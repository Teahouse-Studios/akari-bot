"""akaribot.core.queue.base 队列任务清理与取消恢复单元测试。"""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, UTC
from unittest.mock import AsyncMock, patch

from akaribot.core.builtins.bot import Bot
from akaribot.core.database.models import JobQueuesTable
from akaribot.core.queue.base import JobQueueBase
from akaribot.core.queue.codec import decode
from akaribot.core.queue.contracts import ServerAPI
from akaribot.core.queue.server import JobQueueServer
from akaribot.core.queue.transport import PROTOCOL_VERSION, RpcResponse
from akaribot.testing import func_case, Tester
from akaribot.testing.timing import TIME_SCALE


class QueueAuditRuntime(JobQueueBase):
    pass


async def _test_cleanup_keeps_active_tasks():
    old = datetime.now(UTC) - timedelta(minutes=90)
    task_ids = {}
    for status in ("pending", "processing", "done", "failed", "timeout"):
        task_id = await JobQueuesTable.add_task("QUEUE-AUDIT", f"cleanup-{status}", {})
        await JobQueuesTable.filter(task_id=task_id).update(status=status, timestamp=old)
        task_ids[status] = task_id

    await JobQueuesTable.clear_task(time=3600)

    remaining = {
        str(task_id)
        for task_id in await JobQueuesTable.filter(task_id__in=list(task_ids.values())).values_list(
            "task_id", flat=True
        )
    }
    return (
        str(task_ids["pending"]) in remaining
        and str(task_ids["processing"]) in remaining
        and all(str(task_ids[status]) not in remaining for status in ("done", "failed", "timeout"))
    )


async def _test_cleanup_marks_stale_active_timeout():
    old = datetime.now(UTC) - timedelta(hours=3)
    task_ids = []
    for status in ("pending", "processing"):
        task_id = await JobQueuesTable.add_task("QUEUE-AUDIT", f"stale-{status}", {})
        await JobQueuesTable.filter(task_id=task_id).update(status=status, timestamp=old)
        task_ids.append(task_id)
    fire_and_forget_id = await JobQueuesTable.add_task("QUEUE-AUDIT", "stale-submit", {})
    await JobQueuesTable.filter(task_id=fire_and_forget_id).update(
        status="processing", timestamp=old, expects_response=False
    )

    await JobQueuesTable.clear_task(time=3600)
    rows = await JobQueuesTable.filter(task_id__in=task_ids)
    fire_and_forget = await JobQueuesTable.get_or_none(task_id=fire_and_forget_id)
    return (
        len(rows) == 2 and all(row.status == "timeout" and row.result == {} for row in rows) and fire_and_forget is None
    )


async def _test_cancelled_fire_and_forget_task_is_deleted():

    class AuditQueue(JobQueueBase):
        pass

    started = asyncio.Event()
    never = asyncio.Event()

    @AuditQueue.register("cancel-audit")
    async def _handler(args):
        started.set()
        await never.wait()
        return {"success": True}

    task_id = await AuditQueue.submit("QUEUE-CANCEL-AUDIT", "cancel-audit", {})
    (request,) = await AuditQueue.transport.receive(["QUEUE-CANCEL-AUDIT"])

    processing = asyncio.create_task(AuditQueue._process_task(request))
    await asyncio.wait_for(started.wait(), timeout=1 * TIME_SCALE)
    processing.cancel()
    try:
        await processing
    except asyncio.CancelledError:
        pass

    refreshed = await JobQueuesTable.get_or_none(task_id=task_id)
    pending = await AuditQueue.transport.receive(["QUEUE-CANCEL-AUDIT"])
    return refreshed is None and not pending


async def _test_completed_task_is_deleted_after_response_consumption():

    class AuditQueue(JobQueueBase):
        pass

    @AuditQueue.register("done-audit")
    async def _handler(args):
        return {"value": 1}

    request = AuditQueue._request("QUEUE-DONE-AUDIT", "done-audit", {}, timeout=2)
    await AuditQueue.transport.send(request)
    (received,) = await AuditQueue.transport.receive(["QUEUE-DONE-AUDIT"])
    await AuditQueue._process_task(received)

    stored = await JobQueuesTable.get_or_none(task_id=request.task_id)
    responses = await AuditQueue.transport.consume_responses([request.task_id])
    deleted = await JobQueuesTable.get_or_none(task_id=request.task_id)
    return (
        stored is not None
        and stored.status == "done"
        and stored.result["value"] == {"value": 1}
        and len(responses) == 1
        and responses[0].envelope["value"] == {"value": 1}
        and deleted is None
    )


async def _test_concurrent_consumers_claim_once():

    class AuditQueue(JobQueueBase):
        name = "QUEUE-AUDIT-INTERNAL"

    handler_calls = 0

    @AuditQueue.register("claim-audit")
    async def _handler(args):
        nonlocal handler_calls
        handler_calls += 1
        return {"calls": handler_calls}

    task_id = await AuditQueue.submit("QUEUE-AUDIT-CLAIM", "claim-audit", {})
    readers = 0
    both_read = asyncio.Event()
    original_get_all = JobQueuesTable.get_all

    async def _get_same_pending_snapshot(target_clients, limit=None):
        # 补丁作用于进程级的 JobQueuesTable，同一事件循环中其他节点的轮询器也会触发该补丁。
        # 非该测试目标的调用必须原样放行，否则外部轮询器会占用等待计数，使该测试的协程永久等待。
        if "QUEUE-AUDIT-CLAIM" not in target_clients:
            return await original_get_all(target_clients, limit=limit)
        nonlocal readers
        try:
            row = await JobQueuesTable.get(task_id=task_id)
        finally:
            # 读取失败也必须放行对等节点，否则异常会表现为持续阻塞，掩盖真实原因。
            readers += 1
            if readers >= 2:
                both_read.set()
        await asyncio.wait_for(both_read.wait(), timeout=10)
        return [row]

    scheduled = []

    def _capture_task(coro, **kwargs):
        task = asyncio.get_running_loop().create_task(coro, **kwargs)
        # 仅记录当前任务派发的处理协程，避免等待同一事件循环中其他轮询器的执行中任务。
        if str(kwargs.get("name", "")).endswith(str(task_id)):
            scheduled.append(task)
        return task

    with (
        patch.object(JobQueuesTable, "get_all", side_effect=_get_same_pending_snapshot),
        patch("akaribot.core.queue.base.asyncio.create_task", side_effect=_capture_task),
    ):
        await asyncio.gather(
            AuditQueue._check_queue("QUEUE-AUDIT-CLAIM"),
            AuditQueue._check_queue("QUEUE-AUDIT-CLAIM"),
        )

    await asyncio.gather(*scheduled)
    refreshed = await JobQueuesTable.get_or_none(task_id=task_id)
    pending = await AuditQueue.transport.receive(["QUEUE-AUDIT-CLAIM"])
    return len(scheduled) == 1 and handler_calls == 1 and refreshed is None and not pending


async def _test_trigger_hook_result_is_not_overwritten():
    request = QueueAuditRuntime._request(
        "QUEUE-HOOK-AUDIT",
        ServerAPI.trigger_hook.name,
        ServerAPI.trigger_hook.encode_arguments("example"),
        timeout=2,
    )
    await QueueAuditRuntime.transport.send(request)
    (received,) = await JobQueueServer.transport.receive(["QUEUE-HOOK-AUDIT"])
    expected = {"hook": "value"}

    with patch.object(Bot.Hook, "trigger", new=AsyncMock(return_value=expected)):
        await JobQueueServer._process_task(received)

    (response,) = await QueueAuditRuntime.transport.consume_responses([request.task_id])
    refreshed = await JobQueuesTable.get_or_none(task_id=request.task_id)
    return (
        refreshed is None
        and response.status == "done"
        and decode(response.envelope["value"], ServerAPI.trigger_hook.result_type) == expected
    )


async def _test_fire_and_forget_finish_only_deletes_claimed_task():
    task_id = str(await JobQueuesTable.add_task("QUEUE-FINISH-GUARD", "guard", {}))
    await JobQueuesTable.filter(task_id=task_id).update(expects_response=False)
    request = QueueAuditRuntime._request("QUEUE-FINISH-GUARD", "guard", {}, timeout=2, expects_response=False)
    request = replace(request, task_id=task_id)
    await QueueAuditRuntime.transport.respond(
        request,
        RpcResponse(task_id, "done", {"rpc": PROTOCOL_VERSION, "value": None}),
    )
    row = await JobQueuesTable.get_or_none(task_id=task_id)
    await JobQueuesTable.filter(task_id=task_id).delete()
    return row is not None and row.status == "pending"


@func_case
async def test_queue_lifecycle(tester: Tester):
    """akaribot.core.queue.base 队列生命周期测试。"""
    await tester.test(_test_cleanup_keeps_active_tasks, "定时清理保留活动任务测试")
    await tester.test(_test_cleanup_marks_stale_active_timeout, "超时活动任务进入 timeout 测试")
    await tester.test(_test_cancelled_fire_and_forget_task_is_deleted, "取消的免响应任务及时删除测试")
    await tester.test(_test_completed_task_is_deleted_after_response_consumption, "等待型结果读取后删除测试")
    await tester.test(_test_concurrent_consumers_claim_once, "并发接收节点仅认领 1 次任务")
    await tester.test(_test_trigger_hook_result_is_not_overwritten, "保留 trigger_hook 原始返回值测试")
    await tester.test(_test_fire_and_forget_finish_only_deletes_claimed_task, "免响应完成仅删除已认领任务")
    return tester
