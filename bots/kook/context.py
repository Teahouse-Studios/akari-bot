import asyncio
from dataclasses import dataclass
from typing import Any

import httpx
import orjson
from khl import Message, MessageTypes, PublicChannel, User

from core.builtins.message.mention import render_at_code
from core.builtins.message.chain import MessageChain, MessageNodes
from core.builtins.message.elements import PlainElement, ImageElement, AudioElement, VideoElement, MentionElement
from core.builtins.session.context import ContextManager
from core.builtins.session.bot_state import BotState
from core.builtins.session.features import Features
from core.builtins.session.info import SessionInfo
from core.config.network import proxy, ssl_verify
from core.logger import Logger
from core.utils.media import resolve_media_path
from .client import bot
from .client import token as kook_token
from .features import features as kook_features
from .info import client_name, target_group_prefix, target_person_prefix, target_guild_prefix

kook_base = "https://www.kookapp.cn"
kook_headers = {"Authorization": f"Bot {kook_token}"}


@dataclass(slots=True)
class KOOKReactionContext:
    """KOOK Reaction 事件中执行回复与删除所需的平台字段。"""

    origin_message_id: str
    emoji: str
    user_id: str


async def call_api(endpoint: str, **params):
    url = f"{kook_base}/api/v3/{endpoint}"
    async with httpx.AsyncClient(proxy=proxy, verify=ssl_verify) as client:
        resp = await client.post(url, data=params, headers=kook_headers)
    try:
        data = orjson.loads(resp.text)
    except orjson.JSONDecodeError as exc:
        raise ValueError({"status_code": resp.status_code, "body": resp.text}) from exc
    if not 200 <= resp.status_code < 300 or not isinstance(data, dict) or data.get("code") not in (None, 0):
        raise ValueError(data)
    return data


async def get_channel(session_info: SessionInfo) -> PublicChannel | User | None:
    if session_info.target_from == target_group_prefix:
        _channel = await bot.client.fetch_public_channel(session_info.get_common_target_id())
        if not _channel:
            return None
    elif session_info.target_from == target_person_prefix:
        _channel = await bot.client.fetch_user(session_info.get_common_target_id())
        if not _channel:
            return None
    else:
        Logger.warning(f"Unknown target_from: {session_info.target_from}")
        return None
    return _channel


async def get_guild(session_info: SessionInfo):
    """从 KOOK 频道会话或服务器事件会话取得 Guild。"""
    if session_info.target_from == target_guild_prefix:
        return await bot.client.fetch_guild(session_info.get_common_target_id())
    if session_info.target_from == target_group_prefix:
        channel = await get_channel(session_info)
        if isinstance(channel, PublicChannel):
            return await bot.client.fetch_guild(channel.guild_id)
    return None


class KOOKContextManager(ContextManager):
    context: dict[str, Message | KOOKReactionContext] = {}
    features: Features = kook_features

    @classmethod
    async def check_native_permission(cls, session_info: SessionInfo, user_id: str | None = None) -> bool:
        if user_id is None and session_info.target_from == target_person_prefix:
            return True
        ctx = cls.context.get(session_info.session_id)
        if isinstance(ctx, Message):
            Logger.info("Identifying for channel: " + str(ctx.ctx.channel.id))
            channel = await bot.client.fetch_public_channel(ctx.ctx.channel.id)
        else:
            channel = await bot.client.fetch_public_channel(session_info.get_common_target_id())
        author = (
            str(user_id).split("|")[-1]
            if user_id
            else (ctx.author.id if isinstance(ctx, Message) else session_info.get_common_sender_id())
        )
        try:
            guild = await bot.client.fetch_guild(channel.guild_id)
            user_roles = (await guild.fetch_user(author)).roles
            guild_roles = await guild.fetch_roles()
            for i in guild_roles:
                if i.id in user_roles and i.has_permission(0):
                    return True
            if str(author) == str(guild.master_id):
                return True
            return False
        except Exception:
            # 被查询的成员可能已不在服务器中，平台查不到成员记录时会直接报错，按无权限处理。
            if user_id is None:
                raise
            Logger.exception(f"Failed to check native permission for {user_id} in {session_info.target_id}: ")
            return False

    @classmethod
    async def check_bot_state(cls, session_info: SessionInfo) -> BotState:
        """Resolve KOOK guild roles and expose their permission bitmasks."""
        if session_info.target_from == target_person_prefix:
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
                raw={"channel_type": "person"},
            )
        try:
            guild = await get_guild(session_info)
            if guild is None:
                return BotState(available=None, joined=None, error="KOOK guild is unavailable")
            me = await bot.client.fetch_me()
            bot_user_id = str(getattr(me, "id", ""))
            member = await guild.fetch_user(bot_user_id)
            role_ids = [int(role_id) for role_id in getattr(member, "roles", [])]
            roles = await guild.fetch_roles()
            role_map = {int(role.id): role for role in roles}
            is_owner = str(guild.master_id) == bot_user_id
            role_permissions = {
                str(role_id): int(role_map[role_id].permissions) for role_id in role_ids if role_id in role_map
            }
            is_admin = is_owner or any(
                role_map[role_id].has_permission(0) for role_id in role_ids if role_id in role_map
            )
            raw = {
                "guild_id": str(guild.id),
                "member_id": bot_user_id,
                "roles": role_ids,
                "role_permissions": role_permissions,
            }
            try:
                channel = await get_channel(session_info)
                if isinstance(channel, PublicChannel):
                    channel_permissions = await channel.fetch_permission()
                    raw["channel_permissions"] = {
                        "sync": channel_permissions.sync,
                        "role_overwrites": [
                            {"role_id": str(item.role_id), "allow": item.allow, "deny": item.deny}
                            for item in channel_permissions.roles
                        ],
                        "user_overwrites": [
                            {"user_id": str(item.user.id), "allow": item.allow, "deny": item.deny}
                            for item in channel_permissions.users
                        ],
                    }
            except Exception as exc:
                raw["channel_permissions_error"] = str(exc)
            return BotState(
                available=True,
                joined=True,
                is_owner=is_owner,
                is_admin=is_admin,
                can_read_messages=None,
                can_read_all_messages=None,
                can_send_messages=None,
                can_send_proactive_messages=None,
                can_manage_messages=is_admin,
                can_manage_members=is_admin,
                can_restrict_members=is_admin,
                can_react=None,
                can_send_private_messages=True,
                permissions={"role_permissions": role_permissions, "admin_role": is_admin},
                raw=raw,
            )
        except Exception as exc:
            Logger.exception(f"Failed to check KOOK bot state in {session_info.target_id}: ")
            return BotState(available=None, joined=None, error=str(exc))

    @classmethod
    async def send_message(
        cls,
        session_info: SessionInfo,
        message: MessageChain | MessageNodes,
        quote: bool = True,
    ) -> list[str]:
        msg_ids = []
        try:
            return await cls._send_message(
                session_info,
                message,
                quote=quote,
                msg_ids=msg_ids,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            Logger.exception(f"Failed to send KOOK message to {session_info.target_id}: ")
            return msg_ids

    @classmethod
    async def _send_message(
        cls,
        session_info: SessionInfo,
        message: MessageChain | MessageNodes,
        quote: bool = True,
        msg_ids: list[str] | None = None,
    ) -> list[str]:
        raw_ctx = cls.context.get(session_info.session_id)
        ctx = raw_ctx if isinstance(raw_ctx, Message) else None
        reaction_ctx = raw_ctx if isinstance(raw_ctx, KOOKReactionContext) else None
        _channel = None
        if not ctx:
            _channel = await get_channel(session_info)
            if not _channel:
                Logger.warning(f"Channel {session_info.target_id} not found, cannot send message.")
                return []

        if msg_ids is None:
            msg_ids = []
        if isinstance(message, MessageNodes):
            Logger.error("This session does not support message nodes, check if bug exists.")
            return []

        async def send_to_channel(content, message_type: MessageTypes | None = None):
            kwargs: dict[str, Any] = {}
            if message_type is not None:
                kwargs["type"] = message_type
            if reaction_ctx and quote and not msg_ids:
                kwargs["quote"] = reaction_ctx.origin_message_id
            channel = _channel
            if channel is None:
                raise RuntimeError("KOOK channel is unavailable.")
            return await channel.send(content, **kwargs)

        for x in message.as_sendable(session_info):
            if isinstance(x, PlainElement):
                if x.allow_parse:
                    x.text = render_at_code(x.text, client_name, lambda at: f"(met){at.id}(met)")
                if ctx:
                    send_ = await ctx.reply(
                        x.text,
                        use_quote=quote and not msg_ids and ctx is not None,
                    )

                else:
                    send_ = await send_to_channel(x.text)
                Logger.info(f"[Bot] -> [{session_info.target_id}]: {x.text}")
                msg_ids.append(str(send_.get("msg_id", "")))
            if isinstance(x, ImageElement):
                image_path = await resolve_media_path(x)
                if image_path is None:
                    continue
                with open(image_path, "rb") as image:
                    url = await bot.create_asset(image)
                if ctx:
                    send_ = await ctx.reply(
                        url,
                        use_quote=quote and not msg_ids and ctx is not None,
                        type=MessageTypes.IMG,
                    )
                else:
                    send_ = await send_to_channel(url, MessageTypes.IMG)
                Logger.info(f"[Bot] -> [{session_info.target_id}]: Image: {str(x.path)}")
                msg_ids.append(str(send_.get("msg_id", "")))
            if isinstance(x, AudioElement):
                audio_path = await resolve_media_path(x)
                if audio_path is None:
                    continue
                with open(audio_path, "rb") as audio:
                    url = await bot.create_asset(audio)
                if ctx:
                    send_ = await ctx.reply(
                        url,
                        use_quote=quote and not msg_ids and ctx is not None,
                        type=MessageTypes.AUDIO,
                    )
                else:
                    send_ = await send_to_channel(url, MessageTypes.AUDIO)
                Logger.info(f"[Bot] -> [{session_info.target_id}]: Audio: {str(x.__dict__)}")
                msg_ids.append(str(send_.get("msg_id", "")))
            if isinstance(x, VideoElement):
                video_path = await resolve_media_path(x)
                if video_path is None:
                    continue
                with open(video_path, "rb") as video:
                    url = await bot.create_asset(video)
                if ctx:
                    send_ = await ctx.reply(
                        url,
                        use_quote=quote and not msg_ids and ctx is not None,
                        type=MessageTypes.VIDEO,
                    )
                else:
                    send_ = await send_to_channel(url, MessageTypes.VIDEO)
                Logger.info(f"[Bot] -> [{session_info.target_id}]: Video: {str(x.__dict__)}")
                msg_ids.append(str(send_.get("msg_id", "")))
            if isinstance(x, MentionElement):
                if x.client == client_name and session_info.target_from == target_group_prefix:
                    if ctx:
                        send_ = await ctx.reply(
                            f"(met){x.id}(met)",
                            use_quote=quote and not msg_ids and ctx is not None,
                        )
                    else:
                        send_ = await send_to_channel(f"(met){x.id}(met)")
                    Logger.info(f"[Bot] -> [{session_info.target_id}]: Mention: {x.client}|{str(x.id)}")
                    msg_ids.append(str(send_.get("msg_id", "")))

        return msg_ids

    @classmethod
    async def send_private_msg(
        cls,
        session_info: SessionInfo,
        user_id: str,
        message: MessageChain | MessageNodes,
    ) -> list[str]:
        # KOOK 的私聊场景以用户为频道，get_channel 据此取得 User 对象
        uid = user_id.split("|")[-1]
        try:
            msg_ids = await KOOKContextManager.send_message(
                cls.derive_private_session(session_info, f"{target_person_prefix}|{uid}", target_person_prefix),
                message,
                quote=False,
            )
            # 接口未返回 msg_id 时上游会填入空串，此处过滤以免将失败判定为成功
            return [msg_id for msg_id in msg_ids if msg_id]
        except Exception:
            Logger.exception(f"Failed to send private message to {user_id}: ")
            return []

    @classmethod
    async def delete_message(
        cls, session_info: SessionInfo, message_id: str | list[str], reason: str | None = None
    ) -> None:
        ctx = cls.context.get(session_info.session_id)
        if isinstance(ctx, KOOKReactionContext):
            endpoint = (
                "direct-message/delete-reaction"
                if session_info.target_from == target_person_prefix
                else "message/delete-reaction"
            )
            try:
                await call_api(endpoint, msg_id=ctx.origin_message_id, emoji=ctx.emoji, user_id=ctx.user_id)
                Logger.info(
                    f'Removed reaction "{ctx.emoji}" from message {ctx.origin_message_id} '
                    f"for user {ctx.user_id} in session {session_info.session_id}"
                )
            except Exception:
                Logger.exception(
                    f'Failed to remove reaction "{ctx.emoji}" from message {ctx.origin_message_id} '
                    f"for user {ctx.user_id} in session {session_info.session_id}: "
                )
            return

        if isinstance(message_id, str):
            message_id = [message_id]
        if not isinstance(message_id, list):
            raise TypeError("Message ID must be a list or str")

        _channel = await get_channel(session_info)
        if not _channel:
            Logger.warning(f"Channel {session_info.target_id} not found, cannot delete message.")
            return
        for id_ in message_id:
            try:
                if session_info.target_from == target_person_prefix:
                    await call_api("direct-message/delete", msg_id=id_)
                else:
                    await call_api("message/delete", msg_id=id_)
                Logger.info(f"Deleted message {id_} in session {session_info.session_id}")
            except Exception:
                Logger.exception(f"Failed to delete message {id_} in session {session_info.session_id}: ")

    @classmethod
    async def grant_permission_group(
        cls,
        session_info: SessionInfo,
        user_id: str | list[str],
        permission_group_id: str | list[str],
        reason: str | None = None,
    ) -> None:
        user_ids = [user_id] if isinstance(user_id, str) else user_id
        group_ids = [permission_group_id] if isinstance(permission_group_id, str) else permission_group_id
        if not isinstance(user_ids, list) or not isinstance(group_ids, list):
            raise TypeError("User ID and permission group ID must be a list or str")

        guild = await get_guild(session_info)
        if guild is None:
            return
        for uid in user_ids:
            member_id = str(uid).split("|")[-1]
            for group_id in group_ids:
                role_id = str(group_id).split("|")[-1]
                await guild.grant_role(member_id, role_id)
        Logger.info(f"Granted permission groups {group_ids} for members {user_ids} in guild {guild.id}")

    @classmethod
    async def revoke_permission_group(
        cls,
        session_info: SessionInfo,
        user_id: str | list[str],
        permission_group_id: str | list[str],
        reason: str | None = None,
    ) -> None:
        user_ids = [user_id] if isinstance(user_id, str) else user_id
        group_ids = [permission_group_id] if isinstance(permission_group_id, str) else permission_group_id
        if not isinstance(user_ids, list) or not isinstance(group_ids, list):
            raise TypeError("User ID and permission group ID must be a list or str")

        guild = await get_guild(session_info)
        if guild is None:
            return
        for uid in user_ids:
            member_id = str(uid).split("|")[-1]
            for group_id in group_ids:
                role_id = str(group_id).split("|")[-1]
                await guild.revoke_role(member_id, role_id)
        Logger.info(f"Revoked permission groups {group_ids} for members {user_ids} in guild {guild.id}")

    @classmethod
    async def add_reaction(cls, session_info: SessionInfo, message_id: str | list[str], emoji: str) -> None:
        ctx = cls.context.get(session_info.session_id)
        if isinstance(ctx, KOOKReactionContext):
            message_id = ctx.origin_message_id
        if message_id is None:
            Logger.warning(f"KOOK reaction target is unavailable in session {session_info.session_id}.")
            return
        if isinstance(message_id, str):
            message_id = [message_id]
        if not isinstance(message_id, list):
            raise TypeError("Message ID must be a list or str")

        if session_info.session_id not in cls.context:
            raise ValueError("Session not found in context")

        _channel = await get_channel(session_info)
        if not _channel:
            Logger.warning(f"Channel {session_info.target_id} not found, cannot add reaction.")
            return

        try:
            if session_info.target_from == target_person_prefix:
                await call_api("direct-message/add-reaction", msg_id=message_id[-1], emoji=emoji)
            else:
                await call_api("message/add-reaction", msg_id=message_id[-1], emoji=emoji)
            Logger.info(f'Added reaction "{emoji}" to message {message_id} in session {session_info.session_id}')
        except Exception:
            Logger.exception(
                f'Failed to add reaction "{emoji}" to message {message_id} in session {session_info.session_id}: '
            )

    @classmethod
    async def remove_reaction(cls, session_info: SessionInfo, message_id: str | list[str], emoji: str) -> None:
        ctx = cls.context.get(session_info.session_id)
        if isinstance(ctx, KOOKReactionContext):
            message_id = ctx.origin_message_id
        if message_id is None:
            Logger.warning(f"KOOK reaction target is unavailable in session {session_info.session_id}.")
            return
        if isinstance(message_id, str):
            message_id = [message_id]
        if not isinstance(message_id, list):
            raise TypeError("Message ID must be a list or str")

        if session_info.session_id not in cls.context:
            raise ValueError("Session not found in context")

        _channel = await get_channel(session_info)
        if not _channel:
            Logger.warning(f"Channel {session_info.target_id} not found, cannot add reaction.")
            return

        try:
            if session_info.target_from == target_person_prefix:
                await call_api(
                    "direct-message/delete-reaction",
                    msg_id=message_id[-1],
                    emoji=emoji,
                )
            else:
                await call_api(
                    "message/delete-reaction",
                    msg_id=message_id[-1],
                    emoji=emoji,
                )
            Logger.info(f'Removed reaction "{emoji}" from message {message_id} in session {session_info.session_id}')
        except Exception:
            Logger.exception(
                f'Failed to remove reaction "{emoji}" to message {message_id} in session {session_info.session_id}: '
            )

    @classmethod
    async def start_typing(cls, session_info: SessionInfo) -> None:
        pass

    @classmethod
    async def end_typing(cls, session_info: SessionInfo) -> None:
        pass

    @classmethod
    async def error_signal(cls, session_info: SessionInfo) -> None:
        pass


class KOOKFetchedContextManager(KOOKContextManager):
    pass
