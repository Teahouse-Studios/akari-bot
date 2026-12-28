"""JobQueue 后端初始化与通用传输接口约定测试。"""

import asyncio
import time
import uuid
from unittest.mock import patch

from akaribot.core.config.jobqueue import JobQueueConfig, JobQueueSecretConfig
from akaribot.core.database.models import JobQueuesTable
from akaribot.core.queue.backend import create_jobqueue_backend
from akaribot.core.queue.base import JobQueueBase
from akaribot.core.queue.database import DatabaseJobQueueBackend, DatabaseMessageTransport, DatabasePeerRegistry
from akaribot.core.queue.errors import RpcProtocolError
from akaribot.core.queue.transport import BatchSendResult, PROTOCOL_VERSION, RpcRequest, RpcResponse
from akaribot.core.queue.websocket import WebSocketJobQueueBackend
from akaribot.core.queue.websocket import (
    _encode_frame,
    _fit_error_response,
    _fit_request_tracebacks,
    _request_to_wire,
    _response_to_wire,
)
from akaribot.testing import func_case, Tester
from akaribot.testing.mock.config import mock_config


async def _test_database_backend_is_a_complete_isolated_bundle():
    first = create_jobqueue_backend("database")
    second = create_jobqueue_backend(" DATABASE ")
    assert isinstance(first, DatabaseJobQueueBackend)
    assert isinstance(first.transport, DatabaseMessageTransport)
    assert isinstance(first.registry, DatabasePeerRegistry)
    assert first.registry.transport is first.transport
    assert first is not second and first.registry is not second.registry and first.transport is not second.transport
    assert not first.ready
    await first.start(None)
    assert first.ready
    await first.close()
    return not first.ready


async def _test_backend_factory_obeys_config_without_fallback():
    with mock_config(JobQueueConfig, jobqueue_backend="database"):
        configured = create_jobqueue_backend()
    if not isinstance(configured, DatabaseJobQueueBackend):
        return False
    with (
        mock_config(
            JobQueueConfig,
            jobqueue_websocket_mode="embedded",
            jobqueue_websocket_url="ws://127.0.0.1:8765/jobqueue",
            jobqueue_websocket_queue_size=1000,
            jobqueue_websocket_max_message_bytes=1048576,
            jobqueue_websocket_command_timeout=10,
        ),
        mock_config(JobQueueSecretConfig, jobqueue_websocket_token=""),
    ):
        websocket = create_jobqueue_backend("websocket")
    if not isinstance(websocket, WebSocketJobQueueBackend):
        return False
    for name, error_type in (("redis", ValueError), ("", ValueError), (None, ValueError)):
        try:
            if name is None:
                with mock_config(JobQueueConfig, jobqueue_backend=None):
                    create_jobqueue_backend()
            else:
                create_jobqueue_backend(name)
            return False
        except error_type:
            pass
    return True


async def _test_partial_backend_start_is_closed_transactionally():
    class PartialStartBackend(DatabaseJobQueueBackend):
        closed = False

        async def start(self, identity):
            self._ready = True
            raise RuntimeError("partial backend start")

        async def close(self):
            self.closed = True
            await super().close()

    class FailingPeer(JobQueueBase):
        pass

    backend = PartialStartBackend()
    FailingPeer.configure_backend(backend)
    try:
        await FailingPeer.check_job_queue()
        return False
    except RuntimeError as exc:
        return (
            str(exc) == "partial backend start" and backend.closed and not backend.ready and not FailingPeer.is_running
        )


async def _test_batch_result_must_cover_every_request_once():
    requests = [
        RpcRequest("task-a", "target", "method", None, time.time() + 1),
        RpcRequest("task-b", "target", "method", None, time.time() + 1),
    ]
    try:
        JobQueueBase._validate_batch_result(requests, BatchSendResult(accepted=frozenset({"task-a"})))
        return False
    except RpcProtocolError:
        pass
    try:
        BatchSendResult(accepted=frozenset({"task-a"}), unknown=frozenset({"task-a"}))
        return False
    except ValueError:
        return True


def _test_websocket_diagnostics_fit_small_frames():
    request = RpcRequest(
        "traceback-request",
        "target",
        "method",
        None,
        time.time() + 1,
        caller_traceback="调用方\n" * 4000,
    )
    fitted_request = _fit_request_tracebacks([request], 2048)[0]
    request_frame = {
        "type": "command",
        "id": "0" * 36,
        "op": "send_many",
        "requests": [_request_to_wire(fitted_request)],
    }
    response = RpcResponse(
        "traceback-response",
        "failed",
        {
            "rpc": PROTOCOL_VERSION,
            "error": {
                "code": "remote_error",
                "type": "ValueError",
                "message": "失败",
                "traceback": "远端\n" * 20000,
            },
        },
    )
    fitted_response = _fit_error_response(response, 2048)
    response_frame = {"type": "response", "response": _response_to_wire(fitted_response)}
    return len(_encode_frame(request_frame, 2048)) <= 2048 and len(_encode_frame(response_frame, 2048)) <= 2048


async def _test_database_receive_batch_claim_sql_count():
    transport = DatabaseMessageTransport()
    target = f"BATCH-SQL-{uuid.uuid4().hex[:8]}"
    requests = [RpcRequest(str(uuid.uuid4()), target, "batch.ping", {"i": i}, time.time() + 30) for i in range(20)]
    task_ids = [request.task_id for request in requests]
    await transport.send_many(requests)

    db = JobQueuesTable._meta.db
    sql_count = 0
    orig_execute_query = db.execute_query
    orig_execute_query_dict = db.execute_query_dict

    async def counted_execute_query(*args, **kwargs):
        nonlocal sql_count
        sql_count += 1
        return await orig_execute_query(*args, **kwargs)

    async def counted_execute_query_dict(*args, **kwargs):
        nonlocal sql_count
        sql_count += 1
        return await orig_execute_query_dict(*args, **kwargs)

    try:
        with (
            patch.object(db, "execute_query", side_effect=counted_execute_query),
            patch.object(db, "execute_query_dict", side_effect=counted_execute_query_dict),
        ):
            claimed = await transport.receive([target], peer_id="BATCH-PEER-1")
        claimed_ids = [req.task_id for req in claimed]
        rows = await JobQueuesTable.filter(task_id__in=task_ids).all()
        return (
            len(claimed) == 20
            and set(claimed_ids) == set(task_ids)
            and sql_count <= 3
            and len(rows) == 20
            and all(row.status == "processing" and row.claimed_by == "BATCH-PEER-1" for row in rows)
        )
    finally:
        await JobQueuesTable.filter(task_id__in=task_ids).delete()


async def _test_database_receive_concurrent_peers_disjoint_claims():
    transport = DatabaseMessageTransport()
    target = f"BATCH-RACE-{uuid.uuid4().hex[:8]}"
    race_requests = [RpcRequest(str(uuid.uuid4()), target, "batch.race", {"i": i}, time.time() + 30) for i in range(20)]
    race_ids = [request.task_id for request in race_requests]
    partial_requests = [
        RpcRequest(str(uuid.uuid4()), target, "batch.partial", {"i": i}, time.time() + 30) for i in range(10)
    ]
    partial_ids = [request.task_id for request in partial_requests]
    all_ids = race_ids + partial_ids

    try:
        await transport.send_many(race_requests)
        orig_get_all = JobQueuesTable.get_all
        fetched = 0
        both_fetched = asyncio.Event()

        async def synchronized_get_all(targets, limit=None):
            nonlocal fetched
            rows = await orig_get_all(targets, limit=limit)
            fetched += 1
            if fetched >= 2:
                both_fetched.set()
            await asyncio.wait_for(both_fetched.wait(), timeout=5)
            return rows

        # 同步 2 个节点的候选快照，强制双方携带相同任务列表并发进入批量认领。
        with patch.object(JobQueuesTable, "get_all", side_effect=synchronized_get_all):
            claimed_a, claimed_b = await asyncio.gather(
                transport.receive([target], peer_id="RACE-PEER-A"),
                transport.receive([target], peer_id="RACE-PEER-B"),
            )

        ids_a = {req.task_id for req in claimed_a}
        ids_b = {req.task_id for req in claimed_b}
        if ids_a & ids_b or (ids_a | ids_b) != set(race_ids):
            return False

        race_rows = await JobQueuesTable.filter(task_id__in=race_ids).all()
        for row in race_rows:
            expected_owner = "RACE-PEER-A" if str(row.task_id) in ids_a else "RACE-PEER-B"
            if row.status != "processing" or row.claimed_by != expected_owner:
                return False

        # 验证混合批次中仅认领 `pending` 状态的任务，其他节点正在处理的任务仍由原节点持有。
        await transport.send_many(partial_requests)
        mixed_claimed = await JobQueuesTable.claim_batch(all_ids, peer_id="RACE-PEER-C")
        mixed_ids = {str(row.task_id) for row in mixed_claimed}
        if mixed_ids != set(partial_ids):
            return False

        rechecked_race_rows = await JobQueuesTable.filter(task_id__in=race_ids).all()
        return all(row.claimed_by in {"RACE-PEER-A", "RACE-PEER-B"} for row in rechecked_race_rows)
    finally:
        await JobQueuesTable.filter(task_id__in=all_ids).delete()


@func_case
async def test_jobqueue_backend(tester: Tester):
    await tester.test(_test_database_backend_is_a_complete_isolated_bundle, "数据库后端完整初始化且实例隔离")
    await tester.test(_test_backend_factory_obeys_config_without_fallback, "后端配置严格选择且不静默回退")
    await tester.test(_test_partial_backend_start_is_closed_transactionally, "后端部分启动失败后执行关闭回滚")
    await tester.test(_test_batch_result_must_cover_every_request_once, "批量投递结果完整且互斥")
    await tester.test(_test_websocket_diagnostics_fit_small_frames, "WebSocket 小帧仍可传递错误诊断")
    await tester.test(_test_database_receive_batch_claim_sql_count, "数据库后端批量认领维持常数次 SQL 查询")
    await tester.test(_test_database_receive_concurrent_peers_disjoint_claims, "双节点并发批量认领互斥且不覆盖")
    return tester
