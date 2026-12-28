from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import ButtonFrame, I18NContext, Image
from core.logger import Logger
from core.utils.button import build_button_rows
from core.utils.image_table import ImageTable, image_table_render
from ..utils.forum import build_forum_markdown_table, build_section_markdown_table
from ..utils.wikilib import PageInfo

MAX_SECTION_CHOICES = 50
SECTION_BUTTONS_PER_ROW = 10
MAX_FORUM_TOPICS = 50
FORUM_BUTTONS_PER_ROW = 10


def supports_markdown_table(session_info) -> bool:
    return bool(
        session_info.client_name == "QQBot"
        and session_info.support_markdown
        and session_info.support_markdown_extension
        and session_info.support_action_text
    )


def _chunk_buttons(choices: list[dict], max_buttons: int, buttons_per_row: int) -> list[dict]:
    button_data = []
    rb = {}
    for choice in choices[:max_buttons]:
        rb.update(choice)
        if len(rb.keys()) >= buttons_per_row:
            button_data.append(rb.copy())
            rb.clear()
    if rb:
        button_data.append(rb)
    return button_data


async def build_section_choices(
    session: Bot.MessageSession,
    page: PageInfo,
    *,
    title: str | None = None,
    max_buttons: int = MAX_SECTION_CHOICES,
) -> tuple[MessageChain, bool]:
    """构造章节选择消息，返回消息链与是否使用 Markdown 表格。"""
    sections = page.sections or []
    button_choices = (
        [{str(i + 1): str(i + 1)} for i in range(len(sections))] if session.session_info.support_button else []
    )
    Logger.debug(button_choices)
    button_data = _chunk_buttons(button_choices, max_buttons, SECTION_BUTTONS_PER_ROW)
    Logger.debug(button_data)
    message = MessageChain.create()
    allow_section_prompt = page.info.is_allowed or not session.session_info.use_url_manager
    message.append(
        I18NContext(
            "wiki.message.invalid_section.prompt"
            if page.invalid_section and allow_section_prompt
            else "wiki.message.talk_page.prompt"
        )
    )
    use_markdown = supports_markdown_table(session.session_info)
    if use_markdown:
        message.extend(
            build_section_markdown_table(sections, title or page.title or "", session.session_info.prefixes[0])
        )
    else:
        session_data = [[str(i + 1), sections[i]] for i in range(len(sections))]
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
            message.extend([Image(ii) for ii in table_images])
        if not session.session_info.support_button:
            message.append(I18NContext("wiki.message.invalid_section.select"))
            message.append(I18NContext("message.wait.reply.prompt"))
        elif len(button_choices) > max_buttons:
            message.append(I18NContext("wiki.message.invalid_section.select.button.limit"))
    if button_data and not use_markdown:
        message.append(ButtonFrame(build_button_rows(button_data)))
    return message, use_markdown


async def build_forum_choices(
    session: Bot.MessageSession,
    page: PageInfo,
    *,
    max_topics: int = MAX_FORUM_TOPICS,
    buttons_per_row: int = FORUM_BUTTONS_PER_ROW,
) -> tuple[MessageChain, bool]:
    """构造论坛主题选择消息，返回消息链与是否使用 Markdown 表格。"""
    forum_data = page.forum_data
    img_table_data = []
    img_table_headers = ["#"]
    button_data = []
    for key in forum_data:
        if key == "#":
            img_table_headers += forum_data[key]["data"]
        else:
            img_table_data.append([key] + forum_data[key]["data"])
    rb = {}
    bi = 1
    for key in forum_data:
        if key != "#":
            rb.update({key: key})
            if len(rb.keys()) >= buttons_per_row:
                button_data.append(rb.copy())
                rb.clear()
        if bi == max_topics:
            break
        bi += 1
    if rb:
        button_data.append(rb)
    Logger.debug(f"Button data: {button_data}")
    message = MessageChain.create()
    message.append(I18NContext("wiki.message.forum.prompt"))
    use_markdown = supports_markdown_table(session.session_info)
    if use_markdown:
        message.extend(build_forum_markdown_table(forum_data, session.session_info.prefixes[0]))
    else:
        table_images = await image_table_render(ImageTable(img_table_data, img_table_headers))
        if table_images:
            message.extend([Image(ii) for ii in table_images])
        if not session.session_info.support_button:
            message.append(I18NContext("wiki.message.invalid_section.select"))
            message.append(I18NContext("message.wait.reply.prompt"))
        else:
            message.append(I18NContext("wiki.message.invalid_section.select.button"))
            if len(forum_data) > max_topics:
                message.append(I18NContext("wiki.message.invalid_section.select.button.limit"))
    if button_data and not use_markdown:
        message.append(ButtonFrame(build_button_rows(button_data)))
    return message, use_markdown
