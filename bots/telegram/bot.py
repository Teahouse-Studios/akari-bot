from pathlib import Path

from aiogram import F, types
from aiogram.enums import MessageEntityType

from bots.telegram.client import dp, aiogram_bot, token
from bots.telegram.config import AiogramConfig
from bots.telegram.context import TelegramContextManager, TelegramFetchedContextManager
from bots.telegram.context_snapshot import TelegramContextSnapshot
from bots.telegram.action_text import handle_action_text_inline_query, is_own_inline_message
from bots.telegram.interactions import handle_button_callback
from bots.telegram.events import handle_left_chat_member, handle_new_chat_members
from bots.telegram.info import *
from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import Audio, Video, Image, Plain
from core.builtins.session.info import SessionInfo
from core.builtins.utils import command_prefix
from core.client.init import client_cleanup, client_init
from core.config.core import CoreConfig
from core.utils.button_runtime import BUTTON_TOKEN_PREFIX
from core.utils.cache import random_cache_path

TELEGRAM_UPDATE_CONCURRENCY_LIMIT = 32

Bot.register_bot(client_name=client_name)

ctx_id = Bot.register_context_manager(TelegramContextManager)
Bot.register_context_manager(TelegramFetchedContextManager, fetch_session=True)

ignored_sender = CoreConfig.ignored_sender
mention_required = CoreConfig.mention_required


async def to_message_chain(msg: types.Message):
    lst = []
    if msg.photo:
        file = await aiogram_bot.get_file(msg.photo[-1].file_id)
        lst.append(Image(f"https://api.telegram.org/file/bot{token}/{file.file_path}"))
    if msg.audio:
        file = await aiogram_bot.get_file(msg.audio.file_id)
        d = await _download_telegram_file(file.file_path)
        lst.append(Audio(d))
    if msg.video:
        file = await aiogram_bot.get_file(msg.video.file_id)
        d = await _download_telegram_file(file.file_path)
        lst.append(Video(d))
    if msg.document:
        mime_type = msg.document.mime_type or ""
        if mime_type.startswith("image/"):
            file = await aiogram_bot.get_file(msg.document.file_id)
            lst.append(Image(f"https://api.telegram.org/file/bot{token}/{file.file_path}"))
        elif mime_type.startswith("audio/"):
            file = await aiogram_bot.get_file(msg.document.file_id)
            d = await _download_telegram_file(file.file_path)
            lst.append(Audio(d))
        elif mime_type.startswith("video/"):
            file = await aiogram_bot.get_file(msg.document.file_id)
            d = await _download_telegram_file(file.file_path)
            lst.append(Video(d))
    if msg.caption:
        lst.append(Plain(msg.caption))
    if msg.text:
        lst.append(Plain(msg.text))
    return MessageChain.assign(lst)


async def _download_telegram_file(file_path: str | None) -> Path:
    if not file_path:
        raise ValueError("Telegram file path is unavailable")
    suffix = Path(file_path).suffix.lstrip(".")
    destination = random_cache_path(suffix)
    await aiogram_bot.download_file(file_path, destination=destination, chunk_size=65536)
    return destination


async def _get_bot_user(message: types.Message) -> types.BotFullInfo:
    bot = message.bot
    if bot is None:
        raise RuntimeError("Telegram bot is unavailable")
    return await bot.me()


@dp.message(F.new_chat_members)
async def member_joined_handler(message: types.Message):
    bot_user = await _get_bot_user(message)
    await handle_new_chat_members(message, bot_user.id, ignored_sender)


@dp.message(F.left_chat_member)
async def member_left_handler(message: types.Message):
    bot_user = await _get_bot_user(message)
    await handle_left_chat_member(message, bot_user.id, ignored_sender)


@dp.message()
async def msg_handler(message: types.Message):
    # Telegram 允许消息仅带 sender_chat（例如匿名管理员或代表频道发言），此时
    # from_user 为 None。核心权限与用户数据按用户 Union 解析，不能把场景 ID 冒充用户 ID。
    if message.from_user is None:
        return
    target_from = f"{target_prefix}|{message.chat.type.title()}"
    target_id = f"{target_from}|{message.chat.id}"
    sender_id = f"{sender_prefix}|{message.from_user.id}"
    if sender_id in ignored_sender:
        return

    reply_id = None
    if message.reply_to_message:
        reply_id = message.reply_to_message.message_id

    text = message.text or ""
    at_message = False
    entities = message.entities or []
    bot_user = await _get_bot_user(message)
    bot_id = bot_user.id
    if is_own_inline_message(message, bot_id):
        at_message = True
    if entities and entities[0].offset == 0:
        first = entities[0]
        if first.type == MessageEntityType.TEXT_MENTION:
            if first.user is None or first.user.id != bot_id:
                return

            at_message = True
            text = text[first.length :].strip()

        elif first.type == MessageEntityType.MENTION:
            bot_username = bot_user.username
            mention_text = text[: first.length]
            if mention_text != f"@{bot_username}":
                return

            at_message = True
            text = text[first.length :].strip()
        else:
            pass

        if at_message and not text:
            text = f"{command_prefix[0]}help"

    if mention_required and not at_message and message.chat.type != "private":
        return

    processed_message = message.model_copy(update={"text": text})
    msg_chain = await to_message_chain(processed_message)

    session = await SessionInfo.assign(
        target_id=target_id,
        sender_id=sender_id,
        sender_name=message.from_user.username,
        target_from=target_from,
        is_private=message.chat.type == "private",
        sender_from=sender_prefix,
        client_name=client_name,
        message_id=str(message.message_id),
        reply_id=str(reply_id) if reply_id is not None else None,
        messages=msg_chain,
        ctx_slot=ctx_id,
        bot_id=str(bot_id),
    )

    await Bot.process_message(session, TelegramContextSnapshot.from_context(message))


@dp.callback_query(F.data.startswith(BUTTON_TOKEN_PREFIX))
async def callback_handler(callback: types.CallbackQuery):
    await handle_button_callback(callback, ctx_id)


@dp.inline_query()
async def inline_query_handler(inline_query: types.InlineQuery):
    await handle_action_text_inline_query(inline_query)


async def on_startup():
    await client_init(target_prefix_list, sender_prefix_list)


async def on_shutdown():
    await client_cleanup()


if AiogramConfig.enable:
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    dp.run_polling(aiogram_bot, tasks_concurrency_limit=TELEGRAM_UPDATE_CONCURRENCY_LIMIT)
