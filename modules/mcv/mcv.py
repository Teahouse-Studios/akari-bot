import asyncio
from datetime import datetime
import re

import orjson
from bs4 import BeautifulSoup
from google_play_scraper import app as google_play_scraper

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.utils.http import get_url

from .gdk import get_gdk_version

BETA_PREVIEW_SECTION_URL = "https://feedback.minecraft.net/hc/en-us/sections/360001185332-Beta-and-Preview-Information-and-Changelogs"
RELEASE_CHANGELOG_SECTION_URL = "https://feedback.minecraft.net/hc/en-us/sections/360001186971-Release-Changelogs"


def _get_play_store_version(package: str) -> str | None:
    try:
        return google_play_scraper(package, lang="en", country="us")["version"]
    except Exception:
        return None


async def _get_official_section_version(section_url: str, title_pattern: str) -> str | None:
    section_id = re.search(r"/sections/(\d+)", section_url)
    if not section_id:
        return None

    api_url = (
        "https://minecraftfeedback.zendesk.com/api/v2/help_center/en-us/"
        f"sections/{section_id.group(1)}/articles.json"
        "?per_page=100&sort_by=position&sort_order=asc"
    )
    try:
        data = orjson.loads(await get_url(api_url, attempt=2, logging_err_resp=False))
        for article in data.get("articles", []):
            title = article.get("title", "")
            match = re.search(title_pattern, title, re.IGNORECASE)
            if match:
                return match.group("version")
    except Exception:
        pass

    try:
        html = await get_url(
            section_url,
            attempt=2,
            logging_err_resp=False,
            headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0"},
        )
        soup = BeautifulSoup(html, "html.parser")
        for article in soup.find_all("a"):
            title = article.get_text(" ", strip=True)
            match = re.search(title_pattern, title, re.IGNORECASE)
            if match:
                return match.group("version")
    except Exception:
        pass
    return None


BEDROCK_RELEASE_TITLE_PATTERN = (
    r"^Minecraft(?::\s*Bedrock Edition)?(?:\s+-\s*|\s+)"
    r"(?P<version>\d+\.\d+(?:\.\d+)?)"
    r"(?:\s+(?:hotfix\s+)?changelog|\s+\(Bedrock\))$"
)


def _parse_official_bedrock_release_title(title: str) -> str | None:
    match = re.match(BEDROCK_RELEASE_TITLE_PATTERN, title, re.IGNORECASE)
    return match.group("version") if match else None


async def _get_official_bedrock_release_version() -> str | None:
    return await _get_official_section_version(
        RELEASE_CHANGELOG_SECTION_URL,
        BEDROCK_RELEASE_TITLE_PATTERN,
    )


async def _get_official_release_version() -> str | None:
    return await _get_official_section_version(
        RELEASE_CHANGELOG_SECTION_URL,
        r"(?P<version>\d+\.\d+(?:[./]\d+)*)\s+(?:hotfix\s+)?changelog\b",
    )


async def _get_official_beta_preview_version() -> str | None:
    return await _get_official_section_version(
        BETA_PREVIEW_SECTION_URL,
        r"Minecraft\s+Beta\s*&\s*Preview\s*-\s*(?P<version>\d+\.\d+(?:[./]\d+)*)",
    )


async def mcjv(msg: Bot.MessageSession):
    try:
        data = orjson.loads(await get_url("https://piston-meta.mojang.com/mc/game/version_manifest.json", 200))
        release = data["latest"]["release"]
        snapshot = data["latest"]["snapshot"]
        time_release = None
        time_snapshot = None
        for v in data["versions"]:
            if v["id"] == release:
                time_release = datetime.fromisoformat(v["releaseTime"]).timestamp()
            if v["id"] == snapshot:
                time_snapshot = datetime.fromisoformat(v["releaseTime"]).timestamp()

        message1 = str(
            I18NContext(
                "mcv.message.mcv.launcher",
                release=release,
                snapshot=snapshot,
                release_time=msg.format_time(time_release),
                snapshot_time=msg.format_time(time_snapshot),
            )
        )
    except Exception:
        message1 = str(I18NContext("mcv.message.mcv.launcher.failed"))
    return I18NContext("mcv.message.mcv", launcher_ver=message1)


async def mcbv(msg: Bot.MessageSession):
    play_store_version = await asyncio.to_thread(_get_play_store_version, "com.mojang.minecraftpe")
    official_release_version = await _get_official_bedrock_release_version()
    official_preview_version = await _get_official_beta_preview_version()

    gdk_release_version = await get_gdk_version("release")
    gdk_preview_version = await get_gdk_version("preview")

    message = I18NContext(
        "mcv.message.mcbv",
        play_store_release=(
            play_store_version
            if play_store_version
            else str(I18NContext("mcv.message.mcbv.get_failed"))
        ),
        official_release=(
            official_release_version
            if official_release_version
            else str(I18NContext("mcv.message.mcbv.get_failed"))
        ),
        official_preview=(
            official_preview_version
            if official_preview_version
            else str(I18NContext("mcv.message.mcbv.get_failed"))
        ),
        gdk_release=(
            gdk_release_version
            if gdk_release_version
            else str(I18NContext("mcv.message.mcbv.get_failed"))
        ),
        gdk_preview=(
            gdk_preview_version
            if gdk_preview_version
            else str(I18NContext("mcv.message.mcbv.get_failed"))
        ),
    )

    return message


# async def mcev(msg: Bot.MessageSession):
#     try:
#         data = await get_url(
#             "https://meedownloads.blob.core.windows.net/win32/x86/updates/Updates.txt",
#             200,
#         )
#         Logger.debug(data)
#         version = re.search(r"(?<=[)(.*?)(?=])", data)[0]
#         Logger.debug(version)
#         return I18NContext("mcv.message.mcev", version=version)
#     except Exception:  # Probably...
#         await msg.finish(I18NContext("mcv.message.error.server"))
