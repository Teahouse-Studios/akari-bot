import re

from aiocqhttp.exceptions import NetworkError

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.component import module
from core.constants import Info
from core.logger import Logger
from .database.models import WikiTargetInfo
from .utils.ab import get_ab
from .utils.ab_qq import get_ab_qq
from .utils.newbie import get_newbie
from .utils.rc import get_rc
from .utils.rc_qq import get_rc_qq
from .utils.user import get_user_info


async def get_target_or_finish(msg: Bot.MessageSession) -> WikiTargetInfo:
    """读取场景的 Wiki 绑定，未设置默认 Wiki 时提示并终结会话。"""
    target = await WikiTargetInfo.get_by_target_id(msg.session_info.target_id)
    if not target.api_link:
        await msg.finish(I18NContext("wiki.message.not_set"))
    return target


rc_ = module("rc", developers=["OasisAkari"], recommend_modules="wiki", doc=True)
ab_ = module("ab", developers=["OasisAkari"], recommend_modules="wiki", doc=True)


@rc_.command(
    "[--legacy] {{I18N:wiki.help.rc}}",
    options_desc={"--legacy": "{I18N:help.option.legacy}"},
)
@ab_.command(
    "[--legacy] {{I18N:wiki.help.ab}}",
    options_desc={"--legacy": "{I18N:help.option.legacy}"},
)
async def _(msg: Bot.MessageSession):
    target = await get_target_or_finish(msg)
    start_wiki = target.api_link
    headers = target.headers
    legacy = True
    command = msg.trigger_msg.split()[0]
    if not msg.parsed_msg and msg.session_info.support_handle_message_nodes:
        if msg.session_info.tmp.get("onebot_impl") in ["napcat", "llonebot"]:
            try:
                await msg.send_message(I18NContext("wiki.message.ntqq.forward.sending"))

                if command == "rc":
                    nodelist = await get_rc_qq(msg, start_wiki, headers)
                    return await msg.send_message(nodelist)
                elif command == "ab":
                    nodelist = await get_ab_qq(msg, start_wiki, headers)
                    return await msg.send_message(nodelist)
            except NetworkError:
                legacy = False
                await msg.send_message(I18NContext("wiki.message.ntqq.forward.timeout"))
        elif not msg.parsed_msg and Info.web_render_status:
            try:
                if command == "rc":
                    nodelist = await get_rc_qq(msg, start_wiki, headers)
                    return await msg.send_message(nodelist)
                elif command == "ab":
                    nodelist = await get_ab_qq(msg, start_wiki, headers)
                    return await msg.send_message(nodelist)
            except Exception:
                Logger.exception()
                await msg.send_message(I18NContext("wiki.message.rollback"))
    if legacy:
        try:
            if command == "rc":
                res = await get_rc(msg, start_wiki, headers)
                return await msg.send_message(res)
            elif command == "ab":
                res = await get_ab(msg, start_wiki, headers)
                return await msg.send_message(res)
        except Exception:
            Logger.exception()
            await msg.finish(I18NContext("wiki.message.error.fetch_log"))


new = module("newbie", developers=["OasisAkari"], recommend_modules="wiki", doc=True)


@new.command("{{I18N:wiki.help.newbie}}")
async def _(msg: Bot.MessageSession):
    target = await get_target_or_finish(msg)
    start_wiki = target.api_link
    headers = target.headers
    try:
        res = await get_newbie(start_wiki, headers, session=msg)
        await msg.finish(res)
    except Exception:
        Logger.exception()
        await msg.finish(I18NContext("wiki.message.error.fetch_log"))


usr = module("user", developers=["OasisAkari"], recommend_modules="wiki", doc=True)


@usr.command("<username> {{I18N:wiki.help.user}}")
async def _(msg: Bot.MessageSession, username: str):
    target = await get_target_or_finish(msg)
    start_wiki = target.api_link
    headers = target.headers
    match_interwiki = re.match(r"(.*?):(.*)", username)
    if match_interwiki:
        interwikis = target.interwikis
        if match_interwiki.group(1) in interwikis:
            await msg.finish(
                await get_user_info(msg, match_interwiki.group(2), interwikis[match_interwiki.group(1)], headers)
            )
    await msg.finish(await get_user_info(msg, username, start_wiki, headers))
