"""模块 Hook 共用的订阅、资格过滤、运行时调用与带名称分发。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from akaribot.core.constants.exceptions import SendMessageFailed, SessionFinished, WaitCancelException
from akaribot.core.logger import Logger
from akaribot.core.module_runtime import ModuleRuntimeManager
from akaribot.core.utils.platform_scope import platform_scope, scope_allows

if TYPE_CHECKING:
    from akaribot.core.types import Module
    from akaribot.core.types.module.component_meta import HookMeta


DEFAULT_HOOK_TIMEOUT = 5.0
PROTOCOL_EXCEPTIONS = (SessionFinished, WaitCancelException, SendMessageFailed)


@dataclass(frozen=True, slots=True)
class HookSubscription:
    module_name: str
    subscription_id: str
    meta: "HookMeta"
    priority: int
    available_for: tuple[str, ...]
    exclude_from: tuple[str, ...]
    load: bool
    timeout: float = DEFAULT_HOOK_TIMEOUT
    generation: int = 0
    server_scope: bool = False

    @property
    def function(self):
        return self.meta.function


@dataclass(slots=True)
class ModuleHookDispatchOutcome:
    """带名称的 Hook 批量分发的执行摘要。"""

    result: Any = None
    executed: int = 0
    failed: int = 0
    skipped_stale: int = 0


def subscription_sort_key(sub: HookSubscription) -> tuple[int, str, str]:
    return (sub.priority, sub.module_name, sub.subscription_id)


def platform_allows(
    available_for,
    exclude_from,
    target_from: str | None,
    client_name: str | None,
    platform_from: str | None = None,
    platform_name: str | None = None,
) -> bool:
    """按四元组条件匹配一组平台声明，规则与模块、命令的 ``available_for`` 一致。"""
    if not target_from:
        return True
    return scope_allows(
        platform_scope(target_from, client_name, platform_from, platform_name), available_for, exclude_from
    )


def current_generation(module_name: str) -> int | None:
    runtime = ModuleRuntimeManager._staging.get(module_name) or ModuleRuntimeManager._current.get(module_name)
    return runtime.generation if runtime is not None else None


def _module_context_enabled(module: "Module", module_name: str, session_info) -> bool:
    if module.base:
        return True
    if not getattr(session_info, "require_enable_modules", True):
        return True
    enabled = getattr(session_info, "enabled_modules", None)
    if enabled is None:
        return True
    return module_name in enabled


class HookExecutor:
    """共享订阅资格判断。具体 Hook 系统仅实现自身的结果协议。"""

    def __init__(self, modules_manager: Any):
        self._modules_manager = modules_manager

    @staticmethod
    def _module_active(module: "Module") -> bool:
        return bool(module._db_load and module.load)

    @staticmethod
    def _generation_ok(sub: HookSubscription) -> bool:
        if sub.generation <= 0:
            return True
        generation = current_generation(sub.module_name)
        return generation is not None and generation == sub.generation

    def subscription_eligible(
        self,
        sub: HookSubscription,
        target_from: str | None,
        client_name: str | None,
        session_info: Any = None,
        *,
        check_context: bool = True,
        scope: set[str] | None = None,
    ) -> tuple[bool, bool]:
        """返回是否可执行与是否版本过期。"""
        if not sub.load:
            return False, False
        module = self._modules_manager.modules.get(sub.module_name)
        if module is None or not self._module_active(module):
            return False, False
        if not self._generation_ok(sub):
            return False, True
        if session_info is None and ("*" not in module.available_for or "*" not in sub.available_for):
            return False, False
        if target_from:
            if scope is None:
                # platform_from 与 platform_name 仅存在于会话对象上。无法获取会话时（例如 server_scope 的带名称分发）仅按前 2 项判定。
                platform_from = getattr(session_info, "platform_from", None) if session_info is not None else None
                platform_name = getattr(session_info, "platform_name", None) if session_info is not None else None
                scope = platform_scope(target_from, client_name, platform_from, platform_name)
            if not scope_allows(scope, module.available_for, module.exclude_from):
                return False, False
            if not scope_allows(scope, sub.available_for, sub.exclude_from):
                return False, False
        if check_context and session_info is not None and not sub.server_scope:
            if not _module_context_enabled(module, sub.module_name, session_info):
                return False, False
        return True, False


async def invoke_subscription(
    sub: HookSubscription,
    context: Any,
    timeout: float | None = None,
    *,
    transform: Callable[[Any], Any] | None = None,
    task_prefix: str = "module-hook",
) -> Any:
    """在模块运行时中调用订阅，统一处理超时、取消和任务收尾。"""
    _ = task_prefix
    if timeout is None or timeout <= 0:
        async with ModuleRuntimeManager.use(sub.module_name):
            result = await sub.function(context)
        return transform(result) if transform is not None else result

    # 常规超时 Hook 直接通过 asyncio.timeout 等待，避免为每次短耗时调用额外创建 Task。
    async with asyncio.timeout(timeout) as cm:
        async with ModuleRuntimeManager.use(sub.module_name):
            result = await sub.function(context)
    if cm.expired():
        raise asyncio.TimeoutError()
    return transform(result) if transform is not None else result


class ModuleHookExecutor(HookExecutor):
    """带名称的模块 Hook 分发器。"""

    def __init__(self, modules_manager: Any):
        super().__init__(modules_manager)
        self._sorted_cache: dict[tuple[bool, str], tuple[int, tuple[int, ...], tuple[HookSubscription, ...]]] = {}

    def _eligible(
        self,
        sub: HookSubscription,
        target_from: str | None,
        client_name: str | None,
        scope: set[str] | None = None,
    ) -> tuple[bool, bool]:
        # 带名称 Hook 通过明确名称调用，跳过目标场景的模块启用检查。
        return self.subscription_eligible(sub, target_from, client_name, check_context=False, scope=scope)

    def _subscriptions(self, hook_name: str, module_trigger: bool) -> tuple[HookSubscription, ...]:
        index_name = "module_hook_subscriptions" if module_trigger else "modules_hook_subscriptions"
        raw = getattr(self._modules_manager, index_name, {}).get(hook_name)
        cache_key = (module_trigger, hook_name)
        if not raw:
            self._sorted_cache.pop(cache_key, None)
            return ()
        raw_ids = tuple(id(sub) for sub in raw)
        cached = self._sorted_cache.get(cache_key)
        if cached is not None and cached[0] == id(raw) and cached[1] == raw_ids:
            return cached[2]
        ordered = tuple(sorted(raw, key=subscription_sort_key))
        self._sorted_cache[cache_key] = (id(raw), raw_ids, ordered)
        return ordered

    async def dispatch_outcome(
        self,
        hook_name: str,
        session_info: Any = None,
        args: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> ModuleHookDispatchOutcome:
        if not hook_name:
            raise ValueError("Invalid hook name")

        module_name = hook_name.split(".", 1)[0]
        module_trigger = "." not in hook_name
        if module_name not in self._modules_manager.modules:
            raise ValueError(f"Invalid module name {module_name}")

        subscriptions = self._subscriptions(module_name if module_trigger else hook_name, module_trigger)
        if not module_trigger and not subscriptions:
            raise ValueError(f"Invalid hook name {hook_name}")

        from akaribot.core.builtins.session.info import ModuleHookContext

        outcome = ModuleHookDispatchOutcome()
        hook_args = dict(args or {})
        target_from = getattr(session_info, "target_from", None) if session_info is not None else None
        client_name = getattr(session_info, "client_name", None) if session_info is not None else None
        scope = platform_scope(target_from, client_name) if target_from else None
        for sub in subscriptions:
            eligible, stale = self._eligible(sub, target_from, client_name, scope)
            outcome.skipped_stale += int(stale)
            if not eligible:
                continue

            # 每个回调获取独立参数字典，防止广播 Hook 的就地修改影响后续回调。
            context = ModuleHookContext(dict(hook_args), session_info=session_info)
            budget = sub.timeout if timeout is None else timeout
            try:
                result = await invoke_subscription(sub, context, budget)
            except asyncio.CancelledError:
                raise
            except (SystemExit, KeyboardInterrupt):
                raise
            except PROTOCOL_EXCEPTIONS as exc:
                outcome.failed += 1
                if not module_trigger:
                    raise
                Logger.warning(
                    f"Module hook {sub.subscription_id} raised protocol exception {type(exc).__name__}; skipped."
                )
                continue
            except Exception:
                outcome.failed += 1
                if not module_trigger:
                    raise
                Logger.exception(f"Module hook {sub.subscription_id} failed; skipped.")
                continue

            outcome.executed += 1
            outcome.result = result
        return outcome

    async def dispatch(
        self,
        hook_name: str,
        session_info: Any = None,
        args: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        outcome = await self.dispatch_outcome(hook_name, session_info=session_info, args=args, timeout=timeout)
        return None if "." not in hook_name else outcome.result


def build_subscription(module_name: str, meta: "HookMeta", index: int) -> HookSubscription:
    subscription_id = (
        meta.point + ":" + (meta.name or f"anon#{index}")
        if meta.point
        else module_name + ":" + (meta.name or f"anon#{index}")
    )
    return HookSubscription(
        module_name=module_name,
        subscription_id=subscription_id,
        meta=meta,
        priority=meta.priority,
        available_for=tuple(meta.available_for),
        exclude_from=tuple(meta.exclude_from),
        load=meta.load,
        timeout=float(meta.timeout) if meta.timeout is not None else DEFAULT_HOOK_TIMEOUT,
        generation=current_generation(module_name) or 0,
        server_scope=bool(getattr(meta, "server_scope", False)),
    )
