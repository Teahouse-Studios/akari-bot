"""机器人内置模块，提供核心机器人功能接口与会话管理。"""

import asyncio
from typing import TYPE_CHECKING, Any, Awaitable, Callable, cast

from akaribot.core.alive import Alive
from akaribot.core.builtins.message.chain import *
from akaribot.core.builtins.session.context import ContextManager
from akaribot.core.builtins.session.features import Features
from akaribot.core.builtins.session.info import EventInfo, SessionInfo, FetchedSessionInfo, ModuleHookContext
from akaribot.core.builtins.session.internal import MessageSession, FetchedMessageSession, normalize_outgoing_chain
from akaribot.core.builtins.session.lock import ExecutionLockList
from akaribot.core.builtins.temp import *
from akaribot.core.config.base import CoreConfig
from akaribot.core.constants.info import Info
from akaribot.core.constants.path import PrivateData, data_path
from akaribot.core.logger import Logger
from akaribot.core.services.session import inject_features
from akaribot.core.utils.func import convert_list

from akaribot.core.queue.contracts import PlatformAPI, ServerAPI
from akaribot.core.queue.errors import RpcUnavailableError

if TYPE_CHECKING:
    enable_analytics: bool


def _target_union_bind():
    from akaribot.core.database.models import TargetUnionBind

    return TargetUnionBind


def _filter_retired_targets():
    from akaribot.core.services.retired import filter_retired_targets

    return filter_retired_targets


class _ClassProperty:
    def __init__(self, getter: Callable[[type], Any]) -> None:
        self._getter = getter

    def __get__(self, _instance: Any, owner: type | None = None) -> Any:
        return self._getter(owner)


def _enable_analytics() -> bool:
    if "enable_analytics" in globals():
        return bool(globals()["enable_analytics"])
    return bool(CoreConfig.enable_analytics)


class Bot:
    """机器人核心类。"""

    MessageSession = MessageSession

    FetchedMessageSession = FetchedMessageSession

    ModuleHookContext = ModuleHookContext

    # Parser 入口 Hook 上下文，按需导入以避免平台客户端加载服务端模块加载器与数据库依赖。
    @_ClassProperty
    def ParserHookContext(_cls):
        from akaribot.core.builtins.parser.hooks import ParserHookContext

        return ParserHookContext

    EventInfo = EventInfo

    ExecutionLockList = ExecutionLockList

    Info = Info

    Temp = Temp

    PrivateData = PrivateData

    ContextSlots: list[ContextManager] = []

    fetched_session_ctx_slot = 0

    # 为避免 Server 处理耗时阻塞平台 SDK 的消息回调，消息通过后台任务投递。
    # 持有任务引用可防止任务被提前回收，也便于平台关闭时统一取消。
    _message_tasks: set[asyncio.Task[None]] = set()

    @_ClassProperty
    def base_superuser_list(cls) -> list[str]:
        value = CoreConfig.base_superuser
        if isinstance(value, str):
            return [value]
        return list(value)

    @classmethod
    async def process_message(cls, session_info: SessionInfo, ctx: Any, features_override: Features | None = None):
        """处理接收到的消息。

        :param session_info: 会话信息对象，包含消息、用户、平台等信息。
        :param ctx: 平台特定的上下文对象（例如 QQ 机器人实例）。
        :param features_override: 可选的功能特性覆盖对象，用于替代平台默认特性。
        :raises TypeError: 若 `session_info` 不是 `SessionInfo` 实例。
        """
        if not isinstance(session_info, SessionInfo):
            raise TypeError("session_info must be a SessionInfo")

        ctx_manager = cls.ContextSlots[session_info.ctx_slot]

        features = ctx_manager.features if not features_override else features_override

        session_info = inject_features(session_info, features)

        async def _process_msg():
            ctx_manager.add_context(session_info, ctx)
            # 处理期间设置存活状态标记，避免 Server 端的 hold、send 操作与上下文删除发生并发冲突。
            ctx_manager.activate_context(session_info)
            try:
                await ServerAPI.receive_message(session_info)
            finally:
                # 队列异常或任务被取消时也必须释放平台 SDK 消息对象。
                ctx_manager.deactivate_context(session_info)
                ctx_manager.del_context(session_info)

        task = asyncio.create_task(_process_msg(), name=f"process-message-{session_info.session_id or 'unknown'}")
        cls._message_tasks.add(task)

        def _message_task_done(done: asyncio.Task[None]) -> None:
            cls._message_tasks.discard(done)
            try:
                done.result()
            except asyncio.CancelledError:
                pass
            except Exception:
                Logger.exception(f"Failed to process message {session_info.session_id or 'unknown'} in background.")

        task.add_done_callback(_message_task_done)

    @classmethod
    async def cancel_pending_messages(cls) -> None:
        """取消并等待当前平台仍在投递的消息任务。"""
        tasks = list(cls._message_tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @classmethod
    async def process_event(cls, event_info: EventInfo):
        """将平台事件发送至 Server，并交由已绑定该事件的模块处理。

        :param event_info: 平台事件信息对象。
        :raises TypeError: 若 `event_info` 不是 `EventInfo` 实例。
        """
        if not isinstance(event_info, EventInfo):
            raise TypeError("event_info must be an EventInfo")

        return await ServerAPI.receive_event.submit(event_info)

    @staticmethod
    async def post_global_message(
        message: Chainable,
        session_list: list[FetchedSessionInfo] | None = None,
        **kwargs: dict[str, Any],
    ):
        """发送全局消息至所有场景。

        :param message: 消息内容。
        :param session_list: 目标会话列表，为 None 时发送至所有启用全局推送的场景。
        :param kwargs: 传递给 post_message 的其他参数。
        """
        await Bot.post_message("*", message=message, session_list=session_list, **kwargs)

    @classmethod
    async def fetch_target(
        cls, target_id: str, sender_id: str | None = None, create: bool = False, is_private: bool = False
    ) -> FetchedSessionInfo | None:
        """根据场景 ID 获取消息会话信息。

        :param target_id: 场景 ID。
        :param sender_id: 可选的用户 ID。
        :param create: 场景不存在时是否创建。
        :param is_private: 该场景是否为私聊。主动获取的会话缺少平台事件上下文，
                           核心无法判断各平台的私聊前缀格式，需要由调用方指定，默认按非私聊处理。
        :return: 获取的会话信息，获取失败时返回 None。
        """
        try:
            Logger.trace(f"Fetching target {target_id}")
            session = await FetchedSessionInfo.assign(
                target_id=target_id, sender_id=sender_id, fetch=True, create=create, is_private=is_private
            )
        except Exception:
            return None

        return session

    @classmethod
    async def fetch_target_list(cls, target_list: list[str], create: bool = False) -> list[FetchedSessionInfo]:
        """批量获取多个场景的会话信息。

        :param target_list: 场景 ID 列表。
        :param create: 场景不存在时是否创建。
        :return: 成功获取的会话列表。
        """
        fetched = []
        for x in target_list:
            if isinstance(x, str):
                x = await cls.fetch_target(x, create=create)
            if isinstance(x, FetchedSessionInfo):
                fetched.append(x)
        return fetched

    @classmethod
    async def resolve_union_targets(cls, target_list: list[str]) -> list[str]:
        """将场景 ID 解析为其所属场景组的 Union ID。

        :param target_list: 场景组 ID 或平台场景 ID 的列表，2 种写法可以混用。
        :return: 去重后的场景组 ID 列表，保持传入顺序。
        """
        from akaribot.core.database.models import UNION_ID_PREFIXES, UNION_SCOPE_TARGET, TargetUnionInfo

        union_ids = []
        for value in target_list:
            if value.startswith(f"{UNION_ID_PREFIXES[UNION_SCOPE_TARGET]}|"):
                # 场景组 ID 本身表示场景组而非平台场景，直接保留原值，避免调用 resolve_union 时误创建映射记录。
                union_id = value
            else:
                union_info = await TargetUnionInfo.resolve_union(value, create=False)
                union_id = union_info.union_id if union_info else None
            if union_id and union_id not in union_ids:
                union_ids.append(union_id)
        return union_ids

    @classmethod
    async def fetch_union_target_list(
        cls, target_list: str | list[str], create: bool = False
    ) -> list[FetchedSessionInfo]:
        """将场景 ID 按场景组展开后，批量获取会话信息。

        :param target_list: 场景组 ID 或平台场景 ID，2 种写法可以混用，可一次传入多个。
        :param create: 场景不存在时是否创建。
        :return: 成功获取的会话列表。
        """
        union_ids = await cls.resolve_union_targets(convert_list(target_list))
        # 退役客户端停止一切主动推送，与 get_enabled_this_module() 使用同一判断标准。
        target_ids = _filter_retired_targets()(await _target_union_bind().list_ids(union_ids))
        return await cls.fetch_target_list(target_ids, create=create)

    @staticmethod
    async def group_sessions_by_channel(
        session_list: list[FetchedSessionInfo],
    ) -> list[list[FetchedSessionInfo]]:
        """将待推送的会话按“场景组 + 消息通道”合并。

        :param session_list: 待推送的会话列表。
        :return: 分组后的会话列表，每组内部按推送优先级排列。
        """
        channel_maps: dict[str, dict[str, int]] = {}
        order_maps: dict[str, dict[str, int]] = {}
        groups: dict[tuple[str, Any], list[FetchedSessionInfo]] = {}

        for session_ in session_list:
            union_id = session_.target_union_id
            if union_id and union_id not in channel_maps:
                rows = await _target_union_bind().list_push_order(union_id)
                channel_maps[union_id] = {target_id: channel_id for target_id, channel_id, _ in rows}
                order_maps[union_id] = {target_id: index for index, (target_id, _, _) in enumerate(rows)}
            channel_id = channel_maps.get(union_id, {}).get(session_.target_id) if union_id else None
            # 无法查询到消息通道编号即表示该场景不存在绑定记录，单独划为独立分组处理。
            key = (union_id, channel_id) if union_id and channel_id else ("", session_.target_id)
            groups.setdefault(key, []).append(session_)

        # 分组顺序沿用 session_list，组内顺序确定队首与回退顺序，需要与绑定记录的排列一致。
        for (union_id, _), hops in groups.items():
            order = order_maps.get(union_id, {})
            hops.sort(key=lambda hop: order.get(hop.target_id, 0))

        return list(groups.values())

    @classmethod
    async def pick_channel_heads(cls, session_list: list[FetchedSessionInfo]) -> list[FetchedSessionInfo]:
        """按消息通道合并会话列表，返回各通道用于实际发送的队首会话。

        :param session_list: 待发送的会话列表。
        :return: 各通道的队首会话，所有客户端均离线的通道会被跳过。
        """
        heads = []
        for hops in await cls.group_sessions_by_channel(session_list):
            # 离线客户端的任务无人认领且无法触发节点切换，整条通道的消息均无法送达，因此预先将其移出跳转列表。
            hops = [hop for hop in hops if Alive.is_alive(hop.client_name)]
            if not hops:
                Logger.warning("Every client of this channel is offline, skipped sending message.")
                continue

            head = hops[0]
            head.next_hops = [hop.target_id for hop in hops[1:]]
            heads.append(head)
        return heads

    @classmethod
    async def post_message(
        cls,
        module_name: str,
        message: Chainable,
        session_list: list[FetchedSessionInfo] | None = None,
        **kwargs: dict[str, Any],
    ):
        """发送消息至启用此模块的场景。

        :param module_name: 模块名称，用于权限检查和分析统计，"*" 表示全局。
        :param message: 消息内容，支持可转换为消息链的对象或按客户端名称映射的字典，字典模式下以 "default" 键作为默认消息。
        :param session_list: 目标会话列表，为 None 时自动获取启用该模块的所有场景。
        :param kwargs: 保留的扩展参数。
        """
        from akaribot.core.builtins.parser.hooks import OutgoingPayload, Stop, dispatch_outgoing_before_send
        from akaribot.core.database.models import AnalyticsData

        if session_list is None:
            session_list = await Bot.get_enabled_this_module(module_name)

        # 同一条消息通道仅推送一次，其余会话作为发送失败时的备用会话。
        for session_ in await cls.pick_channel_heads(session_list):
            chain = get_message_chain(session_, message)

            if isinstance(chain, dict):
                if session_.client_name in chain:
                    post_message = chain[session_.client_name]
                else:
                    post_message = chain["default"]
            else:
                post_message = chain

            # 主动推送同样需要执行出站规范化，以过滤关键词并拦截敏感信息。
            # 此阶段是服务端唯一检查点，必须在发送前完成校验，避免依赖客户端在渲染阶段补充检查。
            post_message = await normalize_outgoing_chain(session_, post_message, False)
            if post_message is None:
                continue

            # 出站策略（例如机器人被禁止发言时停止主动发言）与常规发送共用同一 Hook 流程。
            outgoing_payload = OutgoingPayload(chain=post_message, quote=False)
            stop_send = await dispatch_outgoing_before_send(
                FetchedMessageSession(session_info=session_), outgoing_payload
            )
            if isinstance(stop_send, Stop):
                continue
            # 改写后的最终消息需要重新执行完整的发送规范化，处理规则与 MessageSession.send_message 相同。
            post_message = await normalize_outgoing_chain(session_, outgoing_payload.chain, False)
            if post_message is None:
                continue

            try:
                await PlatformAPI.post_message.submit(session_, post_message, module_name)
            except RpcUnavailableError:
                # 队首客户端在选定后可能离线，此时回退至剩余场景继续投递。
                await ServerAPI.post_next_hop.submit(session_.next_hops, post_message, module_name)
                continue

            # 若启用分析功能，则记录统计数据。1 条消息通道计为 1 次推送，因此每组仅记录 1 条。
            if _enable_analytics() and module_name:
                await AnalyticsData.create(
                    target_id=session_.target_id,
                    sender_id=session_.sender_id,
                    target_union_id=session_.target_union_id,
                    sender_union_id=session_.sender_union_id,
                    command="",
                    module_name=module_name,
                    module_type="schedule",
                )

    postMessage = post_message
    postGlobalMessage = post_global_message

    @classmethod
    async def start_typing(cls, session_info: SessionInfo) -> None:
        """在指定会话中显示“正在输入……”状态。

        :param session_info: 会话信息。
        :raises TypeError: 若 `session_info` 不是 `SessionInfo` 实例。
        """
        if not isinstance(session_info, SessionInfo):
            raise TypeError("session_info must be a SessionInfo")
        await PlatformAPI.start_typing(session_info)

    @classmethod
    async def end_typing(cls, session_info: SessionInfo) -> None:
        """结束“正在输入……”状态。

        :param session_info: 会话信息。
        :raises TypeError: 若 `session_info` 不是 `SessionInfo` 实例。
        """
        if not isinstance(session_info, SessionInfo):
            raise TypeError("session_info must be a SessionInfo")
        await PlatformAPI.end_typing(session_info)

    @classmethod
    def register_context_manager(cls, ctx_manager: Any, fetch_session: bool = False) -> int:
        """注册上下文管理器（通常为通讯平台适配器的实现）。

        :param ctx_manager: 上下文管理器实例（应继承 `ContextManager`）。
        :param fetch_session: 是否将该管理器用于主动获取会话。
        :return: 该管理器在 `ContextSlots` 中的索引。
        """
        cls.ContextSlots.append(ctx_manager)
        slot_num = len(cls.ContextSlots) - 1

        if fetch_session:
            cls.fetched_session_ctx_slot = slot_num

        return slot_num

    @classmethod
    def register_bot(cls, client_name: str, private_data_path: str | None = None):
        """注册机器人实例。

        :param client_name: 客户端名称（例如 "qq"、"discord"）。
        :param private_data_path: 私有资源目录路径，为 None 时自动使用 `data/private/{client_name}` 路径。
        """
        if private_data_path:
            PrivateData.set(private_data_path)
        else:
            PrivateData.set(data_path / "private" / client_name.lower())

        Info.client_name = client_name

    @classmethod
    async def send_direct_message(
        cls,
        target: SessionInfo | FetchedSessionInfo | FetchedMessageSession | MessageSession | str | None,
        message: Chainable,
        disable_secret_check: bool = False,
    ):
        """直接发送消息至目标场景。

        :param target: 会话信息或场景 ID。
        :param message: 消息内容。
        :param disable_secret_check: 是否禁用敏感内容检查。
        """
        if isinstance(target, str):
            target = await cls.fetch_target(target)

        if isinstance(target, (SessionInfo, FetchedSessionInfo)):
            target = await FetchedMessageSession.from_session_info(target)

        if not target:
            raise ValueError("Target not found.")

        if not isinstance(target, (FetchedMessageSession, MessageSession)):
            raise TypeError("Target must be a SessionInfo, MessageSession or target ID.")

        message = get_message_chain(target.session_info, message)

        await target.send_direct_message(
            message_chain=message,
            disable_secret_check=disable_secret_check,
        )

    @classmethod
    async def send_direct_message_to_union_target(
        cls,
        union_id: str | list[str],
        message: Chainable | Callable[[FetchedSessionInfo], Awaitable[Chainable | None]],
        disable_secret_check: bool = False,
    ) -> None:
        """向场景组绑定的会话发送消息，同一条消息通道仅发送一次。

        :param union_id: 场景组的 Union ID，可一次传入多个。
        :param message: 消息内容，或接受队首会话并返回消息内容的异步工厂，工厂返回 None 表示不发送。
        :param disable_secret_check: 是否禁用敏感内容检查。
        """
        # 退役客户端停止一切主动推送，场景组展开与过滤均由 fetch_union_target_list 完成。
        for session in await cls.pick_channel_heads(await cls.fetch_union_target_list(union_id)):
            # 消息链类型均无 __call__，可据此与消息工厂相区分。
            if callable(message):
                factory = cast(Callable[[FetchedSessionInfo], Awaitable[Chainable | None]], message)
                chain = await factory(session)
            else:
                chain = message
            if chain is None:
                continue
            await cls.send_direct_message(
                session,
                chain,
                disable_secret_check=disable_secret_check,
            )

    @classmethod
    async def send_private_message(
        cls,
        session_info: SessionInfo,
        message: Chainable,
        user_id: str | None = None,
    ) -> list[str]:
        """向指定用户单独发送私聊消息。

        :param session_info: 会话信息。
        :param message: 消息内容。
        :param user_id: 带平台前缀的目标用户 ID，未传入时默认发送给该会话的发送者。
        :return: 消息 ID 列表，为空表示发送失败。
        :raises TypeError: 若 `session_info` 不是 `SessionInfo` 实例。
        """
        if not isinstance(session_info, SessionInfo):
            raise TypeError("session_info must be a SessionInfo")

        user_id = user_id or session_info.sender_id
        if not user_id:
            return []

        # 平台不支持私聊时无需经过队列，直接返回失败结果。
        if not session_info.support_private_msg:
            Logger.warning(f"Client {session_info.client_name} does not support private message.")
            return []

        # 复用 MessageSession 的发送流程，确保关键词过滤与敏感信息检查同样生效。
        session = FetchedMessageSession(session_info=session_info)
        return await session.send_private_message(message, user_id=user_id)

    @classmethod
    async def get_enabled_this_module(cls, module: str) -> list[FetchedSessionInfo]:
        """获取所有启用指定模块的场景会话列表。

        :param module: 模块名称。
        :return: 启用该模块的会话列表。
        """
        from akaribot.core.database.models import TargetUnionInfo

        # 从数据库获取启用此模块的所有场景 ID，同一 Union 下绑定的所有平台场景均需要展开。
        lst = await TargetUnionInfo.get_target_id_list_by_module(module)
        # 退役客户端停止一切主动推送。
        lst = _filter_retired_targets()(lst)
        fetched = []

        for target_id in lst:
            x = await cls.fetch_target(target_id)
            if isinstance(x, FetchedSessionInfo):
                fetched.append(x)
        return fetched

    class Hook:
        """钩子系统，用于在特定事件触发时执行模块代码。"""

        @staticmethod
        async def trigger(
            module_or_hook_name: str,
            session_info: SessionInfo | None = None,
            args=None,
            timeout: float | None = None,
        ) -> Any:
            """触发模块钩子或自定义钩子。

            :param module_or_hook_name: 模块名称或钩子名称，包含 `.` 时视为自定义钩子名称，否则视为模块名称。
            :param session_info: 可选的会话信息。
            :param args: 传递给钩子的参数字典。
            :param timeout: 覆盖订阅默认的最长执行时间，传入 <= 0 时不限制执行时间。
            :return: 钩子函数的返回值。
            :raises ValueError: 若模块或钩子名称无效。
            """
            from akaribot.core.builtins.hooks import dispatch_module_hook

            return await dispatch_module_hook(
                module_or_hook_name,
                session_info=session_info,
                args=args,
                timeout=timeout,
            )


def __getattr__(name: str):
    if name == "enable_analytics":
        return bool(CoreConfig.enable_analytics)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["Bot"]
