from typing import cast

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import Button, ButtonFrame, ButtonRows, I18NContext, Image
from core.builtins.utils import confirm_command
from core.logger import Logger
from core.utils.func import is_int
from ..utils.media import file_preview
from ..utils.screenshot_image import generate_screenshot
from ..utils.wikilib import MAX_RESEARCH_SUGGESTIONS, WikiInfo
from . import callbacks, lifecycle


async def start_query_background(
    session: Bot.MessageSession,
    *,
    send_message,
    render_infobox_list: list,
    render_section_list: list,
    dl_list: list,
    headers: dict,
    wait_msg_list: MessageChain,
    wait_list: list,
    wait_possible_list: list,
    automatic_template_preview: bool,
    preview_invocations: list,
    preview_source: str | None,
    lang: str | None,
) -> None:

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
            result = await callbacks._render_template_preview_message(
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
                from . import query

                await query.query_pages(
                    session,
                    wait_list_,
                    use_prefix=False,
                    preset_message=preset_message,
                    lang=lang,
                )

    async def _bgtask():
        await lifecycle._gather_background(image_and_audio(), wait_confirm(), infobox(), section(), template_preview())

    await lifecycle._start_background_with_release(session, _bgtask, name="wiki-query-background")
