import re

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.builtins.parser.args import parse_argv, parse_template
from core.builtins.parser.command import _split_command
from core.component import module
from core.utils.func import is_int
from .database.models import WikiTargetInfo
from .service.expressions import query_expressions
from .service.output import _normalize_page_name
from .service.query import query_pages
from .utils.magic import extract_expressions
from .utils.wikilib import WikiLib


wiki = module(
    "wiki",
    alias={
        "wiki_start_site": "wiki set",
        "interwiki": "wiki iw",
        "wiki iw set": "wiki iw add",
        "wiki iw del": "wiki iw remove",
        "wiki iw delete": "wiki iw remove",
    },
    recommend_modules="wiki-inline",
    developers=["OasisAkari"],
    doc=True,
)


@wiki.command()
async def _(msg: Bot.MessageSession):
    await query_pages(msg)


@wiki.command("<pagename> [-l <lang>] {{I18N:wiki.help}}", options_desc={"-l": "{I18N:wiki.help.option.l}"})
async def _(msg: Bot.MessageSession, pagename: str, lang: str | None = None):
    await _query_page_input(msg, pagename, lang)


async def _query_page_input(msg: Bot.MessageSession, pagename: str, lang: str | None = None):
    if extract_expressions(pagename):
        await query_expressions(msg, pagename, lang=lang)
        return
    pagename = _normalize_page_name(pagename)
    await query_pages(msg, pagename, lang=lang)


@wiki.command(
    "magic <expression> [-p <page>] {{I18N:wiki.help.magic}}",
    options_desc={"-p": "{I18N:wiki.help.magic.option.p}"},
)
async def magic_words(msg: Bot.MessageSession, expression: str, page: str | None = None):
    tokens = _split_command(msg.trigger_msg.partition(" ")[2])
    if tokens and tokens[0] != "magic":
        parsed = parse_argv(tokens, parse_template(["<pagename> [-l <lang>]"])).args
        option = parsed.get("-l")
        await _query_page_input(msg, parsed["<pagename>"], option.get("<lang>") if isinstance(option, dict) else None)
        return
    await query_expressions(msg, expression, page=page, magic_only=True)


@wiki.command(
    "id <pageid> [-l <lang>] {{I18N:wiki.help.id}}",
    options_desc={"-l": "{I18N:wiki.help.option.l}"},
)
async def _(msg: Bot.MessageSession, pageid: str, lang: str | None = None):
    iw = None
    if match_iw := re.match(r"(.*?):(.*)", pageid):
        iw = match_iw.group(1)
        pageid = match_iw.group(2)
    if not is_int(pageid):
        await msg.finish(I18NContext("wiki.message.id.invalid"))
    await query_pages(msg, pageid=pageid, iw=iw, lang=lang)


@wiki.command("random {{I18N:wiki.help.random}}")
async def _(msg: Bot.MessageSession):
    await query_pages(msg, random_page=True)


@wiki.hook("autosearch")
async def auto_search(ctx: Bot.ModuleHookContext):
    if ctx.session_info is None:
        return []
    title = ctx.args["title"]
    iw = ""
    target = await WikiTargetInfo.get_by_target_id(ctx.session_info.target_id)
    iws = target.interwikis
    query_wiki = target.api_link
    if match_iw := re.match(r"(.*?):(.*)", title):
        if match_iw.group(1) in iws:
            query_wiki = iws[match_iw.group(1)]
            iw = match_iw.group(1) + ":"
            title = match_iw.group(2)
    if not query_wiki:
        return []
    wiki = WikiLib(query_wiki)
    if title != "":
        return [iw + x for x in (await wiki.search_page(title))]
    return [iw + (await wiki.get_json(action="query", list="random", rnnamespace="0"))["query"]["random"][0]["title"]]


@wiki.hook("auto_get_custom_iw_list")
async def auto_get_custom_iw_list(ctx: Bot.ModuleHookContext):
    if ctx.session_info is None:
        return []
    target = await WikiTargetInfo.get_by_target_id(ctx.session_info.target_id)
    if not target:
        return []
    return list(target.interwikis.keys())
