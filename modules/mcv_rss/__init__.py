import asyncio
import re
from datetime import datetime

import orjson
from bs4 import BeautifulSoup

from google_play_scraper import app as google_play_scraper

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import I18NContext, FormattedTime
from core.component import module
from core.config.core import CoreConfig
from core.constants import Secret
from core.logger import Logger
from core.scheduler import IntervalTrigger
from core.utils.http import get_url
from core.utils.storedata import get_stored_list, update_stored_list
from core.utils.web_render import web_render, SourceOptions
from modules.mcv.config import MCVSecretConfig
from modules.mcv.gdk import get_gdk_version
from modules.mcv.mcv import _get_official_bedrock_release_version, _get_official_beta_preview_version

SNAPSHOT_PATTERN = re.compile(r"^(?P<major>[\d.]+)-snapshot-?(?P<patch>\d+)$")
OLD_SNAPSHOT_PATTERN = re.compile(r"^(1\d)|(2[0-5])[w|W]\d{2}[A-Fa-f]$")
PRERELEASE_PATTERN = re.compile(r"^(?P<major>[\d.]+)-pre-?(?P<patch>\d+)$")
RELEASE_CANDIDATE_PATTERN = re.compile(r"^(?P<major>[\d.]+)-rc-?(?P<patch>\d+)$")
RELEASE_PATTERN = re.compile(r"^\d{1,2}\.\d+(\.\d+)?$")

CHANGELOG_URL_PREFIX = "https://www.minecraft.net/en-us/article/minecraft"

BETA_PREVIEW_SECTION_URL = (
    "https://feedback.minecraft.net/hc/en-us/sections/360001185332-Beta-and-Preview-Information-and-Changelogs"
)
VERSION_UPDATE_TARGET_KEYS = {
    "je": {
        "all": "mcv_rss_je_all",
        "dev": "mcv_rss_je_dev",
        "release": "mcv_rss_je_release",
    },
    "be": {
        "all": "mcv_rss_be_all",
        "dev": "mcv_rss_be_dev",
        "release_google": "mcv_rss_be_release_google",
        "release_official": "mcv_rss_be_release_official",
        "release": "mcv_rss_be_release",
        "release_gdk": "mcv_rss_be_release_gdk",
        "dev_official": "mcv_rss_be_dev_official",
        "dev_gdk": "mcv_rss_be_dev_gdk",
    },
}
VERSION_UPDATE_DEFAULTS = {
    "je": {"all": True, "dev": True, "release": True},
    "be": {
        "all": True,
        "dev": True,
        "release": True,
        "release_google": True,
        "release_official": True,
        "release_gdk": False,
        "dev_official": True,
        "dev_gdk": False,
    },
}


def _get_version_target_data(session):
    target_union_info = getattr(session, "target_union_info", None)
    if target_union_info is None:
        session_info = getattr(session, "session_info", None)
        target_union_info = getattr(session_info, "target_union_info", None)
    target_data = getattr(target_union_info, "target_data", {}) if target_union_info else {}
    return target_data if isinstance(target_data, dict) else {}


def _bedrock_platforms(channel: str) -> tuple[str, ...]:
    return ("official", "gdk") if channel == "dev" else ("google", "official", "gdk")


def version_updates_enabled(session, edition: str, channel: str) -> bool:
    if edition not in VERSION_UPDATE_TARGET_KEYS:
        return False
    target_data = _get_version_target_data(session)
    edition_keys = VERSION_UPDATE_TARGET_KEYS[edition]
    edition_defaults = VERSION_UPDATE_DEFAULTS[edition].copy()
    if edition == "be" and MCVSecretConfig.gdk_refresh_token:
        edition_defaults["release_gdk"] = True
        edition_defaults["dev_gdk"] = True

    if channel not in edition_keys:
        return False
    if not bool(target_data.get(edition_keys["all"], edition_defaults["all"])):
        return False
    if channel == "all":
        return True

    if edition == "be":
        if channel in {"dev", "release"}:
            if not bool(target_data.get(edition_keys[channel], edition_defaults[channel])):
                return False
            return any(
                bool(
                    target_data.get(
                        edition_keys[f"{channel}_{platform}"],
                        edition_defaults[f"{channel}_{platform}"],
                    )
                )
                for platform in _bedrock_platforms(channel)
            )
        for base_channel in ("dev", "release"):
            if channel.startswith(f"{base_channel}_"):
                platform = channel.removeprefix(f"{base_channel}_")
                if platform not in _bedrock_platforms(base_channel):
                    return False
                return bool(target_data.get(edition_keys[base_channel], edition_defaults[base_channel])) and bool(
                    target_data.get(edition_keys[channel], edition_defaults[channel])
                )
    return bool(target_data.get(edition_keys[channel], edition_defaults[channel]))


def version_channel_enabled(session, edition: str, channel: str, platform: str | None = None) -> bool:
    if edition == "be" and platform:
        if channel not in {"dev", "release"} or platform not in _bedrock_platforms(channel):
            return False
        return version_updates_enabled(session, edition, f"{channel}_{platform}")
    return version_updates_enabled(session, edition, channel)


def filter_version_sessions(session_list, edition: str, channel: str, platform: str | None = None):
    return [session for session in session_list if version_channel_enabled(session, edition, channel, platform)]


async def post_version_update(
    module_name: str,
    message: MessageChain,
    edition: str,
    channel: str,
    platform: str | None = None,
):
    sessions = await Bot.get_enabled_this_module(module_name)
    await Bot.post_message(
        module_name,
        message=message,
        session_list=filter_version_sessions(sessions, edition, channel, platform),
    )


async def get_bedrock_release_version() -> str:
    return await _get_official_bedrock_release_version() or ""


async def get_bedrock_preview_version() -> str:
    return await _get_official_beta_preview_version() or ""


def get_changelog_url(version: str) -> str | None:
    """Generate changelog url of the given minecraft version id"""
    if m := re.match(SNAPSHOT_PATTERN, version):
        return f"{CHANGELOG_URL_PREFIX}-{m.group('major').replace('.', '-')}-snapshot-{m.group('patch')}"
    if m := re.match(PRERELEASE_PATTERN, version):
        return f"{CHANGELOG_URL_PREFIX}-{m.group('major').replace('.', '-')}-pre-release-{m.group('patch')}"
    if m := re.match(RELEASE_CANDIDATE_PATTERN, version):
        return f"{CHANGELOG_URL_PREFIX}-{m.group('major').replace('.', '-')}-release-candidate-{m.group('patch')}"
    if re.match(RELEASE_PATTERN, version):
        return f"{CHANGELOG_URL_PREFIX}-java-edition-{version.replace('.', '-')}"
    if re.match(OLD_SNAPSHOT_PATTERN, version):
        return f"{CHANGELOG_URL_PREFIX}-snapshot-{version}"
    return None


async def get_article(version):
    link = get_changelog_url(version)
    try:
        if link:
            html = await web_render.source(SourceOptions(url=str(link)))

            soup = BeautifulSoup(html, "html.parser")

            title = soup.find("h1")
            if title and title.text == "404":
                return "", ""
            if title:
                return link, title.text
    except Exception:
        if CoreConfig.debug:
            Logger.exception()
    return "", ""


startup_mute = [True, True]

mcv_rss = module(
    "mcv-rss",
    developers=["OasisAkari", "Dianliang233"],
    desc="{I18N:mcv_rss.help.mcv-rss.desc}",
    alias=["mcv_rss", "mcvrss"],
    doc=True,
    rss=True,
)


@mcv_rss.command(
    "{{I18N:mcv_rss.help.status}}",
    available_without_enable=True,
)
async def _(msg: Bot.MessageSession):
    status = []
    for edition in ("je", "be"):
        channels = (
            ("all", "dev", "release")
            if edition == "je"
            else ("all", "dev", "release_google", "release_official", "release_gdk", "dev_official", "dev_gdk")
        )
        for channel in channels:
            if edition == "be" and "_" in channel:
                base_channel, platform = channel.rsplit("_", 1)
                enabled = version_channel_enabled(msg, edition, base_channel, platform)
            else:
                enabled = version_updates_enabled(msg, edition, channel)
            status.append(
                I18NContext(
                    "mcv_rss.message.settings.status",
                    edition=edition.upper(),
                    channel=channel,
                    enabled="开启" if enabled else "关闭",
                )
            )
    await msg.finish(MessageChain.assign(status))


async def _update_version_setting(
    msg: Bot.MessageSession,
    edition: str,
    channel: str,
    action: str,
    platform: str | None = None,
):
    edition = edition.lower()
    channel = channel.lower()
    action = action.lower()
    platform = platform.lower() if platform else None
    if edition not in VERSION_UPDATE_TARGET_KEYS:
        await msg.finish(I18NContext("mcv_rss.message.settings.invalid-edition"))
    if channel not in {"all", "dev", "release"}:
        await msg.finish(I18NContext("mcv_rss.message.settings.invalid-channel"))
    if action not in {"on", "off", "status"}:
        await msg.finish(I18NContext("mcv_rss.message.settings.invalid-action"))
    if platform and (
        edition != "be"
        or channel == "all"
        or channel not in {"dev", "release"}
        or platform not in _bedrock_platforms(channel)
    ):
        await msg.finish(I18NContext("mcv_rss.message.settings.invalid-platform"))

    if platform:
        enabled = version_channel_enabled(msg, edition, channel, platform)
        target_keys = [VERSION_UPDATE_TARGET_KEYS[edition][f"{channel}_{platform}"]]
        channel_name = f"{channel}_{platform}"
    else:
        enabled = version_updates_enabled(msg, edition, channel)
        target_keys = (
            [VERSION_UPDATE_TARGET_KEYS[edition][f"{channel}_{name}"] for name in _bedrock_platforms(channel)]
            if edition == "be" and channel in {"dev", "release"}
            else [VERSION_UPDATE_TARGET_KEYS[edition][channel]]
        )
        channel_name = channel

    if action == "status":
        await msg.finish(
            I18NContext(
                "mcv_rss.message.settings.status",
                edition=edition.upper(),
                channel=channel_name,
                enabled="开启" if enabled else "关闭",
            )
        )

    new_value = action == "on"
    for target_key in target_keys:
        await msg.session_info.target_union_info.edit_target_data(target_key, new_value)
    await msg.finish(
        I18NContext(
            "mcv_rss.message.settings.updated",
            edition=edition.upper(),
            channel=channel_name,
            enabled="开启" if new_value else "关闭",
        )
    )


@mcv_rss.command(
    "<edition> <channel> <action> {{I18N:mcv_rss.help.settings}}",
    required_admin=True,
    available_without_enable=True,
)
async def _(msg: Bot.MessageSession, edition: str, channel: str, action: str):
    await _update_version_setting(msg, edition, channel, action)


@mcv_rss.command(
    "<edition> <channel> <platform> <action> {{I18N:mcv_rss.help.settings}}",
    required_admin=True,
    available_without_enable=True,
)
async def _(msg: Bot.MessageSession, edition: str, channel: str, platform: str, action: str):
    await _update_version_setting(msg, edition, channel, action, platform)


mcbv_rss = module(
    "mcbv-rss",
    developers=["OasisAkari"],
    desc="{I18N:mcv_rss.help.mcbv-rss.desc}",
    alias=["mcbv_rss", "mcbvrss"],
    doc=True,
    rss=True,
)


# for future use

# mcv_jira_rss = module(
#     "mcv_jira_rss",
#     developers=["OasisAkari", "Dianliang233"],
#     recommend_modules=["mcv_rss"],
#     desc="{I18N:mcv_rss.help.mcv-jira-rss.desc}",
#     alias="mcvjirarss",
#     doc=True,
#     rss=True,
# )
#
#
# @mcv_jira_rss.hook()
# async def _(fetch: Bot, ctx: Bot.ModuleHookContext):
#     await fetch.post_message("mcv_jira_rss", **ctx.args)


@mcv_rss.schedule(IntervalTrigger(seconds=60))
async def _():
    global startup_mute
    url = "https://piston-meta.mojang.com/mc/game/version_manifest.json"
    try:
        verlist = await get_stored_list(Bot.Info.client_name, "mcv_rss")
        file = orjson.loads(await get_url(url, attempt=1, logging_err_resp=False))
        latest = file.get("latest", {})
        release = latest.get("release", "")
        snapshot = latest.get("snapshot", "")
        time_release = 0
        time_snapshot = 0
        for v in file.get("versions", []):
            if v.get("id") == release:
                time_release = datetime.fromisoformat(v.get("releaseTime", "")).timestamp()
            if v.get("id") == snapshot:
                time_snapshot = datetime.fromisoformat(v.get("releaseTime", "")).timestamp()

        if release and release not in verlist:
            Logger.info(f"Huh, we found {release}.")
            if not startup_mute[0]:
                await post_version_update(
                    "mcv-rss",
                    MessageChain.assign(
                        [
                            I18NContext(
                                "mcv_rss.message.mcv-rss.release",
                                version=release,
                                record_time=FormattedTime(time_release, simple=True),
                                posted_time=FormattedTime(datetime.now().timestamp(), simple=True),
                            )
                        ]
                    ),
                    "je",
                    "release",
                )
            verlist.append(release)
            await update_stored_list(Bot.Info.client_name, "mcv_rss", verlist)
            article = await get_article(release)
            if article[0] != "":
                news_titles = await get_stored_list(Bot.Info.client_name, "mcnews")
                if article[1] not in news_titles:
                    if not startup_mute[0]:
                        await post_version_update(
                            "minecraft-news",
                            MessageChain.assign(
                                [
                                    I18NContext(
                                        "minecraft_news.message.update_log",
                                        version=release,
                                        article=article[0],
                                    )
                                ]
                            ),
                            "je",
                            "release",
                        )
                    news_titles.append(article[1])
                    await update_stored_list(Bot.Info.client_name, "mcnews", news_titles)

        if snapshot and snapshot not in verlist:
            Logger.info(f"Huh, we found {snapshot}.")
            if not startup_mute[0]:
                await post_version_update(
                    "mcv-rss",
                    MessageChain.assign(
                        [
                            I18NContext(
                                "mcv_rss.message.mcv-rss.snapshot",
                                version=snapshot,
                                record_time=FormattedTime(time_snapshot, simple=True),
                                posted_time=FormattedTime(datetime.now().timestamp(), simple=True),
                            )
                        ]
                    ),
                    "je",
                    "dev",
                )
            verlist.append(snapshot)
            await update_stored_list(Bot.Info.client_name, "mcv_rss", verlist)
        startup_mute[0] = False
    except Exception:
        if CoreConfig.debug:
            Logger.exception()


@mcbv_rss.schedule(IntervalTrigger(seconds=180))
async def _():
    global startup_mute
    sources = (
        ("release", "google", "com.mojang.minecraftpe", "google"),
        ("release", "gdk", None, "gdk"),
        ("release", "official", None, "official_release"),
        ("dev", "official", None, "preview"),
        ("dev", "gdk", None, "gdk"),
    )
    for channel, platform, source, source_type in sources:
        try:
            if source_type == "google":
                if Secret.ip_country == "China" or not Secret.ip_country:
                    continue
                version_data = await asyncio.to_thread(google_play_scraper, source, lang="en", country="us")
                version = version_data.get("version", "") if isinstance(version_data, dict) else ""
            elif source_type == "official_release":
                version = await get_bedrock_release_version()
            elif source_type == "preview":
                version = await get_bedrock_preview_version()
            elif source_type == "gdk":
                version = await get_gdk_version("release" if channel == "release" else "preview")
            else:
                version = ""
            if not version:
                continue

            storage_key = f"mcbv_rss_{channel}_{platform}"
            versions = await get_stored_list(Bot.Info.client_name, storage_key)
            if version in versions:
                continue

            Logger.info(f"Huh, we found Bedrock {channel} {platform} {version}.")
            if not startup_mute[1]:
                message_key = "mcv_rss.message.mcbv-rss.preview" if channel == "dev" else "mcv_rss.message.mcbv-rss"
                await post_version_update(
                    "mcbv-rss",
                    MessageChain.assign(
                        [
                            I18NContext(
                                message_key,
                                version=version,
                                platform=platform,
                            )
                        ]
                    ),
                    "be",
                    channel,
                    platform,
                )
            versions.append(version)
            await update_stored_list(Bot.Info.client_name, storage_key, versions)
        except Exception:
            if CoreConfig.debug:
                Logger.exception()
    startup_mute[1] = False
