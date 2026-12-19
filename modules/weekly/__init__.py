import re
from html import unescape
from urllib import parse

import orjson

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import Plain, Image, Url, I18NContext
from core.component import module
from core.i18n import Locale
from core.utils.http import get_url
from core.utils.timezone import core_today


async def get_weekly(with_img=False, zh_tw=False):
    from bs4 import BeautifulSoup

    from modules.wiki.utils.wikilib import WikiLib

    locale = Locale("zh_cn" if not zh_tw else "zh_tw")
    result = orjson.loads(
        await get_url(
            "https://zh.minecraft.wiki/api.php?action=parse&page=Template:Mainpage_section_featured_article&prop=text|revid|images&format=json"
            + ("&variant=zh-tw" if zh_tw else ""),
            200,
        )
    )
    b_result = BeautifulSoup(result.get("parse", {}).get("text", {}).get("*", ""), "html.parser")
    html = b_result.find("div", class_="mp-section")
    if html is None:
        raise ValueError("Weekly page layout changed")
    div = html.find("div")
    if div is None:
        raise ValueError("Weekly page layout changed")
    el = div.find_all("div")
    content = el[1]
    text = re.sub(r"<p>", "\n", str(content))  # 分段
    text = re.sub(r"<(.*?)>", "", text, flags=re.DOTALL)  # 移除所有 HTML 标签
    text = re.sub(r"\n\n\n", "\n\n", text)  # 移除不必要的空行
    text = re.sub(r"\n*$", "", text)
    text = unescape(text)
    img = el[0].find("a")

    img_href = img.get("href") if img is not None else None
    img_filename = re.match(r"/w/(.*)", img_href) if isinstance(img_href, str) else None
    page = re.findall(r"(?<=<b><a href=\").*?(?=\")", str(content))
    if page and page[0] == parse.quote("/w/玻璃"):
        msg_list = MessageChain.assign([I18NContext("weekly.message.expired")])
    else:
        msg_list = MessageChain.assign([I18NContext("weekly.message.prompt", text=text)])
    imglink = None
    if img_filename:
        get_image = await (WikiLib("https://zh.minecraft.wiki/")).parse_page_info(img_filename.group(1))
        if get_image.status:
            imglink = get_image.file

    iso_year, iso_week, _ = core_today().isocalendar()

    msg_list.append(
        I18NContext(
            "weekly.message.link",
            img=MessageChain.assign(Url(imglink, trusted=True)) if imglink else locale.t("message.none"),
            article=MessageChain.assign(
                Url(f"https://zh.minecraft.wiki{page[0]}", trusted=True) if page else locale.t("message.none")
            ),
            link=MessageChain.assign(
                Url(
                    f"https://zh.minecraft.wiki/w/Minecraft_Wiki:{parse.quote('特色条目/Minecraft/' + str(iso_year))}#{parse.quote('第' + str(iso_week) + '周')}",
                    trusted=True,
                )
            ),
        )
    )
    if imglink and with_img:
        msg_list.append(Image(path=imglink))

    return msg_list


async def get_weekly_img(with_img=False, zh_tw=False):
    from modules.wiki.utils.screenshot_image import generate_screenshot_v2

    # locale = Locale("zh_cn" if not zh_tw else "zh_tw")
    img = await generate_screenshot_v2(
        "https://zh.minecraft.wiki/w/Template:Mainpage_section_featured_article" + ("?variant=zh-tw" if zh_tw else ""),
        content_mode=False,
        allow_special_page=True,
        element=["div.mp-section"],
    )
    msg_ = []
    if img:
        for i in img:
            msg_.append(Image(i))
    if with_img:
        """result = orjson.loads(await get_url(
            "https://zh.minecraft.wiki/api.php?action=parse&page=Minecraft_Wiki/weekly&prop=images&format=json" +
            ("&variant=zh-tw" if zh_tw else ""),
            200))
        img = result["parse"]["images"]
        if img:
            get_image = await (WikiLib("https://zh.minecraft.wiki/wiki/")).parse_page_info("File:" + img[0])
            if get_image.status:
                msg_.append(Plain(locale.t("weekly.message.image", img=get_image.file)))"""
    return msg_


async def get_teahouse_rss(*args, **kwargs):
    """兼容 weekly-rss 的公开入口，同时延迟加载 RSS 解析依赖。"""
    from .teahouse import get_rss

    try:
        content = await get_rss(*args, **kwargs)
        return content
    except Exception as e:
        return str(I18NContext("message.error")) + str(e)


wky = module("weekly", developers=["Dianliang233"], support_languages=["zh_cn", "zh_tw"], doc=True)


@wky.command("{{I18N:weekly.help}}")
async def _(msg: Bot.MessageSession):
    weekly = await get_weekly(
        msg.session_info.client_name in ["QQ", "TEST", "QQBot"], zh_tw=msg.session_info.locale.locale == "zh_tw"
    )
    await msg.finish(weekly)


@wky.command("image {{I18N:weekly.help.image}}")
async def _(msg: Bot.MessageSession):
    await msg.finish(
        await get_weekly_img(
            msg.session_info.client_name in ["QQ", "TEST", "QQBot"], zh_tw=msg.session_info.locale.locale == "zh_tw"
        )
    )


@wky.command("teahouse {{I18N:weekly.help.teahouse}}")
async def _(msg: Bot.MessageSession):
    weekly = await get_teahouse_rss()
    await msg.finish(weekly)


@wky.command("teahouse image {{I18N:weekly.help.teahouse}}")
async def _(msg: Bot.MessageSession):
    from core.utils.image import msgchain2image

    weekly = await get_teahouse_rss()
    img = await msgchain2image(MessageChain.assign(Plain(weekly)), msg)
    if img:
        await msg.finish(img)
