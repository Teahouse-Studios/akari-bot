"""Shared RPC declarations. Importing this module never loads either receiver."""

from typing import Any, Literal

from akaribot.core.builtins.message.chain import MessageChain, MessageNodes
from akaribot.core.builtins.session.context import ContextManager
from akaribot.core.builtins.session.bot_state import BotState
from akaribot.core.builtins.session.features import Features
from akaribot.core.builtins.session.info import EventInfo, SessionInfo
from .codec import register_value_type
from .peer import ServiceRoute
from .rpc import context_method, context_target, remote, signal


register_value_type("message", MessageChain | MessageNodes)
register_value_type("session", SessionInfo)
register_value_type("event", EventInfo)
register_value_type("features", Features)
register_value_type("bot_state", BotState)


def _platform_target(args) -> str | ServiceRoute:
    return context_target(args)


def _server_session_target(args) -> ServiceRoute:
    session_info = args["session_info"]
    routing_key = session_info.channel_key if session_info.target_union_id else session_info.target_id
    return ServiceRoute(service="Server", routing_key=routing_key, role="server")


def _server_event_target(args) -> ServiceRoute:
    event_info = args["event_info"]
    routing_key = event_info.target_id or event_info.sender_id or str(event_info.event_name)
    return ServiceRoute(service="Server", routing_key=routing_key, role="server")


class PlatformAPI:
    """平台适配器实现的 API 接口。"""

    check_native_permission = context_method(ContextManager.check_native_permission)
    check_bot_state = context_method(ContextManager.check_bot_state)
    send_message = context_method(ContextManager.send_message)
    send_private_msg = context_method(ContextManager.send_private_msg)
    delete_message = context_method(ContextManager.delete_message)
    restrict_member = context_method(ContextManager.restrict_member)
    unrestrict_member = context_method(ContextManager.unrestrict_member)
    kick_member = context_method(ContextManager.kick_member)
    ban_member = context_method(ContextManager.ban_member)
    unban_member = context_method(ContextManager.unban_member)
    grant_permission_group = context_method(ContextManager.grant_permission_group)
    revoke_permission_group = context_method(ContextManager.revoke_permission_group)
    add_reaction = context_method(ContextManager.add_reaction)
    remove_reaction = context_method(ContextManager.remove_reaction)
    start_typing = context_method(ContextManager.start_typing)
    end_typing = context_method(ContextManager.end_typing)
    error_signal = context_method(ContextManager.error_signal)
    hold_context = context_method(ContextManager.hold_context)
    release_context = context_method(ContextManager.release_context)

    @staticmethod
    @remote("platform.post_message", target=_platform_target, timeout=7200)
    async def post_message(
        session_info: SessionInfo, message: MessageChain | MessageNodes, module_name: str = ""
    ) -> list[str]:
        """Post a channel message, handing failed hops back to the server."""
        raise NotImplementedError

    @staticmethod
    @remote("platform.call_onebot_api", target=_platform_target)
    async def call_onebot_api(session_info: SessionInfo, api_name: str, **kwargs: Any) -> dict:
        """Call the platform's explicitly supported OneBot extension."""
        raise NotImplementedError


class ProcessAPI:
    @staticmethod
    @signal("process.resource_usage", timeout=10)
    async def resource_usage() -> dict[str, int]:
        """Report the responding process's own memory footprint in bytes."""
        raise NotImplementedError


class ServerAPI:
    """Server 与平台进程之间的 RPC 接口。"""

    @staticmethod
    @remote("server.report_error")
    async def report_error(method: str, details: str) -> None:
        """Deliver a configured error report from either process."""
        ...

    @staticmethod
    @remote("server.receive_message", target=_server_session_target, timeout=7200)
    async def receive_message(session_info: SessionInfo) -> None:
        """Complete message processing before releasing the originating context."""
        ...

    @staticmethod
    @remote("server.receive_event", target=_server_event_target, timeout=7200)
    async def receive_event(event_info: EventInfo) -> None: ...

    @staticmethod
    @remote("server.trigger_hook", timeout=7200)
    async def trigger_hook(module_or_hook_name: str, session_info: SessionInfo | None = None, **kwargs: Any) -> Any: ...

    @staticmethod
    @remote("server.direct_message")
    async def direct_message(
        session_info: SessionInfo, message: MessageChain | MessageNodes, disable_secret_check: bool = True
    ) -> None: ...

    @staticmethod
    @remote("server.get_bot_version", timeout=30)
    async def get_bot_version() -> str | None: ...

    @staticmethod
    @remote("server.get_web_render_status", timeout=30)
    async def get_web_render_status() -> bool:
        raise NotImplementedError

    @staticmethod
    @remote("server.get_runtime_stats", timeout=30)
    async def get_runtime_stats() -> dict:
        """汇总 JobQueue 后端与自服务端启动以来的解析计数，供 WebUI 状态页展示。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.get_active_session_count", timeout=10)
    async def get_active_session_count() -> int:
        """返回服务端正在执行与等待中的会话数量，供重启前判断是否可以安全退出。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.request_restart", timeout=15)
    async def request_restart() -> bool:
        """请求服务端清理资源后正常退出，由守护进程重启全部子进程。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.get_process_usage", timeout=15)
    async def get_process_usage() -> dict:
        """汇总各进程内存占用。广播查询失败时捕获并在 failures 字段说明原因。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.get_web_render_status_detail", timeout=30)
    async def get_web_render_status_detail() -> dict | None:
        """返回 WebRender 的完整状态详情，已转换为可序列化结构。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.control_web_render", timeout=120)
    async def control_web_render(action: Literal["start", "stop", "restart"]) -> dict:
        """启动、关闭或重启服务端的 WebRender 浏览器。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.test_web_render", timeout=120)
    async def test_web_render(options: dict) -> dict:
        """按 WebUI 提交的参数执行一次渲染测试，失败时通过 error 字段返回原因。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.reload_filter_words", timeout=30)
    async def reload_filter_words() -> bool:
        """使持有词库的进程重新读取 data/filter_words，确保外部写入立即生效。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.get_modules_list", timeout=30)
    async def get_modules_list() -> list[str]:
        raise NotImplementedError

    @staticmethod
    @remote("server.get_modules_info", timeout=30)
    async def get_modules_info(locale: str = "zh_cn") -> dict:
        raise NotImplementedError

    @staticmethod
    @remote("server.get_module_helpdoc", timeout=30)
    async def get_module_helpdoc(module: str, locale: str = "zh_cn") -> dict:
        raise NotImplementedError

    @staticmethod
    @remote("server.get_module_related", timeout=30)
    async def get_module_related(module: str) -> list[str]:
        raise NotImplementedError

    @staticmethod
    @remote("server.post_module_action", timeout=7200)
    async def post_module_action(module: str, action: Literal["load", "unload", "reload"]) -> bool:
        raise NotImplementedError

    @staticmethod
    @remote("server.post_package_install", timeout=7200)
    async def post_package_install(dist: str) -> bool:
        """将新安装的模块包热加载至运行中的服务端。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.post_package_remove", timeout=7200)
    async def post_package_remove(dist: str) -> bool:
        """在卸载包之前，从运行中的服务端热卸载该模块包。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.post_next_hop")
    async def post_next_hop(next_hops: list[str], message: MessageChain | MessageNodes, module_name: str = "") -> bool:
        raise NotImplementedError

    @staticmethod
    @remote("server.resolve_session_unions", timeout=30)
    async def resolve_session_unions(
        target_id: str | None = None,
        sender_id: str | None = None,
        create: bool = True,
    ) -> dict:
        """在服务端解析场景与用户 Union，并返回轻量快照字典。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.query_union_policy", timeout=30)
    async def query_union_policy(
        target_id: str | None = None,
        sender_id: str | None = None,
        create_target: bool = True,
        create_sender: bool = True,
    ) -> dict:
        """在服务端查询场景与用户的封禁、超级用户及信任策略状态。"""
        raise NotImplementedError

    @staticmethod
    @remote("server.record_unfriendly_action", timeout=30)
    async def record_unfriendly_action(
        sender_id: str,
        action: str,
        target_id: str | None = None,
        target_prefix: str | None = None,
        reason: str | None = None,
        check_mute: bool = False,
        block_target: bool = False,
        untrust_sender: bool = False,
    ) -> dict:
        """在服务端记录不友好行为并按策略执行场景封禁或取消信任。"""
        raise NotImplementedError
