import re
import urllib.parse

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import Button, ButtonFrame, ButtonRows, I18NContext, Image, Url
from core.component import module
from core.utils.dirty_check import check
from core.logger import Logger
from .database.models import WikiTargetInfo
from .service import callbacks, lifecycle
from .service.choices import build_forum_choices, build_section_choices
from .utils.diff import DiffError, parse_diff_target
from .utils.mapping import generate_screenshot_v2_blocklist
from .utils.screenshot_image import generate_screenshot
from .utils.media import file_preview
from .utils.wikilib import WikiLib, PageInfo
from .service.expressions import query_expressions
from .service.lifecycle import _start_background_with_release
from .service.query import query_pages
from .service.render_mode import resolve_render_mode

wiki_inline = module(
    "wiki-inline",
    desc="{I18N:wiki.help.wiki-inline.desc}",
    doc=True,
    recommend_modules=["wiki"],
    alias=["wiki_inline", "wiki_regex"],
    developers=["OasisAkari"],
    regex=True,
)


@wiki_inline.regex(r"\[\[(.*?)\]\]", flags=re.I, mode="A", desc="{I18N:wiki.help.wiki-inline.page}")
async def _(msg: Bot.MessageSession):
    if not isinstance(msg.matched_msg, tuple):
        return
    query_list = []
    for x in msg.matched_msg:
        if x != "" and x not in query_list and x[0] != "#":
            query_list.append(x.split("|")[0])
    if query_list:
        await query_pages(msg, query_list[:5], inline_mode=True)


@wiki_inline.regex(
    r"\{\{",
    mode="A",
    desc="{I18N:wiki.help.wiki-inline.template}",
)
async def inline_templates(msg: Bot.MessageSession):
    await query_expressions(msg, msg.as_display(text_only=True), inline=True)


@wiki_inline.regex(
    r"≺(.*?)≻|⧼(.*?)⧽", flags=re.I, mode="A", show_typing=False, desc="{I18N:wiki.help.wiki-inline.mediawiki}"
)
async def _(msg: Bot.MessageSession):
    if not isinstance(msg.matched_msg, tuple):
        return
    query_list = []
    for x in msg.matched_msg:
        for y in x:
            if y != "" and y not in query_list and y[0] != "#":
                query_list.append(y)
    if query_list:
        await query_pages(msg, query_list[:5], mediawiki=True, inline_mode=True)


async def _read_url_page(wiki: WikiLib, url: str, msg: Bot.MessageSession, *, check_render: bool) -> PageInfo | None:
    parts = urllib.parse.urlsplit(url)
    params = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    if "oldid" in params and params["oldid"] != ["0"]:
        return await wiki.parse_page_info(url, session=msg, check_render=check_render)
    if params.get("oldid") == ["0"]:
        del params["oldid"]
    title = WikiLib._title_from_article_url(url, wiki.wiki_info.articlepath) or params.get("title", [None])[0]
    if title:
        args = {key: values[0] for key, values in params.items() if key not in {"title", "curid"} and len(values) == 1}
        if args:
            title += "?" + urllib.parse.urlencode(args)
        if parts.fragment:
            title += "#" + urllib.parse.unquote(parts.fragment)
        return await wiki.parse_page_info(title, session=msg, check_render=check_render)
    pageid = params.get("curid", [""])[0]
    if pageid.isdecimal():
        page = await wiki.parse_page_info(pageid=int(pageid), session=msg, check_render=check_render)
        if page.status and parts.fragment:
            return await wiki.parse_page_info(
                (page.title or "") + "#" + urllib.parse.unquote(parts.fragment),
                session=msg,
                check_render=check_render,
            )
        return page
    return None


async def _send_url_preview(msg: Bot.MessageSession, page: PageInfo, headers: dict) -> None:
    allowed = page.info.is_allowed or not msg.session_info.use_url_manager
    if not (page.status and page.link and page.renderable and allowed and msg.session_info.support_image):
        return
    item = {
        "link": page.link,
        "wiki_info": page.info,
        "title": page.title,
        "section": page.selected_section,
        "is_allowed": allowed and page.info.realurl not in generate_screenshot_v2_blocklist,
        "content_mode": page.has_template_doc
        or page.is_disambiguation
        or page.is_forum_topic
        or (page.title or "").split(":")[0] == "User",
        "diff_data": page.diff_data,
    }
    tracker = lifecycle._WikiMessageTracker(msg)
    buttons = ButtonFrame(
        [
            ButtonRows.assign(
                [
                    Button(
                        msg.t("wiki.message.render.action.button"),
                        "wiki_render_preview",
                        permission="all",
                        click_limit=1,
                    ),
                    Button(msg.t("wiki.message.render.action.delete"), "wiki_render_delete", click_limit=1),
                ]
            )
        ]
    )
    detection_key = (
        "wiki.message.wiki-inline.detected.section"
        if page.selected_section
        else "wiki.message.wiki-inline.detected.page"
    )
    detection_title = (
        urllib.parse.unquote(page.selected_section).replace("_", " ") if page.selected_section else page.title
    )
    await tracker.add(
        await msg.send_message(
            [I18NContext(detection_key, title=detection_title), buttons],
            callback=callbacks._build_render_preview_callback([item], headers, tracker),
            callback_once=False,
            quote=False,
        )
    )


@wiki_inline.regex(
    r"(https?://[-a-zA-Z0-9@:%._+~#=]{2,256}\.[a-z]{2,4}\b[-a-zA-Z0-9@:%_+.~#?&/=]*)",
    flags=re.I,
    mode="A",
    show_typing=False,
    logging=False,
    skip_long_message_confirm=True,
    desc="{I18N:wiki.help.wiki-inline.url}",
)
async def _parse_wiki_urls(msg: Bot.MessageSession):
    match_msg = msg.matched_msg
    if not isinstance(match_msg, tuple):
        return
    render_mode = resolve_render_mode(msg)

    async def _run_bgtask(query_list):
        Logger.trace(query_list)
        for q in query_list:
            for qq in q:
                wiki_ = WikiLib(qq, headers=headers, locale=msg.session_info.locale.locale)
                wiki_.wiki_info = q[qq]
                try:
                    diff_target = parse_diff_target(qq, q[qq])
                except DiffError:
                    diff_target = {}
                if diff_target is not None:
                    await query_pages(msg, qq, start_wiki_api=q[qq].api, use_prefix=False, inline_mode=True)
                    continue
                try:
                    get_page = await _read_url_page(wiki_, qq, msg, check_render=render_mode == "button")
                except Exception:
                    Logger.exception("Failed to query Wiki URL: ")
                    continue
                if get_page:
                    if not get_page.info.is_allowed and msg.session_info.use_url_manager:
                        checked = await check(get_page.title or "", session=msg)
                        if any(not result["status"] for result in checked):
                            continue
                    if get_page.status and get_page.file:
                        preview = await file_preview(get_page.file, msg.session_info)
                        if preview:
                            await msg.send_message(
                                [
                                    I18NContext(
                                        "wiki.message.wiki-inline.flies", file=MessageChain.assign(Url(get_page.file))
                                    )
                                ]
                                + list(preview),
                                quote=False,
                            )
                        continue
                    if render_mode != "auto":
                        if render_mode == "button" and Bot.Info.web_render_status:
                            await _send_url_preview(msg, get_page, headers)
                        continue
                    if msg.session_info.support_image:
                        if (
                            Bot.Info.web_render_status
                            and get_page.status
                            and get_page.title
                            and not get_page.invalid_section
                            and (wiki_.wiki_info.is_allowed or not msg.session_info.use_url_manager)
                        ):
                            content_mode = (
                                get_page.has_template_doc
                                or get_page.title.split(":")[0] in ["User"]
                                or get_page.is_disambiguation
                                or get_page.is_forum_topic
                            )
                            get_infobox = await generate_screenshot(
                                get_page.link or qq,
                                wiki_info=get_page.info,
                                title=get_page.title,
                                section=get_page.selected_section,
                                headers=headers,
                                allow_special_page=(
                                    get_page.info.realurl not in generate_screenshot_v2_blocklist
                                    and (get_page.info.is_allowed or not msg.session_info.use_url_manager)
                                ),
                                content_mode=content_mode,
                                locale=msg.session_info.locale.locale,
                            )
                            if get_infobox:
                                imgs = []
                                for img in get_infobox:
                                    imgs.append(Image(img))
                                await msg.send_message(imgs, quote=False)
                        if (
                            (
                                get_page.invalid_section
                                and (wiki_.wiki_info.is_allowed or not msg.session_info.use_url_manager)
                            )
                            or (get_page.is_talk_page and not get_page.selected_section)
                            and Bot.Info.web_render_status
                        ):
                            if get_page.sections:
                                section_message, markdown_table = await build_section_choices(
                                    msg, get_page, title=get_page.title
                                )
                                if markdown_table:
                                    await msg.send_message(section_message)
                                else:
                                    await msg.send_message(
                                        section_message, callback=callbacks._build_section_callback(get_page)
                                    )
                            else:
                                await msg.send_message(I18NContext("wiki.message.invalid_section"))
                        if get_page.is_forum:
                            # 内联预览沿用更小的每行按钮数与主题上限。
                            forum_message, markdown_table = await build_forum_choices(
                                msg,
                                get_page,
                                max_topics=25,
                                buttons_per_row=5,
                            )
                            if markdown_table:
                                await msg.send_message(forum_message)
                            else:
                                await msg.send_message(
                                    forum_message, callback=callbacks._build_forum_callback(get_page)
                                )

    _query_list = []
    target = await WikiTargetInfo.get_by_target_id(msg.session_info.target_id)
    headers = target.headers
    for x in match_msg:
        try:
            wiki_ = WikiLib(x)
            if check_from_database := await wiki_.check_wiki_info_from_database_cache():
                if check_from_database.available:
                    check_from_api = await wiki_.check_wiki_available()
                    if check_from_api.available:
                        _query_list.append({x: check_from_api.value})
        except Exception:
            Logger.exception("Error occurred while checking wiki info for query: ")

    if _query_list:
        await _start_background_with_release(
            msg,
            lambda: _run_bgtask(tuple(_query_list)),
            name="wiki-inline-background",
        )
