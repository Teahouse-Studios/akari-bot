"""服务条款（ToS）管理系统单元测试（实现位于 modules/core/hooks/tos.py）。"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from akaribot.core.builtins.session.info import SessionInfo
from akaribot.core.config.base import CoreConfig
from akaribot.core.constants.exceptions import SendMessageFailed, SessionFinished, WaitCancelException
from akaribot.core.database.models import SenderUnionInfo
from akaribot.testing import Tester, func_case
from akaribot.testing.mock.config import mock_config
from akaribot.testing.timing import TIME_SCALE
from akaribot.testing.mock.factory import TestDataFactory
from akaribot.testing.mock.session import MockMessageSession
from akaribot.core.utils.container import ExpiringTempDict


async def _test_check_temp_ban_with_nested_dict():
    try:
        from akaribot.modules.core.hooks.tos import check_temp_ban, temp_ban_counter

        temp_ban_counter.clear()
        target_id = "TEST|ban_target_1"
        ban_entry = ExpiringTempDict(exp=300, ts=time.time())
        ban_entry["active"] = True
        temp_ban_counter[target_id] = ban_entry
        result = await check_temp_ban(target_id)
        temp_ban_counter.clear()
        return isinstance(result, (int, float)) and result > 0
    except Exception:
        return False


async def _test_remove_temp_ban():
    try:
        from akaribot.modules.core.hooks.tos import check_temp_ban, remove_temp_ban, temp_ban_counter

        temp_ban_counter.clear()
        target_id = "TEST|ban_target_2"
        ban_entry = ExpiringTempDict(exp=300, ts=time.time())
        ban_entry["active"] = True
        temp_ban_counter[target_id] = ban_entry
        await remove_temp_ban(target_id)
        result = await check_temp_ban(target_id)
        return result is False
    except Exception:
        return False


async def _test_abuse_warn_target_sends_message():
    await TestDataFactory.setup_default_test_env()
    msg = MockMessageSession("~test")
    await msg.async_init("~test")
    msg.session_info.sender_union_info.warns = 0
    msg.session_info.sender_union_info.trusted = False

    with (
        mock_config(CoreConfig, issue_url="https://github.com/test/issues"),
        patch.object(MockMessageSession, "check_super_user", lambda self: False),
        patch("akaribot.modules.core.hooks.tos.tos_report", new_callable=AsyncMock),
        patch("akaribot.modules.core.hooks.tos._warning_counts", return_value=1),
    ):
        from akaribot.modules.core.hooks.tos import abuse_warn_target

        await abuse_warn_target(msg, "test_reason")

    return len(msg.sent) > 0


async def _test_tos_report_delegates_to_send_report():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.message.elements import I18NContextElement
    from akaribot.modules.core.hooks.tos import tos_report

    with (
        patch("akaribot.modules.core.hooks.tos._report_targets", return_value=["TEST|Group|report"]),
        patch("akaribot.modules.core.hooks.tos.send_report", new_callable=AsyncMock) as report,
    ):
        await tos_report("TEST|sender", "TEST|target", "{I18N:tos.message.reason.abuse}")

    message = report.await_args.args[0]
    elements = [element for element in message.values if isinstance(element, I18NContextElement)]
    action = next(element for element in elements if element.key == "tos.message.action")
    return (
        isinstance(message, MessageChain)
        and [element.key for element in elements] == ["tos.message.report", "tos.message.reason", "tos.message.action"]
        and action.kwargs["action"] == "{I18N:tos.message.action.warning}"
        and report.await_args.kwargs["targets"] == ["TEST|Group|report"]
        and "TEST|sender" in report.await_args.kwargs["subject"]
    )


async def _test_tos_report_email_takes_priority():
    from akaribot.core.builtins.bot import Bot
    from akaribot.core.config.base import SMTPConfig
    from akaribot.modules.core.hooks.tos import tos_report

    direct_sender = AsyncMock()
    with (
        mock_config(
            SMTPConfig,
            enable_email_report=True,
            smtp_host="smtp.example.com",
            smtp_recipients=["ops@example.com"],
        ),
        patch("akaribot.core.smtp.send_email") as send_email,
        patch.object(Bot, "send_direct_message", direct_sender),
        patch("akaribot.modules.core.hooks.tos._report_targets", return_value=["TEST|Group|report"]),
    ):
        await tos_report("TEST|sender", "TEST|target", "{I18N:tos.message.reason.abuse}", banned=True)

    subject, body = send_email.call_args.args
    return (
        send_email.call_count == 1 and "TEST|sender" in subject and "TEST|target" in body and not direct_sender.called
    )


async def _test_check_temp_ban_expired():
    try:
        from akaribot.modules.core.hooks.tos import check_temp_ban, temp_ban_counter

        temp_ban_counter.clear()
        target_id = "TEST|ban_expired"
        ban_entry = ExpiringTempDict(exp=0, ts=time.time() - 100)
        ban_entry["active"] = True
        temp_ban_counter[target_id] = ban_entry
        result = await check_temp_ban(target_id)
        temp_ban_counter.clear()
        return result is False
    except Exception:
        return False


async def _bound_sessions(prefix: str):
    first_id = f"TEST|{prefix}|1"
    second_id = f"TEST|{prefix}|2"
    union = await SenderUnionInfo.resolve_union(first_id)
    await union.bind_id(second_id)

    async def make(sender_id: str):
        msg = MockMessageSession("~test")
        msg.session_info = await SessionInfo.assign(
            target_id=f"TEST|Group|{prefix}",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
        )
        return msg

    return await make(first_id), await make(second_id)


async def _test_temp_ban_shared_by_sender_union():
    from akaribot.core.builtins.parser.hooks import Stop
    from akaribot.modules.core.hooks.tos import _temp_ban_check, temp_ban_counter

    first, second = await _bound_sessions("temp-ban-union")
    temp_ban_counter.clear()
    entry = ExpiringTempDict(exp=300, ts=time.time(), root=False)
    entry["count"] = 0
    temp_ban_counter[first.session_info.sender_union_id] = entry
    try:
        with patch("akaribot.modules.core.hooks.tos._enable_tos", return_value=True):
            result = await _temp_ban_check(second)
        return isinstance(result, Stop)
    finally:
        temp_ban_counter.clear()


async def _test_rate_bucket_shared_by_sender_union():
    from akaribot.core.builtins.parser.hooks import Stop
    from akaribot.modules.core.hooks.tos import _buckets_all, _buckets_same, _msg_counter

    first, second = await _bound_sessions("rate-union")
    _buckets_same.clear()
    _buckets_all.clear()
    try:
        with patch("akaribot.modules.core.hooks.tos._enable_tos", return_value=True):
            for index in range(10):
                result = await _msg_counter(first if index % 2 == 0 else second, "same-command")
                assert result is None
            result = await _msg_counter(second, "same-command")
        return isinstance(result, Stop)
    finally:
        _buckets_same.clear()
        _buckets_all.clear()


@func_case
async def test_tos(tester: Tester):
    """akaribot.modules.core.hooks.tos 模块 ToS 管理系统测试"""
    await tester.test(_test_check_temp_ban_with_nested_dict, "check_temp_ban 封禁中测试")
    await tester.test(_test_check_temp_ban_expired, "check_temp_ban 过期封禁测试")
    await tester.test(_test_remove_temp_ban, "remove_temp_ban 测试")
    await tester.test(_test_abuse_warn_target_sends_message, "abuse_warn_target 发送消息测试")
    await tester.test(_test_tos_report_delegates_to_send_report, "tos_report 通过上报服务分发测试")
    await tester.test(_test_tos_report_email_takes_priority, "tos_report 邮件上报优先测试")
    await tester.test(_test_temp_ban_shared_by_sender_union, "临时封禁按用户 Union 共享测试")
    await tester.test(_test_rate_bucket_shared_by_sender_union, "ToS 令牌桶按用户 Union 共享测试")
    await tester.test(_test_counter_overflow_survives_notify_failure, "超过上限后通知发送失败时仍维持拒绝测试")
    await tester.test(_test_penalty_cancellation_propagates, "ToS 通知保留取消与进程退出信号测试")
    await tester.test(_test_enforcement_failure_stops_execution, "ToS 检查故障拒绝执行并保留退出信号测试")
    await tester.test(_test_slow_penalty_keeps_rejection, "ToS 处罚执行较慢时仍维持拦截测试")
    await tester.test(_test_apply_abuse_records_expiring_temp_ban, "_apply_abuse 写入 ExpiringTempDict 临时封禁测试")
    await tester.test(_test_same_bucket_keys_are_bounded, "同类命令频率限制键长度与容量有界测试")
    return tester


async def _dispatch_tos_point(point, msg):
    from akaribot.core.builtins.parser.hooks import ParserHookExecutor, build_subscription
    from akaribot.core.loader import ModulesManager

    module = ModulesManager.modules["tos"]
    subscriptions = [
        build_subscription("tos", meta, index)
        for index, meta in enumerate(module.hooks_list.set)
        if meta.point == point
    ]
    assert subscriptions
    manager = SimpleNamespace(modules={"tos": module}, parser_hook_subscriptions={point: subscriptions})
    return await ParserHookExecutor(manager).dispatch(
        point, msg, module_name="__tos_probe", data={"show_typing": True, "base": False}
    )


async def _test_counter_overflow_survives_notify_failure():
    from akaribot.core.builtins.parser.hooks import HookPoint, Stop, StopScope
    from akaribot.modules.core.hooks.tos import _buckets_all, _buckets_same, _msg_counter

    first, _ = await _bound_sessions("notify-fail-union")
    first.trigger_msg = "flood-command"
    _buckets_same.clear()
    _buckets_all.clear()
    try:
        with patch("akaribot.modules.core.hooks.tos._enable_tos", return_value=True):
            for _ in range(10):
                assert await _msg_counter(first, first.trigger_msg) is None
            for point, scope in (
                (HookPoint.COMMAND_BEFORE_PARSE, StopScope.MESSAGE),
                (HookPoint.REGEX_BEFORE_EXECUTE, StopScope.CANDIDATE),
            ):
                for error in (
                    RuntimeError("report down"),
                    SendMessageFailed(),
                    SessionFinished(),
                    WaitCancelException(),
                ):
                    with patch("akaribot.modules.core.hooks.tos._apply_abuse", new=AsyncMock(side_effect=error)):
                        outcome = await _dispatch_tos_point(point, first)
                    assert outcome.failed == 0 and outcome.executed == 1
                    assert isinstance(outcome.result, Stop) and outcome.result.scope == scope
        return True
    finally:
        _buckets_same.clear()
        _buckets_all.clear()


async def _test_penalty_cancellation_propagates():
    from akaribot.modules.core.hooks.tos import _apply_abuse_safely

    for error in (asyncio.CancelledError(), SystemExit(), KeyboardInterrupt()):
        with patch("akaribot.modules.core.hooks.tos._apply_abuse", new=AsyncMock(side_effect=error)):
            try:
                await _apply_abuse_safely(None, "reason")
            except BaseException as raised:
                assert raised is error
            else:
                return False
    return True


async def _test_enforcement_failure_stops_execution():
    from akaribot.core.builtins.parser.hooks import HookPoint, Stop, StopScope

    first, _ = await _bound_sessions("check-fail-union")
    for point in (
        HookPoint.COMMAND_PREPARE,
        HookPoint.COMMAND_BEFORE_PARSE,
        HookPoint.REGEX_PREPARE,
        HookPoint.REGEX_BEFORE_EXECUTE,
    ):
        with patch("akaribot.modules.core.hooks.tos._enable_tos", side_effect=RuntimeError("check failed")):
            outcome = await _dispatch_tos_point(point, first)
        assert outcome.failed == 0 and outcome.executed == 1
        assert isinstance(outcome.result, Stop) and outcome.result.scope == StopScope.MESSAGE
        assert outcome.result.data["error"] == "tos_check_failed"
        for error in (asyncio.CancelledError(), SystemExit(), KeyboardInterrupt()):
            with patch("akaribot.modules.core.hooks.tos._enable_tos", side_effect=error):
                try:
                    await _dispatch_tos_point(point, first)
                except BaseException as raised:
                    assert raised is error
                else:
                    return False
    return True


async def _test_slow_penalty_keeps_rejection():
    from akaribot.core.builtins.parser.hooks import HookPoint, Stop
    from akaribot.core.loader import ModulesManager
    from akaribot.modules.core.hooks.tos import _buckets_all, _buckets_same, _msg_counter

    enforced_points = {
        HookPoint.COMMAND_PREPARE,
        HookPoint.COMMAND_BEFORE_PARSE,
        HookPoint.REGEX_PREPARE,
        HookPoint.REGEX_BEFORE_EXECUTE,
    }
    metas = [meta for meta in ModulesManager.modules["tos"].hooks_list.set if meta.point in enforced_points]
    assert len(metas) == len(enforced_points) and all(meta.timeout == 0 for meta in metas)

    async def slow_penalty(*_args):
        await asyncio.sleep(0.02)

    first, _ = await _bound_sessions("slow-penalty-union")
    first.trigger_msg = "slow-flood"
    _buckets_same.clear()
    _buckets_all.clear()
    try:
        with patch("akaribot.modules.core.hooks.tos._enable_tos", return_value=True):
            for _ in range(10):
                assert await _msg_counter(first, first.trigger_msg) is None
            with patch("akaribot.modules.core.hooks.tos._apply_abuse", side_effect=slow_penalty):
                outcome = await asyncio.wait_for(
                    _dispatch_tos_point(HookPoint.COMMAND_BEFORE_PARSE, first),
                    timeout=0.5 * TIME_SCALE,
                )
        assert outcome.failed == 0 and outcome.executed == 1
        return isinstance(outcome.result, Stop)
    finally:
        _buckets_same.clear()
        _buckets_all.clear()


async def _test_apply_abuse_records_expiring_temp_ban():
    from akaribot.core.builtins.parser.hooks import Stop
    from akaribot.modules.core.hooks.tos import (
        _apply_abuse,
        _temp_ban_check,
        check_temp_ban,
        sender_scope_key,
        temp_ban_counter,
    )

    first, _ = await _bound_sessions("apply-abuse-type")
    scope_key = sender_scope_key(first)
    temp_ban_counter.clear()
    try:
        with (
            patch("akaribot.modules.core.hooks.tos._enable_tos", return_value=True),
            patch("akaribot.modules.core.hooks.tos._warning_counts", return_value=2),
            patch("akaribot.modules.core.hooks.tos.abuse_warn_target", new=AsyncMock()),
            patch.object(MockMessageSession, "check_super_user", lambda self: False),
        ):
            await _apply_abuse(first, "abuse")
            entry = temp_ban_counter.get(scope_key)
            remaining = await check_temp_ban(scope_key)
            stopped = await _temp_ban_check(first)
        return (
            isinstance(entry, ExpiringTempDict)
            and isinstance(remaining, int)
            and remaining > 0
            and isinstance(stopped, Stop)
        )
    finally:
        temp_ban_counter.clear()


async def _test_same_bucket_keys_are_bounded():
    from akaribot.core.builtins.parser.hooks import Stop
    from akaribot.modules.core.hooks.tos import (
        _MAX_SAME_BUCKETS_PER_SENDER,
        _buckets_all,
        _buckets_same,
        _msg_counter,
        sender_scope_key,
    )

    first, _ = await _bound_sessions("bounded-keys")
    sender_key = sender_scope_key(first)
    _buckets_same.clear()
    _buckets_all.clear()
    try:
        long_cmd = "cmd " + ("x" * 4096)
        with (
            patch("akaribot.modules.core.hooks.tos._enable_tos", return_value=True),
            patch("akaribot.modules.core.hooks.tos._apply_abuse_safely", new=AsyncMock()),
        ):
            for _ in range(10):
                assert await _msg_counter(first, long_cmd) is None
            over_limit = await _msg_counter(first, long_cmd)
            long_keys = list(_buckets_same[sender_key].data.keys())
            if not isinstance(over_limit, Stop) or len(long_keys) != 1 or len(long_keys[0]) > 71:
                return False

            # 即使反复传入不同的长命令，单个发送者的键数量与单个键的长度也保持有界。
            for index in range(_MAX_SAME_BUCKETS_PER_SENDER + 50):
                await _msg_counter(first, f"unique-{index}-" + ("y" * 200))
            all_keys = list(_buckets_same[sender_key].data.keys())
            return len(all_keys) <= _MAX_SAME_BUCKETS_PER_SENDER and all(len(key) <= 71 for key in all_keys)
    finally:
        _buckets_same.clear()
        _buckets_all.clear()
