import asyncio
import urllib.parse

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import I18NContext, Plain, Url
from core.constants.exceptions import SessionContextUnavailable, WaitCancelException
from core.logger import Logger
from core.utils.dirty_check import check
from core.utils.image import msgchain2image
from ..database.models import WikiTargetInfo
from ..utils.magic import (
    MAX_EXPRESSION_LENGTH,
    MAX_INLINE_MAGIC_RESULTS,
    MAX_RESULT_LENGTH,
    MAGIC_TIMEOUT,
    MagicWordError,
    expand_magic,
    extract_expressions,
    get_registry,
)
from ..utils.recommend import finish_with_start_wiki_not_set
from ..utils.template_preview import MAX_TEMPLATE_LENGTH
from ..utils.wikilib import BlockedWikiError, WikiLib
from . import availability, query


async def query_expressions(
    msg: Bot.MessageSession,
    text: str,
    *,
    page: str | None = None,
    magic_only: bool = False,
    inline: bool = False,
    lang: str | None = None,
):
    if not inline:
        text = text.strip()
    if magic_only and not text.startswith("{{"):
        text = "{{" + text + "}}"
    length_limit = MAX_EXPRESSION_LENGTH if magic_only else MAX_TEMPLATE_LENGTH
    if not inline and (len(text) > length_limit or (page and len(page) > MAX_EXPRESSION_LENGTH)):
        await msg.finish(I18NContext("wiki.message.magic.input_long"))
    expressions = extract_expressions(text[: MAX_TEMPLATE_LENGTH * 5])
    if not inline and (
        not expressions or (magic_only and (len(expressions) != 1 or expressions[0].span != (0, len(text))))
    ):
        await msg.finish(I18NContext("wiki.message.magic.invalid"))
    if not expressions:
        return
    target = await WikiTargetInfo.get_by_target_id(msg.session_info.target_id)
    if not target.api_link:
        await finish_with_start_wiki_not_set(msg)
    await availability.finish_if_wiki_blocked(msg, target.api_link)
    site = WikiLib(target.api_link, target.headers, locale=msg.session_info.locale.locale)
    registry = None
    try:
        async with asyncio.timeout(MAGIC_TIMEOUT):
            registry = await get_registry(site)
    except BlockedWikiError as error:
        await availability.finish_if_wiki_blocked(msg, error.url)
        raise
    except Exception:
        Logger.exception("Failed to discover Wiki magic words: ")
    magic_nodes = []
    template_names = []
    template_invocations = {}
    template_namespaces = {"template"} | {name.casefold() for name, ns in site.wiki_info.namespaces.items() if ns == 10}
    for node in expressions:
        is_magic = registry.lookup(node) is not None if registry else type(node).__name__ == "ParserFunction"
        if magic_only or is_magic or str(node)[2:-2].lstrip().startswith("#"):
            magic_nodes.append(node)
        else:
            name = node.name.strip()
            if ":" in name and name.split(":", 1)[0].casefold() in template_namespaces:
                name = name.split(":", 1)[1].strip()
            if name and "{" not in name:
                template_invocations.setdefault(name, str(node))
    template_names = list(template_invocations)[:5]
    if len(template_invocations) > 5:
        template_invocations = {}
    magic_nodes = list({str(node): node for node in magic_nodes}.values())[:MAX_INLINE_MAGIC_RESULTS]
    messages = MessageChain.create()
    errors = set()
    multiple = len(magic_nodes) > 1
    limit = MAX_RESULT_LENGTH if not multiple else (MAX_RESULT_LENGTH - 30 * len(magic_nodes)) // len(magic_nodes)
    for node in magic_nodes:
        call = registry.lookup(node) if registry else None
        try:
            if registry is None:
                raise MagicWordError("unavailable")
            value, is_url = await expand_magic(
                site, registry, str(node), page, limit=limit, max_lines=1 if multiple else 3
            )
            if not site.wiki_info.is_allowed and site.should_check_content(msg):
                checked = await check([str(node), value], session=msg)
                if any(not item["status"] for item in checked):
                    raise MagicWordError("filtered")
            if not value:
                raise MagicWordError("empty")
            if is_url:
                trusted = (
                    site.wiki_info.is_allowed
                    and urllib.parse.urlsplit(value).netloc == urllib.parse.urlsplit(site.wiki_info.realurl).netloc
                )
                result = Url(value, trusted=True if trusted else None)
            else:
                result = Plain(value, allow_parse=False)
            if multiple:
                if call is not None and not is_url:
                    result = Plain(f"{call.label[:24]} = {value}", allow_parse=False)
                messages.append(result)
            else:
                messages.append(result)
        except MagicWordError as error:
            if error.key.endswith(".output_long") and error.content and not error.is_url:
                if not site.wiki_info.is_allowed and site.should_check_content(msg):
                    try:
                        checked = await check([str(node), error.content], session=msg)
                    except Exception:
                        Logger.exception("Failed to check long Wiki magic result: ")
                        error = MagicWordError("unavailable")
                    else:
                        if any(not item["status"] for item in checked):
                            error = MagicWordError("filtered")
                if (
                    error.key.endswith(".output_long")
                    and error.content
                    and isinstance(msg, Bot.MessageSession)
                    and msg.session_info.support_wait
                    and msg.session_info.support_image
                    and Bot.Info.web_render_status
                ):
                    try:
                        confirmed = await msg.wait_confirm(
                            I18NContext("wiki.message.magic.output_long.confirm"),
                            no_confirm_action=False,
                        )
                    except (WaitCancelException, SessionContextUnavailable):
                        confirmed = False
                    if confirmed:
                        try:
                            images = await msgchain2image(
                                MessageChain.assign(Plain(error.content, allow_parse=False)),
                                session=msg,
                            )
                        except Exception:
                            Logger.exception("Failed to render long Wiki magic result: ")
                            images = False
                        if images:
                            messages.extend(MessageChain.assign(images))
                            continue
                        error = MagicWordError("output_long_unavailable")
            key = error.key
            if key not in errors:
                messages.append(I18NContext(key))
                errors.add(key)
        except BlockedWikiError as error:
            await availability.finish_if_wiki_blocked(msg, error.url)
            raise
        except Exception:
            Logger.exception("Failed to expand Wiki magic word: ")
            if "wiki.message.magic.unavailable" not in errors:
                messages.append(I18NContext("wiki.message.magic.unavailable"))
                errors.add("wiki.message.magic.unavailable")
    if template_names:
        await query.query_pages(
            msg,
            template_names,
            template=True,
            preset_message=messages,
            lang=lang,
            template_invocations=template_invocations,
            template_preview_source=text,
        )
    elif messages:
        await msg.finish(messages)
