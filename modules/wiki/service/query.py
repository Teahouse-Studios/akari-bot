import asyncio
from typing import Any, cast

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import (
    Button,
    ButtonFrame,
    ButtonRows,
    Card,
    I18NContext,
    Plain,
    Url,
)
from core.builtins.session.internal import MessageSession, confirm_prompt_key
from core.builtins.session.tasks import SessionTaskManager
from core.constants.exceptions import AbuseWarning, SessionContextUnavailable, SessionFinished
from core.logger import Logger
from ..database.models import WikiTargetInfo
from ..utils.magic import extract_expressions
from ..utils.recommend import finish_with_start_wiki_not_set
from ..utils.template_preview import (
    MAX_TEMPLATE_LENGTH,
    TEMPLATE_PREVIEW_TTL,
    TemplatePreviewError,
    template_parameters,
)
from ..utils.wikilib import (
    BlockedWikiError,
    MAX_RESEARCH_SUGGESTIONS,
    WikiLib,
    PageInfo,
    InvalidWikiError,
    QueryInfo,
)
from . import availability, background, callbacks, lifecycle, output
from .choices import build_forum_choices, build_section_choices
from .query_task import MAX_QUERY_TITLES, build_title_query_task
from .render_mode import resolve_message_style, resolve_render_mode


async def query_pages(
    session: Bot.MessageSession | QueryInfo,
    title: str | list | tuple | None = None,
    pageid: str | None = None,
    iw: str | None = None,
    lang: str | None = None,
    preset_message: MessageChain | None = None,
    start_wiki_api: str | None = None,
    template: bool = False,
    mediawiki: bool = False,
    use_prefix: bool = True,
    inline_mode: bool = False,
    random_page: bool = False,
    template_invocations: dict[str, str] | None = None,
    template_preview_source: str | None = None,
):
    """在查询全过程中保持平台上下文，避免慢请求期间被消息清理流程释放。"""
    if not isinstance(session, MessageSession):
        return await _query_pages_impl(
            session,
            title=title,
            pageid=pageid,
            iw=iw,
            lang=lang,
            preset_message=preset_message,
            start_wiki_api=start_wiki_api,
            template=template,
            mediawiki=mediawiki,
            use_prefix=use_prefix,
            inline_mode=inline_mode,
            random_page=random_page,
            template_invocations=template_invocations,
            template_preview_source=template_preview_source,
        )

    try:
        await session.hold()
    except SessionContextUnavailable:
        Logger.debug("Wiki query skipped because the session context is unavailable.")
        return None
    try:
        return await _query_pages_impl(
            session,
            title=title,
            pageid=pageid,
            iw=iw,
            lang=lang,
            preset_message=preset_message,
            start_wiki_api=start_wiki_api,
            template=template,
            mediawiki=mediawiki,
            use_prefix=use_prefix,
            inline_mode=inline_mode,
            random_page=random_page,
            template_invocations=template_invocations,
            template_preview_source=template_preview_source,
        )
    finally:
        await lifecycle._release_background_session(session)


async def _query_pages_impl(
    session: Bot.MessageSession | QueryInfo,
    title: str | list | tuple | None = None,
    pageid: str | None = None,
    iw: str | None = None,
    lang: str | None = None,
    preset_message: MessageChain | None = None,
    start_wiki_api: str | None = None,
    template: bool = False,
    mediawiki: bool = False,
    use_prefix: bool = True,
    inline_mode: bool = False,
    random_page: bool = False,
    template_invocations: dict[str, str] | None = None,
    template_preview_source: str | None = None,
):
    if isinstance(session, MessageSession):
        target = await WikiTargetInfo.get_by_target_id(session.session_info.target_id)
        start_wiki = target.api_link
        if start_wiki_api:
            start_wiki = start_wiki_api
        interwiki_list = target.interwikis
        headers = target.headers
        prefix = target.prefix
        render_mode = resolve_render_mode(session)
        message_style = resolve_message_style(session)
    elif isinstance(session, QueryInfo):
        start_wiki = session.api
        interwiki_list = {}
        headers = session.headers
        prefix = session.prefix
        render_mode = "auto"
        message_style = "text"
    else:
        raise TypeError("Session must be Bot.MessageSession or QueryInfo.")

    message_tracker = lifecycle._WikiMessageTracker(session) if isinstance(session, Bot.MessageSession) else None

    async def send_message(message_chain, **kwargs):
        result = await cast(MessageSession, session).send_message(message_chain, **kwargs)
        if message_tracker:
            await message_tracker.add(result)
        return result

    if not start_wiki:
        if isinstance(session, MessageSession):
            await finish_with_start_wiki_not_set(session)
    if isinstance(session, MessageSession):
        await availability.finish_if_wiki_blocked(session, start_wiki)
    query_task: dict[str, dict[str, Any]]
    if random_page:
        random_wiki = WikiLib(start_wiki, headers, locale=cast(MessageSession, session).session_info.locale.locale)
        random_result = await random_wiki.get_json(action="query", list="random", rnnamespace="0")
        query_task = {
            start_wiki: {
                "query": [random_result["query"]["random"][0]["title"]],
                "iw_prefix": "",
            }
        }
    elif title:
        query_task = build_title_query_task(
            title,
            start_wiki=start_wiki,
            interwiki_list=interwiki_list,
            prefix=prefix,
            use_prefix=use_prefix,
            dedupe=True,
            max_titles=MAX_QUERY_TITLES,
            invocations=template_invocations,
        )
    elif pageid:
        if not iw:
            query_task = {start_wiki: {"queryid": [pageid], "iw_prefix": ""}}
        else:
            if iw in interwiki_list:
                query_task = {interwiki_list[iw]: {"queryid": [pageid], "iw_prefix": iw}}
            else:
                get_wiki_info = WikiLib(start_wiki)
                await get_wiki_info.fixup_wiki_info()
                if iw in get_wiki_info.wiki_info.interwiki:
                    query_task = {
                        get_wiki_info.wiki_info.interwiki[iw]: {
                            "queryid": [pageid],
                            "iw_prefix": iw,
                        }
                    }
                else:
                    raise ValueError(f'iw_prefix "{iw}" not found.')
    else:
        get_wiki_info = WikiLib(start_wiki)
        query = await get_wiki_info.get_json(action="query", meta="siteinfo", siprop="general")
        query_task = {start_wiki: {"query": [query["query"]["general"]["mainpage"]], "iw_prefix": ""}}
    Logger.debug(query_task)
    msg_list = MessageChain.create()
    wait_msg_list = MessageChain.create()
    wait_list = []
    wait_possible_list = []
    render_infobox_list = []
    render_section_list = []
    render_button_items = []
    preview_invocations = []
    preview_source = template_preview_source
    if not preview_source and template_invocations and len(template_invocations) == 1:
        preview_source = next(iter(template_invocations.values()))
    preview_page_count = len(template_invocations or {})
    preview_template_count = preview_page_count
    if preview_source:
        preview_template_count = sum(type(node).__name__ == "Template" for node in extract_expressions(preview_source))
    preview_has_parameters = False
    for source in (template_invocations or {}).values():
        try:
            preview_has_parameters = preview_has_parameters or bool(template_parameters(source, allow_empty=True))
        except TemplatePreviewError:
            continue
    preview_enabled = (
        bool(preview_source)
        and len(preview_source) <= MAX_TEMPLATE_LENGTH
        and (preview_template_count > 1 or preview_has_parameters)
    )
    dl_list = []
    if preset_message:
        msg_list.extend(preset_message)
    for q in query_task:
        if isinstance(session, MessageSession):
            await availability.finish_if_wiki_blocked(session, q)
        current_task = query_task[q]
        ready_for_query_pages = current_task["query"] if "query" in current_task else []
        ready_for_query_ids = current_task["queryid"] if "queryid" in current_task else []
        iw_prefix = (current_task["iw_prefix"] + ":") if current_task["iw_prefix"] != "" else ""
        try:
            tasks = []
            for rd in ready_for_query_pages:
                if template:
                    rd = f"Template:{rd}"
                if mediawiki:
                    rd = f"MediaWiki:{rd}"
                tasks.append(
                    asyncio.ensure_future(
                        WikiLib(
                            q, headers, locale=cast(MessageSession, session).session_info.locale.locale
                        ).parse_page_info(
                            title=rd,
                            inline=inline_mode,
                            lang=lang,
                            _explicit=1 if iw_prefix else 0,
                            session=session if isinstance(session, Bot.MessageSession) else None,
                            check_render=render_mode == "button",
                        )
                    )
                )
            for rdp in ready_for_query_ids:
                tasks.append(
                    asyncio.ensure_future(
                        WikiLib(
                            q, headers, locale=cast(MessageSession, session).session_info.locale.locale
                        ).parse_page_info(
                            pageid=int(rdp),
                            inline=inline_mode,
                            lang=lang,
                            _explicit=1 if iw_prefix else 0,
                            session=session if isinstance(session, Bot.MessageSession) else None,
                            check_render=render_mode == "button",
                        )
                    )
                )
            query = await asyncio.gather(*tasks, return_exceptions=True)
            reported_error = False
            for result_index, result in enumerate(query):
                if isinstance(result, BaseException):
                    if not isinstance(result, Exception) or isinstance(result, (BlockedWikiError, AbuseWarning)):
                        raise result
                    if not reported_error:
                        if isinstance(result, InvalidWikiError):
                            msg_list.extend([I18NContext("message.error"), Plain(str(result))])
                        else:
                            Logger.error(f"Wiki page query failed: {result}")
                            msg_list.append(I18NContext("wiki.message.error.query"))
                        reported_error = True
                    continue
                Logger.debug(result)
                r: PageInfo = result
                if (
                    template
                    and preview_enabled
                    and isinstance(session, Bot.MessageSession)
                    and (session.session_info.support_button or message_style == "card")
                    and session.session_info.support_image
                    and Bot.Info.web_render_status
                    and render_mode != "off"
                    and result_index < len(ready_for_query_pages)
                ):
                    source = current_task.get("invocations", {}).get(ready_for_query_pages[result_index])
                    invocation = callbacks._template_invocation(
                        r,
                        source,
                        headers,
                        lang,
                        allow_empty=preview_template_count > 1,
                    )
                    if invocation:
                        preview_invocations.append(invocation)
                display_title = None
                display_before_title = None
                if r.title:
                    display_title = iw_prefix + r.title
                if r.before_title:
                    display_before_title = iw_prefix + r.before_title
                new_possible_title_list = []
                if r.possible_research_title:
                    for possible in r.possible_research_title:
                        new_possible_title_list.append(iw_prefix + possible)
                r.possible_research_title = new_possible_title_list[:MAX_RESEARCH_SUGGESTIONS]
                if r.status:
                    plain_slice = MessageChain.create()
                    render_allowed = r.info.is_allowed or not (
                        isinstance(session, Bot.MessageSession) and session.session_info.use_url_manager
                    )
                    content_mode = (
                        r.has_template_doc
                        or (r.title or "").split(":")[0] in ["User"]
                        or r.is_disambiguation
                        or r.is_forum_topic
                    )
                    card_mode = message_style == "card" and render_allowed and bool(r.link)
                    card_description = None
                    if display_before_title and display_before_title != display_title:
                        if r.before_page_property == "template" and r.page_property == "page":
                            plain_slice.append(
                                I18NContext(
                                    "wiki.message.redirect.template_to_page",
                                    title=display_before_title,
                                    redirected_title=display_title,
                                )
                            )
                        else:
                            plain_slice.append(
                                I18NContext(
                                    "wiki.message.redirect",
                                    title=display_before_title,
                                    redirected_title=display_title,
                                )
                            )
                    if (
                        r.link
                        and r.selected_section
                        and render_allowed
                        and not r.invalid_section
                        and Bot.Info.web_render_status
                        and render_mode != "off"
                    ):
                        section_item = {
                            "link": r.link,
                            "url": r.info.realurl,
                            "wiki_info": r.info,
                            "title": r.title,
                            "section": r.selected_section,
                            "is_allowed": render_allowed,
                        }
                        if render_mode == "button":
                            if (
                                getattr(r, "renderable", False)
                                and isinstance(session, Bot.MessageSession)
                                and session.session_info.support_button
                                and session.session_info.support_image
                            ):
                                render_button_items.append(section_item)
                        else:
                            render_section_list.append(
                                {
                                    r.link: {
                                        "url": r.info.realurl,
                                        "wiki_info": r.info,
                                        "title": r.title,
                                        "section": r.selected_section,
                                        "is_allowed": render_allowed,
                                    }
                                }
                            )
                            plain_slice.append(I18NContext("wiki.message.section.rendering"))
                    else:
                        if isinstance(session, Bot.MessageSession) and r.is_disambiguation and r.disambiguation_blocks:
                            plain_slice.extend(output._build_disambiguation_output(session, r, iw_prefix))
                        elif r.desc and not r.is_talk_page:
                            if card_mode:
                                card_description = r.desc
                            else:
                                plain_slice.append(output._format_page_desc(r.desc, session))

                    if card_mode and card_description and card_description.strip():
                        page_image_url = None
                        if not r.revision_id and not r.diff_data:
                            image_wiki = WikiLib(r.info.api, headers)
                            image_wiki.wiki_info = r.info
                            page_image_url = await image_wiki.get_page_image(r.id)
                        plain_slice.append(
                            Card(
                                title=display_title or r.title,
                                description=card_description,
                                url=r.link,
                                pic_url=page_image_url,
                            )
                        )
                    elif r.link:
                        plain_slice.append(Url(r.link, trusted=True if r.info.is_allowed else None))

                    if r.file:
                        dl_list.append(r.file)
                        plain_slice.append(I18NContext("wiki.message.flies"))
                        plain_slice.append(Url(r.file, trusted=True if r.info.is_allowed else None))
                    else:
                        if r.link and not r.selected_section and render_mode != "off":
                            infobox_item = {
                                "link": r.link,
                                "url": r.info.realurl,
                                "wiki_info": r.info,
                                "title": r.title,
                                "is_allowed": render_allowed,
                                "content_mode": content_mode,
                                "diff_data": r.diff_data,
                            }
                            if render_mode == "button":
                                if (
                                    getattr(r, "renderable", False)
                                    and isinstance(session, Bot.MessageSession)
                                    and session.session_info.support_button
                                    and session.session_info.support_image
                                ):
                                    render_button_items.append(infobox_item)
                            else:
                                render_infobox_list.append(
                                    {
                                        r.link: {
                                            "url": r.info.realurl,
                                            "wiki_info": r.info,
                                            "title": r.title,
                                            "is_allowed": render_allowed,
                                            "content_mode": content_mode,
                                            "diff_data": r.diff_data,
                                        }
                                    }
                                )
                    if plain_slice:
                        msg_list.extend(plain_slice)
                    if Bot.Info.web_render_status and render_mode != "off":
                        if (
                            r.invalid_section
                            and (
                                r.info.is_allowed
                                or not (
                                    isinstance(session, Bot.MessageSession) and session.session_info.use_url_manager
                                )
                            )
                        ) or (r.is_talk_page and not r.selected_section):
                            if (
                                isinstance(session, Bot.MessageSession)
                                and session.session_info.support_image
                                and r.sections
                            ):
                                section_message, markdown_table = await build_section_choices(
                                    session, r, title=display_title or r.title
                                )
                                if markdown_table:
                                    await send_message(section_message)
                                else:
                                    await send_message(section_message, callback=callbacks._build_section_callback(r))

                            else:
                                if r.invalid_section and (
                                    r.info.is_allowed
                                    or not (
                                        isinstance(session, Bot.MessageSession) and session.session_info.use_url_manager
                                    )
                                ):
                                    msg_list.append(Plain(I18NContext("wiki.message.invalid_section")))
                        if r.is_forum:
                            if isinstance(session, Bot.MessageSession) and session.session_info.support_image:
                                forum_message, markdown_table = await build_forum_choices(session, r)
                                if markdown_table:
                                    await send_message(forum_message)
                                else:
                                    await send_message(forum_message, callback=callbacks._build_forum_callback(r))

                else:
                    plain_slice = MessageChain.create()
                    wait_plain_slice = MessageChain.create()
                    if display_title and display_before_title:
                        if isinstance(session, Bot.MessageSession) and session.session_info.support_wait:
                            if not session.session_info.target_union_info.target_data.get("wiki_redlink", False):
                                if len(r.possible_research_title) > 1:
                                    wait_plain_slice.extend(
                                        output._build_not_found_choice_prompt(
                                            display_before_title,
                                            r.possible_research_title,
                                            display_title,
                                            session.session_info.support_button,
                                        )
                                    )
                                    wait_possible_list.append(
                                        {display_before_title: {display_title: r.possible_research_title}}
                                    )
                                else:
                                    wait_plain_slice.append(
                                        I18NContext(
                                            "wiki.message.not_found.autofix.confirm",
                                            title=display_before_title,
                                            redirected_title=display_title,
                                        )
                                    )
                                    if isinstance(session, Bot.MessageSession):
                                        _t = confirm_prompt_key(session.session_info)
                                    else:
                                        _t = "message.wait.confirm.prompt"
                                    wait_plain_slice.append(I18NContext(_t))
                            else:
                                if r.edit_link:
                                    plain_slice.append(I18NContext("wiki.message.redlink.not_found"))
                                    plain_slice.append(Url(r.edit_link))
                                else:
                                    plain_slice.append(
                                        I18NContext(
                                            "wiki.message.redlink.not_found.uneditable",
                                            title=display_before_title,
                                        )
                                    )
                        else:
                            wait_plain_slice.append(
                                I18NContext(
                                    "wiki.message.not_found.autofix",
                                    title=display_before_title,
                                    redirected_title=display_title,
                                )
                            )
                        if len(r.possible_research_title) == 1:
                            wait_list.append({display_title: display_before_title})
                    elif r.before_title:
                        plain_slice.append(I18NContext("wiki.message.not_found", title=display_before_title))
                    elif r.id != -1:
                        plain_slice.append(I18NContext("wiki.message.id.not_found", id=str(r.id)))
                    if r.desc and not r.is_talk_page:
                        plain_slice.append(output._format_page_desc(r.desc, session))
                    if r.invalid_namespace and r.before_title:
                        plain_slice.append(
                            I18NContext(
                                "wiki.message.invalid_namespace",
                                namespace=r.invalid_namespace,
                            )
                        )
                    if plain_slice:
                        msg_list.extend(plain_slice)
                    if wait_plain_slice:
                        wait_msg_list.extend(wait_plain_slice)
        except BlockedWikiError as e:
            if isinstance(session, Bot.MessageSession):
                await availability.finish_if_wiki_blocked(session, e.url)
            else:
                raise
        except InvalidWikiError as e:
            # 异常自身不是消息元素，须先取其文本再并入消息链。
            error_message = MessageChain.assign([I18NContext("message.error"), Plain(str(e))])
            if isinstance(session, Bot.MessageSession):
                await send_message(error_message)
            else:
                msg_list.extend(error_message)
    if isinstance(session, Bot.MessageSession) and message_tracker is not None:
        render_callback = None
        preview_ready = (
            preview_enabled
            and len(preview_invocations) == preview_page_count
            and len({item.api for item in preview_invocations}) == 1
        )
        automatic_template_preview = preview_ready and message_style == "card"
        if preview_ready:
            render_infobox_list.clear()
            render_section_list.clear()
            render_button_items.clear()
        has_message_content = bool(msg_list) or bool(render_button_items)
        if preview_ready and has_message_content and not automatic_template_preview:
            preview_label = session.t("wiki.message.template_preview.button")
            msg_list.append(
                ButtonFrame(
                    [
                        ButtonRows.assign(
                            [
                                Button(
                                    preview_label,
                                    "wiki_template_preview",
                                    click_limit=1,
                                ),
                                Button(
                                    session.t("wiki.message.render.action.delete"), "wiki_render_delete", click_limit=1
                                ),
                            ]
                        )
                    ]
                )
            )
            render_callback = callbacks._build_template_preview_callback(
                preview_invocations[0],
                message_tracker,
                source=preview_source,
                invocations=preview_invocations,
                preload_session=session,
            )
        elif render_mode == "button" and session.session_info.support_button and has_message_content:
            render_buttons = []
            if render_button_items:
                render_buttons.append(
                    Button(
                        session.t("wiki.message.render.action.button"),
                        "wiki_render_preview",
                        permission="all",
                        click_limit=1,
                    )
                )
            render_buttons.append(
                Button(
                    session.t("wiki.message.render.action.delete"),
                    "wiki_render_delete",
                    click_limit=1,
                )
            )
            msg_list.append(ButtonFrame([ButtonRows.assign(render_buttons)]))
            pre_render_task = None
            if render_button_items:

                async def pre_render():
                    try:
                        return await callbacks._render_preview_items(session, render_button_items, headers)
                    except Exception:
                        Logger.exception("Wiki WebRender preview preload failed: ")
                        return None

                try:
                    pre_render_task = await lifecycle._start_background_with_release(
                        session, pre_render, name="wiki-render-preview-preload"
                    )
                except Exception:
                    Logger.exception("Failed to start Wiki WebRender preview preload: ")
            render_callback = callbacks._build_render_preview_callback(
                list(render_button_items), headers, message_tracker, pre_render_task=pre_render_task
            )
        if msg_list:
            quote = not session.session_info.support_markdown
            if all(
                [
                    not render_infobox_list,
                    not render_section_list,
                    not dl_list,
                    not wait_list,
                    not wait_possible_list,
                    not automatic_template_preview,
                ]
            ):
                try:
                    await session.finish(
                        msg_list,
                        callback=render_callback,
                        callback_once=False,
                        quote=quote,
                        callback_timeout=TEMPLATE_PREVIEW_TTL if preview_ready else SessionTaskManager.CALLBACK_TTL,
                    )
                except SessionFinished as error:
                    if message_tracker and error.args:
                        await message_tracker.add(error.args[0])
                    if preview_ready and render_callback:
                        await render_callback.preload()
                    raise
            else:
                await send_message(
                    msg_list,
                    callback=render_callback,
                    callback_once=False,
                    quote=quote,
                    callback_timeout=TEMPLATE_PREVIEW_TTL if preview_ready else SessionTaskManager.CALLBACK_TTL,
                )
                if preview_ready and render_callback:
                    await render_callback.preload()

        await background.start_query_background(
            session,
            send_message=send_message,
            render_infobox_list=render_infobox_list,
            render_section_list=render_section_list,
            dl_list=dl_list,
            headers=headers,
            wait_msg_list=wait_msg_list,
            wait_list=wait_list,
            wait_possible_list=wait_possible_list,
            automatic_template_preview=automatic_template_preview,
            preview_invocations=preview_invocations,
            preview_source=preview_source,
            lang=lang,
        )

    else:
        return {
            "msg_list": msg_list,
            "web_render_list": render_infobox_list,
            "dl_list": dl_list,
            "wait_list": wait_list,
            "wait_msg_list": wait_msg_list,
        }
