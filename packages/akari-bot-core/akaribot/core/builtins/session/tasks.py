"""会话任务管理模块，管理等待用户回复和执行回调的任务。"""

import asyncio
import time
import uuid
from typing import Callable, Coroutine, TYPE_CHECKING

from akaribot.core.constants.exceptions import SessionFinished
from akaribot.core.logger import Logger

if TYPE_CHECKING:
    from akaribot.core.builtins.session.internal import MessageSession


class SessionTaskManager:
    """管理等待任务与消息回调。

    任务以稳定的物理 ID 索引，匹配时按当前 Union 绑定关系展开。回调使用独立注册 token，并在发送完成后绑定物理消息 ID。
    """

    # 索引仅使用记录时不可变的物理场景或账号 ID，因为 Union ID 与 channel_id 可能在等待期间变化。
    # 若以快照作永久索引，会导致原物理发送者失去等待对象，甚至被原场景组成员接管。
    _task_list = {}
    _task_sequence = 0

    # 待执行回调字典，键使用独立注册 token 而非消息 ID 别名，因为 message_id 仅在单会话内唯一，
    # 而 channel_key 会合并多个平台入口。
    _callback_list = {}
    CALLBACK_TTL = 1800

    @staticmethod
    def _callback_scope(msg: "MessageSession") -> tuple[str | None, str]:
        return msg.session_info.client_name, msg.session_info.target_id

    @classmethod
    def add_task(
        cls,
        msg: "MessageSession",
        flag: asyncio.Event,
        all_: bool = False,
        reply: list[int] | list[str] | int | str | None = None,
        reply_pending: bool = False,
        timeout: float | None = 120,
        task_type: str | None = None,
        matcher: Callable[["MessageSession"], bool] | None = None,
        allow_fallthrough: bool = False,
    ):
        """将等待任务添加至管理器。

        :param msg: 消息会话对象。
        :param flag: 用于同步的 asyncio.Event 对象，任务完成时触发。
        :param all_: 为 True 时任务对该会话内任意发送者生效，否则仅对触发者生效。
        :param reply: 期望的回复消息 ID（整数、字符串或列表），为 None 时等待任意回复。
        :param timeout: 任务超时时间（单位为秒），默认为 120 秒。
        :param task_type: 覆盖自动推断的任务类型，例如 ``wait_next``。
        :param matcher: 可选的消息匹配器，未匹配时任务继续等待。
        :param allow_fallthrough: 匹配后是否允许当前消息继续进入常规 parser 流程。
        """
        # 使用物理 ID 建立稳定索引，Union 与消息通道均允许在等待期间变化。
        target = msg.session_info.target_id
        sender = msg.session_info.sender_id
        task_type = task_type or ("reply" if reply or reply_pending else "wait")
        if all_:
            sender = "all"

        if target not in cls._task_list:
            cls._task_list[target] = {}
        if sender not in cls._task_list[target]:
            cls._task_list[target][sender] = {}

        # 使用字符串元组保存回复 ID，平台 ID 自身可能包含逗号，避免依赖分隔符拼接。
        reply_ids: tuple[str, ...] | None
        if isinstance(reply, list):
            reply_ids = tuple(str(mid) for mid in reply)
        elif reply is not None:
            reply_ids = (str(reply),)
        else:
            reply_ids = None

        cls._task_sequence += 1
        cls._task_list[target][sender][msg] = {
            "flag": flag,
            "active": True,
            "type": task_type,
            "reply": reply_ids,
            "reply_ready": asyncio.Event(),  # 平台发送完成后才能确定的物理消息 ID。
            "ts": time.time(),
            "timeout": timeout,
            "order": cls._task_sequence,  # 跨用户专属与 all 索引的稳定记录顺序。
            # reply 的物理 message_id 仅在发送它的客户端或平台场景中有意义，
            # 即使 2 个入口属于同一现实通道，也不能跨平台误匹配偶然相同的 ID。
            "reply_scope": cls._callback_scope(msg) if task_type == "reply" else None,
            "matcher": matcher,
            "allow_fallthrough": allow_fallthrough,
        }
        if not reply_pending:
            cls._task_list[target][sender][msg]["reply_ready"].set()
        Logger.debug(cls._task_list)

    @classmethod
    def set_task_reply(
        cls,
        msg: "MessageSession",
        reply: list[int] | list[str] | int | str,
        *,
        all_: bool = False,
    ) -> bool:
        """为发送前记录的 reply 等待任务补全物理消息 ID。"""
        target_tasks = cls._task_list.get(msg.session_info.target_id, {})
        sender_tasks = target_tasks.get("all" if all_ else msg.session_info.sender_id, {})
        task_info = sender_tasks.get(msg)
        if not task_info or not task_info["active"]:
            return False
        if isinstance(reply, list):
            task_info["reply"] = tuple(str(mid) for mid in reply)
        else:
            task_info["reply"] = (str(reply),)
        task_info["reply_ready"].set()
        return True

    @classmethod
    def add_callback(
        cls,
        msg: "MessageSession",
        message_id: list[int] | list[str] | int | str,
        callback: Coroutine | None,
        fallback_ids: list[int] | list[str] | int | str | None = None,
        *,
        timeout: float | None = CALLBACK_TTL,
        once: bool = False,
        allow_all_reply_ids: set[str] | None = None,
    ) -> tuple[tuple[str | None, str], str]:
        """为已发送的消息添加一个回调函数。

        :param message_id: 消息 ID，支持整数、字符串或列表。
        :param callback: 回复到达时执行的回调协程函数。
        :param fallback_ids: 无法获取精确消息 ID 时使用的备用 ID。
        :param timeout: 回调有效秒数，默认为 30 分钟，None 表示不自动过期。
        :param once: 是否在首次触发后立即失效。
        :param allow_all_reply_ids: 允许非原发送者触发的按钮 reply ID。
        """
        if timeout is not None and timeout <= 0:
            raise ValueError("Callback timeout must be positive or None.")
        # 将同一次发送的全部消息 ID、虚拟按钮 ID 与备用 ID 合并为元组，避免平台 ID 包含逗号时产生歧义。
        if isinstance(message_id, list):
            primary_ids = tuple(str(mid) for mid in message_id)
        else:
            primary_ids = (str(message_id),)
        if isinstance(fallback_ids, list):
            fallback = tuple(str(mid) for mid in fallback_ids)
        elif fallback_ids is not None:
            fallback = (str(fallback_ids),)
        else:
            fallback = ()
        callback_key = (cls._callback_scope(msg), uuid.uuid4().hex)
        cls._callback_list[callback_key] = {
            "callback": callback,
            "ts": time.time(),
            "timeout": timeout,
            "once": once,
            "allow_all_reply_ids": frozenset(str(reply_id) for reply_id in (allow_all_reply_ids or set())),
            # 可重复回调必须串行执行，避免同一消息的连续操作并发修改模块状态。
            # 一次性回调在调用回调函数前执行原子删除。
            "lock": asyncio.Lock(),
            "owner_sender_id": msg.session_info.sender_id,
            "primary_ids": tuple(dict.fromkeys(primary_ids)),
            "fallback_ids": frozenset(fallback),
        }
        return callback_key

    @classmethod
    def extend_callback(
        cls,
        callback_key: tuple[tuple[str | None, str], str],
        message_ids: list[int] | list[str] | int | str,
    ) -> tuple[tuple[str | None, str], str] | None:
        """为尚未触发的回调补充发送后才获取的物理消息 ID。"""
        callback_info = cls._callback_list.get(callback_key)
        if callback_info is None:
            return None
        if isinstance(message_ids, list):
            additional = tuple(str(mid) for mid in message_ids)
        else:
            additional = (str(message_ids),)
        callback_info["primary_ids"] = tuple(dict.fromkeys(additional + callback_info["primary_ids"]))
        return callback_key

    @classmethod
    def remove_callback(cls, callback_key: tuple[tuple[str | None, str], str] | None) -> None:
        """撤销一组仍在有效期内的回调别名。"""
        if callback_key is not None:
            cls._callback_list.pop(callback_key, None)

    @staticmethod
    def _callback_expired(callback_info: dict, now: float | None = None) -> bool:
        timeout = callback_info.get("timeout", SessionTaskManager.CALLBACK_TTL)
        return timeout is not None and (time.time() if now is None else now) - callback_info["ts"] >= timeout

    @staticmethod
    def _attach_callback_message_id(session: "MessageSession", callback_info: dict) -> None:
        session_info = session.session_info
        if session_info.message_id is not None:
            return
        reply_id = str(session_info.reply_id) if session_info.reply_id is not None else None
        for message_id in callback_info.get("primary_ids", ()):
            if reply_id is None or message_id != reply_id:
                session_info.message_id = str(message_id)
                return

    @classmethod
    def get_result(cls, msg: "MessageSession"):
        """获取指定任务的执行结果。

        :param msg: 消息会话对象。
        :return: 任务完成后的结果（通常为 MessageSession 对象），无结果时返回 None。
        """
        task_info = cls._task_list.get(msg.session_info.target_id, {}).get(msg.session_info.sender_id, {}).get(msg)
        if task_info and "result" in task_info:
            return task_info["result"]
        return None

    @classmethod
    def remove_task(cls, msg: "MessageSession", all_: bool = False) -> dict | None:
        """移除等待任务并清理已经为空的父级索引。"""
        target = msg.session_info.target_id
        sender = "all" if all_ else msg.session_info.sender_id
        target_tasks = cls._task_list.get(target)
        if not target_tasks:
            return None
        sender_tasks = target_tasks.get(sender)
        if not sender_tasks:
            return None

        task_info = sender_tasks.pop(msg, None)
        if task_info:
            task_info["active"] = False
            task_info["reply_ready"].set()
        if not sender_tasks:
            target_tasks.pop(sender, None)
        if not target_tasks:
            cls._task_list.pop(target, None)
        return task_info

    @classmethod
    def get(cls):
        """获取完整的任务列表。

        :return: 任务列表字典。
        """
        return cls._task_list

    @classmethod
    def active_count(cls) -> int:
        """返回仍处于等待状态的任务数量。"""
        return sum(
            1
            for target_tasks in cls._task_list.values()
            for sender_tasks in target_tasks.values()
            for task_info in sender_tasks.values()
            if task_info.get("active")
        )

    @classmethod
    async def bg_check(cls):
        """后台检查任务超时。"""
        for target in cls._task_list:
            for sender in cls._task_list[target]:
                for session in cls._task_list[target][sender]:
                    if cls._task_list[target][sender][session]["active"]:
                        elapsed_time = time.time() - cls._task_list[target][sender][session]["ts"]
                        timeout = cls._task_list[target][sender][session].get("timeout", 3600)

                        if timeout is not None and elapsed_time > timeout:
                            cls._task_list[target][sender][session]["active"] = False
                            cls._task_list[target][sender][session]["reply_ready"].set()
                            cls._task_list[target][sender][session]["flag"].set()

        for message_id in cls._callback_list.copy():
            if cls._callback_expired(cls._callback_list[message_id]):
                del cls._callback_list[message_id]

    @classmethod
    async def _active_tasks(cls, session: "MessageSession") -> list[tuple["MessageSession", dict]]:
        if not cls._task_list:
            return []

        from akaribot.core.database.models import SenderUnionBind, TargetUnionBind, union_mutation

        target_ids = {session.session_info.target_id}
        sender_ids = {session.session_info.sender_id} if session.session_info.sender_id else set()
        # 绑定与通道变更是低频管理操作，读取候选集合时与对应操作共用变更作用域。
        # 这样可避免先读取旧 Union、再读取新消息通道而组合出数据库中不存在的范围。
        async with union_mutation():
            target_bind, sender_bind = await asyncio.gather(
                TargetUnionBind.get_or_none(target_id=session.session_info.target_id),
                SenderUnionBind.get_or_none(sender_id=session.session_info.sender_id)
                if session.session_info.sender_id
                else asyncio.sleep(0, result=None),
            )
            queries = []
            if target_bind:
                queries.append(
                    TargetUnionBind.filter(
                        union_id=target_bind.union_id,
                        channel_id=target_bind.channel_id,
                    ).values_list("target_id", flat=True)
                )
            else:
                queries.append(asyncio.sleep(0, result=[]))
            if sender_bind:
                queries.append(
                    SenderUnionBind.filter(union_id=sender_bind.union_id).values_list("sender_id", flat=True)
                )
            else:
                queries.append(asyncio.sleep(0, result=[]))
            current_target_ids, current_sender_ids = await asyncio.gather(*queries)
            target_ids.update(current_target_ids)
            sender_ids.update(current_sender_ids)

        tasks: list[tuple[MessageSession, dict]] = []
        reply_scope = cls._callback_scope(session)
        for target_id in target_ids:
            target_tasks = cls._task_list.get(target_id, {})
            for sender in (*sender_ids, "all"):
                for waiting_session, task_info in list(target_tasks.get(sender, {}).items()):
                    if not task_info["active"]:
                        continue
                    if task_info["type"] == "reply" and task_info["reply_scope"] != reply_scope:
                        continue
                    tasks.append((waiting_session, task_info))
        return sorted(tasks, key=lambda item: item[1]["order"])

    @classmethod
    async def _complete_wait_task(
        cls,
        waiting_session: "MessageSession",
        task_info: dict,
        session: "MessageSession",
    ) -> bool:
        try:
            await session.hold()
        except Exception:
            Logger.exception("Failed to hold the context of a wait-task result.")
            return False

        # hold_context 跨进程让出执行权期间，等待命令可能已失效，需要丢弃结果并释放上下文持有计数。
        if not task_info["active"]:
            try:
                await session.release()
            except Exception:
                Logger.exception("Failed to release an inactive wait-task result context.")
            return False

        waiting_session._adopt_wait_result(session)
        task_info["result"] = session
        task_info["active"] = False
        task_info["flag"].set()
        return True

    @classmethod
    def cancel_wait(cls, session: "MessageSession") -> int:
        """取消该会话记录的全部等待任务，使 ``wait_*`` 立即以取消结束。

        与超时清理不同，此处直接移除任务条目。等待中的协程恢复后无法获取结果，
        会抛出 ``WaitCancelException``，由调用方正常收尾。
        """
        cancelled = 0
        for target, target_tasks in list(cls._task_list.items()):
            for sender, sender_tasks in list(target_tasks.items()):
                task_info = sender_tasks.pop(session, None)
                if task_info is None:
                    continue
                task_info["active"] = False
                task_info["reply_ready"].set()
                task_info["flag"].set()
                cancelled += 1
                if not sender_tasks:
                    target_tasks.pop(sender, None)
            if not target_tasks:
                cls._task_list.pop(target, None)
        return cancelled

    @classmethod
    async def check(
        cls,
        session: "MessageSession",
        *,
        allow_wait_fallthrough: bool = False,
        is_command_message: bool = False,
    ) -> bool:
        """检查新消息是否匹配任何等待中的任务或回调。

        :param session: 新收到的消息会话。
        :param allow_wait_fallthrough: 匹配并行等待后是否仍继续常规匹配流程。
        :param is_command_message: 消息是否形如命令。命令消息交由 parser 正常执行，
            并跳过允许并行分发的等待任务。
        """
        handled = False

        # 先查找处于 ready 状态的精确引用目标。若不存在，则同时等待所有 pending 任务中的任意一个，
        # 避免记录早但发送阻塞的任务阻塞后续 ready 任务。
        while True:
            active_tasks = await cls._active_tasks(session)
            if not active_tasks:
                break

            reply_id = str(session.session_info.reply_id) if session.session_info.reply_id is not None else None
            exact_matches = [
                item
                for item in active_tasks
                if item[1]["type"] == "reply"
                and item[1]["reply_ready"].is_set()
                and reply_id is not None
                and reply_id in (item[1]["reply"] or ())
            ]
            if exact_matches:
                matched_task = exact_matches[0]
                handled = await cls._complete_wait_task(*matched_task, session)
                if handled and allow_wait_fallthrough and matched_task[1].get("allow_fallthrough", False):
                    handled = False
                break

            pending_tasks = [
                task_info
                for _waiting_session, task_info in active_tasks
                if task_info["type"] == "reply" and not task_info["reply_ready"].is_set()
            ]
            if reply_id is not None and pending_tasks:
                readiness_waiters = [
                    asyncio.create_task(task_info["reply_ready"].wait()) for task_info in pending_tasks
                ]
                try:
                    await asyncio.wait(readiness_waiters, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for waiter in readiness_waiters:
                        if not waiter.done():
                            waiter.cancel()
                    await asyncio.gather(*readiness_waiters, return_exceptions=True)
                continue

            wait_matches = [item for item in active_tasks if item[1]["type"] != "reply"]
            if is_command_message:
                # 命令交由 parser 匹配，避免被当作等待回答取走，并行等待保持等待状态。
                wait_matches = [item for item in wait_matches if not item[1].get("allow_fallthrough", False)]
            wait_matches = [
                item for item in wait_matches if item[1].get("matcher") is None or item[1]["matcher"](session)
            ]
            if wait_matches:
                matched_task = wait_matches[0]
                handled = await cls._complete_wait_task(*matched_task, session)
                if handled and allow_wait_fallthrough and matched_task[1].get("allow_fallthrough", False):
                    handled = False
            break

        # 已完成的独占等待任务优先取走消息，允许 fallthrough 的 wait_next 任务除外。
        if handled:
            return True

        # 若无引用目标，则无法匹配回调。直接调用 str(None) 会生成字面量 "None"，
        # 若平台或测试注册了同名消息 ID，常规消息也会错误取走该回调。
        if session.session_info.reply_id is None:
            return False

        # 先按真实或虚拟消息 ID 执行精确匹配。`bot_id` 回退仅在当前作用域与发送者下匹配唯一回调时生效，
        # 以确保引用消息与目标发送记录一一对应。
        exact_matches = []
        fallback_matches = []
        for callback_key, callback_info in list(cls._callback_list.items()):
            # 匹配前先按回调自身的 timeout 检查是否过期，bg_check() 仅负责定时清理。
            if cls._callback_expired(callback_info):
                cls._callback_list.pop(callback_key, None)
                continue
            callback_scope, _registration_token = callback_key
            if callback_scope != cls._callback_scope(session):
                continue
            reply_id = str(session.session_info.reply_id)
            if (
                callback_info["owner_sender_id"] is not None
                and callback_info["owner_sender_id"] != session.session_info.sender_id
                and reply_id not in callback_info.get("allow_all_reply_ids", ())
            ):
                continue
            candidate = (callback_key, callback_info)
            if reply_id in callback_info.get("primary_ids", ()):
                exact_matches.append(candidate)
            elif reply_id in callback_info.get("fallback_ids", ()):
                fallback_matches.append(candidate)

        # 真实或虚拟主 ID 优先级高于 `bot_id` 回退。同等级存在多个候选时无法确定目标发送记录，
        # 此处保留全部注册记录并跳过本次匹配。
        matched = None
        if len(exact_matches) == 1:
            matched = exact_matches[0]
        elif not exact_matches and len(fallback_matches) == 1:
            matched = fallback_matches[0]
        if matched:
            callback_key, callback_info = matched
            callback = callback_info["callback"]
            cls._attach_callback_message_id(session, callback_info)
            if callback_info.get("once", False):
                # 一次性回调在调用回调函数前执行原子删除，避免并发回复导致重复执行。
                cls._callback_list.pop(callback_key, None)
                if callback:
                    try:
                        await callback(session)
                    except SessionFinished:
                        # 回调调用 msg.finish() 结束当前交互属于正常控制流信号。
                        # 此处就地拦截，避免异常逸出至 JobQueue 执行层而使任务一直停留在 processing 状态直至超时。
                        pass
                return True

            async with callback_info["lock"]:
                # 在匹配与获取执行锁之间，回调可能已因发送失败被清理、主动撤销
                # 或被过期任务删除。执行前必须重新确认注册身份与有效期，防止失效引用再次生效。
                if cls._callback_list.get(callback_key) is not callback_info:
                    return False
                if cls._callback_expired(callback_info):
                    cls._callback_list.pop(callback_key, None)
                    return False
                if callback:
                    try:
                        await callback(session)
                    except SessionFinished:
                        pass
                return True
        return False


__all__ = ["SessionTaskManager"]
