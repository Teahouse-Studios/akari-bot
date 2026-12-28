"""read_all_messages 特性与正则模块管控单元测试。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from akaribot.adapters.qqbot.features import group_disable_read_all_message_features
from akaribot.core.builtins.parser.message import regex_module_enabled
from akaribot.core.builtins.session.features import Features
from akaribot.core.builtins.session.info import SessionInfo
from akaribot.core.builtins.session.internal import MessageSession
from akaribot.core.builtins.session.bot_state import BotState
from akaribot.core.constants.exceptions import SessionFinished
from akaribot.core.logger import Logger
from akaribot.testing import HasI18N, Tester, func_case
from akaribot.core.types.module import Module
from akaribot.modules.core.common_tools.help import create_module_entry, format_module_entries
from akaribot.modules.core.admin_tools.modules import config_modules


def _make_module(**kwargs) -> Module:
    base = {
        "module_name": "unittest_module",
        "alias": None,
        "recommend_modules": None,
        "developers": None,
    }
    base.update(kwargs)
    return Module.assign(**base)


class _FakeSession:
    def __init__(self, support_rss: bool = True, read_all_messages: bool = True):
        self.support_rss = support_rss
        self.read_all_messages = read_all_messages


def _test_unsupported_reason_rss():
    mod = _make_module(rss=True)
    return (
        mod.unsupported_reason(_FakeSession(support_rss=False)) == "rss"
        and mod.unsupported_reason(_FakeSession()) is None
    )


def _test_unsupported_reason_regex():
    mod = _make_module(regex=True)
    return (
        mod.unsupported_reason(_FakeSession(read_all_messages=False)) == "regex"
        and mod.unsupported_reason(_FakeSession()) is None
    )


def _test_event_module_markdown_strikethrough():
    entry = create_module_entry(_make_module(event=True), "captcha", [], _FakeSession(read_all_messages=False))
    return format_module_entries([entry]) == "🔐 ~~captcha~~"


def _test_regex_blocked_when_cannot_read_all():
    mod = _make_module(regex=True)
    return regex_module_enabled(mod, "unittest_module", ["unittest_module"], False) is False


def _test_regex_allowed_when_can_read_all():
    mod = _make_module(regex=True)
    return regex_module_enabled(mod, "unittest_module", ["unittest_module"], True) is True


def _test_base_module_still_exempt():
    mod = _make_module(regex=True, base=True)
    return regex_module_enabled(mod, "unittest_module", [], False) is True


def _test_non_regex_module_unaffected():
    mod = _make_module()
    return (
        regex_module_enabled(mod, "unittest_module", ["unittest_module"], False) is True
        and regex_module_enabled(mod, "unittest_module", [], False) is False
    )


async def _enable_prompt(
    module_name: str,
    features=group_disable_read_all_message_features,
    target_from: str = "TEST|Group",
    client_name: str = "TEST",
    bot_state: BotState | None = None,
    return_session_info: bool = False,
    target_suffix: str = "",
) -> str | tuple[str, SessionInfo]:
    session_info = await SessionInfo.assign(
        target_id=f"{target_from}|enable_{module_name}{target_suffix}",
        target_from=target_from,
        client_name=client_name,
        sender_id=f"{client_name}|1",
        features=features,
    )
    msg = MessageSession(session_info=session_info)
    msg.parsed_msg = {"enable": True, "<module>": module_name, "...": []}
    captured = []

    async def _capture(self, message_chain=None, **kwargs):
        captured.append(message_chain)
        raise SessionFinished

    async def _check_bot_state(self):
        return bot_state

    with (
        patch.object(MessageSession, "finish", new=_capture),
        patch.object(MessageSession, "send_message", new=_capture),
        patch.object(MessageSession, "check_super_user", lambda self: False),
        patch.object(MessageSession, "check_bot_state", new=_check_bot_state),
    ):
        try:
            await config_modules(msg)
        except SessionFinished:
            pass

    rendered = []
    for chain in captured:
        for element in chain if isinstance(chain, list) else [chain]:
            rendered.append(session_info.locale.t_str(str(element)))
    output = " | ".join(rendered)
    return (output, session_info) if return_session_info else output


async def _has_i18n(text: str, key: str, /, *, session_info: SessionInfo | None = None, **params) -> bool:
    payload: dict[str, object] = {"output": text}
    if session_info is not None:
        payload["session_info"] = session_info
    return await HasI18N(key, **params).match(payload)


async def _test_enable_regex_module_is_rejected():
    actual, session_info = await _enable_prompt("wiki-inline", return_session_info=True)
    if not await _has_i18n(actual, "core.message.module.enable.unsupported_regex", session_info=session_info):
        Logger.error(f"Unexpected regex rejection prompt: {actual!r}")
        return False
    return True


async def _test_enable_rss_module_is_rejected():
    actual, session_info = await _enable_prompt("minecraft-news", return_session_info=True)
    if not await _has_i18n(actual, "core.message.module.enable.unsupported_rss", session_info=session_info):
        Logger.error(f"Unexpected RSS rejection prompt: {actual!r}")
        return False
    return True


async def _test_enable_plain_module_still_works():
    actual, session_info = await _enable_prompt("coin", return_session_info=True)
    return await _has_i18n(actual, "core.message.module.enable.success", session_info=session_info, module="coin")


async def _test_enable_event_module_is_rejected():
    # 该用例特意使用 QQ 官方群会话，术语随之展示为“群聊”。
    actual, session_info = await _enable_prompt(
        "captcha", target_from="QQBot|Group", client_name="QQBot", return_session_info=True
    )
    if not await _has_i18n(actual, "core.message.module.enable.unsupported_event", session_info=session_info):
        Logger.error(f"Unexpected event rejection prompt: {actual!r}")
        return False
    return True


async def _test_enable_event_module_warns_permissions():
    actual, session_info = await _enable_prompt(
        "captcha",
        features=Features(read_all_messages=True),
        target_from="QQBot|Group",
        client_name="QQBot",
        return_session_info=True,
    )
    return await _has_i18n(
        actual, "core.message.module.enable.success", session_info=session_info, module="captcha"
    ) and await _has_i18n(actual, "core.message.module.enable.event_permissions", session_info=session_info)


async def _test_enable_captcha_is_rejected_when_bot_permissions_are_missing():
    actual, session_info = await _enable_prompt(
        "captcha",
        features=Features(read_all_messages=True),
        target_from="QQBot|Group",
        client_name="QQBot",
        bot_state=BotState(
            can_read_all_messages=True,
            can_send_messages=True,
            can_send_proactive_messages=False,
            can_manage_members=False,
            can_restrict_members=False,
        ),
        return_session_info=True,
        target_suffix="_missing_bot_permissions",
    )
    permissions = session_info.locale.t("message.delimiter").join(
        session_info.locale.t(f"core.message.module.bot_permission.{name}")
        for name in ("send_proactive_messages", "manage_members", "restrict_members")
    )
    return (
        await _has_i18n(
            actual,
            "core.message.module.enable.unsupported_bot_permissions",
            session_info=session_info,
            permissions=permissions,
        )
        and await _has_i18n(
            actual, "core.message.module.bot_permission.send_proactive_messages", session_info=session_info
        )
        and await _has_i18n(actual, "core.message.module.bot_permission.manage_members", session_info=session_info)
        and await _has_i18n(actual, "core.message.module.bot_permission.restrict_members", session_info=session_info)
        and not await _has_i18n(
            actual, "core.message.module.enable.success", session_info=session_info, module="captcha"
        )
        and "captcha" not in (session_info.target_union_info.modules or [])
    )


async def _test_enable_captcha_allows_unknown_bot_permissions():
    actual, session_info = await _enable_prompt(
        "captcha",
        features=Features(read_all_messages=True),
        target_from="QQBot|Group",
        client_name="QQBot",
        bot_state=BotState(can_read_all_messages=True),
        return_session_info=True,
        target_suffix="_unknown_bot_permissions",
    )
    return await _has_i18n(actual, "core.message.module.enable.success", session_info=session_info, module="captcha")


async def _test_enable_all_skips_modules_with_missing_bot_permissions():
    allowed = _make_module(module_name="allowed", required_bot_permissions=["can_send_messages"])
    blocked = _make_module(module_name="blocked", required_bot_permissions=["can_manage_members"])
    allowed._db_load = blocked._db_load = True
    config_module = AsyncMock(return_value=True)
    session_info = SessionInfo(
        target_id="TEST|Group|enable-all-bot-permissions",
        target_from="TEST|Group",
        client_name="TEST",
        enabled_modules=[],
        target_union_info=SimpleNamespace(config_module=config_module),
    )
    msg = MessageSession(session_info=session_info)
    msg.parsed_msg = {"enable": True, "all": True, "<module>": None, "...": []}

    async def _finish(_self, _message_chain=None, **_kwargs):
        raise SessionFinished

    async def _check_bot_state(_self):
        return BotState(can_send_messages=True, can_manage_members=False)

    with (
        patch(
            "akaribot.modules.core.admin_tools.modules.ModulesManager.return_modules_list",
            return_value={"allowed": allowed, "blocked": blocked},
        ),
        patch.object(MessageSession, "finish", new=_finish),
        patch.object(MessageSession, "check_super_user", lambda self: False),
        patch.object(MessageSession, "check_bot_state", new=_check_bot_state),
    ):
        try:
            await config_modules(msg)
        except SessionFinished:
            pass
    return config_module.await_args.args == (["allowed"], True)


@func_case
async def test_read_all_messages(tester: Tester):
    """core 模块 read_all_messages 特性与正则模块管控测试"""
    await tester.test(_test_unsupported_reason_rss, "推送模块受限判定")
    await tester.test(_test_unsupported_reason_regex, "正则模块受限判定")
    await tester.test(_test_event_module_markdown_strikethrough, "事件模块菜单删除线")
    await tester.test(_test_regex_blocked_when_cannot_read_all, "无权限时跳过正则匹配")
    await tester.test(_test_regex_allowed_when_can_read_all, "有权限时正则正常匹配")
    await tester.test(_test_base_module_still_exempt, "base 模块跳过读取全部消息权限检查")
    await tester.test(_test_non_regex_module_unaffected, "未标记模块不受影响")
    await tester.test(_test_enable_regex_module_is_rejected, "启用正则模块被拒绝")
    await tester.test(_test_enable_rss_module_is_rejected, "启用推送模块被拒绝")
    await tester.test(_test_enable_event_module_is_rejected, "启用事件模块被拒绝")
    await tester.test(_test_enable_event_module_warns_permissions, "事件模块权限提醒")
    await tester.test(
        _test_enable_captcha_is_rejected_when_bot_permissions_are_missing, "Captcha 缺少机器人权限时拒绝启用"
    )
    await tester.test(_test_enable_captcha_allows_unknown_bot_permissions, "未知机器人权限不误拒绝 Captcha")
    await tester.test(_test_enable_all_skips_modules_with_missing_bot_permissions, "批量启用跳过缺少机器人权限的模块")
    await tester.test(_test_enable_plain_module_still_works, "普通模块正常启用")
    return tester
