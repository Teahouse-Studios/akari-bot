"""Unit tests for Minecraft version push settings."""

from types import SimpleNamespace

from core.tester import Tester, func_case
from modules.mcv.gdk import (
    _build_xbl_auth_payload,
    _format_gdk_version,
    _get_latest_gdk_version,
    _parse_gdk_filename,
)
from modules.mcv.mcv import _parse_official_bedrock_release_title
from modules.mcv_rss import filter_version_sessions, version_channel_enabled, version_updates_enabled


def _session(target_data=None):
    return SimpleNamespace(target_union_info=SimpleNamespace(target_data=target_data or {}))


def _message_session(target_data=None):
    return SimpleNamespace(session_info=_session(target_data))


async def _test_defaults_and_overrides():
    return (
        version_updates_enabled(_session(), "je", "all")
        and version_updates_enabled(_session(), "je", "dev")
        and version_updates_enabled(_session(), "je", "release")
        and version_updates_enabled(_session(), "be", "all")
        and version_updates_enabled(_session(), "be", "dev")
        and version_updates_enabled(_session(), "be", "release")
        and not version_updates_enabled(_session(), "be", "dev_google")
        and not version_updates_enabled(_session(), "be", "release_gdk")
        and version_channel_enabled(_session(), "be", "release", "google")
        and version_channel_enabled(_session(), "be", "dev", "official")
        and not version_channel_enabled(_session(), "be", "dev", "google")
        and not version_channel_enabled(_session({"mcv_rss_be_release": False}), "be", "release", "google")
        and not version_updates_enabled(_session({"mcv_rss_je_all": False}), "je", "release")
        and not version_updates_enabled(_session({"mcv_rss_je_dev": False}), "je", "dev")
        and not version_updates_enabled(_session({"mcv_rss_be_dev": False}), "be", "dev_official")
        and not version_updates_enabled(_session({"mcv_rss_be_release_google": False}), "be", "release_google")
        and not version_updates_enabled(_session({"mcv_rss_be_all": False}), "be", "release_official")
        and version_updates_enabled(_session({"mcv_rss_je_dev": False}), "je", "release")
        and not version_updates_enabled(_message_session({"mcv_rss_be_all": False}), "be", "dev")
        and version_updates_enabled(_session({"mcv_rss_be_dev": True}), "be", "dev")
        and version_updates_enabled(_session({"mcv_rss_je_all": "yes"}), "je", "release")
        and not version_updates_enabled(_session({"mcv_rss_je_all": []}), "je", "release")
        and version_updates_enabled(_session({"mcv_rss_je_all": None}), "je", "release")
    )


async def _test_filtering():
    sessions = [
        _session(),
        _session({"mcv_rss_je_all": False}),
        _session({"mcv_rss_je_dev": False}),
        _session({"mcv_rss_be_dev": True}),
    ]
    return (
        filter_version_sessions(sessions, "je", "dev") == [sessions[0], sessions[3]]
        and filter_version_sessions(sessions, "je", "release") == [sessions[0], sessions[2], sessions[3]]
        and filter_version_sessions(sessions, "be", "dev") == sessions
    )


async def _test_official_bedrock_release_title():
    return (
        _parse_official_bedrock_release_title("Minecraft: Bedrock Edition 26.63 Hotfix Changelog") == "26.63"
        and _parse_official_bedrock_release_title("Minecraft: Bedrock Edition 26.60 Changelog") == "26.60"
        and _parse_official_bedrock_release_title("Minecraft: Bedrock Edition - 1.21.120 (Bedrock)") == "1.21.120"
        and _parse_official_bedrock_release_title("Minecraft - 1.21.120 (Bedrock)") == "1.21.120"
        and _parse_official_bedrock_release_title("1.21.120 Changelog") is None
    )


async def _test_gdk_auth_payload():
    payload = _build_xbl_auth_payload("access-token")
    return (
        payload["RelyingParty"] == "http://auth.xboxlive.com" and payload["Properties"]["RpsTicket"] == "t=access-token"
    )


async def _test_gdk_version_parsing():
    return (
        _format_gdk_version("1.26.5203.0") == "1.26.52.3"
        and _format_gdk_version("1.26.301.0") == "1.26.3.1"
        and _parse_gdk_filename("Microsoft.MinecraftUWP_1.26.5203.0_x64__8wekyb3d8bbwe.msixvc") == "1.26.52.3"
        and _parse_gdk_filename("update-1.26.5203.0.abcdef.xsp") is None
        and _parse_gdk_filename(
            "98bd2335/1.26.5203.0.abcdef/Microsoft.MinecraftWindowsBeta_1.26.5203.0_x64__8wekyb3d8bbwe.msixvc"
        )
        == "1.26.52.3"
        and _parse_gdk_filename("update-1.26.5203.xsp") is None
        and _get_latest_gdk_version(
            [
                {"FileName": "Microsoft.MinecraftUWP_1.26.6501.0_x64__8wekyb3d8bbwe.msixvc"},
                {"FileName": "Microsoft.MinecraftWindowsBeta_1.26.7000.70_x64__8wekyb3d8bbwe.msixvc"},
                {"FileName": "update-1.27.0040.0.abcdef.xsp"},
                {
                    "RelativeUrl": "8faf62df/1.27.0040.0/Microsoft.MinecraftWindowsBeta_1.27.0040.0_x64__8wekyb3d8bbwe.msixvc"
                },
            ]
        )
        == "1.26.70.0"
    )


@func_case
async def test_mcv_rss_version_push_settings(tester: Tester):
    await tester.test(_test_defaults_and_overrides, "Minecraft 版本推送默认值与群组覆盖测试")
    await tester.test(_test_filtering, "Minecraft 版本推送场景过滤测试")
    await tester.test(_test_gdk_version_parsing, "Minecraft GDK 版本解析测试")
    await tester.test(_test_gdk_auth_payload, "Minecraft GDK Xbox Live 身份验证参数测试")
    await tester.test(_test_official_bedrock_release_title, "Minecraft 官方基岩版正式版标题解析测试")
    return tester
