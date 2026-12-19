import discord

from bots.discord.client import ensure_client_initialized
from bots.discord.info import *
from bots.discord.slash_context import DiscordSlashContextManager
from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.session.info import SessionInfo
from core.logger import Logger

slash_ctx_id = Bot.register_context_manager(DiscordSlashContextManager)


async def ctx_to_session(ctx: discord.ApplicationContext | discord.AutocompleteContext, command: str) -> SessionInfo:
    await ensure_client_initialized()
    target_from = target_channel_prefix
    if isinstance(ctx, discord.ApplicationContext):
        channel = ctx.channel
        if channel is None:
            raise ValueError("Discord slash context has no channel.")
        if isinstance(channel, discord.DMChannel):
            target_from = target_dm_channel_prefix
        target_id = f"{target_from}|{channel.id}"
        author = ctx.author
        if author is None:
            raise ValueError("Discord slash context has no author.")
        sender_id = f"{sender_prefix}|{author.id}"
        sender_name = author.name
    else:
        channel = ctx.interaction.channel
        if isinstance(channel, discord.PartialMessage):
            target_id = f"{target_dm_channel_prefix}|{channel.id}"
        else:
            target_id = f"{target_from}|{ctx.interaction.channel_id}"
        user = ctx.interaction.user
        if user is None:
            raise ValueError("Discord interaction has no user.")
        sender_id = f"{sender_prefix}|{user.id}"
        sender_name = user.name
    msg_chain = MessageChain.assign(f"/{str(ctx.command).split(' ')[0]} {command}")
    command_obj = ctx.command
    if command_obj is None:
        raise ValueError("Discord slash command is unavailable.")

    session = await SessionInfo.assign(
        target_id=target_id,
        sender_id=sender_id,
        sender_name=sender_name,
        target_from=target_from,
        is_private=target_from == target_dm_channel_prefix,
        sender_from=sender_prefix,
        client_name=client_name,
        message_id=str(command_obj.id),
        messages=msg_chain,
        ctx_slot=slash_ctx_id,
        prefixes=["~", "/"],
    )

    return session


async def slash_parser(ctx: discord.ApplicationContext, command: str):
    session = await ctx_to_session(ctx, command)
    Logger.info("Parsing...")
    await Bot.process_message(session, ctx)
