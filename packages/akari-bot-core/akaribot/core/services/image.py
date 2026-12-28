from __future__ import annotations

import asyncio
import base64
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast, overload

from PIL import Image as PILImage
from jinja2 import FileSystemLoader, Environment

from akaribot.core.builtins.message.chain import MessageChain, MessageNodes
from akaribot.core.builtins.message.elements import PlainElement, ImageElement, EmbedElement
from akaribot.core.config.base import CoreConfig
from akaribot.core.constants.path import templates_path
from akaribot.core.i18n import get_core_locale
from akaribot.core.logger import Logger
from akaribot.core.utils.cache import random_cache_path
from akaribot.core.utils.web_render import web_render, ElementScreenshotOptions

if TYPE_CHECKING:
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.builtins.session.info import SessionInfo, FetchedSessionInfo


env = Environment(loader=FileSystemLoader(templates_path), autoescape=True, enable_async=True)


def get_fontsize(font, text):
    """计算指定字体渲染文本后的宽高尺寸。"""
    left, top, right, bottom = font.getbbox(text)
    return right - left, bottom - top


@overload
def cb64imglst(b64imglst: list[str], bot_img: Literal[False] = False) -> list[PILImage.Image]: ...


@overload
def cb64imglst(b64imglst: list[str], bot_img: Literal[True]) -> list[ImageElement]: ...


def cb64imglst(b64imglst: list[str], bot_img: bool = False) -> list[PILImage.Image] | list[ImageElement]:
    """转换 base64 编码的图片列表。

    :param b64imglst: base64 编码的图片列表。
    :param bot_img: 是否将图片转换为机器人 ImageElement 对象。
    :return: PIL Image 或 ImageElement 对象列表。
    """
    img_lst: list[Any] = []
    for x in b64imglst:
        b = base64.b64decode(x)
        bio = BytesIO(b)
        bimg = PILImage.open(bio)
        if bot_img:
            bimg = ImageElement.assign(bimg)
        img_lst.append(bimg)
    return img_lst


save_source = True


async def msgnode2image(
    message_node: MessageNodes, session: MessageSession | SessionInfo | FetchedSessionInfo | None = None
):
    new_chain_list = []
    for m in message_node.values:
        for x in m.as_sendable(session):
            new_chain_list.append(x)
    message_chain = MessageChain.assign(new_chain_list)
    return await msgchain2image(message_chain, session)


async def msgchain2image(
    message_chain: list | MessageChain, session: MessageSession | SessionInfo | FetchedSessionInfo | None = None
) -> list[ImageElement] | None:
    """使用 WebRender 将消息链转换为图片。

    :param message_chain: 消息链或消息元素列表。
    :param session: 消息会话信息，用于转换消息链为可发送格式时使用。
    :return: ImageElement 列表，渲染失败时返回 ``False``。
    """

    if isinstance(message_chain, list):
        message_chain = MessageChain.assign(message_chain)

    # 传入 MessageSession 时提取其 session_info 以获取 locale，传入 SessionInfo 时原样保留。
    resolved_session = cast("SessionInfo", getattr(session, "session_info", session)) if session is not None else None

    # 图片不支持可点击的行内交互元素，关闭 Markdown 渲染可将操作文本等元素转换为纯文本，避免模板无法识别而丢失内容。
    message_list = message_chain.as_sendable(session, enable_markdown=False)
    renderable_list = []
    for m in message_list:
        if isinstance(m, ImageElement):
            try:
                await m.get_base64(mime=True)
            except Exception:
                Logger.exception(f"Unable to get image {m.path}, skipping this element: ")
                continue
        elif isinstance(m, EmbedElement):
            if m.image is not None:
                try:
                    await m.image.get_base64(mime=True)
                except Exception:
                    Logger.exception(f"Unable to get embed image {m.image.path}, skipping the image: ")
                    m.image = None
        renderable_list.append(m)
    locale = resolved_session.locale if resolved_session and resolved_session.locale else get_core_locale()
    title = locale.t("message.list")
    embed_link_text = locale.t("message.embed.link")
    embed_inline_text = locale.t("message.embed.inline")

    html_content = await env.get_template("msgchain_to_image.html").render_async(
        title=title,
        embed_link_text=embed_link_text,
        embed_inline_text=embed_inline_text,
        message_list=renderable_list,
        isinstance=isinstance,
        PlainElement=PlainElement,
        ImageElement=ImageElement,
        EmbedElement=EmbedElement,
        use_font_mirror=CoreConfig.use_font_mirror,
    )
    fname = f"{random_cache_path()}.html"
    await asyncio.to_thread(Path(fname).write_text, html_content, encoding="utf-8")

    Logger.info("[WebRender] Converting message chain...")
    pic_list = await web_render.element_screenshot(
        ElementScreenshotOptions(
            content=html_content,
            element=[".botbox"],
            dark_mode=getattr(session, "dark_mode", False),
        )
    )
    if not pic_list:
        Logger.exception("[WebRender] Generation Failed.")
        return None

    return cb64imglst(pic_list, bot_img=True)


async def svg_render(file_path: str | Path) -> list[ImageElement] | None:
    """使用 WebRender 渲染 SVG 文件。

    :param file_path: SVG 文件路径。
    :return: 机器人 Image 对象列表，渲染失败时返回 ``None``。
    """

    svg_content = await asyncio.to_thread(Path(file_path).read_text, encoding="utf-8")

    html_content = await env.get_template("svg_template.html").render_async(
        svg=svg_content, use_font_mirror=CoreConfig.use_font_mirror
    )

    fname = f"{random_cache_path()}.html"
    await asyncio.to_thread(Path(fname).write_text, html_content, encoding="utf-8")

    pic_list = await web_render.element_screenshot(
        ElementScreenshotOptions(content=html_content, element=[".botbox"], counttime=False, output_type="png")
    )
    if not pic_list:
        Logger.exception("[WebRender] Generation Failed.")
        return None

    return cb64imglst(pic_list, bot_img=True)
