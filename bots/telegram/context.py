import asyncio
from datetime import datetime, timedelta

from aiogram.types import ChatPermissions

from bots.telegram.buttons import build_telegram_button_markup
from bots.telegram.action_text import can_use_inline_action_text
from bots.telegram.client import aiogram_bot
from bots.telegram.context_snapshot import TelegramContextSnapshot
from bots.telegram.features import features as telegram_features
from bots.telegram.info import client_name
from bots.telegram.message_builder import (
    build_telegram_operations,
    collect_telegram_content,
    execute_telegram_operations,
)
from core.builtins.message.chain import MessageChain, MessageNodes
from core.builtins.session.context import ContextManager
from core.builtins.session.features import Features
from core.builtins.session.info import SessionInfo
from core.builtins.session.bot_state import BotState
from core.logger import Logger


class TelegramContextManager(ContextManager):
    context: dict[str, TelegramContextSnapshot] = {}
    features: Features = telegram_features

    @classmethod
    async def check_native_permission(cls, session_info: SessionInfo, user_id: str | None = None) -> bool:
        ctx = cls.context.get(session_info.session_id)
        if not ctx:
            chat = await aiogram_bot.get_chat(session_info.get_common_target_id())
            chat_id = chat.id
            chat_type = str(getattr(chat.type, "value", chat.type))
            if not session_info.sender_id:
                return False
            sender_id = int(session_info.sender_id.split("|")[-1])
        else:
            chat_id = ctx.chat_id
            chat_type = ctx.chat_type
            sender_id = ctx.user_id
        # 私聊没有场景成员，指定成员时一律按无权限处理。
        if chat_type == "private":
            return user_id is None
        member_id = int(str(user_id).split("|")[-1]) if user_id else sender_id
        try:
            admins = [member.user.id for member in await aiogram_bot.get_chat_administrators(chat_id)]
            return member_id in admins
        except Exception:
            # 被查询的成员可能已退群，平台查不到成员记录时会直接报错，按无权限处理。
            if user_id is None:
                raise
            Logger.exception(f"Failed to check native permission for {user_id} in {session_info.target_id}: ")
            return False

    @classmethod
    async def check_bot_state(cls, session_info: SessionInfo) -> BotState:
        """Read the bot's Telegram ``ChatMember`` state for this chat."""
        ctx = cls.context.get(session_info.session_id)
        try:
            if ctx:
                chat_id = ctx.chat_id
                chat_type = ctx.chat_type
            else:
                chat = await aiogram_bot.get_chat(session_info.get_common_target_id())
                chat_id = chat.id
                chat_type = str(getattr(chat.type, "value", chat.type))

            me = await aiogram_bot.me()
            if chat_type == "private":
                return BotState(
                    available=True,
                    joined=True,
                    is_owner=None,
                    is_admin=None,
                    can_read_messages=True,
                    can_read_all_messages=True,
                    can_send_messages=True,
                    can_send_proactive_messages=True,
                    can_manage_messages=None,
                    can_manage_members=None,
                    can_restrict_members=None,
                    can_react=True,
                    can_send_private_messages=True,
                    raw={"status": "private", "user_id": me.id},
                )

            member = await aiogram_bot.get_chat_member(chat_id, me.id)
            status_value = getattr(member, "status", "unknown")
            status = str(getattr(status_value, "value", status_value))
            raw = member.model_dump(mode="json") if hasattr(member, "model_dump") else {"status": status}
            permissions = {
                key: value
                for key in (
                    "can_change_info",
                    "can_delete_messages",
                    "can_manage_video_chats",
                    "can_restrict_members",
                    "can_promote_members",
                    "can_invite_users",
                    "can_post_messages",
                    "can_edit_messages",
                    "can_pin_messages",
                    "can_manage_topics",
                )
                if (value := getattr(member, key, None)) is not None
            }
            joined = status not in {"left", "kicked"}
            is_owner = status == "creator"
            is_admin = is_owner or status == "administrator"
            return BotState(
                available=True,
                joined=joined,
                is_owner=is_owner,
                is_admin=is_admin,
                can_read_messages=joined,
                can_read_all_messages=None,
                can_send_messages=(
                    True
                    if status in {"member", "administrator", "creator"}
                    else getattr(member, "can_send_messages", None)
                ),
                can_send_proactive_messages=(
                    True
                    if status in {"member", "administrator", "creator"}
                    else getattr(member, "can_send_messages", None)
                ),
                can_manage_messages=permissions.get("can_delete_messages"),
                can_manage_members=permissions.get("can_restrict_members") or permissions.get("can_promote_members"),
                can_restrict_members=permissions.get("can_restrict_members"),
                can_react=joined,
                can_send_private_messages=True if session_info.is_private else None,
                permissions=permissions,
                raw=raw,
            )
        except Exception as exc:
            Logger.exception(f"Failed to check Telegram bot state in {session_info.target_id}: ")
            return BotState(available=None, joined=None, raw={}, error=str(exc))

    @classmethod
    async def send_message(
        cls,
        session_info: SessionInfo,
        message: MessageChain | MessageNodes,
        quote: bool = True,
    ) -> list[str]:
        try:
            return await cls._send_message(
                session_info,
                message,
                quote=quote,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            Logger.exception(f"Failed to send Telegram message to {session_info.target_id}: ")
            return []

    @classmethod
    async def _send_message(
        cls,
        session_info: SessionInfo,
        message: MessageChain | MessageNodes,
        quote: bool = True,
    ) -> list[str]:
        if isinstance(message, MessageNodes):
            Logger.error("This session does not support message nodes, check if bug exists.")
            return []

        content = await collect_telegram_content(
            session_info,
            message,
        )
        supports_inline_queries = True
        if content.action_texts:
            try:
                supports_inline_queries = can_use_inline_action_text(
                    session_info.target_from,
                    bool((await aiogram_bot.me()).supports_inline_queries),
                )
            except Exception:
                Logger.exception("Failed to detect Telegram Inline Mode support, using copy buttons: ")
                supports_inline_queries = False
        markup = build_telegram_button_markup(
            content.button_rows,
            session_info.sender_id,
            action_texts=content.action_texts,
            supports_inline_queries=supports_inline_queries,
        )
        operations = build_telegram_operations(content, reply_markup=markup)
        reply_id = int(session_info.message_id) if quote and session_info.message_id else None
        sent_messages = await execute_telegram_operations(
            aiogram_bot,
            session_info.get_common_target_id(),
            operations,
            reply_to_message_id=reply_id,
            reply_markup=markup,
        )
        for sent in sent_messages:
            Logger.info(f"[Bot] -> [{session_info.target_id}]: Aggregated Telegram message {sent.message_id}")
        return [str(sent.message_id) for sent in sent_messages]

    @classmethod
    async def send_private_msg(
        cls,
        session_info: SessionInfo,
        user_id: str,
        message: MessageChain | MessageNodes,
    ) -> list[str]:
        # Telegram 中用户的私聊 chat_id 即其用户 ID，可直接作为私聊场景发送
        uid = user_id.split("|")[-1]
        try:
            msg_ids = await TelegramContextManager.send_message(
                cls.derive_private_session(session_info, f"{client_name}|Private|{uid}", f"{client_name}|Private"),
                message,
                quote=False,
            )
            return [str(msg_id) for msg_id in msg_ids]
        except Exception:
            # 对方未曾主动私聊机器人时 aiogram 会抛出异常，此处一律视为发送失败
            Logger.exception(f"Failed to send private message to {user_id}: ")
            return []

    @classmethod
    async def delete_message(
        cls, session_info: SessionInfo, message_id: str | list[str], reason: str | None = None
    ) -> None:

        if isinstance(message_id, str):
            message_id = [message_id]
        if not isinstance(message_id, list):
            raise TypeError("Message ID must be a list or str")

        for msg_id in message_id:
            try:
                await aiogram_bot.delete_message(chat_id=session_info.get_common_target_id(), message_id=int(msg_id))
                Logger.info(f"Deleted message {msg_id} in session {session_info.session_id}")
            except Exception:
                Logger.exception(f"Failed to delete message {msg_id} in session {session_info.session_id}: ")

    @classmethod
    async def restrict_member(
        cls, session_info: SessionInfo, user_id: str | list[str], duration: int | None = None, reason: str | None = None
    ) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        until_date = None
        if duration:
            until_date = datetime.now() + timedelta(seconds=duration)
        if session_info.target_from != f"{client_name}|Private":
            for x in user_id:
                try:
                    await aiogram_bot.restrict_chat_member(
                        chat_id=session_info.get_common_target_id(),
                        user_id=int(x.split("|")[-1]),
                        permissions=ChatPermissions(
                            can_send_messages=False,
                            can_send_media_messages=False,
                            can_send_polls=False,
                            can_send_other_messages=False,
                            can_add_web_page_previews=False,
                        ),
                        until_date=until_date,
                    )
                    Logger.info(
                        f"Restricted member {x}{f' ({duration}s)' if duration else ' '} in group {
                            session_info.target_id
                        }"
                    )
                except Exception:
                    Logger.exception(f"Failed to restrict member {x} in group {session_info.target_id}: ")

    @classmethod
    async def unrestrict_member(cls, session_info: SessionInfo, user_id: str | list[str]) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from != f"{client_name}|Private":
            for x in user_id:
                try:
                    await aiogram_bot.restrict_chat_member(
                        chat_id=session_info.get_common_target_id(),
                        user_id=int(x.split("|")[-1]),
                        permissions=ChatPermissions(
                            can_send_messages=True,
                            can_send_media_messages=True,
                            can_send_polls=True,
                            can_send_other_messages=True,
                            can_add_web_page_previews=True,
                        ),
                    )
                    Logger.info(f"Unrestricted member {x} in group {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to unrestrict member {x} in group {session_info.target_id}: ")

    @classmethod
    async def kick_member(cls, session_info: SessionInfo, user_id: str | list[str], reason: str | None = None) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from != f"{client_name}|Private":
            for x in user_id:
                try:
                    await aiogram_bot.ban_chat_member(
                        chat_id=session_info.get_common_target_id(), user_id=int(x.split("|")[-1])
                    )
                    await aiogram_bot.unban_chat_member(
                        chat_id=session_info.get_common_target_id(), user_id=int(x.split("|")[-1])
                    )
                    Logger.info(f"Kicked member {x} in group {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to kick member {x} in group {session_info.target_id}: ")

    @classmethod
    async def ban_member(cls, session_info: SessionInfo, user_id: str | list[str], reason: str | None = None) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from != f"{client_name}|Private":
            for x in user_id:
                try:
                    await aiogram_bot.ban_chat_member(
                        chat_id=session_info.get_common_target_id(), user_id=int(x.split("|")[-1])
                    )
                    Logger.info(f"Banned member {x} in group {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to ban member {x} in group {session_info.target_id}: ")

    @classmethod
    async def unban_member(cls, session_info: SessionInfo, user_id: str | list[str]) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from != f"{client_name}|Private":
            for x in user_id:
                try:
                    await aiogram_bot.unban_chat_member(
                        chat_id=session_info.get_common_target_id(), user_id=int(x.split("|")[-1])
                    )
                    Logger.info(f"Unbanned member {x} in group {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to unban member {x} in group {session_info.target_id}: ")

    @classmethod
    async def start_typing(cls, session_info: SessionInfo) -> None:
        pass

    @classmethod
    async def end_typing(cls, session_info: SessionInfo) -> None:
        pass

    @classmethod
    async def error_signal(cls, session_info: SessionInfo) -> None:
        pass


class TelegramFetchedContextManager(TelegramContextManager):
    pass
