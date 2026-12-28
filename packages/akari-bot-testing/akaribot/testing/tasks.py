"""回收测试进程内的遗留任务。

注册表用例与 ``@func_case`` 入口都会启动队列轮询、等待对象或平台任务，它们与后续用例共用同一
事件循环与内存数据库，必须在当前用例结束时随上下文一并回收。
"""

import asyncio

from .timing import TIME_SCALE

# 后台任务可能在自身的 CancelledError 处理中继续等待，因此必须为取消收尾设置上限，
# 防止无响应的用例无限阻塞整个进程。
CANCEL_TIMEOUT = 1.0 * TIME_SCALE

# 超时监控自身创建的等待任务前缀，清理用例遗留任务时按此前缀跳过。
PROGRESS_TASK_PREFIX = "function-test-progress:"


def consume_task_result(task: asyncio.Task) -> None:
    """取走任务的异常，避免未回收的异常在解释器退出时抛出。"""
    if task.cancelled():
        return
    try:
        task.exception()
    except asyncio.CancelledError:
        pass


async def cancel_task(task: asyncio.Task) -> bool:
    """取消单个任务，返回它是否在时限内完成收尾。"""
    if task.done():
        await asyncio.gather(task, return_exceptions=True)
        return True
    task.cancel()
    done, _ = await asyncio.wait((task,), timeout=CANCEL_TIMEOUT)
    if task not in done:
        task.cancel()
        task.add_done_callback(consume_task_result)
        return False
    await asyncio.gather(task, return_exceptions=True)
    return True


async def current_tasks() -> set[asyncio.Task]:
    """返回当前未完成的任务集合。"""
    return {task for task in asyncio.all_tasks() if not task.done()}


async def cancel_orphan_tasks(baseline: set[asyncio.Task] | None = None) -> bool:
    """取消 ``baseline`` 之外的任务，返回它们是否全部在时限内完成收尾。"""
    current = asyncio.current_task()
    tasks = [
        task
        for task in asyncio.all_tasks()
        if task is not current
        and not task.done()
        and not task.get_name().startswith(PROGRESS_TASK_PREFIX)
        and (baseline is None or task not in baseline)
    ]
    if not tasks:
        return True
    completed = await asyncio.gather(*(cancel_task(task) for task in tasks))
    return all(completed)


__all__ = ["CANCEL_TIMEOUT", "cancel_orphan_tasks", "cancel_task", "consume_task_result", "current_tasks"]
