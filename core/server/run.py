"""服务器主运行模块。"""

import asyncio
import signal

from core.constants import Info, lang_list, all_locales_path
from core.logger import Logger
from core.queue.server import JobQueueServer
from core.queue.rpc import set_default_peer
from core.server.init import init_async, load_prompt
from core.server.terminate import _wait_for_restart_exit, cleanup_sessions

from core.i18n import build_locale_snapshot, connect_locale_snapshot

stop_event = asyncio.Event()


def inner_ctrl_c_signal_handler(sig, frame):
    stop_event.set()


signal.signal(signal.SIGINT, inner_ctrl_c_signal_handler)


async def main(process_stop_event=None):
    """服务器主函数。"""
    Logger.info("Starting AkariBot Server...")
    set_default_peer(JobQueueServer)
    queue_task = None
    try:
        locale_loaded_err = build_locale_snapshot(list(lang_list.keys()), all_locales_path, "akari-bot")
        connect_locale_snapshot("akari-bot")
        await init_async(send_prompt=False)
        queue_task = asyncio.create_task(JobQueueServer.check_job_queue(), name="server-queue-poller")
        await JobQueueServer.wait_ready()
        # 重启提示须等发起者所在客户端完成 Peer 注册，且投递自身依赖队列结果泵，
        # 故置于当前 Server 注册 ready 并开始轮询之后。
        await load_prompt(locale_loaded_err)
        while not stop_event.is_set() and not (process_stop_event and process_stop_event.is_set()):
            # 队列轮询是 Server 的生命线。它若因数据库或代码异常退出而主循环仍继续，
            # 进程会表现为在线却不再收发任何消息，守护进程也无法察觉并重启。
            done, _ = await asyncio.wait({queue_task}, timeout=1)
            if queue_task in done:
                if queue_task.cancelled():
                    if JobQueueServer._shutting_down:
                        await _wait_for_restart_exit()
                        if stop_event.is_set() or (process_stop_event and process_stop_event.is_set()):
                            break
                        raise RuntimeError("Server queue poller stopped during shutdown without restarting.")
                    raise RuntimeError("Server queue poller was cancelled unexpectedly.")
                if error := queue_task.exception():
                    raise error
                raise RuntimeError("Server queue poller stopped unexpectedly.")
    finally:
        Logger.info("Stopping AkariBot Server...")
        await cleanup_sessions()
        # cleanup_sessions 会在释放依赖 Queue 的后台 context 后停止 poller；初始化在
        # poller 建立前失败时，仍需在此取消已创建的局部任务。
        if queue_task is not None:
            if not queue_task.done():
                queue_task.cancel()
            await asyncio.gather(queue_task, return_exceptions=True)
        Logger.success("AkariBot Server stopped successfully.")


def run_async(
    subprocess: bool = False,
    binary_mode: bool = False,
    process_stop_event=None,
    daemon_pid: int | None = None,
    hub_pid: int | None = None,
):
    """运行服务器。

    :param subprocess: 是否以子进程模式运行
    :param binary_mode: 是否启用二进制模式
    :param process_stop_event: 守护进程用于请求优雅停止的事件
    :param daemon_pid: 守护进程 PID，用于统计非 Peer 进程的内存占用
    :param hub_pid: 内置 JobQueue Hub 子进程 PID，同上
    """
    Info.subprocess = subprocess
    Info.binary_mode = binary_mode
    Info.daemon_pid = daemon_pid
    Info.hub_pid = hub_pid
    asyncio.run(main(process_stop_event))


if __name__ == "__main__":
    run_async()
