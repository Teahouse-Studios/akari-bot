import asyncio
import time

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import I18NContext, Image
from core.logger import Logger
from core.utils.func import is_int
from core.utils.url_audit import evaluate_url_policy
from ..utils.screenshot_image import generate_screenshot
from ..utils.template_preview import (
    TEMPLATE_PREVIEW_TTL,
    TemplateInvocation,
    TemplatePreviewError,
    generate_template_preview,
    template_parameters,
)
from ..utils.wikilib import PageInfo
from . import lifecycle
from .lifecycle import _WikiMessageTracker
from .render_mode import resolve_render_mode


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
                task = await lifecycle._start_background_with_release(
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
            resolve_render_mode(session) == "off"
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
            from . import query

            await query.query_pages(msg, title=f"{title}#{sections[index]}", start_wiki_api=api)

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
            from . import query

            await query.query_pages(msg, title=topics[display], start_wiki_api=api)

    return _callback
