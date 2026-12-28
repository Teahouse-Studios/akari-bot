from datetime import timedelta
from typing import Annotated

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.component import module
from core.logger import Logger
from core.queue.contracts import ServerAPI
from core.scheduler import DateTrigger, IntervalTrigger
from core.types import Choice
from core.utils.timezone import core_now
from .database.models import WikiBotAccountList
from .service.availability import ensure_wiki_available, resolve_cached_wiki_api
from .utils.bot import BotAccount, LoginFailed

wb = module("wiki-bot", required_superuser=True, doc=True, alias=["wiki_bot", "wbot"])


@wb.command("login <apilink> <account> <password>")
async def _(msg: Bot.MessageSession, apilink: str, account: str, password: str):
    info = await ensure_wiki_available(msg, apilink, error_action="query", combined_info=True)
    try:
        login = await BotAccount._login(info.api, account, password)
        if await WikiBotAccountList.add(info.api, account, password):
            BotAccount.cookies[info.api] = login
            await msg.finish(I18NContext("wiki.message.wiki-bot.login.success"))
        else:
            await msg.finish(I18NContext("wiki.message.wiki-bot.login.already"))
    except LoginFailed as e:
        Logger.error(f"Login failed: {e}")
        await msg.finish(I18NContext("wiki.message.wiki-bot.login.failed", detail=e))


@wb.command("logout <apilink>")
async def _(msg: Bot.MessageSession, apilink: str):
    apilink = await resolve_cached_wiki_api(apilink)
    if await WikiBotAccountList.remove(apilink):
        await msg.finish(I18NContext("message.success"))
    else:
        await msg.finish(I18NContext("message.failed"))


@wb.command("toggle (true|false)")
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    await msg.session_info.target_union_info.edit_target_data("use_bot_account", status)
    await msg.finish(
        I18NContext("wiki.message.wiki-bot.toggle.enable" if status else "wiki.message.wiki-bot.toggle.disable")
    )


@wb.hook("login_wiki_bots")
async def _(ctx: Bot.ModuleHookContext):
    Logger.debug("Received login_wiki_bots hook: " + str(ctx.args["cookies"]))


@wb.schedule(DateTrigger(core_now() + timedelta(seconds=30)))
@wb.schedule(IntervalTrigger(minutes=30))
async def _():
    try:
        Logger.info("Start login wiki bot account...")
        await BotAccount.login()
        await ServerAPI.trigger_hook.submit("wikilog.keepalive")
        Logger.success("Successfully login wiki bot account.")
    except Exception as e:
        # 登录失败不应中断后续周期任务，等下一轮重试即可
        Logger.error(f"Failed to login wiki bot account: {e}")
