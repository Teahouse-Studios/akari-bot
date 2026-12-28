from typing import cast

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import I18NContext, Plain
from core.utils.url_audit import evaluate_url_policy
from ..utils.wikilib import BlockedWikiError, WikiInfo, WikiLib, WikiStatus


async def finish_if_wiki_blocked(msg: Bot.MessageSession, api_link: str) -> None:
    """在发起内容查询前拒绝全局 URL 阻止列表中的 Wiki API。"""
    if not evaluate_url_policy(api_link).blocked:
        return
    await msg.finish(I18NContext("wiki.message.invalid.blocked"))


async def check_wiki_status(
    msg: Bot.MessageSession,
    wikiurl: str,
    *,
    headers: dict | None = None,
    ignore_url_policy: bool = False,
) -> WikiStatus:
    """查询 Wiki 可用性，位于阻止列表时终结会话。"""
    try:
        return await WikiLib(wikiurl, headers=headers).check_wiki_available(ignore_url_policy=ignore_url_policy)
    except BlockedWikiError as exc:
        await msg.finish(I18NContext("wiki.message.invalid.blocked", name=exc.url))


async def ensure_wiki_available(
    msg: Bot.MessageSession,
    wikiurl: str,
    *,
    error_action: str,
    headers: dict | None = None,
    ignore_url_policy: bool = False,
    combined_info: bool = False,
) -> WikiInfo:
    """校验 Wiki 可用性，不可用时终结会话；可用时返回站点信息。"""
    check = await check_wiki_status(msg, wikiurl, headers=headers, ignore_url_policy=ignore_url_policy)
    if not check.available:
        prompts = [I18NContext(f"wiki.message.error.{error_action}")]
        if check.message:
            if combined_info:
                prompts.append(Plain(str(I18NContext("wiki.message.error.info")) + check.message))
            else:
                prompts.extend((I18NContext("wiki.message.error.info"), Plain(check.message)))
        await msg.finish(prompts if combined_info else MessageChain.assign(prompts))
    return cast(WikiInfo, check.value)


async def resolve_cached_wiki_api(wikiurl: str) -> str:
    check = await WikiLib(wikiurl).check_wiki_info_from_database_cache()
    return cast(WikiInfo, check.value).api if check.available else wikiurl
