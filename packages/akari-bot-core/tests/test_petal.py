"""akaribot.core.services.petal 花瓣系统单元测试（依赖数据库与配置）。"""

import time
from datetime import datetime, timedelta
from unittest.mock import patch

from akaribot.core.config.base import CoreConfig
from akaribot.testing import func_case, Tester
from akaribot.testing.mock.config import mock_config
from akaribot.testing.mock.factory import TestDataFactory
from akaribot.testing.mock.session import MockMessageSession
from akaribot.core.utils.timezone import core_now


async def _set_target_offset(msg: MockMessageSession, offset: str) -> None:
    await msg.session_info.target_union_info.edit_target_data("timezone_offset", offset)
    await msg.session_info.refresh_info()


async def _delete_store(store_key: str) -> None:
    from akaribot.core.database.models import StoredData

    await StoredData.filter(stored_key=store_key).delete()


async def _other_target_session(msg: MockMessageSession, target_id: str, offset: str):
    from akaribot.core.builtins.session.info import SessionInfo
    from akaribot.core.builtins.session.internal import MessageSession

    session_info = await SessionInfo.assign(
        target_id=target_id,
        target_from="TEST|Console",
        client_name="TEST",
        sender_id=msg.session_info.sender_id,
    )
    await session_info.target_union_info.edit_target_data("timezone_offset", offset)
    await session_info.refresh_info()
    return MessageSession(session_info=session_info)


async def _test_cost_petal_insufficient_with_mock():
    try:
        from akaribot.core.services.petal import cost_petal

        await TestDataFactory.ensure_sender(petal=0)
        msg = MockMessageSession("~test")
        await msg.async_init("~test")

        with mock_config(CoreConfig, enable_petal=True):
            result = await cost_petal(msg, 100, send_prompt=False)
            if result is not False:
                return False

        return True
    except Exception:
        return False


async def _test_petal_session_balance_stays_in_sync():
    from akaribot.core.database.models import SenderUnionInfo
    from akaribot.core.services.petal import gained_petal, lost_petal, cost_petal

    await TestDataFactory.ensure_sender(petal=0)
    msg = MockMessageSession("~test")
    await msg.async_init("~test")

    with mock_config(
        CoreConfig,
        enable_petal=True,
        enable_get_petal=True,
        petal_gained_limit=100,
        petal_lost_limit=100,
    ):
        await gained_petal(msg, 10)
        await cost_petal(msg, 3, send_prompt=False)
        await lost_petal(msg, 2)

    actual = await SenderUnionInfo.get(union_id=msg.session_info.sender_union_id)
    return msg.session_info.petal == actual.petal == 5


async def _test_sign_petal_once_per_day():
    from akaribot.core.database.models import SenderUnionInfo, StoredData
    from akaribot.core.services.petal import sign_get_petal

    await TestDataFactory.ensure_sender(petal=0)
    msg = MockMessageSession("~test")
    await msg.async_init("~test")

    store_key = "Union|signedpetal"
    try:
        with mock_config(CoreConfig, enable_petal=True, petal_sign_min=5, petal_sign_max=5, petal_sign_rate=1.0):
            first = await sign_get_petal(msg)
            second = await sign_get_petal(msg)
            # 今日已签到时返回 0，余额保持不变。
            if first != 5 or second != 0:
                return False
            # 将签到记录的过期时间调整为过去，模拟跨越每日边界。
            stored = await StoredData.get(stored_key=store_key)
            quota = dict(stored.value[0])
            quota[msg.session_info.sender_union_id]["expired"] = 0
            stored.value = [quota]
            await stored.save(update_fields=["value"])
            third = await sign_get_petal(msg)

        actual = await SenderUnionInfo.get(union_id=msg.session_info.sender_union_id)
        return third == 5 and actual.petal == 10
    finally:
        await StoredData.filter(stored_key=f"{store_key}").delete()


async def _test_sign_is_shared_across_scenes():
    from akaribot.core.services.petal import sign_get_petal

    await TestDataFactory.ensure_sender(petal=0)
    msg = MockMessageSession("~test")
    await msg.async_init("~test")
    await _delete_store("Union|signedpetal")
    try:
        with mock_config(CoreConfig, enable_petal=True, petal_sign_min=5, petal_sign_max=5, petal_sign_rate=1.0):
            await _set_target_offset(msg, "+8")
            first = await sign_get_petal(msg)
            other = await _other_target_session(msg, "TEST|Console|petal_target_b", "+14")
            second = await sign_get_petal(other)
        # 同一账号在不同场景共用签到记录，避免因场景时区不同而重复签到。
        return first == 5 and second == 0
    finally:
        await _delete_store("Union|signedpetal")


async def _test_sign_target_offset_change_rolls():
    from akaribot.core.database.models import StoredData
    from akaribot.core.services.petal import sign_get_petal

    await TestDataFactory.ensure_sender(petal=0)
    msg = MockMessageSession("~test")
    await msg.async_init("~test")
    await _delete_store("Union|signedpetal")
    try:
        with mock_config(CoreConfig, enable_petal=True, petal_sign_min=5, petal_sign_max=5, petal_sign_rate=1.0):
            await _set_target_offset(msg, "+8")
            first = await sign_get_petal(msg)
            await _set_target_offset(msg, "+14")
            second = await sign_get_petal(msg)

            stored = await StoredData.get(stored_key="Union|signedpetal")
            quota = dict(stored.value[0])
            quota[msg.session_info.sender_union_id]["expired"] = 0
            stored.value = [quota]
            await stored.save(update_fields=["value"])
            third = await sign_get_petal(msg)

            stored = await StoredData.get(stored_key="Union|signedpetal")
            record = dict(stored.value[0])[msg.session_info.sender_union_id]
            rolled = 86000 < record["expired"] - time.time() <= 86500
            moved = record["offset"] == "+14"

            quota = dict(stored.value[0])
            quota[msg.session_info.sender_union_id]["expired"] = 0
            stored.value = [quota]
            await stored.save(update_fields=["value"])
            fourth = await sign_get_petal(msg)

            stored = await StoredData.get(stored_key="Union|signedpetal")
            stable_record = dict(stored.value[0])[msg.session_info.sender_union_id]
            stable_expiry = datetime.fromtimestamp(stable_record["expired"], tz=msg.session_info.tz)
            stable = (stable_expiry.hour, stable_expiry.minute, stable_expiry.second) == (0, 0, 0)

            quota = dict(stored.value[0])
            quota[msg.session_info.sender_union_id].pop("offset", None)
            quota[msg.session_info.sender_union_id]["expired"] = 0
            stored.value = [quota]
            await stored.save(update_fields=["value"])
            fifth = await sign_get_petal(msg)

            stored = await StoredData.get(stored_key="Union|signedpetal")
            legacy_record = dict(stored.value[0])[msg.session_info.sender_union_id]
            legacy_rolled = 86000 < legacy_record["expired"] - time.time() <= 86500

        return (
            first == 5
            and second == 0
            and third == 5
            and fourth == 5
            and fifth == 5
            and rolled
            and moved
            and stable
            and legacy_rolled
        )
    finally:
        await _delete_store("Union|signedpetal")


async def _test_gained_lost_limits_follow_target_offset():
    from akaribot.core.database.models import StoredData
    from akaribot.core.services.petal import gained_petal, lost_petal

    await TestDataFactory.ensure_sender(petal=10)
    msg = MockMessageSession("~test")
    await msg.async_init("~test")
    keys = ("Union|gainedpetal", "Union|lostpetal")
    for key in keys:
        await _delete_store(key)
    try:
        with mock_config(
            CoreConfig,
            enable_petal=True,
            enable_get_petal=True,
            petal_gained_limit=5,
            petal_lost_limit=5,
        ):
            await _set_target_offset(msg, "+5:30")
            await gained_petal(msg, 1)
            await lost_petal(msg, 1)

        for key in keys:
            stored = await StoredData.get(stored_key=key)
            record = dict(stored.value[0])[msg.session_info.sender_union_id]
            if record["offset"] != "+5:30":
                return False
            expiry = datetime.fromtimestamp(record["expired"], tz=msg.session_info.tz)
            if (expiry.hour, expiry.minute, expiry.second) != (0, 0, 0):
                return False
        return True
    finally:
        for key in keys:
            await _delete_store(key)


async def _test_petal_reset_runs_once_per_cycle():
    from akaribot.core.database.models import SenderUnionInfo, StoredData
    from akaribot.core.services.petal import PETAL_CYCLE_STORE_KEY, reset_petals_if_due

    sender = await TestDataFactory.ensure_sender(petal=10)

    try:
        await StoredData.filter(stored_key=PETAL_CYCLE_STORE_KEY).delete()
        with mock_config(CoreConfig, enable_petal=True, petal_keep_rate=0.2, petal_reset_crontab="0 0 1 * *"):
            first = await reset_petals_if_due()
            second = await reset_petals_if_due()
            # 模拟服务停止期间跨过周期边界，标记停留在上一周期时补充结算 1 次。
            stored = await StoredData.get(stored_key=PETAL_CYCLE_STORE_KEY)
            stored.value = [(core_now() - timedelta(days=1)).isoformat()]
            await stored.save(update_fields=["value"])
            third = await reset_petals_if_due()

        refreshed = await SenderUnionInfo.get(union_id=sender.union_id)
        return first >= 1 and second == 0 and third >= 1 and refreshed.petal == 0
    finally:
        await StoredData.filter(stored_key=PETAL_CYCLE_STORE_KEY).delete()


def _test_sample_uniform_sign():
    from akaribot.core.services.petal import _sample_uniform_sign

    with patch("akaribot.core.services.petal.Random.random", side_effect=[0.0, 0.999999, 0.5]):
        return (
            _sample_uniform_sign(2, 12) == 2 and _sample_uniform_sign(2, 12) == 12 and _sample_uniform_sign(5, 5) == 5
        )


def _test_sample_geometric_sign():
    from akaribot.core.services.petal import _sample_geometric_sign

    with mock_config(CoreConfig, petal_sign_rate=0.0):
        zero = _sample_geometric_sign(2, 12)
    with (
        mock_config(CoreConfig, petal_sign_rate=0.5),
        patch("akaribot.core.services.petal.Random.random", side_effect=[0.1, 0.9]),
    ):
        one_step = _sample_geometric_sign(2, 12)
    with mock_config(CoreConfig, petal_sign_rate=1.0):
        same_bounds = _sample_geometric_sign(5, 5)
    return zero == 2 and one_step == 3 and same_bounds == 5


def _test_sample_binomial_sign():
    from akaribot.core.services.petal import _sample_binomial_sign

    with mock_config(CoreConfig, petal_sign_rate=0.0):
        zero = _sample_binomial_sign(2, 12)
    with mock_config(CoreConfig, petal_sign_rate=1.0):
        one = _sample_binomial_sign(2, 12)
    with (
        mock_config(CoreConfig, petal_sign_rate=0.5),
        patch("akaribot.core.services.petal.Random.random", side_effect=[0.1, 0.6, 0.4]),
    ):
        trials = _sample_binomial_sign(2, 5)
    return zero == 2 and one == 12 and trials == 4


async def _test_sign_distribution_selection():
    from akaribot.core.services.petal import sign_get_petal

    await TestDataFactory.ensure_sender(petal=0)
    msg = MockMessageSession("~test")
    await msg.async_init("~test")

    async def sign_with(**overrides):
        await _delete_store("Union|signedpetal")
        config = dict(enable_petal=True, petal_sign_min=2, petal_sign_max=12)
        config.update(overrides)
        with mock_config(CoreConfig, **config):
            return await sign_get_petal(msg)

    try:
        with patch("akaribot.core.services.petal.Random.random", return_value=0.0):
            default = await sign_with()
            uniform = await sign_with(petal_sign_distribution="uniform")
            uniform_alias = await sign_with(petal_sign_distribution="U")
            binomial_alias = await sign_with(petal_sign_distribution="B", petal_sign_rate=1.0)
            binomial = await sign_with(petal_sign_distribution="binomial", petal_sign_rate=1.0)
            unknown = await sign_with(petal_sign_distribution="unknown", petal_sign_rate=1.0)
        with patch("akaribot.core.services.petal.Random.random", side_effect=[0.1, 0.9]):
            geometric_alias = await sign_with(petal_sign_distribution="G", petal_sign_rate=0.5)
        with patch("akaribot.core.services.petal.Random.random", side_effect=[0.1, 0.9]):
            geometry = await sign_with(petal_sign_distribution="geometry", petal_sign_rate=0.5)
        return (
            default == 2
            and uniform == 2
            and uniform_alias == 2
            and binomial_alias == 12
            and binomial == 12
            and unknown == 2
            and geometric_alias == 3
            and geometry == 3
        )
    finally:
        await _delete_store("Union|signedpetal")


@func_case
async def test_petal(tester: Tester):
    """akaribot.core.services.petal 花瓣系统测试"""
    await tester.test(_test_cost_petal_insufficient_with_mock, "cost_petal 花瓣不足模拟测试")
    await tester.test(_test_sample_uniform_sign, "均匀分布采样测试")
    await tester.test(_test_sample_geometric_sign, "几何分布采样测试")
    await tester.test(_test_sample_binomial_sign, "二项分布采样测试")
    await tester.test(_test_petal_session_balance_stays_in_sync, "花瓣变更后会话余额同步测试")
    await tester.test(_test_sign_petal_once_per_day, "签到每日仅 1 次且跨日重置测试")
    await tester.test(_test_sign_distribution_selection, "签到分布选择测试")
    await tester.test(_test_sign_is_shared_across_scenes, "签到记录跨场景共享")
    await tester.test(_test_sign_target_offset_change_rolls, "修改场景时区后首个周期按 24 小时滚动")
    await tester.test(_test_gained_lost_limits_follow_target_offset, "获取与失去上限按场景时区刷新")
    await tester.test(_test_petal_reset_runs_once_per_cycle, "花瓣周期结算每周期仅 1 次测试")

    return tester
