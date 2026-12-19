import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

import discord
from discord import Message

from bots.discord.buttons import build_discord_button_view
from bots.discord.client import discord_bot
from bots.discord.features import features as discord_features
from bots.discord.info import target_channel_prefix, target_dm_channel_prefix, target_guild_prefix
from bots.discord.message_builder import build_discord_payloads, execute_discord_payloads
from bots.discord.utils import get_channel_id, get_sender_id
from core.builtins.message.chain import MessageChain, MessageNodes
from core.builtins.session.context import ContextManager
from core.builtins.session.features import Features
from core.builtins.session.info import SessionInfo
from core.builtins.session.bot_state import BotState
from core.logger import Logger


@dataclass(slots=True)
class DiscordReactionContext:
    """Raw reaction 事件恢复出的最小平台上下文。"""

    channel: discord.abc.Messageable
    user: discord.User | discord.Member
    message: Message | None
    emoji: str | discord.PartialEmoji


def resolve_discord_reference(ctx, quote: bool):
    """取得 Discord 普通消息或交互所引用的平台消息。"""
    if not quote or ctx is None:
        return None
    if isinstance(ctx, Message):
        return ctx
    return getattr(ctx, "message", None)


async def get_discord_guild(session_info: SessionInfo):
    if session_info.target_from == target_channel_prefix:
        channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
        return cast(discord.abc.GuildChannel, channel).guild
    if session_info.target_from == target_guild_prefix:
        guild_id = int(session_info.get_common_target_id())
        return discord_bot.get_guild(guild_id) or await discord_bot.fetch_guild(guild_id)
    return None


class DiscordContextManager(ContextManager):
    context: dict[str, Any] = {}
    features: Features = discord_features
    typing_flags: dict[str, asyncio.Event] = {}
    typing_tasks: dict[str, asyncio.Task[None]] = {}
    TYPING_SHUTDOWN_TIMEOUT = 1.0

    @classmethod
    async def check_native_permission(cls, session_info: SessionInfo, user_id: str | None = None) -> bool:

        ctx: Message | discord.Interaction | DiscordReactionContext | None = cls.context.get(session_info.session_id)

        Logger.debug(f"Checking permissions for session: {session_info.session_id}")

        # 私聊不存在服务器成员与频道权限对象，不能先访问 channel.guild 或 permissions_for。
        if user_id is None and session_info.target_from == target_dm_channel_prefix:
            return True

        try:
            channel = ctx.channel if ctx else await discord_bot.fetch_channel(int(get_channel_id(session_info)))
            guild = getattr(channel, "guild", None)
            if user_id is not None:
                if guild is None:
                    return False
                member_id = int(str(user_id).split("|")[-1])
                author = guild.get_member(member_id) or await guild.fetch_member(member_id)
            elif not ctx:
                if guild is None:
                    return False
                author = await guild.fetch_member(int(get_sender_id(session_info)))
            else:
                author = ctx.user if hasattr(ctx, "user") else ctx.author
                if (
                    isinstance(ctx, DiscordReactionContext)
                    and not isinstance(author, discord.Member)
                    and guild is not None
                ):
                    # Raw Reaction 在成员缓存缺失时只能先取得 User；频道权限计算需要完整 Member。
                    author = await guild.fetch_member(cast(discord.User, author).id)
            if (
                isinstance(channel, discord.DMChannel)
                or cast(discord.abc.GuildChannel, channel).permissions_for(cast(discord.Member, author)).administrator
            ):
                return True
        except Exception:
            Logger.exception()
        return False

    @classmethod
    async def check_bot_state(cls, session_info: SessionInfo) -> BotState:
        """Resolve Discord's effective guild/channel permission bitset for the bot."""
        try:
            ctx = cls.context.get(session_info.session_id)
            channel = getattr(ctx, "channel", None) if ctx else None
            if channel is None and session_info.target_from != target_guild_prefix:
                channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
            guild = getattr(channel, "guild", None) or await get_discord_guild(session_info)
            if guild is None:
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
                    raw={"channel_type": "dm"},
                )

            bot_user = discord_bot.user
            if bot_user is None:
                return BotState(available=None, joined=None, error="Discord bot user is unavailable")
            member = guild.me
            if member is None or member.id != bot_user.id:
                member = await guild.fetch_member(bot_user.id)
            permissions = (
                cast(discord.abc.GuildChannel, channel).permissions_for(member)
                if channel is not None and getattr(channel, "guild", None) is not None
                else member.guild_permissions
            )
            values = {name: bool(getattr(permissions, name)) for name in discord.Permissions.VALID_FLAGS}
            return BotState(
                available=True,
                joined=True,
                is_owner=guild.owner_id == member.id,
                is_admin=bool(permissions.administrator),
                can_read_messages=values.get("view_channel"),
                can_read_all_messages=values.get("read_message_history"),
                can_send_messages=values.get("send_messages"),
                can_send_proactive_messages=values.get("send_messages"),
                can_manage_messages=values.get("manage_messages"),
                can_manage_members=any(
                    values.get(name) for name in ("kick_members", "ban_members", "moderate_members")
                ),
                can_restrict_members=values.get("moderate_members"),
                can_react=values.get("add_reactions"),
                can_send_private_messages=True,
                permissions=values,
                raw={
                    "guild_id": str(guild.id),
                    "channel_id": str(getattr(channel, "id", "")),
                    "value": permissions.value,
                },
            )
        except Exception as exc:
            Logger.exception(f"Failed to check Discord bot state in {session_info.target_id}: ")
            return BotState(available=None, joined=None, error=str(exc))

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
            Logger.exception(f"Failed to send Discord message to {session_info.target_id}: ")
            return []

    @classmethod
    async def _send_message(
        cls,
        session_info: SessionInfo,
        message: MessageChain | MessageNodes,
        quote: bool = True,
    ) -> list[str]:

        ctx: Message | discord.Interaction | DiscordReactionContext | None = cls.context.get(session_info.session_id)
        if ctx:
            channel = ctx.channel
        else:
            channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))

        if isinstance(message, MessageNodes):
            Logger.error("This session does not support message nodes, check if bug exists.")
            return []

        payloads = await build_discord_payloads(session_info, message)
        action_texts = payloads[-1].action_texts if payloads else []
        view = build_discord_button_view(
            payloads[-1].button_rows if payloads else [],
            session_info.sender_id,
            action_texts=action_texts,
            modal_title=session_info.locale.t("message.action_text.modal.title"),
            input_label=session_info.locale.t("message.action_text.modal.input"),
            select_placeholder=session_info.locale.t("message.action_text.select"),
        )
        reference = resolve_discord_reference(ctx, quote)
        sent_messages = await execute_discord_payloads(channel, payloads, reference=reference, view=view)
        for sent in sent_messages:
            Logger.info(f"[Bot] -> [{session_info.target_id}]: Aggregated Discord message {sent.id}")
        return [str(sent.id) for sent in sent_messages]

    @classmethod
    async def send_private_msg(
        cls,
        session_info: SessionInfo,
        user_id: str,
        message: MessageChain | MessageNodes,
    ) -> list[str]:
        uid = user_id.split("|")[-1]
        if not uid.isdigit():
            Logger.warning(f"Invalid user id {user_id}, cannot send private message.")
            return []

        try:
            user = await discord_bot.fetch_user(int(uid))
            # 私信频道须先建立才具有 ID，对方关闭私信时 create_dm 会抛出 Forbidden
            dm_channel = user.dm_channel or await user.create_dm()
            # 显式指定基类：Slash 子类只能回应交互，无法向任意频道发送消息
            return await DiscordContextManager.send_message(
                cls.derive_private_session(
                    session_info, f"{target_dm_channel_prefix}|{dm_channel.id}", target_dm_channel_prefix
                ),
                message,
                quote=False,
            )
        except Exception:
            Logger.exception(f"Failed to send private message to {user_id}: ")
            return []

    @classmethod
    async def delete_message(
        cls, session_info: SessionInfo, message_id: str | list[str], reason: str | None = None
    ) -> None:
        ctx = cls.context.get(session_info.session_id)
        if isinstance(ctx, DiscordReactionContext):
            if ctx.message is None:
                Logger.warning(
                    f"Discord reaction origin {session_info.reply_id} is unavailable; cannot remove reaction."
                )
                return
            try:
                await ctx.message.remove_reaction(ctx.emoji, cast(discord.abc.Snowflake, ctx.user))
                Logger.info(
                    f'Removed reaction "{ctx.emoji}" from message {ctx.message.id} '
                    f"for user {ctx.user.id} in session {session_info.session_id}"
                )
            except Exception:
                Logger.exception(
                    f'Failed to remove reaction "{ctx.emoji}" from message {ctx.message.id} '
                    f"for user {ctx.user.id} in session {session_info.session_id}: "
                )
            return

        if isinstance(message_id, str):
            message_id = [message_id]
        if not isinstance(message_id, list):
            raise TypeError("Message ID must be a list or str")

        for msg_id in message_id:
            try:
                channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
                message = await cast(discord.abc.Messageable, channel).fetch_message(int(msg_id))
                if message:
                    await message.delete(reason=reason)
                    Logger.info(f"Deleted message {msg_id} in session {session_info.session_id}")
            except discord.NotFound:
                Logger.warning(f"Message {msg_id} not found in session {session_info.session_id}")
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

        if not duration:
            duration = 1800
        until_date = datetime.now() + timedelta(seconds=duration)
        if session_info.target_from == target_channel_prefix:
            for x in user_id:
                try:
                    channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
                    member = await cast(discord.abc.GuildChannel, channel).guild.fetch_member(int(x.split("|")[-1]))
                    await member.timeout(until=until_date, reason=reason)
                    Logger.info(f"Restricted member {x} ({duration}s) in channel {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to restrict member {x} in channel {session_info.target_id}: ")

    @classmethod
    async def unrestrict_member(cls, session_info: SessionInfo, user_id: str | list[str]) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from == target_channel_prefix:
            for x in user_id:
                try:
                    channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
                    member = await cast(discord.abc.GuildChannel, channel).guild.fetch_member(int(x.split("|")[-1]))
                    await member.timeout(None)
                    Logger.info(f"Unrestricted member {x} in channel {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to unrestrict member {x} in channel {session_info.target_id}: ")

    @classmethod
    async def kick_member(cls, session_info: SessionInfo, user_id: str | list[str], reason: str | None = None) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from == target_channel_prefix:
            for x in user_id:
                try:
                    channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
                    member = await cast(discord.abc.GuildChannel, channel).guild.fetch_member(int(x.split("|")[-1]))
                    await member.kick(reason=reason)
                    Logger.info(f"Kicked member {x} in channel {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to kick member {x} in channel {session_info.target_id}: ")

    @classmethod
    async def ban_member(cls, session_info: SessionInfo, user_id: str | list[str], reason: str | None = None) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from == target_channel_prefix:
            for x in user_id:
                try:
                    channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
                    member = await cast(discord.abc.GuildChannel, channel).guild.fetch_member(int(x.split("|")[-1]))
                    await member.ban(reason=reason)
                    Logger.info(f"Banned member {x} in channel {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to ban member {x} in channel {session_info.target_id}: ")

    @classmethod
    async def unban_member(cls, session_info: SessionInfo, user_id: str | list[str]) -> None:
        if isinstance(user_id, str):
            user_id = [user_id]
        if not isinstance(user_id, list):
            raise TypeError("User ID must be a list or str")

        if session_info.target_from == target_channel_prefix:
            for x in user_id:
                try:
                    channel = await discord_bot.fetch_channel(int(get_channel_id(session_info)))
                    user = await discord_bot.fetch_user(int(x.split("|")[-1]))
                    await cast(discord.abc.GuildChannel, channel).guild.unban(user)
                    Logger.info(f"Unbanned member {x} in channel {session_info.target_id}")
                except Exception:
                    Logger.exception(f"Failed to unban member {x} in channel {session_info.target_id}: ")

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

        guild = await get_discord_guild(session_info)
        if guild is None:
            return
        fetched_roles = None
        roles = []
        for group_id in group_ids:
            role_id = int(str(group_id).split("|")[-1])
            role = guild.get_role(role_id)
            if role is None:
                fetched_roles = fetched_roles or await guild.fetch_roles()
                role = next((item for item in fetched_roles if item.id == role_id), None)
            if role is None:
                raise ValueError(f"Discord role {group_id} not found in guild {guild.id}")
            roles.append(role)

        for uid in user_ids:
            member = await guild.fetch_member(int(str(uid).split("|")[-1]))
            await member.add_roles(*roles, reason=reason)
            Logger.info(f"Granted permission groups {group_ids} for member {uid} in guild {guild.id}")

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

        guild = await get_discord_guild(session_info)
        if guild is None:
            return
        fetched_roles = None
        roles = []
        for group_id in group_ids:
            role_id = int(str(group_id).split("|")[-1])
            role = guild.get_role(role_id)
            if role is None:
                fetched_roles = fetched_roles or await guild.fetch_roles()
                role = next((item for item in fetched_roles if item.id == role_id), None)
            if role is None:
                raise ValueError(f"Discord role {group_id} not found in guild {guild.id}")
            roles.append(role)

        for uid in user_ids:
            member = await guild.fetch_member(int(str(uid).split("|")[-1]))
            await member.remove_roles(*roles, reason=reason)
            Logger.info(f"Revoked permission groups {group_ids} for member {uid} in guild {guild.id}")

    @classmethod
    async def add_reaction(cls, session_info: SessionInfo, message_id: str | list[str] | None, emoji: str) -> None:
        ctx = cls.context.get(session_info.session_id)
        if isinstance(ctx, DiscordReactionContext):
            message_id = session_info.reply_id
        if message_id is None:
            Logger.warning(f"Discord reaction target is unavailable in session {session_info.session_id}.")
            return
        if isinstance(message_id, str):
            message_id = [message_id]
        if not isinstance(message_id, list):
            raise TypeError("Message ID must be a list or str")

        if not message_id:
            Logger.warning(f"Discord reaction target is unavailable in session {session_info.session_id}.")
            return

        if session_info.session_id not in cls.context:
            raise ValueError("Session not found in context")

        if c := await discord_bot.fetch_channel(int(get_channel_id(session_info))):
            m = (
                ctx.message
                if isinstance(ctx, DiscordReactionContext)
                else await cast(discord.abc.Messageable, c).fetch_message(int(message_id[-1]))
            )
            if m:
                try:
                    await m.add_reaction(emoji)
                    Logger.info(
                        f'Added reaction "{emoji}" to message {message_id} in session {session_info.session_id}'
                    )
                except Exception:
                    Logger.exception(
                        f'Failed to add reaction "{emoji}" to message {message_id} in session {
                            session_info.session_id
                        }: '
                    )

    @classmethod
    async def remove_reaction(cls, session_info: SessionInfo, message_id: str | list[str] | None, emoji: str) -> None:
        ctx = cls.context.get(session_info.session_id)
        reaction_user = discord_bot.user
        if reaction_user is None:
            Logger.warning(f"Discord bot user is unavailable in session {session_info.session_id}.")
            return
        if isinstance(ctx, DiscordReactionContext):
            message_id = session_info.reply_id
        if message_id is None:
            Logger.warning(f"Discord reaction target is unavailable in session {session_info.session_id}.")
            return
        if isinstance(message_id, str):
            message_id = [message_id]
        if not isinstance(message_id, list):
            raise TypeError("Message ID must be a list or str")

        if not message_id:
            Logger.warning(f"Discord reaction target is unavailable in session {session_info.session_id}.")
            return

        if session_info.session_id not in cls.context:
            raise ValueError("Session not found in context")

        if c := await discord_bot.fetch_channel(int(get_channel_id(session_info))):
            m = (
                ctx.message
                if isinstance(ctx, DiscordReactionContext)
                else await cast(discord.abc.Messageable, c).fetch_message(int(message_id[-1]))
            )
            if m:
                try:
                    await m.remove_reaction(emoji, cast(discord.abc.Snowflake, reaction_user))
                    Logger.info(
                        f'Removed reaction "{emoji}" to message {message_id} in session {session_info.session_id}'
                    )
                except Exception:
                    Logger.exception(
                        f'Failed to remove reaction "{emoji}" to message {message_id} in session {
                            session_info.session_id
                        }: '
                    )

    @classmethod
    async def start_typing(cls, session_info: SessionInfo) -> None:
        previous_task = cls.typing_tasks.pop(session_info.session_id, None)
        if previous_task:
            previous_task.cancel()
            await asyncio.gather(previous_task, return_exceptions=True)

        flag = asyncio.Event()
        session_id = session_info.session_id
        cls.typing_flags[session_id] = flag

        async def _typing():
            try:
                ctx = cls.context.get(session_info.session_id)
                if ctx:
                    async with cast(discord.abc.Messageable, ctx.channel).typing():
                        Logger.debug(f"Start typing in session: {session_info.session_id}")
                        await flag.wait()
            except asyncio.CancelledError:
                raise
            except Exception:
                Logger.exception(f"Failed to start typing in session {session_info.session_id}: ")
            finally:
                if cls.typing_flags.get(session_info.session_id) is flag:
                    cls.typing_flags.pop(session_info.session_id, None)
                current_task = asyncio.current_task()
                if cls.typing_tasks.get(session_info.session_id) is current_task:
                    cls.typing_tasks.pop(session_info.session_id, None)

        cls.typing_tasks[session_id] = asyncio.create_task(_typing(), name=f"discord-typing-{session_id}")

    @classmethod
    async def end_typing(cls, session_info: SessionInfo) -> None:
        flag = cls.typing_flags.pop(session_info.session_id, None)
        if flag:
            flag.set()
        task = cls.typing_tasks.pop(session_info.session_id, None)
        if task:
            await asyncio.gather(task, return_exceptions=True)
        Logger.debug(f"End typing in session: {session_info.session_id}")

    @classmethod
    async def shutdown(cls) -> None:
        """释放当前 Discord 上下文管理器持有的输入状态任务。"""
        for flag in tuple(cls.typing_flags.values()):
            flag.set()

        current = asyncio.current_task()
        tasks = {task for task in cls.typing_tasks.values() if task is not current and not task.done()}
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=cls.TYPING_SHUTDOWN_TIMEOUT)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

        cls.typing_flags.clear()
        cls.typing_tasks.clear()

    @classmethod
    async def error_signal(cls, session_info: SessionInfo) -> None:
        pass


class DiscordFetchedContextManager(DiscordContextManager):
    pass  # 由于 DiscordContextManager 已具备无 ctx 时主动获取的特性，因此不需要额外实现，此处继承为后续可能的扩展备用
