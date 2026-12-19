import asyncio
import re
import time
import urllib.parse
from typing import Any, cast

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import (
    Button,
    ButtonFrame,
    ButtonRows,
    Card,
    I18NContext,
    Markdown,
    Plain,
    Image,
    Url,
)
from core.builtins.session.internal import FinishedSession, MessageSession, confirm_prompt_key
from core.builtins.session.tasks import SessionTaskManager
from core.builtins.parser.args import parse_argv, parse_template
from core.builtins.parser.command import _split_command
from core.builtins.utils import confirm_command
from core.builtins.types import MessageElement
from core.component import module
from core.constants.exceptions import (
    AbuseWarning,
    SessionContextUnavailable,
    SessionFinished,
    WaitCancelException,
)
from core.logger import Logger
from core.utils.func import is_int
from core.utils.dirty_check import check
from core.utils.image import msgchain2image
from core.utils.image_table import image_table_render, ImageTable
from core.utils.url_audit import evaluate_url_policy
from core.utils.button import build_button_rows
from .database.models import WikiSiteInfo, WikiTargetInfo
from .utils.forum import build_forum_markdown_table, build_section_markdown_table
from .utils.disambiguation import (
    build_disambiguation_table,
    build_disambiguation_text,
    is_disambiguation_overlong,
)
from .utils.recommend import finish_with_start_wiki_not_set
from .utils.media import file_preview
from .utils.magic import (
    MAX_EXPRESSION_LENGTH,
    MAX_INLINE_MAGIC_RESULTS,
    MAX_RESULT_LENGTH,
    MAGIC_TIMEOUT,
    MagicWordError,
    expand_magic,
    extract_expressions,
    get_registry,
)
from .utils.screenshot_image import generate_screenshot
from .utils.template_preview import (
    MAX_TEMPLATE_LENGTH,
    TEMPLATE_PREVIEW_TTL,
    TemplateInvocation,
    TemplatePreviewError,
    generate_template_preview,
    template_parameters,
)
from .utils.wikilib import (
    BlockedWikiError,
    MAX_RESEARCH_SUGGESTIONS,
    WikiLib,
    PageInfo,
    WikiInfo,
    InvalidWikiError,
    QueryInfo,
)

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

WIKI_RENDER_MODE_KEY = "wiki_render_mode"
WIKI_MESSAGE_STYLE_KEY = "wiki_message_style"


class _WikiMessageTracker:
    def __init__(self, session: Bot.MessageSession):
        self.session_info = session.session_info
        self.message_ids: list[str | int] = []
        self.deleted = False

    async def add(self, result: FinishedSession | None) -> None:
        message_ids = getattr(result, "message_id", None) if result else None
        if not message_ids:
            return
        if isinstance(message_ids, (str, int)):
            message_ids = [message_ids]
        new_ids = [message_id for message_id in message_ids if message_id not in self.message_ids]
        if not new_ids:
            return
        if self.deleted:
            await FinishedSession(self.session_info, new_ids).delete()
            return
        self.message_ids.extend(new_ids)

    async def delete(self) -> None:
        self.deleted = True
        if self.message_ids:
            message_ids = self.message_ids
            self.message_ids = []
            await FinishedSession(self.session_info, cast(list[str], message_ids)).delete()


def _wiki_render_mode(session: Bot.MessageSession | QueryInfo) -> str:
    if not isinstance(session, MessageSession):
        return "auto"
    target_union = session.session_info.target_union_info
    configured = (target_union.target_data or {}).get(WIKI_RENDER_MODE_KEY) if target_union else None
    if _wiki_message_style(session) == "card" and configured != "off":
        return "auto"
    if configured not in {"button", "auto", "off"}:
        return "button" if session.session_info.support_button else "auto"
    if configured == "button" and not session.session_info.support_button:
        return "auto"
    return configured


def _wiki_message_style(session: Bot.MessageSession | QueryInfo) -> str:
    if (
        not isinstance(session, MessageSession)
        or session.session_info.client_name != "QQBot"
        or not session.session_info.support_card
    ):
        return "text"
    target_union = session.session_info.target_union_info
    configured = (target_union.target_data or {}).get(WIKI_MESSAGE_STYLE_KEY) if target_union else None
    if configured not in {"text", "card"}:
        return "text"
    return configured


def _template_invocation(page, source, headers, language=None, *, allow_empty=False):
    if not source or not page.status or page.id <= 0 or not page.title or page.selected_section:
        return None
    if not evaluate_url_policy(page.info.api).allowed:
        return None
    namespace, _, _ = page.title.partition(":")
    if page.info.namespaces.get(namespace, 10 if namespace.casefold() == "template" else None) != 10:
        return None
    try:
        template_parameters(source, allow_empty=allow_empty)
    except TemplatePreviewError:
        return None
    return TemplateInvocation(source, page.info.api, page.title, page.id, page.info, dict(headers), language)


async def _render_template_preview_message(invocation, session, *, source=None, invocations=None):
    try:
        kwargs = {}
        if source is not None:
            kwargs["source"] = source
        if invocations is not None:
            kwargs["invocations"] = invocations
        return Image(await generate_template_preview(invocation, session, **kwargs))
    except TemplatePreviewError as error:
        return I18NContext(error.key)
    except Exception:
        Logger.exception("Failed to render Wiki template preview: ")
        return I18NContext("wiki.message.template_preview.unavailable")


def _build_template_preview_callback(invocation, tracker, *, source=None, invocations=None, preload_session=None):
    created = time.monotonic()
    attempted = False
    task = None
    start_lock = asyncio.Lock()

    async def prepare(session):
        return await _render_template_preview_message(invocation, session, source=source, invocations=invocations)

    async def preload(session=None):
        nonlocal task
        async with start_lock:
            if task is None and not tracker.deleted:
                session = session or preload_session
                if session is None:
                    return None
                task = await _start_background_with_release(
                    session, lambda: prepare(session), name="wiki-template-preview-preload"
                )
                if tracker.deleted and task and not task.done():
                    task.cancel()
        return task

    async def callback(session):
        nonlocal attempted, task
        owner = tracker.session_info
        incoming = session.session_info
        if (incoming.client_name, incoming.target_id, incoming.sender_id) != (
            owner.client_name,
            owner.target_id,
            owner.sender_id,
        ):
            return
        action = session.as_display(text_only=True).strip()
        if action == "wiki_render_delete":
            await tracker.delete()
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return
        if action != "wiki_template_preview" or attempted or tracker.deleted:
            return
        attempted = True

        if time.monotonic() - created > TEMPLATE_PREVIEW_TTL:
            if task and not task.done():
                task.cancel()
            result = I18NContext("wiki.message.template_preview.expired")
        elif (
            _wiki_render_mode(session) == "off"
            or not Bot.Info.web_render_status
            or not evaluate_url_policy(invocation.api).allowed
        ):
            result = I18NContext("wiki.message.template_preview.unavailable")
        else:
            pending = await preload(session)
            if pending is None:
                return
            result = await asyncio.shield(pending)
        if not tracker.deleted:
            await tracker.add(await session.send_message(result, quote=False))

    setattr(callback, "preload", preload)
    return callback


async def _render_preview_items(
    session: Bot.MessageSession,
    items: list[dict],
    headers: dict,
    *,
    report_failure: bool = False,
) -> MessageChain:
    result = MessageChain.create()
    for item in items:
        try:
            images = await generate_screenshot(
                item["link"],
                wiki_info=item["wiki_info"],
                title=item["title"],
                headers=headers,
                section=item.get("section"),
                allow_special_page=item["is_allowed"],
                content_mode=item.get("content_mode", False),
                diff_data=item.get("diff_data"),
                locale=session.session_info.locale.locale,
            )
            if images:
                result.extend([Image(image) for image in images])
            elif report_failure:
                result.append(I18NContext("wiki.message.error.render_section"))
        except Exception:
            Logger.exception("Failed to render Wiki preview: ")
            if report_failure:
                result.append(I18NContext("wiki.message.error.render_section"))
    return result


def _build_render_preview_callback(
    items: list[dict],
    headers: dict,
    tracker: _WikiMessageTracker,
    pre_render_task: asyncio.Task | None = None,
):

    async def _callback(session: Bot.MessageSession):
        action = session.as_display(text_only=True).strip()
        if action == "wiki_render_delete":
            try:
                await tracker.delete()
                if pre_render_task and not pre_render_task.done():
                    pre_render_task.cancel()
                    await asyncio.gather(pre_render_task, return_exceptions=True)
            except Exception:
                Logger.exception("Failed to delete Wiki result messages: ")
            return
        if action != "wiki_render_preview":
            return
        try:
            rendered = None
            if pre_render_task is not None:
                try:
                    rendered = await asyncio.shield(pre_render_task)
                except asyncio.CancelledError:
                    if not pre_render_task.cancelled():
                        raise
                except Exception:
                    Logger.exception("Wiki WebRender preview preload failed: ")
            if not rendered:
                rendered = await _render_preview_items(session, items, headers)
            if rendered:
                await tracker.add(await session.send_message(rendered, quote=False))
        except Exception:
            # A browser/WAF failure is expected to be possible even after the API pre-check.
            Logger.exception("Wiki WebRender preview failed: ")

    return _callback


async def _release_background_session(session: Bot.MessageSession) -> None:
    try:
        await session.release()
    except BaseException:
        Logger.exception("Failed to release Wiki background context: ")


async def _run_background_with_release(session: Bot.MessageSession, awaitable):
    try:
        return await awaitable
    finally:
        await _release_background_session(session)


async def _start_background_with_release(
    session: Bot.MessageSession, awaitable_factory, *, name: str
) -> asyncio.Task | None:
    try:
        await session.hold()
    except SessionContextUnavailable:
        Logger.debug("Wiki background skipped because the session context is unavailable.")
        return None
    awaitable = None
    runner = None
    try:
        awaitable = awaitable_factory()
        runner = _run_background_with_release(session, awaitable)
        task = wiki.spawn(
            runner,
            name=name,
            suppress_errors=(SessionContextUnavailable, SessionFinished, WaitCancelException),
        )
    except BaseException:
        # create_task() may fail before taking ownership of either coroutine. Close both explicitly
        # to avoid coroutine-leak warnings, then undo the already successful hold.
        if runner is not None:
            runner.close()
        if awaitable is not None and hasattr(awaitable, "close"):
            awaitable.close()
        await _release_background_session(session)
        raise

    try:
        # Let the runner enter its try/finally before handing it to detached lifecycle code.
        # Cancelling a never-started coroutine skips its finally block and would leak both the
        # inner awaitable and the held platform context.
        await asyncio.sleep(0)
    except BaseException:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise
    return task


async def _gather_background(*awaitables):
    results = await asyncio.gather(*awaitables, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


def _build_section_callback(page: PageInfo):
    title = page.title or ""
    if page.revision_id:
        title += f"?oldid={page.revision_id}"
    sections = tuple(page.sections or ())
    api = page.info.api

    async def _callback(msg: Bot.MessageSession):
        display = msg.as_display(text_only=True)
        if not is_int(display):
            return
        index = int(display) - 1
        if 0 <= index < len(sections):
            await query_pages(msg, title=f"{title}#{sections[index]}", start_wiki_api=api)

    return _callback


def _build_forum_callback(page: PageInfo):
    api = page.info.api
    topics = {
        str(key): value["text"]
        for key, value in page.forum_data.items()
        if key != "#" and isinstance(value, dict) and value.get("text")
    }

    async def _callback(msg: Bot.MessageSession):
        display = msg.as_display(text_only=True)
        Logger.debug(f"callback: {display}")
        if is_int(display) and display in topics:
            await query_pages(msg, title=topics[display], start_wiki_api=api)

    return _callback


def _build_disambiguation_output(msg: Bot.MessageSession, page: PageInfo, interwiki_prefix: str) -> MessageChain:
    blocks = page.disambiguation_blocks
    command_prefix = msg.session_info.prefixes[0]
    if is_disambiguation_overlong(blocks):
        if (
            msg.session_info.client_name == "QQBot"
            and msg.session_info.support_markdown_extension
            and msg.session_info.support_action_text
        ):
            return build_disambiguation_table(
                blocks,
                command_prefix,
                msg.session_info.locale.t("wiki.message.disambiguation.table.header"),
                interwiki_prefix,
            )
        return MessageChain.create()
    return build_disambiguation_text(blocks, command_prefix, interwiki_prefix)


def _build_not_found_choice_prompt(
    title: str,
    possible_titles: list[str],
    preferred_title: str,
    support_button: bool,
) -> MessageChain:
    possible_titles = possible_titles[:MAX_RESEARCH_SUGGESTIONS]
    prompt = MessageChain.assign(I18NContext("wiki.message.not_found.autofix.choice", title=title))
    preferred_number = str(possible_titles.index(preferred_title) + 1) if preferred_title in possible_titles else "1"
    if not support_button:
        for index, possible_title in enumerate(possible_titles, start=1):
            prompt.append(Plain(f"{index}. {possible_title}"))
        prompt.append(
            I18NContext(
                "wiki.message.not_found.autofix.choice.prompt",
                number=preferred_number,
            )
        )
        prompt.append(I18NContext("message.wait.next_message.prompt"))
    return prompt


def _normalize_page_name(pagename: str) -> str:
    if match := re.fullmatch(r"\[{1,2}\s*(.*?)\s*\]{1,2}", pagename):
        return match.group(1).split("|", 1)[0].strip()
    if match := re.fullmatch(r"\{{1,2}\s*(.*?)\s*\}{1,2}", pagename):
        title = match.group(1).split("|", 1)[0].strip()
        return f"Template:{title}"
    return pagename


async def finish_if_wiki_blocked(msg: Bot.MessageSession, api_link: str) -> None:
    """在发起内容查询前拒绝全局 URL 阻止列表中的 Wiki API。"""
    if not evaluate_url_policy(api_link).blocked:
        return

    wiki_name = api_link
    cached = await WikiSiteInfo.get_or_none(api_link=api_link)
    site_info = cached.site_info if cached else None
    if isinstance(site_info, dict):
        query = site_info.get("query")
        general = query.get("general") if isinstance(query, dict) else None
        if isinstance(general, dict) and general.get("sitename"):
            wiki_name = general["sitename"]
            if general.get("lang"):
                wiki_name += f" ({general['lang']})"

    await msg.finish(I18NContext("wiki.message.invalid.blocked"))


def _format_page_desc(desc: str, session: Bot.MessageSession | QueryInfo):
    if isinstance(session, MessageSession) and session.session_info.support_markdown:
        lines = desc.splitlines() or [""]
        # Markdown 元素后再拼接其它元素时，这个尾换行会与 MessageChain
        # 的分隔换行组成空行，避免 QQ 手机端把下一行吞进引用块。
        return Markdown("\n".join(f"> {line}" if line else ">" for line in lines) + "\n")
    return Plain(desc)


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
    await finish_if_wiki_blocked(msg, target.api_link)
    site = WikiLib(target.api_link, target.headers, locale=msg.session_info.locale.locale)
    registry = None
    try:
        async with asyncio.timeout(MAGIC_TIMEOUT):
            registry = await get_registry(site)
    except BlockedWikiError as error:
        await finish_if_wiki_blocked(msg, error.url)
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
            await finish_if_wiki_blocked(msg, error.url)
            raise
        except Exception:
            Logger.exception("Failed to expand Wiki magic word: ")
            if "wiki.message.magic.unavailable" not in errors:
                messages.append(I18NContext("wiki.message.magic.unavailable"))
                errors.add("wiki.message.magic.unavailable")
    if template_names:
        await query_pages(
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
        await _release_background_session(session)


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
        render_mode = _wiki_render_mode(session)
        message_style = _wiki_message_style(session)
    elif isinstance(session, QueryInfo):
        start_wiki = session.api
        interwiki_list = {}
        headers = session.headers
        prefix = session.prefix
        render_mode = "auto"
        message_style = "text"
    else:
        raise TypeError("Session must be Bot.MessageSession or QueryInfo.")

    message_tracker = _WikiMessageTracker(session) if isinstance(session, Bot.MessageSession) else None

    async def send_message(message_chain, **kwargs):
        result = await cast(MessageSession, session).send_message(message_chain, **kwargs)
        if message_tracker:
            await message_tracker.add(result)
        return result

    if not start_wiki:
        if isinstance(session, MessageSession):
            await finish_with_start_wiki_not_set(session)
    if isinstance(session, MessageSession):
        await finish_if_wiki_blocked(session, start_wiki)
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
        if isinstance(title, str):
            title = [title]
        title = list(dict.fromkeys(title))
        if len(title) > 15:
            raise AbuseWarning("{I18N:tos.message.reason.wiki_abuse}")
        query_task = {start_wiki: {"query": [], "iw_prefix": ""}}
        for t in title:
            invocation_source = (template_invocations or {}).get(t)
            if prefix and use_prefix:
                t = prefix + t
            if not t:
                continue
            if t[0] == ":":
                if len(t) > 1:
                    query_task[start_wiki]["query"].append(t[1:])
                    if invocation_source:
                        query_task[start_wiki].setdefault("invocations", {})[t[1:]] = invocation_source
            else:
                match_interwiki = re.match(r"^(.*?):(.*)", t)
                matched = False
                if match_interwiki:
                    g1 = match_interwiki.group(1)
                    g2 = match_interwiki.group(2)
                    if g1 in interwiki_list:
                        interwiki_url = interwiki_list[g1]
                        if interwiki_url not in query_task:
                            query_task[interwiki_url] = {"query": [], "iw_prefix": g1}
                        query_task[interwiki_url]["query"].append(g2)
                        if invocation_source:
                            query_task[interwiki_url].setdefault("invocations", {})[g2] = invocation_source
                        matched = True
                if not matched:
                    query_task[start_wiki]["query"].append(t)
                    if invocation_source:
                        query_task[start_wiki].setdefault("invocations", {})[t] = invocation_source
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
            await finish_if_wiki_blocked(session, q)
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
                    invocation = _template_invocation(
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
                            plain_slice.extend(_build_disambiguation_output(session, r, iw_prefix))
                        elif r.desc and not r.is_talk_page:
                            if card_mode:
                                card_description = r.desc
                            else:
                                plain_slice.append(_format_page_desc(r.desc, session))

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
                                i_msg_lst = MessageChain.create()
                                button_data_ = []
                                if session.session_info.support_button:
                                    for i in range(len(r.sections)):
                                        button_data_.append({str(i + 1): str(i + 1)})
                                Logger.debug(button_data_)
                                button_data = []
                                rb = {}
                                for b in button_data_[0:50]:
                                    rb.update(b)
                                    if len(rb.keys()) >= 10:
                                        button_data.append(rb.copy())
                                        rb.clear()
                                if rb:
                                    button_data.append(rb)

                                Logger.debug(button_data)
                                i_msg_lst.append(
                                    I18NContext(
                                        "wiki.message.invalid_section.prompt"
                                        if r.invalid_section
                                        and (
                                            r.info.is_allowed
                                            or not (
                                                isinstance(session, Bot.MessageSession)
                                                and session.session_info.use_url_manager
                                            )
                                        )
                                        else "wiki.message.talk_page.prompt"
                                    )
                                )
                                use_markdown_section = (
                                    session.session_info.client_name == "QQBot"
                                    and session.session_info.support_markdown
                                    and session.session_info.support_markdown_extension
                                    and session.session_info.support_action_text
                                )
                                if use_markdown_section:
                                    i_msg_lst.extend(
                                        build_section_markdown_table(
                                            r.sections,
                                            display_title or r.title or "",
                                            session.session_info.prefixes[0],
                                        )
                                    )
                                else:
                                    session_data = [[str(i + 1), r.sections[i]] for i in range(len(r.sections))]
                                    table_images = await image_table_render(
                                        ImageTable(
                                            session_data,
                                            [
                                                session.t("wiki.message.table.header.id"),
                                                session.t("wiki.message.table.header.section"),
                                            ],
                                        )
                                    )
                                    if table_images:
                                        i_msg_lst += [Image(ii) for ii in table_images]
                                    if not session.session_info.support_button:
                                        i_msg_lst.append(I18NContext("wiki.message.invalid_section.select"))
                                        i_msg_lst.append(I18NContext("message.wait.reply.prompt"))
                                    elif len(button_data_) > 50:
                                        i_msg_lst.append(
                                            I18NContext("wiki.message.invalid_section.select.button.limit")
                                        )

                                if button_data and not use_markdown_section:
                                    i_msg_lst.append(ButtonFrame(build_button_rows(button_data)))
                                if use_markdown_section:
                                    await send_message(i_msg_lst)
                                else:
                                    await send_message(i_msg_lst, callback=_build_section_callback(r))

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
                                forum_data = r.forum_data
                                use_markdown_forum = (
                                    session.session_info.client_name == "QQBot"
                                    and session.session_info.support_markdown
                                    and session.session_info.support_markdown_extension
                                    and session.session_info.support_action_text
                                )
                                img_table_data = []
                                img_table_headers = ["#"]
                                button_data = []

                                for x in forum_data:
                                    if x == "#":
                                        img_table_headers += forum_data[x]["data"]
                                    else:
                                        img_table_data.append([x] + forum_data[x]["data"])
                                rb = {}
                                bi = 1
                                for b in forum_data:
                                    if b != "#":
                                        rb.update({b: b})
                                        if len(rb.keys()) >= 10:
                                            button_data.append(rb.copy())
                                            rb.clear()
                                    if bi == 50:
                                        break
                                    bi += 1
                                if rb:
                                    button_data.append(rb)
                                Logger.debug(f"Button data: {button_data}")
                                forum_msg_lst: list[MessageElement] = []
                                forum_msg_lst.append(I18NContext("wiki.message.forum.prompt"))
                                if use_markdown_forum:
                                    forum_msg_lst.extend(
                                        build_forum_markdown_table(forum_data, session.session_info.prefixes[0])
                                    )
                                else:
                                    img_table = ImageTable(img_table_data, img_table_headers)
                                    table_images = await image_table_render(img_table)
                                    if table_images:
                                        forum_msg_lst += [Image(ii) for ii in table_images]
                                    if not session.session_info.support_button:
                                        forum_msg_lst.append(I18NContext("wiki.message.invalid_section.select"))
                                        forum_msg_lst.append(I18NContext("message.wait.reply.prompt"))
                                    else:
                                        forum_msg_lst.append(I18NContext("wiki.message.invalid_section.select.button"))
                                        if len(forum_data) > 50:
                                            forum_msg_lst.append(
                                                I18NContext("wiki.message.invalid_section.select.button.limit")
                                            )

                                if button_data and not use_markdown_forum:
                                    forum_msg_lst.append(ButtonFrame(build_button_rows(button_data)))
                                if use_markdown_forum:
                                    await send_message(forum_msg_lst)
                                else:
                                    await send_message(forum_msg_lst, callback=_build_forum_callback(r))

                else:
                    plain_slice = MessageChain.create()
                    wait_plain_slice = MessageChain.create()
                    if display_title and display_before_title:
                        if isinstance(session, Bot.MessageSession) and session.session_info.support_wait:
                            if not session.session_info.target_union_info.target_data.get("wiki_redlink", False):
                                if len(r.possible_research_title) > 1:
                                    wait_plain_slice.extend(
                                        _build_not_found_choice_prompt(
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
                        plain_slice.append(_format_page_desc(r.desc, session))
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
                await finish_if_wiki_blocked(session, e.url)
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
            render_callback = _build_template_preview_callback(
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
                        return await _render_preview_items(session, render_button_items, headers)
                    except Exception:
                        Logger.exception("Wiki WebRender preview preload failed: ")
                        return None

                try:
                    pre_render_task = await _start_background_with_release(
                        session, pre_render, name="wiki-render-preview-preload"
                    )
                except Exception:
                    Logger.exception("Failed to start Wiki WebRender preview preload: ")
            render_callback = _build_render_preview_callback(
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

        async def infobox():
            if render_infobox_list and session.session_info.support_image:
                infobox_msg_list = []
                for i in render_infobox_list:
                    for ii in i:
                        Logger.info(i[ii]["url"])
                        get_infobox = await generate_screenshot(
                            ii,
                            wiki_info=cast(WikiInfo, i[ii]["wiki_info"]),
                            title=cast(str | None, i[ii]["title"]),
                            headers=headers,
                            allow_special_page=i[ii]["is_allowed"],
                            content_mode=i[ii]["content_mode"],
                            diff_data=cast(dict | None, i[ii].get("diff_data")),
                            locale=session.session_info.locale.locale,
                        )
                        if get_infobox:
                            for img in get_infobox:
                                infobox_msg_list.append(Image(img))
                if infobox_msg_list:
                    await send_message(infobox_msg_list, quote=False)

        async def section():
            if render_section_list and session.session_info.support_image:
                section_msg_list = MessageChain.create()
                for i in render_section_list:
                    for ii in i:
                        if i[ii]["is_allowed"]:
                            get_section = await generate_screenshot(
                                ii,
                                wiki_info=cast(WikiInfo, i[ii]["wiki_info"]),
                                title=cast(str | None, i[ii]["title"]),
                                headers=headers,
                                section=cast(str | None, i[ii]["section"]),
                                locale=session.session_info.locale.locale,
                            )
                            if get_section:
                                for img in get_section:
                                    section_msg_list.append(Image(img))
                            else:
                                section_msg_list.append(I18NContext("wiki.message.error.render_section"))
                if section_msg_list:
                    await send_message(section_msg_list, quote=False)

        async def image_and_audio():
            if dl_list:
                for f in dl_list:
                    preview = await file_preview(f, session.session_info)
                    if preview:
                        await send_message(preview, quote=False)

        async def template_preview():
            if automatic_template_preview:
                result = await _render_template_preview_message(
                    preview_invocations[0], session, source=preview_source, invocations=preview_invocations
                )
                await send_message(result, quote=False)

        async def wait_confirm():
            if wait_msg_list and session.session_info.support_wait:
                Logger.debug(wait_possible_list)
                Logger.debug(wait_list)
                button_rows: list[ButtonRows] = []
                wi = 1
                if len(wait_list) == 1:
                    button_rows.append(
                        ButtonRows.assign(
                            [
                                Button(session.t("message.button.yes"), confirm_command[0]),
                                Button(session.t("message.button.no"), "no"),
                            ]
                        )
                    )
                elif len(wait_list) > 1:
                    button_rows.append(
                        ButtonRows.assign(
                            [
                                Button(display_title, str(index))
                                for index, redirect in enumerate(wait_list, start=wi)
                                for display_title in redirect
                            ]
                        )
                    )
                    wi += len(wait_list)
                if wait_possible_list:
                    # [{a: {b: [c,d,e]}}]
                    for w in wait_possible_list:
                        for ww in w:
                            for www in w[ww]:
                                titles = w[ww][www][:MAX_RESEARCH_SUGGESTIONS]
                                button_rows.extend(
                                    ButtonRows.assign([Button(title, str(index))])
                                    for index, title in enumerate(titles, start=wi)
                                )
                                wi += len(titles)
                    if button_rows:
                        button_rows[-1].buttons.append(Button(session.t("wiki.message.render.action.delete"), "close"))

                if button_rows and session.session_info.support_button:
                    wait_msg_list.append(ButtonFrame(button_rows))
                confirm = await session.wait_next_message(wait_msg_list, delete=True, append_instruction=False)
                auto_index = False
                index = 0
                if confirm.as_display(text_only=True) in confirm_command:
                    auto_index = True
                elif is_int(confirm.as_display(text_only=True)):
                    index = int(confirm.as_display(text_only=True)) - 1
                else:
                    return
                preset_message = MessageChain.create()
                wait_list_ = []
                for w in wait_list:
                    for wd in w:
                        preset_message.append(
                            I18NContext(
                                "wiki.message.redirect.autofix",
                                title=w[wd],
                                redirected_title=wd,
                            )
                        )
                        wait_list_.append(wd)
                if auto_index:
                    for wp in wait_possible_list:
                        for wpk in wp:
                            keys = list(wp[wpk].keys())
                            preset_message.append(
                                I18NContext(
                                    "wiki.message.redirect.autofix",
                                    title=wpk,
                                    redirected_title=keys[0],
                                )
                            )
                            wait_list_.append(keys[0])
                else:
                    for wp in wait_possible_list:
                        for wpk in wp:
                            keys = list(wp[wpk].keys())
                            if len(wp[wpk][keys[0]]) > index:
                                preset_message.append(
                                    I18NContext(
                                        "wiki.message.redirect.autofix",
                                        title=wpk,
                                        redirected_title=wp[wpk][keys[0]][index],
                                    )
                                )
                                wait_list_.append(wp[wpk][keys[0]][index])

                if wait_list_:
                    await query_pages(
                        session,
                        wait_list_,
                        use_prefix=False,
                        preset_message=preset_message,
                        lang=lang,
                    )

        async def _bgtask():
            await _gather_background(image_and_audio(), wait_confirm(), infobox(), section(), template_preview())

        await _start_background_with_release(session, _bgtask, name="wiki-query-background")

    else:
        return {
            "msg_list": msg_list,
            "web_render_list": render_infobox_list,
            "dl_list": dl_list,
            "wait_list": wait_list,
            "wait_msg_list": wait_msg_list,
        }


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
