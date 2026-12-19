import re
from typing import Annotated

import httpx

from core.builtins.bot import Bot
from core.builtins.message.elements import PlainElement, RawElement
from core.builtins.message.internal import I18NContext
from core.component import module
from core.types import Param
from .bili_api import get_video_info

bili = module(
    "bilibili",
    alias="bili",
    developers=["DoroWolf"],
    desc="{I18N:bilibili.help.desc}",
    doc=True,
    support_languages=["zh_cn"],
    regex=True,
)


@bili.command("<bid> {{I18N:bilibili.help}}", available_for=["Discord|Channel"])
@bili.command(
    "<bid> [-i] {{I18N:bilibili.help}}",
    options_desc={"-i": "{I18N:bilibili.help.option.i}"},
    exclude_from=["Discord|Channel"],
)
async def _(msg: Bot.MessageSession, bid: str, info: Annotated[bool, Param("-i")] = False):
    if bid[:2].upper() == "BV":
        query = f"?bvid={bid}"
    elif bid[:2].upper() == "AV":
        query = f"?aid={bid[2:]}"
    else:
        return await msg.finish(I18NContext("bilibili.message.invalid"))
    output = await get_video_info(msg, query, info)
    await msg.finish(output)


@bili.regex(r"av(\d+)\b", flags=re.I, mode="A", desc="{I18N:bilibili.help.regex.av}", element_filter=(PlainElement,))
async def _(msg: Bot.MessageSession):
    raw_matched = msg.matched_msg
    if not isinstance(raw_matched, tuple):
        return
    for video in raw_matched[:5]:
        if video:
            query = f"?aid={video}"
            output = await get_video_info(msg, query)
            await msg.send_message(output)


@bili.regex(r"BV[a-zA-Z0-9]{10}", mode="A", desc="{I18N:bilibili.help.regex.bv}", element_filter=(PlainElement,))
async def _(msg: Bot.MessageSession):
    raw_matched = msg.matched_msg
    if not isinstance(raw_matched, tuple):
        return
    for video in raw_matched[:5]:
        if video:
            query = f"?bvid={video}"
            output = await get_video_info(msg, query)
            await msg.send_message(output)


@bili.regex(
    r"(?:http[s]?:.*?)?(?:bili(?:22|33|2233)\.cn|b23\.tv).*?([A-Za-z0-9]{7})(?:.*?|)",
    mode="A",
    desc="{I18N:bilibili.help.regex.url}",
    show_typing=False,
    element_filter=(PlainElement, RawElement),
    text_only=False,
)
async def _(msg: Bot.MessageSession):
    raw_matched = msg.matched_msg
    if not isinstance(raw_matched, tuple):
        return
    for video in raw_matched[:5]:
        if video != "":
            query = await parse_shorturl(f"https://b23.tv/{video}")
            if query:
                output = await get_video_info(msg, query)
                await msg.send_message(output)


async def parse_shorturl(shorturl):
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(shorturl, follow_redirects=False)
            target_url = resp.headers.get("Location")

        video = re.search(r"/video/([^/?]+)", target_url)
        if video:
            return f"?bvid={video.group(1)}"
        return None
    except Exception:
        return None
