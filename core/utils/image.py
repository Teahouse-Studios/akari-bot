from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast, overload

from PIL import Image as PILImage
from jinja2 import FileSystemLoader, Environment

from core.builtins.message.chain import MessageChain, MessageNodes
from core.builtins.message.elements import PlainElement, ImageElement, EmbedElement
from core.config.core import CoreConfig
from core.constants.path import templates_path
from core.logger import Logger
from core.utils.cache import random_cache_path
from core.utils.web_render import web_render, ElementScreenshotOptions

if TYPE_CHECKING:
    from core.builtins.session.internal import MessageSession
    from core.builtins.session.info import SessionInfo, FetchedSessionInfo


env = Environment(loader=FileSystemLoader(templates_path), autoescape=True, enable_async=True)
use_font_mirror = CoreConfig.use_font_mirror


def get_fontsize(font, text):
    left, top, right, bottom = font.getbbox(text)
    return right - left, bottom - top


@overload
def cb64imglst(b64imglst: list[str], bot_img: Literal[False] = False) -> list[PILImage.Image]: ...


@overload
def cb64imglst(b64imglst: list[str], bot_img: Literal[True]) -> list[ImageElement]: ...


def cb64imglst(b64imglst: list[str], bot_img: bool = False) -> list[PILImage.Image] | list[ImageElement]:
    """转换base64编码的图片列表。

    :param b64imglst: base64编码的图片列表。
    :param bot_img: 是否将图片转换为机器人 ImageElement 对象。
    :return: PIL Image 或机器人 Image 对象列表。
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
    """使用WebRender将消息链转换为图片。

    :param message_chain: 消息链或消息链列表。
    :param session: 消息会话信息，用于转换消息链为可发送格式时使用。
    :return: 机器人 Image 对象。
    """

    if isinstance(message_chain, list):
        message_chain = MessageChain.assign(message_chain)

    # MessageSession 本身不持有 locale，需先取出其 session_info；
    # SessionInfo 没有该属性，原样返回
    resolved_session = cast("SessionInfo", getattr(session, "session_info", session)) if session is not None else None

    # 图片是纯文本载体，无从承载可点击的行内元素，故按不支持 markdown 转换：
    # 指令操作等元素会就地降级为纯文本，否则模板认不出它们，其内容会静默丢失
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
    title = "Message List"
    if resolved_session and resolved_session.locale:
        title = resolved_session.locale.t("message.list")

    html_content = await env.get_template("msgchain_to_image.html").render_async(
        title=title,
        message_list=renderable_list,
        isinstance=isinstance,
        PlainElement=PlainElement,
        ImageElement=ImageElement,
        EmbedElement=EmbedElement,
        use_font_mirror=use_font_mirror,
    )
    fname = f"{random_cache_path()}.html"
    with open(fname, "w", encoding="utf-8") as fi:
        fi.write(html_content)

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
    """使用WebRender渲染svg文件。

    :param file_path: svg文件路径。
    :return: 机器人 Image 对象。
    """

    with open(file_path, "r", encoding="utf-8") as file:
        svg_content = file.read()

    html_content = await env.get_template("svg_template.html").render_async(
        svg=svg_content, use_font_mirror=use_font_mirror
    )

    fname = f"{random_cache_path()}.html"
    with open(fname, "w", encoding="utf-8") as fi:
        fi.write(html_content)

    pic_list = await web_render.element_screenshot(
        ElementScreenshotOptions(content=html_content, element=[".botbox"], counttime=False, output_type="png")
    )
    if not pic_list:
        Logger.exception("[WebRender] Generation Failed.")
        return None

    return cb64imglst(pic_list, bot_img=True)
