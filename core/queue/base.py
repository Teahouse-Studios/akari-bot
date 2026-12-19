"""Symmetric RPC runtime. Contracts own codecs; transports own delivery."""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
import traceback
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from uuid import uuid4

from core.constants import QueueAlreadyRunning
from core.logger import Logger
from core.queue.backend import create_jobqueue_backend, JobQueueBackend
from core.queue.errors import (
    ERROR_TYPES,
    RpcCancelledError,
    RpcError,
    RpcMethodNotFoundError,
    RpcProtocolError,
    RpcRemoteError,
    RpcTimeoutError,
    RpcUnavailableError,
)
from core.queue.transport import (
    BatchSendResult,
    DEFAULT_TIMEOUT_SECONDS,
    JsonValue,
    PROTOCOL_VERSION,
    RpcRequest,
    RpcResponse,
    MessageTransport,
    MAX_RPC_TRACEBACK_LENGTH,
)
from core.queue.peer import (
    PeerIdentity,
    PeerRegistry,
    PeerSelector,
    ServiceRoute,
    SignalContext,
    SignalReceipt,
    SignalReport,
)

current_peer: ContextVar[type[JobQueueBase] | None] = ContextVar("rpc_current_peer", default=None)
current_request: ContextVar[RpcRequest | None] = ContextVar("rpc_current_request", default=None)
type Handler = Callable[[JsonValue], Awaitable[JsonValue]]
type SignalHandler = Callable[[SignalContext, JsonValue], Awaitable[JsonValue]]

_RPC_CONTEXT_MARKER = "--- RPC request context ---"
_RPC_CALLER_TRACEBACK_MARKER = "caller traceback (originating process):"


class QueueDrainTimeout(TimeoutError):
    """维护窗口未能在预算内排空在途 handler；调用方应放弃本轮维护。"""

    def __init__(self, peer_name: str, pending: list[asyncio.Task]):
        blocked = ", ".join(task.get_name() for task in pending)
        super().__init__(f"{len(pending)} JobQueue handler(s) did not drain for {peer_name}: {blocked}")
        self.peer_name = peer_name
        self.pending = list(pending)


class JobQueueBase:
    name = "Internal|" + str(uuid4())
    _auto_peer_id = True
    TASK_TIMEOUT_SECONDS = DEFAULT_TIMEOUT_SECONDS
    # Abandon is best-effort cleanup.  A database lock or disconnected backend must
    # not keep the caller (or shutdown) blocked after the original RPC has ended.
    ABANDON_TIMEOUT_SECONDS = 5.0
    SHUTDOWN_POLL_LOCK_TIMEOUT_SECONDS = 5.0
    SHUTDOWN_OPERATION_TIMEOUT_SECONDS = 1.0
    MAINTENANCE_POLL_LOCK_TIMEOUT_SECONDS = 5.0
    MAINTENANCE_OPERATION_TIMEOUT_SECONDS = 15.0
    MAINTENANCE_DRAIN_POLL_SECONDS = 0.05
    POLL_INTERVAL_SECONDS = 0.1
    backend: JobQueueBackend | None = None
    registry: PeerRegistry
    transport: MessageTransport
    handlers: dict[str, Handler] = {}
    signal_handlers: dict[str, list[SignalHandler]] = {}
    identity: PeerIdentity | None = None
    _pending: dict[str, asyncio.Future[RpcResponse]] = {}
    _process_tasks: set[asyncio.Task[None]] = set()
    _cleanup_tasks: set[asyncio.Task[None]] = set()
    pause_event = asyncio.Event()
    pause_event.set()
    _poll_lock = asyncio.Lock()
    _maintenance_lock = asyncio.Lock()
    _poller_task: asyncio.Task | None = None
    _ready_event = asyncio.Event()
    _registered = False
    _maintenance_active = False
    _maintenance_owner: asyncio.Task | None = None
    _maintenance_exclusive_owner: asyncio.Task | None = None
    _maintenance_waiters: set[asyncio.Task] = set()
    is_running = False
    _shutting_down = False
    HEARTBEAT_INTERVAL_SECONDS = 15
    RECONCILE_INTERVAL_SECONDS = 10
    _next_heartbeat = 0.0
    _next_reconcile = 0.0

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls.handlers = dict(cls.handlers)
        cls.signal_handlers = {name: list(handlers) for name, handlers in cls.signal_handlers.items()}
        cls.identity = None
        cls._pending = {}
        cls._process_tasks = set()
        cls._cleanup_tasks = set()
        cls.pause_event = asyncio.Event()
        cls.pause_event.set()
        cls._poll_lock = asyncio.Lock()
        cls._maintenance_lock = asyncio.Lock()
        cls._poller_task = None
        cls._ready_event = asyncio.Event()
        cls._registered = False
        cls._maintenance_active = False
        cls._maintenance_owner = None
        cls._maintenance_exclusive_owner = None
        cls._maintenance_waiters = set()
        cls.is_running = False
        cls._shutting_down = False
        cls._next_heartbeat = 0.0
        cls._next_reconcile = 0.0
        cls._auto_peer_id = "name" not in cls.__dict__
        if cls._auto_peer_id:
            cls.name = "Internal|" + str(uuid4())
        if "backend" not in cls.__dict__:
            cls.backend = create_jobqueue_backend("database")
        if cls.backend is None:
            raise TypeError("JobQueue subclasses must configure a complete backend")
        cls.registry = cls.backend.registry
        cls.transport = cls.backend.transport

    @classmethod
    def configure_backend(cls, backend: JobQueueBackend) -> None:
        """在 Peer 启动前装配一套内部一致的控制面和数据面后端。"""
        if cls.is_running:
            raise RuntimeError("Cannot reconfigure a running JobQueue backend")
        if cls._registered:
            raise RuntimeError("Cannot reconfigure a registered JobQueue backend before stopping it")
        if not getattr(backend, "name", None):
            raise TypeError("JobQueue backend must declare a nonempty name")
        if not hasattr(backend, "registry") or not hasattr(backend, "transport"):
            raise TypeError("JobQueue backend must provide both registry and transport")
        cls.backend = backend
        cls.registry = backend.registry
        cls.transport = backend.transport

    @classmethod
    def register(cls, name: str, handler: Handler | None = None):
        """Bind a wire method directly or as a decorator; reject duplicate bindings."""

        def bind(func: Handler):
            if name in cls.handlers:
                raise ValueError(f"RPC method already registered on {cls.__name__}: {name}")
            cls.handlers[name] = func
            return func

        return bind(handler) if handler is not None else bind

    @classmethod
    def configure_peer(
        cls,
        *,
        role: str,
        service: str,
        node_id: str | None = None,
        capabilities: list[str] | tuple[str, ...] = (),
        metadata: dict | None = None,
    ) -> PeerIdentity:
        """Declare the process identity advertised through the shared registry."""
        if cls.is_running:
            raise RuntimeError("Cannot reconfigure a running JobQueue peer")
        if cls._registered:
            raise RuntimeError("Cannot reconfigure a registered JobQueue peer before stopping it")
        if not isinstance(role, str) or not role or len(role) > 32:
            raise ValueError("Peer role must be a nonempty string no longer than 32 characters")
        if not isinstance(service, str) or not service or len(service) > 128:
            raise ValueError("Peer service must be a nonempty string no longer than 128 characters")
        if not isinstance(capabilities, (list, tuple)) or any(
            not isinstance(capability, str) or not capability for capability in capabilities
        ):
            raise ValueError("Peer capabilities must be a list or tuple of nonempty strings")
        peer_id = "Internal|" + str(uuid4()) if cls._auto_peer_id else cls.name
        if not isinstance(peer_id, str) or not peer_id or len(peer_id) > 128:
            raise ValueError("Peer ID must be a nonempty string no longer than 128 characters")
        if metadata is not None and not isinstance(metadata, dict):
            raise TypeError("Peer metadata must be a dictionary")
        peer_metadata = {**(metadata or {}), "pid": os.getpid()}
        json.dumps(peer_metadata, allow_nan=False)
        if node_id is None:
            # 延迟导入配置模板，避免仅导入 JobQueue 基础模块便触发配置系统的初始化副作用。
            from core.config.jobqueue import JobQueueConfig

            node_id = JobQueueConfig.jobqueue_node_id
            if isinstance(node_id, str):
                node_id = node_id.strip() or None
        # 正常启动会在 pre_init 中持久化缺失值；此回退仅供绕过守护进程的独立入口和测试使用。
        resolved_node_id = str(uuid4()) if node_id is None else node_id
        if not isinstance(resolved_node_id, str) or not resolved_node_id or len(resolved_node_id) > 128:
            raise ValueError("Peer node ID must be a nonempty string no longer than 128 characters")
        identity = PeerIdentity(
            peer_id=peer_id,
            node_id=resolved_node_id,
            role=role,
            service=service,
            capabilities=tuple(capabilities),
            metadata=peer_metadata,
        )
        # 所有可能失败的验证完成后再切换类级生命周期状态，避免半配置污染。
        cls.name = peer_id
        cls.identity = identity
        cls._ready_event.clear()
        cls._registered = False
        cls._maintenance_active = False
        cls._maintenance_owner = None
        cls._maintenance_exclusive_owner = None
        cls._maintenance_waiters.clear()
        cls._shutting_down = False
        cls.pause_event.set()
        from core.constants import Info

        Info.peer_id = peer_id
        Info.peer_role = role
        return identity

    @classmethod
    def on_signal(cls, name: str, handler: SignalHandler | None = None):
        """Register one of any number of local subscribers for a signal name."""

        def bind(func: SignalHandler):
            cls.signal_handlers.setdefault(name, []).append(func)
            return func

        return bind(handler) if handler is not None else bind

    @classmethod
    def validate_target(cls, target: str) -> None:
        if not isinstance(target, str) or not target:
            raise RpcUnavailableError("RPC destination is missing.", target=target)

    @classmethod
    async def ensure_target_available(cls, target: str, route: ServiceRoute | None = None) -> None:
        """Optionally verify a destination against an authoritative transport directory."""

    @classmethod
    async def resolve_target(cls, target: str | ServiceRoute) -> str:
        """Resolve a logical service route from the authoritative peer directory."""
        if isinstance(target, str):
            return target
        peer = await cls.registry.select_route(target)
        if peer is None:
            return target.service
        cls._update_peer_cache(peer.snapshot())
        return peer.peer_id

    @classmethod
    def _request_duration(cls, timeout: float | None) -> float:
        if timeout is not None and (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("RPC timeout must be a positive finite duration.")
        duration = cls.TASK_TIMEOUT_SECONDS if timeout is None else min(timeout, cls.TASK_TIMEOUT_SECONDS)
        if (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or not math.isfinite(duration)
            or duration <= 0
        ):
            raise ValueError("RPC timeout must be a positive finite duration.")
        return float(duration)

    @staticmethod
    def _target_label(target: str | ServiceRoute) -> str:
        return target if isinstance(target, str) else target.service

    @classmethod
    def _request(
        cls,
        target: str,
        method: str,
        payload: JsonValue,
        timeout: float | None,
        *,
        message_kind: str = "rpc",
        correlation_id: str | None = None,
        expects_response: bool = True,
        task_id: str | None = None,
        deadline: float | None = None,
        caller_traceback: str | None = None,
    ) -> RpcRequest:
        task_id = task_id or str(uuid4())
        try:
            cls.validate_target(target)
        except RpcError as exc:
            exc.method, exc.target, exc.task_id = method, target, task_id
            raise
        if not isinstance(method, str) or not method:
            raise ValueError("RPC method must be a nonempty string.")
        if len(method) > 512:
            raise ValueError("RPC method must be no longer than 512 characters.")
        if len(target) > 512:
            raise ValueError("RPC destination must be no longer than 512 characters.")
        if message_kind not in ("rpc", "signal"):
            raise ValueError("RPC message kind must be rpc or signal.")
        if not isinstance(expects_response, bool):
            raise TypeError("RPC expects_response must be a boolean.")
        if caller_traceback is not None and (
            not isinstance(caller_traceback, str) or len(caller_traceback) > MAX_RPC_TRACEBACK_LENGTH
        ):
            raise ValueError("RPC caller traceback must be a string within the protocol size limit.")
        duration = cls._request_duration(timeout)
        json.dumps(payload, allow_nan=False)
        deadline = time.time() + duration if deadline is None else deadline
        if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
            raise ValueError("RPC deadline must be a finite timestamp.")
        return RpcRequest(
            task_id,
            target,
            method,
            payload,
            deadline,
            source_peer_id=cls.name,
            correlation_id=correlation_id,
            message_kind=message_kind,
            expects_response=expects_response,
            caller_traceback=caller_traceback,
        )

    @staticmethod
    def _truncate_traceback(
        value: str,
        limit: int = MAX_RPC_TRACEBACK_LENGTH,
        marker: str = "\n... traceback truncated ...\n",
    ) -> str:
        if len(value) <= limit:
            return value
        if limit <= len(marker):
            return value[:limit]
        head = (limit - len(marker)) // 2
        tail = limit - len(marker) - head
        return value[:head] + marker + value[-tail:]

    @classmethod
    def _capture_caller_traceback(cls) -> str:
        frames = traceback.format_stack()
        details = "".join(frames[:-2])
        parent = current_request.get()
        if parent is not None and parent.caller_traceback:
            details += (
                "\n--- parent RPC request ---\n"
                f"method: {parent.method}\n"
                f"target: {parent.target}\n"
                f"task_id: {parent.task_id}\n"
                f"{parent.caller_traceback.rstrip()}"
            )
        return cls._truncate_traceback(details)

    @classmethod
    def _format_error_details(
        cls,
        request: RpcRequest,
        remote_traceback: str,
        *,
        caller_traceback: str | None = None,
    ) -> str:
        remote_traceback = remote_traceback.rstrip() if isinstance(remote_traceback, str) else ""
        context_prefix = "\n".join(
            [
                _RPC_CONTEXT_MARKER,
                f"method: {request.method}",
                f"target: {request.target}",
                f"task_id: {request.task_id}",
                f"source_peer_id: {request.source_peer_id or '<unknown>'}",
            ]
        )
        if caller_traceback is None:
            caller_traceback = request.caller_traceback
        caller_traceback = caller_traceback.rstrip() if isinstance(caller_traceback, str) else ""
        caller_label = _RPC_CALLER_TRACEBACK_MARKER

        # Keep request metadata intact, then divide the remaining budget
        # between the remote traceback and the originating-process stack.
        if caller_traceback:
            fixed_context = f"{context_prefix}\n{caller_label}"
            available = MAX_RPC_TRACEBACK_LENGTH - len(fixed_context) - 1
            if remote_traceback:
                available -= 2
            available = max(0, available)
            caller_reserve = min(len(caller_traceback), available // 2 if remote_traceback else available)
            remote_budget = min(len(remote_traceback), available - caller_reserve)
            caller_budget = min(len(caller_traceback), available - remote_budget)
            remote_traceback = cls._truncate_traceback(
                remote_traceback,
                remote_budget,
                "\n... remote traceback truncated ...\n",
            )
            caller_traceback = cls._truncate_traceback(caller_traceback, caller_budget)
            context_details = f"{fixed_context}\n{caller_traceback}"
        else:
            context_details = context_prefix
            remote_budget = MAX_RPC_TRACEBACK_LENGTH - len(context_details) - (2 if remote_traceback else 0)
            remote_traceback = cls._truncate_traceback(
                remote_traceback,
                max(0, remote_budget),
                "\n... remote traceback truncated ...\n",
            )

        details = "\n\n".join(part for part in (remote_traceback, context_details) if part)
        # The allocation above is exact; retain a defensive guard if future
        # context fields change without updating the budget calculation.
        return cls._truncate_traceback(details)

    @staticmethod
    def _has_request_context(request: RpcRequest, details: str) -> bool:
        if not isinstance(details, str) or _RPC_CONTEXT_MARKER not in details:
            return False
        return all(
            field in details
            for field in (
                f"method: {request.method}",
                f"target: {request.target}",
                f"task_id: {request.task_id}",
            )
        )

    @classmethod
    def _remote_traceback_part(cls, request: RpcRequest, details: str) -> str:
        if not cls._has_request_context(request, details):
            return details
        return details.split(f"\n\n{_RPC_CONTEXT_MARKER}", 1)[0].rstrip()

    @classmethod
    def _merge_error_traceback(
        cls,
        request: RpcRequest,
        remote_traceback: str | None,
        *,
        caller_traceback: str | None = None,
    ) -> str:
        remote_traceback = remote_traceback if isinstance(remote_traceback, str) else ""
        if caller_traceback is None:
            caller_traceback = request.caller_traceback
        caller_traceback = caller_traceback if isinstance(caller_traceback, str) else ""
        if remote_traceback and cls._has_request_context(request, remote_traceback):
            # Current receivers send a complete diagnostic. Rebuild it with the
            # locally captured caller stack so a small intermediary cannot
            # replace the authoritative origin with a truncated copy.
            remote_part = cls._remote_traceback_part(request, remote_traceback)
            if caller_traceback:
                return cls._format_error_details(request, remote_part, caller_traceback=caller_traceback)
            return cls._truncate_traceback(remote_traceback)
        return cls._format_error_details(request, remote_traceback, caller_traceback=caller_traceback)

    @classmethod
    def _annotate_error(
        cls,
        error: RpcError,
        *,
        method: str,
        target: str,
        task_id: str,
        caller_traceback: str | None = None,
    ) -> RpcError:
        error.method = method
        error.target = target
        error.task_id = task_id
        existing_traceback = getattr(error, "traceback", "")
        if caller_traceback is not None and not getattr(error, "caller_traceback", ""):
            error.caller_traceback = caller_traceback
        request = RpcRequest(
            task_id,
            target,
            method,
            None,
            0,
            source_peer_id=cls.name,
            caller_traceback=getattr(error, "caller_traceback", None) or caller_traceback,
        )
        diagnostic_traceback = existing_traceback
        if not isinstance(diagnostic_traceback, str) or not diagnostic_traceback:
            diagnostic_traceback = str(error) or type(error).__name__
        error.traceback = cls._merge_error_traceback(
            request,
            diagnostic_traceback,
            caller_traceback=getattr(error, "caller_traceback", None) or caller_traceback,
        )
        return error

    @staticmethod
    def _validate_batch_result(requests: list[RpcRequest], result: BatchSendResult) -> None:
        if not isinstance(result, BatchSendResult):
            raise RpcProtocolError("Transport returned an invalid batch delivery result.")
        expected = {request.task_id for request in requests}
        if len(expected) != len(requests):
            raise RpcProtocolError("Transport batch contains duplicate task IDs.")
        reported = set(result.accepted) | result.rejected.keys() | set(result.unknown)
        if reported != expected:
            raise RpcProtocolError("Transport batch delivery result does not cover exactly the submitted requests.")

    @classmethod
    async def _abandon_with_timeout(cls, task_ids: list[str]) -> None:
        if not task_ids:
            return
        abandon_task = asyncio.create_task(cls.transport.abandon(task_ids))
        cls._cleanup_tasks.add(abandon_task)
        try:
            done, _ = await asyncio.wait((abandon_task,), timeout=cls.ABANDON_TIMEOUT_SECONDS)
        except asyncio.CancelledError:
            abandon_task.add_done_callback(cls._abandon_task_done)
            raise
        if not done:
            abandon_task.add_done_callback(cls._abandon_task_done)
            Logger.error(f"Timed out cleaning up {len(task_ids)} abandoned JobQueue delivery(ies).")
            return
        abandon_task.result()

    @classmethod
    def _abandon_task_done(cls, task: asyncio.Task) -> None:
        cls._cleanup_tasks.discard(task)
        if task.cancelled():
            return
        try:
            task.result()
        except Exception:
            Logger.exception("Abandoned JobQueue delivery cleanup failed after cancellation.")

    @classmethod
    async def call(
        cls,
        target: str | ServiceRoute,
        method: str,
        payload: JsonValue,
        *,
        timeout: float | None = None,
    ) -> JsonValue:
        task_id = str(uuid4())
        deadline = time.time() + cls._request_duration(timeout)
        resolved_target = cls._target_label(target)
        caller_traceback = cls._capture_caller_traceback()
        future = None
        response_received = False
        try:
            async with asyncio.timeout(max(0, deadline - time.time())):
                resolved_target = await cls.resolve_target(target)
                request = cls._request(
                    resolved_target,
                    method,
                    payload,
                    timeout,
                    task_id=task_id,
                    deadline=deadline,
                    caller_traceback=caller_traceback,
                )
                future = asyncio.get_running_loop().create_future()
                cls._pending[request.task_id] = future
                await cls.ensure_target_available(
                    resolved_target,
                    target if isinstance(target, ServiceRoute) else None,
                )
                await cls.transport.send(request)
                response = await future
                response_received = True
            return cls._decode_response(request, response)
        except RpcError as exc:
            raise cls._annotate_error(
                exc,
                method=method,
                target=resolved_target,
                task_id=task_id,
                caller_traceback=caller_traceback,
            )
        except TimeoutError as exc:
            error = RpcTimeoutError(
                f"RPC {method} on {resolved_target} exceeded its deadline; remote completion is unknown.",
            )
            raise cls._annotate_error(
                error,
                method=method,
                target=resolved_target,
                task_id=task_id,
                caller_traceback=caller_traceback,
            ) from exc
        finally:
            cls._pending.pop(task_id, None)
            if future is not None and not future.done():
                future.cancel()
            # send() 可能在 INSERT 已提交后才因取消或连接异常返回。只要已建立
            # 本地 waiter，就按“投递结果未知”处理并尝试删除该任务；删除不存在的 ID
            # 是安全的，且不会取消已经开始的远端处理器。
            if future is not None and not response_received:
                try:
                    await cls._abandon_with_timeout([task_id])
                except Exception:
                    Logger.exception(f"Failed to clean up abandoned RPC {task_id}.")

    @classmethod
    async def submit(
        cls,
        target: str | ServiceRoute,
        method: str,
        payload: JsonValue,
        *,
        timeout: float | None = None,
    ) -> str:
        """Return an accepted task ID; acceptance does not promise execution success."""
        task_id = str(uuid4())
        deadline = time.time() + cls._request_duration(timeout)
        resolved_target = cls._target_label(target)
        caller_traceback = cls._capture_caller_traceback()
        try:
            async with asyncio.timeout(max(0, deadline - time.time())):
                resolved_target = await cls.resolve_target(target)
                request = cls._request(
                    resolved_target,
                    method,
                    payload,
                    timeout,
                    expects_response=False,
                    task_id=task_id,
                    deadline=deadline,
                    caller_traceback=caller_traceback,
                )
                await cls.ensure_target_available(
                    resolved_target,
                    target if isinstance(target, ServiceRoute) else None,
                )
                await cls.transport.send(request)
        except RpcError as exc:
            raise cls._annotate_error(
                exc,
                method=method,
                target=resolved_target,
                task_id=task_id,
                caller_traceback=caller_traceback,
            )
        except TimeoutError as exc:
            error = RpcTimeoutError(f"RPC submission {method} exceeded its deadline; acceptance is unknown.")
            raise cls._annotate_error(
                error,
                method=method,
                target=resolved_target,
                task_id=task_id,
                caller_traceback=caller_traceback,
            ) from exc
        return task_id

    @classmethod
    async def emit_signal(
        cls,
        name: str,
        payload: JsonValue,
        selector: PeerSelector | None = None,
        *,
        timeout: float | None = 30,
    ) -> SignalReceipt:
        """Fan out one signal into an independent direct delivery per ready peer."""
        event_id = str(uuid4())
        deadline = time.time() + cls._request_duration(timeout)
        peers = []
        requests = []
        batch_result = BatchSendResult()
        submitted = False
        caller_traceback = None if name.startswith("peer.") else cls._capture_caller_traceback()
        try:
            async with asyncio.timeout(max(0, deadline - time.time())):
                peers = await cls.registry.resolve(selector)
                for peer in peers:
                    cls._update_peer_cache(peer.snapshot())
                requests = [
                    cls._request(
                        peer.peer_id,
                        name,
                        payload,
                        timeout,
                        message_kind="signal",
                        correlation_id=event_id,
                        expects_response=False,
                        deadline=deadline,
                        caller_traceback=caller_traceback,
                    )
                    for peer in peers
                ]
                if requests:
                    batch_result = await cls.transport.send_many(requests)
                    cls._validate_batch_result(requests, batch_result)
                submitted = True
        except RpcError as exc:
            raise cls._annotate_error(
                exc,
                method=name,
                target="fan-out",
                task_id=event_id,
                caller_traceback=caller_traceback,
            )
        except TimeoutError as exc:
            error = RpcTimeoutError(f"Signal submission {name} exceeded its deadline; acceptance is unknown.")
            raise cls._annotate_error(
                error,
                method=name,
                target="fan-out",
                task_id=event_id,
                caller_traceback=caller_traceback,
            ) from exc
        finally:
            if requests and not submitted:
                try:
                    await cls._abandon_with_timeout([request.task_id for request in requests])
                except Exception:
                    Logger.exception(f"Failed to clean up interrupted signal fan-out {event_id}.")
        task_to_peer = {request.task_id: peer.peer_id for peer, request in zip(peers, requests)}
        return SignalReceipt(
            event_id,
            {
                task_to_peer[request.task_id]: request.task_id
                for request in requests
                if request.task_id in batch_result.accepted
            },
            {
                task_to_peer[request.task_id]: batch_result.rejected[request.task_id]
                for request in requests
                if request.task_id in batch_result.rejected
            },
            tuple(task_to_peer[request.task_id] for request in requests if request.task_id in batch_result.unknown),
        )

    @classmethod
    async def gather_signal(
        cls,
        name: str,
        payload: JsonValue,
        selector: PeerSelector | None = None,
        *,
        timeout: float | None = 30,
    ) -> SignalReport:
        """Fan out a signal and collect each process instance's independent ACK."""
        event_id = str(uuid4())
        deadline = time.time() + cls._request_duration(timeout)
        peers = []
        requests = []
        futures = {}
        outcomes = []
        batch_result = BatchSendResult()
        completed = False
        caller_traceback = None if name.startswith("peer.") else cls._capture_caller_traceback()
        try:
            try:
                async with asyncio.timeout(max(0, deadline - time.time())):
                    peers = await cls.registry.resolve(selector)
                    for peer in peers:
                        cls._update_peer_cache(peer.snapshot())
                    requests = [
                        cls._request(
                            peer.peer_id,
                            name,
                            payload,
                            timeout,
                            message_kind="signal",
                            correlation_id=event_id,
                            deadline=deadline,
                            caller_traceback=caller_traceback,
                        )
                        for peer in peers
                    ]
                    for request in requests:
                        future = asyncio.get_running_loop().create_future()
                        cls._pending[request.task_id] = future
                        futures[request.task_id] = future
                    if requests:
                        batch_result = await cls.transport.send_many(requests)
                        cls._validate_batch_result(requests, batch_result)
            except RpcError as exc:
                raise cls._annotate_error(
                    exc,
                    method=name,
                    target="fan-out",
                    task_id=event_id,
                    caller_traceback=caller_traceback,
                )
            except TimeoutError as exc:
                error = RpcTimeoutError(f"Signal submission {name} exceeded its deadline; acceptance is unknown.")
                raise cls._annotate_error(
                    error,
                    method=name,
                    target="fan-out",
                    task_id=event_id,
                    caller_traceback=caller_traceback,
                ) from exc

            async def wait_one(request: RpcRequest):
                if request.task_id in batch_result.rejected:
                    return cls._annotate_error(
                        RpcUnavailableError(batch_result.rejected[request.task_id]),
                        method=name,
                        target=request.target,
                        task_id=request.task_id,
                        caller_traceback=request.caller_traceback,
                    )
                if request.task_id in batch_result.unknown:
                    return cls._annotate_error(
                        RpcUnavailableError("Signal delivery acceptance is unknown."),
                        method=name,
                        target=request.target,
                        task_id=request.task_id,
                        caller_traceback=request.caller_traceback,
                    )
                try:
                    async with asyncio.timeout(max(0, request.deadline - time.time())):
                        response = await futures[request.task_id]
                except RpcError as exc:
                    return cls._annotate_error(
                        exc,
                        method=name,
                        target=request.target,
                        task_id=request.task_id,
                        caller_traceback=request.caller_traceback,
                    )
                except TimeoutError:
                    return cls._annotate_error(
                        RpcTimeoutError("Signal acknowledgement exceeded its deadline."),
                        method=name,
                        target=request.target,
                        task_id=request.task_id,
                        caller_traceback=request.caller_traceback,
                    )
                except Exception as exc:
                    remote_traceback = traceback.format_exc()
                    return cls._annotate_error(
                        RpcRemoteError(
                            str(exc),
                            remote_type=type(exc).__name__,
                            traceback=cls._format_error_details(
                                request,
                                remote_traceback,
                                caller_traceback=request.caller_traceback,
                            ),
                            caller_traceback=request.caller_traceback or "",
                            remote_traceback=remote_traceback,
                        ),
                        method=name,
                        target=request.target,
                        task_id=request.task_id,
                        caller_traceback=request.caller_traceback,
                    )
                try:
                    return cls._decode_response(request, response)
                except RpcError as exc:
                    return cls._annotate_error(
                        exc,
                        method=name,
                        target=request.target,
                        task_id=request.task_id,
                        caller_traceback=request.caller_traceback,
                    )
                except Exception as exc:
                    remote_traceback = traceback.format_exc()
                    return cls._annotate_error(
                        RpcRemoteError(
                            str(exc),
                            remote_type=type(exc).__name__,
                            traceback=cls._format_error_details(
                                request,
                                remote_traceback,
                                caller_traceback=request.caller_traceback,
                            ),
                            caller_traceback=request.caller_traceback or "",
                            remote_traceback=remote_traceback,
                        ),
                        method=name,
                        target=request.target,
                        task_id=request.task_id,
                        caller_traceback=request.caller_traceback,
                    )

            outcomes = await asyncio.gather(*(wait_one(request) for request in requests))
            completed = True
        finally:
            abandoned = []
            for request in requests:
                future = cls._pending.pop(request.task_id, None)
                if not completed or future is None or future.cancelled() or not future.done():
                    abandoned.append(request.task_id)
                if future is not None and not future.done():
                    future.cancel()
            if abandoned:
                try:
                    await cls._abandon_with_timeout(abandoned)
                except Exception:
                    Logger.exception(f"Failed to clean up {len(abandoned)} abandoned signal deliveries.")
        results, errors = {}, {}
        for peer, outcome in zip(peers, outcomes):
            if isinstance(outcome, BaseException):
                errors[peer.peer_id] = getattr(outcome, "traceback", "") or str(outcome)
            else:
                results[peer.peer_id] = outcome
        return SignalReport(event_id, results, errors)

    @classmethod
    def _response_protocol_error(cls, request: RpcRequest, message: str) -> RpcProtocolError:
        caller_traceback = request.caller_traceback if isinstance(request.caller_traceback, str) else ""
        return RpcProtocolError(
            message,
            method=request.method,
            target=request.target,
            task_id=request.task_id,
            traceback=cls._merge_error_traceback(
                request,
                f"RpcProtocolError: {message}",
                caller_traceback=caller_traceback,
            ),
            caller_traceback=caller_traceback,
            remote_traceback="",
        )

    @classmethod
    def _response_tracebacks(cls, request: RpcRequest, error: dict) -> tuple[str, str, str]:
        remote_traceback = error.get("traceback", "")
        request_caller_traceback = request.caller_traceback if isinstance(request.caller_traceback, str) else ""
        response_caller_traceback = error.get("caller_traceback")
        if response_caller_traceback is None or response_caller_traceback == "":
            caller_traceback = request_caller_traceback
        else:
            caller_traceback = response_caller_traceback
        if (
            not isinstance(remote_traceback, str)
            or len(remote_traceback) > MAX_RPC_TRACEBACK_LENGTH
            or not isinstance(caller_traceback, str)
            or len(caller_traceback) > MAX_RPC_TRACEBACK_LENGTH
        ):
            raise cls._response_protocol_error(request, "Invalid RPC response traceback.")
        details = cls._merge_error_traceback(
            request,
            remote_traceback,
            caller_traceback=caller_traceback,
        )
        pure_remote_traceback = cls._remote_traceback_part(request, remote_traceback)
        return pure_remote_traceback, caller_traceback, details

    @classmethod
    def _decode_response(cls, request: RpcRequest, response: RpcResponse) -> JsonValue:
        context = {"method": request.method, "target": request.target, "task_id": request.task_id}
        envelope = response.envelope
        request_caller_traceback = request.caller_traceback if isinstance(request.caller_traceback, str) else ""
        if response.status == "timeout":
            # Timeout rows created by stale-task cleanup may have an empty
            # envelope; when diagnostics are present, preserve them just as
            # for a normal failed response.
            if not isinstance(envelope, dict) or envelope.get("rpc") != PROTOCOL_VERSION:
                raise RpcTimeoutError(
                    "The remote request expired.",
                    traceback=cls._merge_error_traceback(
                        request,
                        "RpcTimeoutError: The remote request expired.",
                        caller_traceback=request_caller_traceback,
                    ),
                    caller_traceback=request_caller_traceback,
                    remote_traceback="",
                    **context,
                )
            error = envelope.get("error")
            if not isinstance(error, dict):
                raise RpcTimeoutError(
                    "The remote request expired.",
                    traceback=cls._merge_error_traceback(
                        request,
                        "RpcTimeoutError: The remote request expired.",
                        caller_traceback=request_caller_traceback,
                    ),
                    caller_traceback=request_caller_traceback,
                    remote_traceback="",
                    **context,
                )
            remote_traceback, caller_traceback, details = cls._response_tracebacks(request, error)
            if not remote_traceback:
                details = cls._merge_error_traceback(
                    request,
                    f"{error.get('type', 'RpcTimeoutError')}: {error.get('message', 'The remote request expired.')}",
                    caller_traceback=caller_traceback,
                )
            raise RpcTimeoutError(
                str(error.get("message", "The remote request expired.")),
                remote_type=str(error.get("type", "")),
                traceback=details,
                caller_traceback=caller_traceback,
                remote_traceback=remote_traceback,
                **context,
            )
        if not isinstance(envelope, dict) or envelope.get("rpc") != PROTOCOL_VERSION:
            raise cls._response_protocol_error(request, "Invalid RPC response envelope.")
        if response.status == "done" and "value" in envelope:
            return envelope["value"]
        error = envelope.get("error")
        if response.status != "failed" or not isinstance(error, dict):
            raise cls._response_protocol_error(request, "Invalid RPC response status or error.")
        error_code = error.get("code")
        if not isinstance(error_code, str):
            raise cls._response_protocol_error(request, "Invalid RPC response error code.")
        error_type = ERROR_TYPES.get(error_code, RpcRemoteError)
        remote_traceback, caller_traceback, details = cls._response_tracebacks(request, error)
        if not remote_traceback:
            details = cls._merge_error_traceback(
                request,
                f"{error.get('type', error_type.__name__)}: {error.get('message', 'Remote RPC failed.')}",
                caller_traceback=caller_traceback,
            )
        raise error_type(
            str(error.get("message", "Remote RPC failed.")),
            remote_type=str(error.get("type", "")),
            traceback=details,
            caller_traceback=caller_traceback,
            remote_traceback=remote_traceback,
            **context,
        )

    @classmethod
    async def _finish_error(
        cls,
        request: RpcRequest,
        error: RpcError,
        remote_type: str = "",
        traceback_details: str = "",
    ) -> None:
        error_payload: dict[str, JsonValue] = {
            "code": error.code,
            "type": remote_type or type(error).__name__,
            "message": str(error),
        }
        if traceback_details:
            error_payload["traceback"] = cls._merge_error_traceback(
                request,
                traceback_details,
                caller_traceback=request.caller_traceback,
            )
        else:
            error_payload["traceback"] = cls._merge_error_traceback(
                request,
                f"{type(error).__name__}: {error}",
                caller_traceback=request.caller_traceback,
            )
        await cls.transport.respond(
            request,
            RpcResponse(
                request.task_id,
                "timeout" if isinstance(error, RpcTimeoutError) else "failed",
                {
                    "rpc": PROTOCOL_VERSION,
                    "error": error_payload,
                },
            ),
        )

    @classmethod
    async def report_error(cls, method: str, details: str) -> None:
        """Override to submit reports without blocking on another RPC."""
        Logger.error(f"RPC {method} failed:\n{details}")

    @classmethod
    async def _process_task(cls, request: RpcRequest) -> None:
        peer_token = current_peer.set(cls)
        request_token = current_request.set(request)
        try:
            if request.version != PROTOCOL_VERSION:
                raise RpcProtocolError(f"Unsupported RPC protocol version: {request.version}.")
            if not isinstance(request.expects_response, bool):
                raise RpcProtocolError("Invalid RPC response expectation flag.")
            if request.caller_traceback is not None and (
                not isinstance(request.caller_traceback, str)
                or len(request.caller_traceback) > MAX_RPC_TRACEBACK_LENGTH
            ):
                raise RpcProtocolError("Invalid RPC caller traceback.")
            if (
                isinstance(request.deadline, bool)
                or not isinstance(request.deadline, (int, float))
                or not math.isfinite(request.deadline)
            ):
                raise RpcProtocolError("Invalid RPC deadline.")
            remaining = min(request.deadline - time.time(), cls._request_duration(None))
            if remaining <= 0:
                raise RpcTimeoutError("Request expired before execution.")
            deadline_scope = asyncio.timeout(remaining)
            try:
                async with deadline_scope:
                    if request.message_kind == "signal":
                        value = await cls._dispatch_signal(request)
                    elif request.message_kind == "rpc":
                        handler = cls.handlers.get(request.method)
                        if handler is None:
                            raise RpcMethodNotFoundError(f"RPC method is not registered: {request.method}.")
                        value = await handler(request.payload)
                    else:
                        raise RpcProtocolError(f"Unsupported message kind: {request.message_kind}.")
                    json.dumps(value, allow_nan=False)
            except TimeoutError as exc:
                if deadline_scope.expired():
                    raise RpcTimeoutError("Remote handler exceeded its deadline.") from exc
                # A handler's own TimeoutError is a remote application failure,
                # distinct from the RPC deadline expiring.
                raise
            await cls.transport.respond(
                request,
                RpcResponse(request.task_id, "done", {"rpc": PROTOCOL_VERSION, "value": value}),
            )
        except asyncio.CancelledError:
            details = cls._format_error_details(request, traceback.format_exc())
            try:
                await asyncio.shield(
                    cls._finish_error(
                        request,
                        RpcCancelledError("Remote handler was cancelled."),
                        traceback_details=details,
                    )
                )
            except Exception:
                Logger.exception(f"Failed to record cancelled RPC {request.task_id}.")
            raise
        except RpcError as exc:
            details = cls._format_error_details(request, traceback.format_exc())
            warning = f"RPC {request.method} ({request.task_id}) failed [{exc.code}]: {exc}"
            if not request.expects_response:
                warning += f"\n{details}"
            Logger.warning(warning)
            await cls._finish_error(request, exc, traceback_details=details)
        except Exception as exc:
            details = cls._format_error_details(request, traceback.format_exc())
            await cls._finish_error(request, RpcRemoteError(str(exc)), type(exc).__name__, details)
            try:
                await cls.report_error(request.method, details)
            except Exception:
                Logger.exception(f"Failed to report RPC error for {request.method}.")
        finally:
            current_request.reset(request_token)
            current_peer.reset(peer_token)

    @classmethod
    async def _dispatch_signal(cls, request: RpcRequest) -> JsonValue:
        context = SignalContext(request.correlation_id or request.task_id, request.source_peer_id, cls.name)
        signal_payload = request.payload
        lifecycle_signals = {
            "peer.ready",
            "peer.welcome",
            "peer.maintenance",
            "peer.resumed",
            "peer.draining",
            "peer.stopped",
        }
        request_payload = request.payload
        if request.method in lifecycle_signals and not isinstance(request_payload, dict):
            raise RpcProtocolError("Peer lifecycle signal payload must be an object.")
        # 生命周期信号的载荷已在上方校验；非字典载荷不会进入这些分支
        lifecycle_data = request_payload if isinstance(request_payload, dict) else {}
        if request.method in ("peer.ready", "peer.welcome"):
            peer_id = lifecycle_data.get("peer_id")
            if not isinstance(peer_id, str) or not peer_id:
                raise RpcProtocolError("Peer lifecycle signal is missing a valid peer ID.")
            if request.source_peer_id != peer_id:
                raise RpcProtocolError("Peer lifecycle signal source does not match its announced peer ID.")
            announced = await cls.registry.resolve(PeerSelector.peer(peer_id))
            if not announced:
                return []
            signal_payload = announced[0].snapshot()
            # Registry 已确认该实例重新处于 ready；允许同一进程内的轮询器重启
            # 覆盖先前 stopped 缓存，同时仍拒绝没有权威租约的迟到 ready 信号。
            cls._update_peer_cache(signal_payload, force=True)
            if request.method == "peer.ready" and request.source_peer_id and cls.identity is not None:
                records = await cls.registry.resolve(PeerSelector.peer(cls.name))
                if records:
                    welcome = cls._request(
                        request.source_peer_id,
                        "peer.welcome",
                        records[0].snapshot(),
                        30,
                        message_kind="signal",
                        correlation_id=context.event_id,
                        expects_response=False,
                    )
                    await cls.transport.send(welcome)
        elif request.method in ("peer.maintenance", "peer.draining", "peer.stopped"):
            peer_id = lifecycle_data.get("peer_id")
            if not isinstance(peer_id, str) or not peer_id:
                raise RpcProtocolError("Peer lifecycle signal is missing a valid peer ID.")
            if request.source_peer_id != peer_id:
                raise RpcProtocolError("Peer lifecycle signal source does not match its announced peer ID.")
            state = {
                "peer.maintenance": "maintenance",
                "peer.draining": "draining",
                "peer.stopped": "stopped",
            }[request.method]
            announced = await cls.registry.lookup(peer_id)
            if announced is None or announced.state != state:
                return []
            signal_payload = announced.snapshot()
            cls._update_peer_cache(signal_payload)
        elif request.method == "peer.resumed":
            peer_id = lifecycle_data.get("peer_id")
            if not isinstance(peer_id, str) or not peer_id:
                raise RpcProtocolError("Peer lifecycle signal is missing a valid peer ID.")
            if request.source_peer_id != peer_id:
                raise RpcProtocolError("Peer lifecycle signal source does not match its announced peer ID.")
            records = await cls.registry.resolve(PeerSelector.peer(peer_id))
            if not records:
                return []
            signal_payload = records[0].snapshot()
            cls._update_peer_cache(signal_payload, force=True)
        handlers = cls.signal_handlers.get(request.method, [])
        outcomes = await asyncio.gather(
            *(handler(context, signal_payload) for handler in handlers), return_exceptions=True
        )
        errors = []
        results: list[JsonValue] = []
        for outcome in outcomes:
            if not isinstance(outcome, BaseException):
                results.append(outcome)
                continue
            error_traceback = "".join(
                traceback.format_exception(type(outcome), outcome, outcome.__traceback__)
            ).rstrip()
            errors.append(f"{type(outcome).__name__}: {outcome}\n{error_traceback}")
        if errors:
            raise RuntimeError("; ".join(errors))
        return results

    @classmethod
    async def _refresh_peer_cache(cls):
        expired_peer_ids = await cls.registry.expire_stale()
        records = await cls.registry.resolve()
        from core.alive import Alive

        for peer_id in expired_peer_ids:
            data = Alive.values.get(peer_id, {})
            Alive.refresh_peer(
                peer_id,
                str(data.get("service", "")),
                role=str(data.get("role", "client")),
                state="stopped",
                capabilities=list(data.get("capabilities", [])),
                metadata={
                    key: value
                    for key, value in data.items()
                    if key
                    not in {
                        "peer_id",
                        "client_name",
                        "service",
                        "role",
                        "state",
                        "capabilities",
                        "lease_until",
                        "ts",
                    }
                },
            )
        Alive.replace_peers(records)
        return records

    @staticmethod
    def _update_peer_cache(snapshot: dict, *, force: bool = False) -> None:
        from core.alive import Alive

        peer_id = snapshot.get("peer_id")
        if not isinstance(peer_id, str) or not peer_id:
            return
        lease_until = snapshot.get("lease_until")
        if isinstance(lease_until, (int, float)):
            from datetime import UTC, datetime

            lease_until = datetime.fromtimestamp(lease_until, UTC)
        Alive.refresh_peer(
            peer_id,
            str(snapshot.get("service", "")),
            role=str(snapshot.get("role", "client")),
            state=str(snapshot.get("state", "ready")),
            capabilities=list(snapshot.get("capabilities", [])),
            metadata=dict(snapshot.get("metadata", {})),
            lease_until=lease_until,
            force=force,
        )

    @classmethod
    def _process_task_done(cls, task: asyncio.Task[None]) -> None:
        cls._process_tasks.discard(task)
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception:
            Logger.exception(f"Unhandled {cls.__name__} RPC task failure.")

    @classmethod
    async def _check_queue(cls, target: str | None = None, claim_new: bool = True):
        if cls._pending:
            for response in await cls.transport.consume_responses(list(cls._pending)):
                future = cls._pending.get(response.task_id)
                if future is not None and not future.done():
                    future.set_result(response)
        if not claim_new:
            return
        targets = [cls.name]
        if target:
            targets.append(target)
        elif cls.identity is not None:
            targets.append(cls.identity.service)
        for request in await cls.transport.receive(list(dict.fromkeys(targets)), cls.name):
            task = asyncio.create_task(
                cls._process_task(request), name=f"{request.message_kind}:{request.method}:{request.task_id}"
            )
            cls._process_tasks.add(task)
            task.add_done_callback(cls._process_task_done)

    @classmethod
    async def check_job_queue(cls, target: str | None = None):
        if cls.is_running:
            raise QueueAlreadyRunning
        current = asyncio.current_task()
        cls._poller_task = current
        cls.is_running = True
        graceful_stop = False
        backend_started = False
        backend = cls.backend
        if backend is None:
            cls.is_running = False
            raise RuntimeError("JobQueue backend has not been configured")
        try:
            await backend.start(cls.identity)
            backend_started = True
            await cls._start_peer()
            while True:
                async with cls._poll_lock:
                    await cls._check_queue(target, claim_new=cls.pause_event.is_set())
                    await cls._maintain_peer()
                await asyncio.sleep(cls.POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            graceful_stop = True
            raise
        finally:
            if graceful_stop or cls._shutting_down or cls._registered:
                try:
                    async with asyncio.timeout(cls.SHUTDOWN_OPERATION_TIMEOUT_SECONDS):
                        await cls._stop_peer()
                except TimeoutError:
                    Logger.warning(f"Timed out stopping JobQueue peer {cls.name} after poller exit.")
            cls.is_running = False
            if cls._poller_task is current:
                cls._poller_task = None
            for task_id, future in list(cls._pending.items()):
                if not future.done():
                    future.set_result(
                        RpcResponse(
                            task_id,
                            "failed",
                            {
                                "rpc": PROTOCOL_VERSION,
                                "error": {
                                    "code": "unavailable",
                                    "type": "RpcUnavailableError",
                                    "message": "Local RPC result pump stopped.",
                                },
                            },
                        )
                    )
            pending_task_ids = list(cls._pending)
            if pending_task_ids:
                try:
                    await cls._abandon_with_timeout(pending_task_ids)
                except Exception:
                    Logger.exception(f"Failed to clean up {len(pending_task_ids)} RPCs after result pump stopped.")
            if backend_started or backend.ready:
                try:
                    await asyncio.shield(backend.close())
                except Exception:
                    Logger.exception(f"Failed to close JobQueue backend {backend.name}.")

    @classmethod
    async def wait_ready(cls, timeout: float = 30) -> None:
        if cls.identity is None or cls._ready_event.is_set():
            return
        async with asyncio.timeout(timeout):
            while not cls._ready_event.is_set():
                task = cls._poller_task
                if task is not None and task.done():
                    await task
                    raise RuntimeError("JobQueue poller stopped before peer registration completed")
                await asyncio.sleep(0.01)

    @classmethod
    async def _start_peer(cls) -> None:
        if cls.identity is None:
            return
        try:
            await cls.registry.register(cls.identity, "starting")
        except (Exception, asyncio.CancelledError):
            # register() 也可能在事务已提交后才因取消或连接状态异常返回。
            # 以唯一 peer_id 尝试回滚，不让半注册实例保留到租约自然过期。
            try:
                await asyncio.shield(cls.registry.unregister(cls.name))
            except Exception:
                Logger.exception(f"Failed to roll back partial JobQueue registration for {cls.name}.")
            raise
        cls._registered = True
        if not await cls.registry.set_state(cls.name, "ready"):
            await cls.registry.register(cls.identity, "ready")
        records = await cls._refresh_peer_cache()
        own = next((record for record in records if record.peer_id == cls.name), None)
        if own is not None:
            await cls.emit_signal(
                "peer.ready",
                own.snapshot(),
                PeerSelector.all().excluding(cls.name),
                timeout=30,
            )
        now = time.monotonic()
        cls._next_heartbeat = now + cls.HEARTBEAT_INTERVAL_SECONDS
        cls._next_reconcile = now + cls.RECONCILE_INTERVAL_SECONDS
        cls._ready_event.set()

    @classmethod
    async def _maintain_peer(cls) -> None:
        if cls.identity is None or cls._shutting_down or cls._maintenance_active:
            return
        now = time.monotonic()
        if now >= cls._next_heartbeat:
            if not await cls.registry.renew(cls.identity):
                await cls.registry.register(cls.identity, "ready")
            cls._next_heartbeat = now + cls.HEARTBEAT_INTERVAL_SECONDS
        if now >= cls._next_reconcile:
            await cls._refresh_peer_cache()
            cls._next_reconcile = now + cls.RECONCILE_INTERVAL_SECONDS

    @classmethod
    async def _stop_peer(cls) -> None:
        if cls.identity is None or not cls._registered:
            return
        unregistered = False
        try:
            await cls.registry.set_state(cls.name, "draining")
            unregistered = await cls.registry.unregister(cls.name)
            if unregistered:
                record = await cls.registry.lookup(cls.name)
                await cls.emit_signal(
                    "peer.stopped",
                    record.snapshot() if record is not None else cls.identity.snapshot("stopped"),
                    PeerSelector.all().excluding(cls.name),
                    timeout=10,
                )
        except Exception:
            Logger.exception(f"Failed to publish peer shutdown for {cls.name}.")
        finally:
            cls._ready_event.clear()
            cls._maintenance_active = False
            from core.alive import Alive

            Alive.refresh_peer(
                cls.name,
                cls.identity.service,
                role=cls.identity.role,
                state="stopped",
                capabilities=list(cls.identity.capabilities),
                metadata=cls.identity.metadata,
            )
            if not unregistered:
                try:
                    async with asyncio.timeout(cls.SHUTDOWN_OPERATION_TIMEOUT_SECONDS):
                        await cls.registry.unregister(cls.name)
                except TimeoutError:
                    Logger.warning(f"Timed out unregistering JobQueue peer {cls.name}.")
                except Exception:
                    Logger.exception(f"Failed to unregister JobQueue peer {cls.name}.")
            cls._registered = False

    @classmethod
    async def cancel_process_tasks(cls) -> None:
        current = asyncio.current_task()
        tasks = [task for task in cls._process_tasks if task is not current]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            done, _ = await asyncio.wait(tasks, timeout=cls.SHUTDOWN_OPERATION_TIMEOUT_SECONDS)
            await asyncio.gather(*done, return_exceptions=True)
            cls._process_tasks.difference_update(done)
        cleanup_tasks = [task for task in cls._cleanup_tasks if task is not current]
        for task in cleanup_tasks:
            if not task.done():
                task.cancel()
        if cleanup_tasks:
            done, _ = await asyncio.wait(cleanup_tasks, timeout=cls.SHUTDOWN_OPERATION_TIMEOUT_SECONDS)
            await asyncio.gather(*done, return_exceptions=True)
            cls._cleanup_tasks.difference_update(done)

    @classmethod
    async def wait_process_tasks(cls, timeout: float | None = None) -> list[asyncio.Task]:
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        while True:
            current = asyncio.current_task()
            # 等维护锁的任务只有在本窗口释放后才会继续，等它们必然互锁；它们在
            # 此之前也不会执行模块代码，因此不计入排空范围。
            tasks = [
                task
                for task in cls._process_tasks
                if task is not current and not task.done() and task not in cls._maintenance_waiters
            ]
            if not tasks:
                return []
            if deadline is None:
                wait_timeout = cls.MAINTENANCE_DRAIN_POLL_SECONDS
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return tasks
                wait_timeout = min(remaining, cls.MAINTENANCE_DRAIN_POLL_SECONDS)
            # 分片等待：在途 handler 随时可能转为等待维护锁，须重新筛选。
            await asyncio.wait(tasks, timeout=wait_timeout)

    @classmethod
    async def stop_job_queue(cls) -> None:
        task = cls._poller_task
        if task is None or task is asyncio.current_task():
            if cls._registered:
                try:
                    async with asyncio.timeout(cls.SHUTDOWN_OPERATION_TIMEOUT_SECONDS):
                        await cls._stop_peer()
                except TimeoutError:
                    Logger.warning(f"Timed out stopping JobQueue peer {cls.name}.")
            return
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if cls._registered:
            try:
                async with asyncio.timeout(cls.SHUTDOWN_OPERATION_TIMEOUT_SECONDS):
                    await cls._stop_peer()
            except TimeoutError:
                Logger.warning(f"Timed out stopping JobQueue peer {cls.name}.")

    @classmethod
    async def _acquire_shutdown_poll_lock(cls) -> bool:
        try:
            async with asyncio.timeout(cls.SHUTDOWN_POLL_LOCK_TIMEOUT_SECONDS):
                await cls._poll_lock.acquire()
        except TimeoutError:
            Logger.warning(f"Timed out waiting for JobQueue poll lock while shutting down {cls.name}.")
            return False
        return True

    @classmethod
    async def begin_shutdown(cls) -> None:
        already_shutting_down = cls._shutting_down
        cls._shutting_down = True
        cls.pause_event.clear()
        poll_lock_acquired = True
        if not already_shutting_down and cls._registered:
            poll_lock_acquired = await cls._acquire_shutdown_poll_lock()
            if poll_lock_acquired:
                cls._poll_lock.release()
        if already_shutting_down or cls.identity is None or not cls._registered or not poll_lock_acquired:
            return
        try:
            async with asyncio.timeout(cls.SHUTDOWN_OPERATION_TIMEOUT_SECONDS):
                await cls.registry.set_state(cls.name, "draining")
                cls._update_peer_cache(cls.identity.snapshot("draining"))
                await cls.emit_signal(
                    "peer.draining",
                    cls.identity.snapshot("draining"),
                    PeerSelector.all().excluding(cls.name),
                    timeout=10,
                )
        except TimeoutError:
            Logger.warning(f"Timed out publishing JobQueue peer shutdown for {cls.name}.")
        except Exception:
            Logger.exception(f"Failed to publish peer draining state for {cls.name}.")

    @classmethod
    @asynccontextmanager
    async def maintenance_window(cls, *, exclusive: bool = True):
        """Drain handlers, optionally excluding polling while the body runs."""
        current = asyncio.current_task()
        if current is None:
            raise RuntimeError("maintenance_window must be used within a running event loop")
        if cls._maintenance_owner is current:
            if exclusive and cls._maintenance_exclusive_owner is not current:
                poll_lock_acquired = await cls._acquire_poll_lock(
                    cls.MAINTENANCE_POLL_LOCK_TIMEOUT_SECONDS,
                    "maintenance",
                )
                if not poll_lock_acquired:
                    raise TimeoutError("Timed out waiting for JobQueue poll lock during maintenance.")
                try:
                    cls._maintenance_exclusive_owner = current
                    try:
                        yield
                    finally:
                        cls._maintenance_exclusive_owner = None
                finally:
                    if poll_lock_acquired:
                        cls._poll_lock.release()
            else:
                # asyncio.Lock 不可重入；嵌套窗口复用同一任务已有的范围。
                yield
            return
        cls._maintenance_waiters.add(current)
        try:
            async with cls._maintenance_lock:
                cls._maintenance_waiters.discard(current)
                cls.pause_event.clear()
                maintenance_started = False
                try:
                    poll_lock_acquired = await cls._acquire_poll_lock(
                        cls.MAINTENANCE_POLL_LOCK_TIMEOUT_SECONDS,
                        "maintenance",
                    )
                    if not poll_lock_acquired:
                        raise TimeoutError("Timed out waiting for JobQueue poll lock during maintenance.")
                    cls._poll_lock.release()
                    deadline = time.monotonic() + cls.MAINTENANCE_OPERATION_TIMEOUT_SECONDS
                    async with asyncio.timeout_at(deadline):
                        maintenance_started = await cls._begin_maintenance()
                    pending = await cls.wait_process_tasks(deadline - time.monotonic())
                    if pending:
                        error = QueueDrainTimeout(cls.name, pending)
                        Logger.warning(str(error))
                        raise error
                    cls._maintenance_owner = current
                    try:
                        if exclusive:
                            poll_lock_acquired = await cls._acquire_poll_lock(
                                cls.MAINTENANCE_POLL_LOCK_TIMEOUT_SECONDS,
                                "maintenance",
                            )
                            if not poll_lock_acquired:
                                raise TimeoutError("Timed out waiting for JobQueue poll lock during maintenance.")
                            try:
                                cls._maintenance_exclusive_owner = current
                                try:
                                    yield
                                finally:
                                    cls._maintenance_exclusive_owner = None
                            finally:
                                if poll_lock_acquired:
                                    cls._poll_lock.release()
                        else:
                            yield
                    finally:
                        cls._maintenance_owner = None
                finally:
                    if maintenance_started or cls._maintenance_active:
                        try:
                            async with asyncio.timeout(cls.MAINTENANCE_OPERATION_TIMEOUT_SECONDS):
                                await cls._end_maintenance()
                        except TimeoutError:
                            Logger.warning(f"Timed out ending JobQueue maintenance for {cls.name}.")
                    if not cls._shutting_down:
                        cls.pause_event.set()
        finally:
            cls._maintenance_waiters.discard(current)

    @classmethod
    async def _acquire_poll_lock(cls, timeout: float, operation: str) -> bool:
        try:
            async with asyncio.timeout(timeout):
                await cls._poll_lock.acquire()
        except TimeoutError:
            Logger.warning(f"Timed out waiting for JobQueue poll lock during {operation} for {cls.name}.")
            return False
        return True

    @classmethod
    async def _begin_maintenance(cls) -> bool:
        if cls.identity is None or not cls._registered or cls._shutting_down or cls._maintenance_active:
            return False
        try:
            if not await cls.registry.set_state(
                cls.name,
                "maintenance",
                lease_seconds=cls.registry.MAINTENANCE_LEASE_SECONDS,
            ):
                return False
        except Exception:
            Logger.exception(f"Failed to enter peer maintenance state for {cls.name}.")
            return False
        cls._maintenance_active = True
        cls._update_peer_cache(cls.identity.snapshot("maintenance"))
        try:
            await cls.emit_signal(
                "peer.maintenance",
                cls.identity.snapshot("maintenance"),
                PeerSelector.all().excluding(cls.name),
                timeout=10,
            )
        except Exception:
            Logger.exception(f"Failed to publish peer maintenance state for {cls.name}.")
        return True

    @classmethod
    async def _end_maintenance(cls) -> None:
        try:
            if cls.identity is None or not cls._registered or cls._shutting_down:
                return
            await cls.registry.register(cls.identity, "ready")
            records = await cls.registry.resolve(PeerSelector.peer(cls.name))
            if not records:
                return
            snapshot = records[0].snapshot()
            cls._update_peer_cache(snapshot, force=True)
            await cls.emit_signal(
                "peer.resumed",
                snapshot,
                PeerSelector.all().excluding(cls.name),
                timeout=10,
            )
        except Exception:
            Logger.exception(f"Failed to publish peer resumed state for {cls.name}.")
        finally:
            cls._maintenance_active = False

    @classmethod
    @asynccontextmanager
    async def shutdown_window(cls):
        """Stop new claims, cancel handlers, then exclude database polling."""
        await cls.begin_shutdown()
        poll_lock_acquired = False
        try:
            await cls.cancel_process_tasks()
            poll_lock_acquired = await cls._acquire_shutdown_poll_lock()
            yield
        finally:
            if poll_lock_acquired:
                cls._poll_lock.release()
            cls._shutting_down = False
            cls.pause_event.set()
