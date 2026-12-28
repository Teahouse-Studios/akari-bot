"""服务器后台任务模块。"""

import asyncio

from akaribot.core.builtins.session.tasks import SessionTaskManager
from akaribot.core.constants import Info, Secret
from akaribot.core.database.models import JobQueuesTable
from akaribot.core.logger import Logger
from akaribot.core.utils.container import ExpiringTempDict
from akaribot.core.utils.http import get_url
from akaribot.core.services.petal import reset_petals_if_due
from akaribot.core.utils.web_render import check_web_render_status, init_web_render


_background_task: asyncio.Task[None] | None = None


async def hourly_background_task():
    """每小时执行一次的后台检查任务。"""
    await SessionTaskManager.bg_check()
    await JobQueuesTable.clear_task()
    await ExpiringTempDict.clear_all()
    await reset_petals_if_due()


async def _fetch_public_ip() -> str | None:
    providers = [
        "https://api.ip.sb/ip",
        "https://api.ipify.org",
        "https://icanhazip.com",
        "https://checkip.amazonaws.com",
    ]

    Logger.info("Fetching public IP...")
    for url in providers:
        try:
            data = await get_url(url, timeout=5, fmt="text")
            ip = data.strip() if isinstance(data, str) else None
            if ip:
                Logger.success("Successfully fetched public IP.")
                return ip

        except Exception:
            continue
    else:
        Logger.exception("Failed to fetch public IP.")
        return None


async def fetch_ip_info():
    try:
        ip = await _fetch_public_ip()
        if not ip:
            return

        Secret.add(ip)
        Secret.ip_address = ip

        Logger.info("Getting IP information...")
        ip_info = await get_url("http://ip-api.com/json/{ip}", timeout=10, fmt="json")
        if ip_info and ip_info.get("country"):
            Secret.ip_country = ip_info.get("country")
        Logger.success("Successfully get IP information.")
    except Exception:
        Logger.exception("Failed to get IP information.")


async def init_background_task():
    """初始化后台任务。

    并行执行以下初始化操作：

    1. 获取公网 IP 与地理信息。
    2. 初始化 WebRender 并检查其状态。
    3. 检查并执行花瓣周期重置。
    """

    async def _init_web_render():
        Logger.info("Starting WebRender...")
        try:
            await init_web_render()
            Info.web_render_status = await check_web_render_status()
            if Info.web_render_status:
                Logger.success("WebRender started successfully.")
        except asyncio.CancelledError as e:
            raise e
        except Exception:
            Info.web_render_status = False
            Logger.exception("Failed to initialize WebRender.")

    async def _init_petal_reset():
        await reset_petals_if_due()

    # 各项初始化通过 `TaskGroup` 并行执行，保持结构化并发控制。
    # 任一任务意外失败时会取消并等待其余任务，避免父任务结束后浏览器初始化仍在后台运行。
    async with asyncio.TaskGroup() as group:
        group.create_task(fetch_ip_info(), name="server-ip-info-init")
        group.create_task(_init_web_render(), name="server-web-render-init")
        group.create_task(_init_petal_reset(), name="server-petal-settlement")


def _background_task_done(task: asyncio.Task[None]) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception:
        Logger.exception("Server background initialization failed.")


def start_background_task() -> asyncio.Task[None]:
    """启动并持有 Server 后台初始化任务。重复调用时复用仍在运行的任务。"""
    global _background_task
    if _background_task is None or _background_task.done():
        _background_task = asyncio.create_task(init_background_task(), name="server-background-init")
        _background_task.add_done_callback(_background_task_done)
    return _background_task


async def stop_background_task() -> None:
    """取消并等待后台初始化，确保 WebRender 关闭不会与浏览器启动并发执行。"""
    global _background_task
    task = _background_task
    _background_task = None
    if task is None:
        return
    if not task.done():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)


__all__ = [
    "hourly_background_task",
    "init_background_task",
    "start_background_task",
    "stop_background_task",
]
