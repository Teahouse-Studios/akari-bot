"""akaribot.core.builtins.session 会话系统单元测试。"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from akaribot.core.builtins.session.context import ContextManager
from akaribot.core.builtins.session.features import Features
from akaribot.core.builtins.session.info import SessionInfo
from akaribot.core.builtins.session.lock import ExecutionLockList
from akaribot.core.builtins.session.tasks import SessionTaskManager
from akaribot.core.constants import SessionContextUnavailable
from akaribot.core.database.models import SenderUnionInfo, TargetUnionBind, TargetUnionInfo
from akaribot.core.logger import Logger
from akaribot.core.queue.contracts import PlatformAPI
from akaribot.core.queue.errors import RpcRemoteError
from akaribot.testing import func_case, Tester
from akaribot.testing.mock.session import MockMessageSession
from akaribot.testing.timing import TIME_SCALE


async def _wait_until(predicate, timeout: float | None = None) -> bool:
    deadline = asyncio.get_running_loop().time() + (timeout if timeout is not None else 5 * TIME_SCALE)
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.001)
    return bool(predicate())


async def _make_held_session(
    target_id: str,
    sender_id: str,
    client_name: str,
    *,
    reply_id: str | None = None,
):
    from akaribot.core.builtins.session.internal import MessageSession

    class HeldSession(MessageSession):
        hold_calls = 0
        release_calls = 0

        async def hold(self):
            self.hold_calls += 1

        async def release(self):
            self.release_calls += 1

    return HeldSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from=f"{client_name}|Group",
            client_name=client_name,
            sender_id=sender_id,
            sender_from=client_name,
            reply_id=reply_id,
        )
    )


async def _test_features_inject_action_text():
    try:
        session_info = await SessionInfo.assign(
            target_id="TEST|Group|action_text",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|1",
            features=Features(support_action_text=True),
        )
        return session_info.support_action_text is True
    except Exception:
        return False


async def _test_check_bot_state_records_session_info():
    from akaribot.core.builtins.session.bot_state import BotState
    from akaribot.core.builtins.session.internal import MessageSession

    session_info = await SessionInfo.assign(
        target_id="TEST|Group|bot-state",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|1",
    )
    session = MessageSession(session_info)
    state = BotState(can_send_messages=True)
    with patch.object(PlatformAPI, "check_bot_state", new=AsyncMock(return_value=state)):
        result = await session.check_bot_state()
    return result is state and session_info.bot_state is state


async def _test_release_context_tolerates_prior_platform_cleanup():
    session_id = "session-release-after-platform-cleanup"
    session = SimpleNamespace(session_id=session_id)
    ContextManager.context[session_id] = object()
    ContextManager.context_marks_hold[session_id] = 1
    ContextManager.context.pop(session_id)
    try:
        ContextManager.release_context(session)
        return session_id not in ContextManager.context_marks_hold
    except KeyError:
        return False
    finally:
        ContextManager.context.pop(session_id, None)
        ContextManager.context_marks_hold.pop(session_id, None)


async def _test_context_manager_typing_lifecycle():
    class _TestContextManager(ContextManager):
        context = {}
        typing_flags = {}
        typing_tasks = {}

        @classmethod
        async def check_native_permission(cls, session_info, user_id=None):
            return False

        @classmethod
        async def check_bot_state(cls, session_info):
            raise NotImplementedError

        @classmethod
        async def send_message(cls, session_info, message, quote=True):
            return []

        @classmethod
        async def send_private_msg(cls, session_info, user_id, message):
            return []

        @classmethod
        async def delete_message(cls, session_info, message_id, reason=None):
            return None

        @classmethod
        async def restrict_member(cls, session_info, user_id, duration=None, reason=None):
            return None

        @classmethod
        async def unrestrict_member(cls, session_info, user_id):
            return None

        @classmethod
        async def kick_member(cls, session_info, user_id, reason=None):
            return None

        @classmethod
        async def ban_member(cls, session_info, user_id, reason=None):
            return None

        @classmethod
        async def unban_member(cls, session_info, user_id):
            return None

        @classmethod
        async def grant_permission_group(cls, session_info, user_id, permission_group_id, reason=None):
            return None

        @classmethod
        async def revoke_permission_group(cls, session_info, user_id, permission_group_id, reason=None):
            return None

        @classmethod
        async def add_reaction(cls, session_info, message_id, emoji):
            return None

        @classmethod
        async def remove_reaction(cls, session_info, message_id, emoji):
            return None

        @classmethod
        async def start_typing(cls, session_info):
            await super().start_typing(session_info)

        @classmethod
        async def end_typing(cls, session_info):
            await super().end_typing(session_info)

        @classmethod
        async def error_signal(cls, session_info):
            return None

    missing = SimpleNamespace(session_id="missing-typing-session")
    active = SimpleNamespace(session_id="active-typing-session")
    _TestContextManager.context[active.session_id] = object()
    try:
        before_tasks = set(asyncio.all_tasks())
        try:
            await _TestContextManager.start_typing(missing)
        except ValueError as exc:
            if str(exc) != "Session not found in context":
                return False
        else:
            return False
        if (
            missing.session_id in _TestContextManager.typing_flags
            or missing.session_id in _TestContextManager.typing_tasks
            or set(asyncio.all_tasks()) != before_tasks
        ):
            return False

        try:
            await _TestContextManager.end_typing(missing)
        except ValueError as exc:
            if str(exc) != "Session not found in context":
                return False
        else:
            return False

        await _TestContextManager.start_typing(active)
        first_flag = _TestContextManager.typing_flags.get(active.session_id)
        first_task = _TestContextManager.typing_tasks.get(active.session_id)
        if first_flag is None or first_task is None or first_task.done():
            return False

        await _TestContextManager.start_typing(active)
        second_flag = _TestContextManager.typing_flags.get(active.session_id)
        second_task = _TestContextManager.typing_tasks.get(active.session_id)
        if (
            not first_flag.is_set()
            or not first_task.done()
            or second_flag is None
            or second_task is None
            or second_flag is first_flag
            or second_task is first_task
            or second_task.done()
        ):
            return False

        await _TestContextManager.end_typing(active)
        return (
            second_flag.is_set()
            and second_task.done()
            and active.session_id not in _TestContextManager.typing_flags
            and active.session_id not in _TestContextManager.typing_tasks
        )
    finally:
        for task in list(_TestContextManager.typing_tasks.values()):
            task.cancel()
        if _TestContextManager.typing_tasks:
            await asyncio.gather(*_TestContextManager.typing_tasks.values(), return_exceptions=True)
        _TestContextManager.context.clear()
        _TestContextManager.typing_flags.clear()
        _TestContextManager.typing_tasks.clear()


async def _test_hold_normalizes_remote_context_unavailable():
    from akaribot.core.builtins.session.internal import MessageSession

    session = MessageSession(
        SessionInfo(
            target_id="TEST|Group|hold-unavailable",
            target_from="TEST|Group",
            client_name="TEST",
        )
    )
    for remote_type in (SessionContextUnavailable.__name__, ValueError.__name__):
        remote_error = RpcRemoteError(
            "Session not found in context",
            remote_type=remote_type,
        )
        with patch.object(PlatformAPI, "hold_context", new=AsyncMock(side_effect=remote_error)):
            try:
                await session.hold()
            except SessionContextUnavailable:
                continue
            return False

    unexpected = RpcRemoteError("Session not found in context", remote_type="RuntimeError")
    with patch.object(PlatformAPI, "hold_context", new=AsyncMock(side_effect=unexpected)):
        try:
            await session.hold()
        except SessionContextUnavailable:
            return False
        except RpcRemoteError as exc:
            return exc is unexpected
    return False


async def _test_session_refresh_updates_derived_union_state():
    target_id = "TEST|Group|refresh-derived-state"
    sender_id = "TEST|refresh-derived-state"
    session_info = await SessionInfo.assign(
        target_id=target_id,
        target_from="TEST|Group",
        client_name="TEST",
        sender_id=sender_id,
        prefixes=["/"],
    )
    target = await TargetUnionInfo.get_by_target_id(target_id)
    sender = await SenderUnionInfo.get_by_sender_id(sender_id)
    target.locale = "en_us"
    target.muted = True
    target.modules = ["refresh-module"]
    target.banned_users = [sender.union_id]
    target.custom_admins = [sender.union_id]
    target.target_data = {
        **target.target_data,
        "command_prefix": ["!"],
        "timezone_offset": "+8",
        "invalid_module_prompt": False,
    }
    sender.superuser = True
    sender.petal = 42
    sender.sender_data = {**sender.sender_data, "typing_prompt": False}
    await target.save(update_fields=["locale", "muted", "modules", "banned_users", "custom_admins", "target_data"])
    await sender.save(update_fields=["superuser", "petal", "sender_data"])
    await TargetUnionBind.filter(target_id=target_id).update(channel_id=7)

    await session_info.refresh_info()
    return (
        session_info.superuser
        and session_info.petal == 42
        and session_info.banned_users == [sender.union_id]
        and session_info.custom_admins == [sender.union_id]
        and session_info.muted is True
        and session_info.locale.locale == "en_us"
        and session_info.platform_prefixes == ["/"]
        and session_info.prefixes[:2] == ["/", "!"]
        and session_info._tz_offset == "+8"
        and session_info.timezone_offset.total_seconds() == 8 * 3600
        and session_info.enabled_modules == ["refresh-module"]
        and session_info.target_channel_id == 7
        and not session_info.typing_prompt_enabled
        and not session_info.invalid_module_prompt_enabled
    )


async def _test_session_refresh_does_not_recreate_deleted_unions():
    sender_target_id = "TEST|Group|refresh-deleted-sender"
    sender_id = "TEST|refresh-deleted-sender"
    target_target_id = "TEST|Group|refresh-deleted-target"
    target_sender_id = "TEST|refresh-deleted-target"

    sender_session = await SessionInfo.assign(
        target_id=sender_target_id,
        target_from="TEST|Group",
        client_name="TEST",
        sender_id=sender_id,
    )
    target_session = await SessionInfo.assign(
        target_id=target_target_id,
        target_from="TEST|Group",
        client_name="TEST",
        sender_id=target_sender_id,
    )

    try:
        await sender_session.sender_union_info.delete_union()
        try:
            await sender_session.refresh_info()
        except ValueError as exc:
            sender_failed_closed = "SenderUnionInfo not found" in str(exc)
        else:
            sender_failed_closed = False

        await target_session.target_union_info.delete_union()
        try:
            await target_session.refresh_info()
        except ValueError as exc:
            target_failed_closed = "TargetUnionInfo not found" in str(exc)
        else:
            target_failed_closed = False

        return (
            sender_failed_closed
            and target_failed_closed
            and await SenderUnionInfo.get_by_sender_id(sender_id, create=False) is None
            and await TargetUnionInfo.get_by_target_id(target_target_id, create=False) is None
        )
    finally:
        for model, platform_id in (
            (SenderUnionInfo, sender_id),
            (TargetUnionInfo, sender_target_id),
            (SenderUnionInfo, target_sender_id),
            (TargetUnionInfo, target_target_id),
        ):
            union = await model.resolve_union(platform_id, create=False)
            if union:
                await union.delete_union()


async def _test_lock_add_remove():
    try:
        msg = MockMessageSession("~test")
        await msg.async_init("~test")

        if ExecutionLockList.check(msg):
            return False

        ExecutionLockList.add(msg)
        if not ExecutionLockList.check(msg):
            return False

        ExecutionLockList.remove(msg)
        if ExecutionLockList.check(msg):
            return False

        return True
    except Exception:
        return False


async def _make_lock_contenders(sender_id: str):
    first = MockMessageSession("~test")
    await first.async_init("~test")
    first.session_info = await first.session_info.__class__.assign(
        target_id="TEST|Console|0",
        client_name="TEST",
        target_from="TEST",
        sender_id=sender_id,
        sender_from="TEST",
        sender_name="TEST",
    )
    second = MockMessageSession("~test")
    second.session_info = await first.session_info.__class__.assign(
        target_id="TEST|Console|0",
        client_name="TEST",
        target_from="TEST",
        sender_id=sender_id,
        sender_from="TEST",
        sender_name="TEST2",
    )
    return first, second


async def _test_lock_expires_after_timeout():
    from akaribot.core.builtins.session.lock import LOCK_TIMEOUT

    owner, contender = await _make_lock_contenders("TEST|lock-timeout")
    ExecutionLockList._list.clear()
    ExecutionLockList._acquired_at.clear()
    ExecutionLockList._reservations.clear()
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        if await ExecutionLockList.acquire(contender):
            return False
        token = ExecutionLockList.state(owner).lock_token
        # 回拨获取时间以模拟持有超过 LOCK_TIMEOUT，无需真实等待。
        ExecutionLockList._acquired_at[token] = time.monotonic() - LOCK_TIMEOUT - 1
        return await ExecutionLockList.acquire(contender)
    finally:
        ExecutionLockList.remove(contender)
        ExecutionLockList.remove(owner)
        ExecutionLockList._list.clear()
        ExecutionLockList._acquired_at.clear()
        ExecutionLockList._reservations.clear()


async def _test_waiting_acquire_wakes_on_lease_expiry():
    owner, contender = await _make_lock_contenders("TEST|lock-timeout-wait")
    ExecutionLockList._list.clear()
    ExecutionLockList._acquired_at.clear()
    ExecutionLockList._reservations.clear()
    try:
        with patch("akaribot.core.builtins.session.lock.LOCK_TIMEOUT", 0.05):
            if not await ExecutionLockList.acquire(owner):
                return False
            return await asyncio.wait_for(ExecutionLockList.acquire(contender, wait=True), timeout=1 * TIME_SCALE)
    finally:
        ExecutionLockList.remove(contender)
        ExecutionLockList.remove(owner)
        ExecutionLockList._list.clear()
        ExecutionLockList._acquired_at.clear()
        ExecutionLockList._reservations.clear()


async def _test_lock_shared_by_bound_identities():
    try:
        first = MockMessageSession("~test")
        await first.async_init("~test")
        await first.session_info.sender_union_info.bind_id("TEST|bound-lock")

        second = MockMessageSession("~test")
        second.session_info = await first.session_info.__class__.assign(
            target_id="TEST|Console|0",
            client_name="TEST",
            target_from="TEST",
            sender_id="TEST|bound-lock",
            sender_from="TEST",
            sender_name="TEST2",
        )

        ExecutionLockList.add(first)
        locked = ExecutionLockList.check(second)
        ExecutionLockList.remove(first)
        return locked and not ExecutionLockList.check(second)
    except Exception:
        ExecutionLockList._list.clear()
        return False


async def _test_lock_non_owner_cannot_release():
    owner = MockMessageSession("~test")
    await owner.async_init("~test")
    await owner.session_info.sender_union_info.bind_id("TEST|lock-contender")

    contender = MockMessageSession("~test")
    contender.session_info = await owner.session_info.__class__.assign(
        target_id="TEST|Console|0",
        client_name="TEST",
        target_from="TEST",
        sender_id="TEST|lock-contender",
        sender_from="TEST",
        sender_name="TEST2",
    )

    ExecutionLockList._list.clear()
    try:
        ExecutionLockList.add(owner)
        ExecutionLockList.remove(contender)
        return ExecutionLockList.check(owner) and ExecutionLockList.check(contender)
    finally:
        ExecutionLockList.remove(owner)
        ExecutionLockList._list.clear()


async def _test_old_owner_cannot_release_reacquired_lock():
    first = MockMessageSession("~test")
    await first.async_init("~test")
    await first.session_info.sender_union_info.bind_id("TEST|lock-reacquired")

    second = MockMessageSession("~test")
    second.session_info = await first.session_info.__class__.assign(
        target_id="TEST|Console|0",
        client_name="TEST",
        target_from="TEST",
        sender_id="TEST|lock-reacquired",
        sender_from="TEST",
        sender_name="TEST2",
    )

    ExecutionLockList._list.clear()
    try:
        ExecutionLockList.add(first)
        ExecutionLockList.remove(first)
        ExecutionLockList.add(second)
        ExecutionLockList.remove(first)
        return ExecutionLockList.check(second)
    finally:
        ExecutionLockList.remove(second)
        ExecutionLockList._list.clear()


async def _test_lock_detects_union_merge_by_physical_bindings():
    from akaribot.core.builtins.session.internal import MessageSession

    first_sender = "TEST|lock-merge-first"
    second_sender = "TEST|lock-merge-second"
    target_id = "TEST|Group|lock-merge"
    first_info = await SessionInfo.assign(
        target_id=target_id,
        target_from="TEST|Group",
        client_name="TEST",
        sender_id=first_sender,
        sender_from="TEST",
    )
    second_info = await SessionInfo.assign(
        target_id=target_id,
        target_from="TEST|Group",
        client_name="TEST",
        sender_id=second_sender,
        sender_from="TEST",
    )
    owner = MessageSession(first_info)
    contender = MessageSession(second_info)
    ExecutionLockList._list.clear()
    merged = None
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        merged = await first_info.sender_union_info.merge_union(second_info.sender_union_info)
        if merged is None:
            return False
        await contender.session_info.refresh_info()
        return await ExecutionLockList.is_locked(contender) and not await ExecutionLockList.acquire(contender)
    finally:
        ExecutionLockList.remove(owner)
        ExecutionLockList.remove(contender)
        ExecutionLockList._list.clear()
        if merged:
            await merged.delete_union()
        target = await TargetUnionInfo.get_by_target_id(target_id, create=False)
        if target:
            await target.delete_union()


async def _test_wait_resume_reacquires_after_competing_command():
    from akaribot.core.builtins.session.internal import MessageSession

    class WaitSession(MessageSession):
        async def end_typing(self):
            return None

        async def hold(self):
            return None

        async def release(self):
            return None

    session_info = await SessionInfo.assign(
        target_id="TEST|Group|wait-reacquire",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|wait-reacquire",
        sender_from="TEST",
    )
    owner = WaitSession(session_info)
    contender = MessageSession(
        await SessionInfo.assign(
            target_id=session_info.target_id,
            target_from=session_info.target_from,
            client_name=session_info.client_name,
            sender_id=session_info.sender_id,
            sender_from=session_info.sender_from,
        )
    )
    incoming = WaitSession(
        await SessionInfo.assign(
            target_id=session_info.target_id,
            target_from=session_info.target_from,
            client_name=session_info.client_name,
            sender_id=session_info.sender_id,
            sender_from=session_info.sender_from,
        )
    )
    SessionTaskManager._task_list.clear()
    ExecutionLockList._list.clear()
    wait_task = None
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        wait_task = asyncio.create_task(owner.wait_next_message(timeout=1 * TIME_SCALE))
        if not await _wait_until(lambda: bool(SessionTaskManager.get()) and not ExecutionLockList.check(owner)):
            return False

        if not await ExecutionLockList.acquire(contender):
            return False
        if not await SessionTaskManager.check(incoming):
            return False
        await asyncio.sleep(0)
        if wait_task.done():
            return False

        ExecutionLockList.remove(contender)
        result = await asyncio.wait_for(wait_task, timeout=0.5 * TIME_SCALE)
        return result is incoming and ExecutionLockList.check(owner) and not SessionTaskManager.get()
    finally:
        if wait_task and not wait_task.done():
            wait_task.cancel()
            try:
                await wait_task
            except asyncio.CancelledError:
                pass
        ExecutionLockList.remove(owner)
        ExecutionLockList.remove(contender)
        ExecutionLockList._list.clear()
        SessionTaskManager._task_list.clear()


async def _test_cancelled_wait_leaves_no_task_or_lease():
    from akaribot.core.builtins.session.internal import MessageSession

    class WaitSession(MessageSession):
        async def end_typing(self):
            return None

    msg = WaitSession(
        await SessionInfo.assign(
            target_id="TEST|Group|wait-cancel-cleanup",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|wait-cancel-cleanup",
            sender_from="TEST",
        )
    )
    SessionTaskManager._task_list.clear()
    ExecutionLockList._list.clear()
    task = None
    try:
        if not await ExecutionLockList.acquire(msg):
            return False
        task = asyncio.create_task(msg.wait_next_message(timeout=None))
        if not await _wait_until(lambda: bool(SessionTaskManager.get()) and not ExecutionLockList.check(msg)):
            return False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return not SessionTaskManager.get() and not ExecutionLockList.get()
    finally:
        if task and not task.done():
            task.cancel()
        ExecutionLockList.remove(msg)
        ExecutionLockList._list.clear()
        SessionTaskManager._task_list.clear()


async def _test_execution_lock_state_does_not_survive_session_serialization():
    from akaribot.core.builtins.converter import converter
    from akaribot.core.builtins.session.internal import MessageSession

    owner = MessageSession(
        await SessionInfo.assign(
            target_id="TEST|Group|lock-serialization",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|lock-serialization",
            sender_from="TEST",
        )
    )
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        copied_info = converter.structure(converter.unstructure(owner.session_info), SessionInfo)
        copied = MessageSession(copied_info)
        copied_removed = ExecutionLockList.remove(copied)
        return (
            not copied_removed
            and ExecutionLockList.check(owner)
            and ExecutionLockList.state(owner).lock_token is not None
            and ExecutionLockList.state(copied).lock_token is None
        )
    finally:
        ExecutionLockList.remove(owner)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()


async def _test_partial_overlap_merge_reservations_do_not_deadlock():
    from akaribot.core.builtins.session.internal import MessageSession

    first = MessageSession(
        await SessionInfo.assign(
            target_id="TEST|Group|partial-reservation",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|partial-reservation-a",
            sender_from="TEST",
        )
    )
    second = MessageSession(
        await SessionInfo.assign(
            target_id="TEST|Group|partial-reservation",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|partial-reservation-c",
            sender_from="TEST",
        )
    )
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    try:
        if not await ExecutionLockList.acquire(first) or not await ExecutionLockList.acquire(second):
            return False
        if not await ExecutionLockList.reserve(first, {"TEST|shared-reservation"}):
            return False
        second_reserved = await asyncio.wait_for(
            ExecutionLockList.reserve(second, {"TEST|shared-reservation"}),
            timeout=0.2 * TIME_SCALE,
        )
        first_token = ExecutionLockList.state(first).lock_token
        return (
            not second_reserved
            and first_token in ExecutionLockList._reservations
            and ExecutionLockList.check(first)
            and ExecutionLockList.state(second).lock_token is None
            and ExecutionLockList.count() == 1
        )
    finally:
        ExecutionLockList.remove(first)
        ExecutionLockList.remove(second)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()


async def _test_active_sender_leases_are_barriered_before_merge():
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.modules.core.common_tools._union_merge import (
        apply_sender_merge,
        plan_sender_merge,
        reserve_sender_merge,
    )

    target_id = "TEST|Group|active-sender-merge-barrier"
    first_id = "TEST|active-sender-merge-first"
    second_id = "TEST|active-sender-merge-second"
    first = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=first_id,
            sender_from="TEST",
        )
    )
    merge_command = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=second_id,
            sender_from="TEST",
        )
    )
    first_contender = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=first_id,
            sender_from="TEST",
        )
    )
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    reserve_task = None
    merged = None
    try:
        if not await ExecutionLockList.acquire(first) or not await ExecutionLockList.acquire(merge_command):
            return False
        plan = await plan_sender_merge(
            first.session_info.sender_union_info, merge_command.session_info.sender_union_info
        )
        reserve_task = asyncio.create_task(reserve_sender_merge(merge_command, plan))
        if not await _wait_until(lambda: bool(ExecutionLockList._reservations)):
            return False
        if reserve_task.done() or await ExecutionLockList.acquire(first_contender):
            return False

        ExecutionLockList.remove(first)
        reserved_plan = await asyncio.wait_for(reserve_task, timeout=10)
        with patch("akaribot.modules.core.common_tools._union_merge.write_merge_log"):
            merged = await apply_sender_merge(reserved_plan, set(), merge_command)
        keys = ExecutionLockList.get()
        return (
            merged is not None
            and first_id in keys
            and second_id in keys
            and merged.union_id in keys
            and ExecutionLockList.count() == 1
            and not ExecutionLockList._reservations
        )
    finally:
        if reserve_task and not reserve_task.done():
            reserve_task.cancel()
            try:
                await reserve_task
            except asyncio.CancelledError:
                pass
        ExecutionLockList.remove(first)
        ExecutionLockList.remove(merge_command)
        ExecutionLockList.remove(first_contender)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()
        if merged:
            await merged.delete_union()
        target = await TargetUnionInfo.get_by_target_id(target_id, create=False)
        if target:
            await target.delete_union()


async def _test_cross_user_wait_result_keeps_root_lock_subject():
    from akaribot.core.builtins.session.internal import MessageSession

    class LifecycleSession(MessageSession):
        hold_calls = 0
        release_calls = 0

        async def end_typing(self):
            return None

        async def hold(self):
            self.hold_calls += 1

        async def release(self):
            self.release_calls += 1

    target_id = "TEST|Group|cross-user-wait-subject"
    owner = LifecycleSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|cross-user-owner",
            sender_from="TEST",
        )
    )
    incoming = LifecycleSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|cross-user-responder",
            sender_from="TEST",
        )
    )
    owner_contender = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=owner.session_info.sender_id,
            sender_from="TEST",
        )
    )
    responder_contender = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=incoming.session_info.sender_id,
            sender_from="TEST",
        )
    )
    SessionTaskManager._task_list.clear()
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    wait_task = None
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        wait_task = asyncio.create_task(owner.wait_anyone(timeout=1 * TIME_SCALE))
        if not await _wait_until(lambda: bool(SessionTaskManager.get()) and not ExecutionLockList.check(owner)):
            return False

        if not await SessionTaskManager.check(incoming):
            return False
        result = await asyncio.wait_for(wait_task, timeout=0.5 * TIME_SCALE)
        await result.sleep(0)
        keys = ExecutionLockList.get()
        owner_is_serialized = not await ExecutionLockList.acquire(owner_contender)
        responder_is_free = await ExecutionLockList.acquire(responder_contender)
        await owner.release_execution_resources()
        return (
            result is incoming
            and owner.session_info.sender_id in keys
            and incoming.session_info.sender_id not in keys
            and owner_is_serialized
            and responder_is_free
            and incoming.hold_calls == 1
            and incoming.release_calls == 1
        )
    finally:
        if wait_task and not wait_task.done():
            wait_task.cancel()
            try:
                await wait_task
            except asyncio.CancelledError:
                pass
        ExecutionLockList.remove(owner)
        ExecutionLockList.remove(owner_contender)
        ExecutionLockList.remove(responder_contender)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()
        SessionTaskManager._task_list.clear()


async def _test_wait_result_session_releases_shared_lease():
    from akaribot.core.builtins.session.internal import MessageSession

    class WaitSession(MessageSession):
        async def send_message(self, *args, **kwargs):
            return type("Sent", (), {"message_id": ["nested-wait-prompt"]})()

        async def hold(self):
            return None

        async def release(self):
            return None

        async def end_typing(self):
            return None

    async def make(reply_id=None):
        return WaitSession(
            await SessionInfo.assign(
                target_id="TEST|Group|nested-wait-lease",
                target_from="TEST|Group",
                client_name="TEST",
                sender_id="TEST|nested-wait-owner",
                sender_from="TEST",
                reply_id=reply_id,
                features=Features(support_quote=True),
            )
        )

    owner = await make()
    responder = await make()
    contender = await make()
    reply = await make("nested-wait-prompt")
    SessionTaskManager._task_list.clear()
    ExecutionLockList._list.clear()
    ExecutionLockList._acquired_at.clear()
    ExecutionLockList._reservations.clear()
    first_wait = None
    second_wait = None
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        first_wait = asyncio.create_task(owner.wait_next_message(timeout=1 * TIME_SCALE))
        if not await _wait_until(lambda: bool(SessionTaskManager.get()) and not ExecutionLockList.check(owner)):
            return False
        if not await SessionTaskManager.check(responder):
            return False
        result = await asyncio.wait_for(first_wait, timeout=0.5 * TIME_SCALE)
        if not ExecutionLockList.check(owner):
            return False
        # 后续流程在等待结果会话上再次等待时，必须释放根命令持有的同一租约，
        # 否则等待期间的并发命令会被误判定为正在执行。
        second_wait = asyncio.create_task(result.wait_reply("prompt", timeout=1 * TIME_SCALE))
        if not await _wait_until(lambda: bool(SessionTaskManager.get())):
            return False
        if ExecutionLockList.check(owner):
            return False
        released = await ExecutionLockList.acquire(contender)
        ExecutionLockList.remove(contender)
        if not released:
            return False
        if not await SessionTaskManager.check(reply):
            return False
        second_result = await asyncio.wait_for(second_wait, timeout=0.5 * TIME_SCALE)
        return second_result is reply and ExecutionLockList.check(owner)
    finally:
        for task in (second_wait, first_wait):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        ExecutionLockList.remove(owner)
        ExecutionLockList.remove(contender)
        ExecutionLockList._list.clear()
        ExecutionLockList._acquired_at.clear()
        ExecutionLockList._reservations.clear()
        SessionTaskManager._task_list.clear()


async def _test_wait_result_unknown_command_cleans_up_shared_lease():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.parser.message import parser
    from akaribot.core.builtins.session.internal import MessageSession

    class WaitSession(MessageSession):
        async def hold(self):
            return None

        async def release(self):
            return None

        async def end_typing(self):
            return None

    async def make(text: str):
        return WaitSession(
            await SessionInfo.assign(
                target_id="TEST|Group|wait-result-unknown-command",
                target_from="TEST|Group",
                client_name="TEST",
                sender_id="TEST|wait-result-unknown-command",
                sender_from="TEST",
                messages=MessageChain.assign(text),
            )
        )

    owner = await make("")
    incoming = await make("~zzzzzzzzzzzzzzzz")
    ExecutionLockList._list.clear()
    ExecutionLockList._acquired_at.clear()
    ExecutionLockList._reservations.clear()
    try:
        owner._share_execution_state(incoming)
        if not await ExecutionLockList.acquire(owner):
            return False
        ExecutionLockList.remove(owner)
        await parser(incoming)
        return not ExecutionLockList._list and ExecutionLockList.state(owner).lock_token is None
    finally:
        ExecutionLockList.remove(owner)
        ExecutionLockList.remove(incoming)
        ExecutionLockList._list.clear()
        ExecutionLockList._acquired_at.clear()
        ExecutionLockList._reservations.clear()
        SessionTaskManager._task_list.clear()


async def _test_wait_result_context_release_retries_once():
    from akaribot.core.builtins.session.internal import MessageSession

    class RetryReleaseSession(MessageSession):
        release_calls = 0

        async def release(self):
            self.release_calls += 1
            if self.release_calls == 1:
                raise RuntimeError("transient release failure")

    class SuccessfulReleaseSession(MessageSession):
        release_calls = 0

        async def release(self):
            self.release_calls += 1

    root = MessageSession(
        await SessionInfo.assign(
            target_id="TEST|Group|context-release-retry",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|context-release-retry",
            sender_from="TEST",
        )
    )
    retrying = RetryReleaseSession(root.session_info)
    successful = SuccessfulReleaseSession(root.session_info)
    root._adopt_wait_result(retrying)
    root._adopt_wait_result(successful)
    await root.release_execution_resources()
    return (
        retrying.release_calls == 2
        and successful.release_calls == 1
        and not ExecutionLockList.state(root).held_contexts
    )


async def _test_wait_confirm_can_preserve_merge_barrier():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.session.internal import MessageSession

    class IncomingSession(MessageSession):
        hold_calls = 0
        release_calls = 0

        async def hold(self):
            self.hold_calls += 1

        async def release(self):
            self.release_calls += 1

    incoming = IncomingSession(
        await SessionInfo.assign(
            target_id="TEST|Group|preserve-merge-barrier",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|preserve-merge-barrier",
            sender_from="TEST",
            messages=MessageChain.assign("是"),
        )
    )

    class PromptSession(MessageSession):
        lock_seen_during_send = False

        async def send_message(self, *args, **kwargs):
            self.lock_seen_during_send = ExecutionLockList.check(self)
            await SessionTaskManager.check(incoming)
            return type("Sent", (), {"message_id": ["prompt"]})()

        async def end_typing(self):
            return None

    owner = PromptSession(
        await SessionInfo.assign(
            target_id=incoming.session_info.target_id,
            target_from=incoming.session_info.target_from,
            client_name=incoming.session_info.client_name,
            sender_id=incoming.session_info.sender_id,
            sender_from=incoming.session_info.sender_from,
        )
    )
    SessionTaskManager._task_list.clear()
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        confirmed = await owner.wait_confirm(
            "prompt",
            delete=False,
            timeout=0.5 * TIME_SCALE,
            release_execution_lock=False,
        )
        lock_still_owned = ExecutionLockList.check(owner)
        await owner.release_execution_resources()
        return (
            confirmed
            and owner.lock_seen_during_send
            and lock_still_owned
            and incoming.hold_calls == 1
            and incoming.release_calls == 1
        )
    finally:
        ExecutionLockList.remove(owner)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()
        SessionTaskManager._task_list.clear()


async def _test_parser_wait_result_keeps_root_merge_barrier():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.parser.message import parser
    from akaribot.core.builtins.session.internal import MessageSession

    class IncomingSession(MessageSession):
        hold_calls = 0
        release_calls = 0

        async def hold(self):
            self.hold_calls += 1

        async def release(self):
            self.release_calls += 1

    target_id = "TEST|Group|parser-preserve-merge-barrier"
    sender_id = "TEST|parser-preserve-merge-barrier"
    owner = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
        )
    )
    incoming = IncomingSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
            messages=MessageChain.assign("是"),
        )
    )
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        if not await ExecutionLockList.reserve(owner, {"TEST|merge-peer"}):
            return False
        token = ExecutionLockList.state(owner).lock_token
        SessionTaskManager.add_task(owner, flag, timeout=60)

        await parser(incoming)

        result = SessionTaskManager.get_result(owner)
        lease_intact = (
            token is not None
            and ExecutionLockList.state(owner).lock_token == token
            and token in ExecutionLockList._list
            and token in ExecutionLockList._reservations
        )
        await owner.release_execution_resources()
        return (
            flag.is_set()
            and result is incoming
            and incoming._execution_state is owner._execution_state
            and not incoming._execution_state_owner
            and lease_intact
            and incoming.hold_calls == 1
            and incoming.release_calls == 1
        )
    finally:
        SessionTaskManager.remove_task(owner)
        ExecutionLockList.remove(owner)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()
        SessionTaskManager._task_list.clear()


async def _test_inactive_wait_releases_context_acquired_during_hold():
    from akaribot.core.builtins.session.internal import MessageSession

    class BlockingHoldSession(MessageSession):
        hold_started = asyncio.Event()
        allow_hold = asyncio.Event()
        release_calls = 0

        async def hold(self):
            self.hold_started.set()
            await self.allow_hold.wait()

        async def release(self):
            self.release_calls += 1

    waiting = MessageSession(
        await SessionInfo.assign(
            target_id="TEST|Group|inactive-hold",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|inactive-hold",
            sender_from="TEST",
        )
    )
    incoming = BlockingHoldSession(waiting.session_info)
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(waiting, flag, timeout=60)
    check_task = asyncio.create_task(SessionTaskManager.check(incoming))
    try:
        await asyncio.wait_for(incoming.hold_started.wait(), timeout=0.5 * TIME_SCALE)
        task_info = SessionTaskManager.remove_task(waiting)
        incoming.allow_hold.set()
        handled = await asyncio.wait_for(check_task, timeout=0.5 * TIME_SCALE)
        return (
            not handled
            and task_info is not None
            and "result" not in task_info
            and incoming.release_calls == 1
            and not flag.is_set()
        )
    finally:
        if not check_task.done():
            check_task.cancel()
        SessionTaskManager._task_list.clear()


async def _test_sleep_waits_for_competing_lease_before_resuming():
    from akaribot.core.builtins.session.internal import MessageSession

    original_sleep = asyncio.sleep
    sleep_entered = asyncio.Event()
    finish_sleep = asyncio.Event()

    async def controlled_sleep(_seconds):
        sleep_entered.set()
        await finish_sleep.wait()

    session_info = await SessionInfo.assign(
        target_id="TEST|Group|sleep-reacquire",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|sleep-reacquire",
        sender_from="TEST",
    )
    owner = MessageSession(session_info)
    contender = MessageSession(
        await SessionInfo.assign(
            target_id=session_info.target_id,
            target_from=session_info.target_from,
            client_name=session_info.client_name,
            sender_id=session_info.sender_id,
            sender_from=session_info.sender_from,
        )
    )
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    sleep_task = None
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        with patch("akaribot.core.builtins.session.internal.asyncio.sleep", controlled_sleep):
            sleep_task = asyncio.create_task(owner.sleep(10))
            await sleep_entered.wait()
            if not await ExecutionLockList.acquire(contender):
                return False
            finish_sleep.set()
            await original_sleep(0)
            if sleep_task.done():
                return False
            ExecutionLockList.remove(contender)
            await asyncio.wait_for(sleep_task, timeout=0.5 * TIME_SCALE)
        return ExecutionLockList.check(owner)
    finally:
        if sleep_task and not sleep_task.done():
            sleep_task.cancel()
        ExecutionLockList.remove(owner)
        ExecutionLockList.remove(contender)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()


async def _test_cancelled_sleep_reacquire_keeps_competing_lease():
    from akaribot.core.builtins.session.internal import MessageSession

    original_sleep = asyncio.sleep
    sleep_entered = asyncio.Event()
    finish_sleep = asyncio.Event()

    async def controlled_sleep(_seconds):
        sleep_entered.set()
        await finish_sleep.wait()

    session_info = await SessionInfo.assign(
        target_id="TEST|Group|sleep-cancel-reacquire",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|sleep-cancel-reacquire",
        sender_from="TEST",
    )
    owner = MessageSession(session_info)
    contender = MessageSession(
        await SessionInfo.assign(
            target_id=session_info.target_id,
            target_from=session_info.target_from,
            client_name=session_info.client_name,
            sender_id=session_info.sender_id,
            sender_from=session_info.sender_from,
        )
    )
    ExecutionLockList._list.clear()
    ExecutionLockList._reservations.clear()
    sleep_task = None
    try:
        if not await ExecutionLockList.acquire(owner):
            return False
        with patch("akaribot.core.builtins.session.internal.asyncio.sleep", controlled_sleep):
            sleep_task = asyncio.create_task(owner.sleep(10))
            await sleep_entered.wait()
            if not await ExecutionLockList.acquire(contender):
                return False
            finish_sleep.set()
            await original_sleep(0)
            if sleep_task.done():
                return False
            sleep_task.cancel()
            try:
                await sleep_task
            except asyncio.CancelledError:
                pass
        return ExecutionLockList.check(contender) and ExecutionLockList.count() == 1
    finally:
        if sleep_task and not sleep_task.done():
            sleep_task.cancel()
        ExecutionLockList.remove(owner)
        ExecutionLockList.remove(contender)
        ExecutionLockList._list.clear()
        ExecutionLockList._reservations.clear()


async def _test_send_message_binds_button_callback_reply_id():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.message.elements import ButtonFrameElement
    from akaribot.core.builtins.message.internal import Button
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.i18n import Locale

    captured = {}

    class FakeJobQueueServer:
        @classmethod
        async def client_send_message(cls, session_info, chain, **kwargs):
            captured["chain"] = chain
            return ["physical-message"]

    async def callback(_session):
        pass

    session = SessionInfo(
        target_id="TEST|Group|callback",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|1",
        bot_id="bot-fallback",
        locale=Locale("zh_cn"),
        support_button=True,
        tmp={},
    )
    msg = MessageSession(session)
    SessionTaskManager._callback_list.clear()
    try:
        with patch.object(PlatformAPI, "send_message", new=FakeJobQueueServer.client_send_message):
            finished = await msg.send_message(
                MessageChain.assign(Button("Choose", "1")),
                callback=callback,
                callback_timeout=60,
                callback_once=True,
            )

        sendable = captured["chain"].as_sendable(session)
        frame = next(element for element in sendable if isinstance(element, ButtonFrameElement))
        virtual_reply_id = frame.rows[0].buttons[0].reply_id
        registered = list(SessionTaskManager._callback_list.values())
        return (
            finished.message_id == ["physical-message"]
            and virtual_reply_id is not None
            and len(registered) == 1
            and registered[0]["primary_ids"] == ("physical-message", virtual_reply_id)
            and registered[0]["fallback_ids"] == frozenset({"bot-fallback"})
            and registered[0]["timeout"] == 60
            and registered[0]["once"]
        )
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_button_callback_registered_before_send_returns():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.message.elements import ButtonFrameElement
    from akaribot.core.builtins.message.internal import Button
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.i18n import Locale

    called = 0

    async def callback(_session):
        nonlocal called
        called += 1

    session = SessionInfo(
        target_id="TEST|Group|callback-race",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|callback-race",
        bot_id="bot-fallback",
        locale=Locale("zh_cn"),
        support_button=True,
        tmp={},
    )
    msg = MessageSession(session)

    class RacingJobQueueServer:
        @classmethod
        async def client_send_message(cls, session_info, chain, **kwargs):
            sendable = chain.as_sendable(session_info)
            frame = next(element for element in sendable if isinstance(element, ButtonFrameElement))
            reply = MessageSession(
                SessionInfo(
                    target_id=session_info.target_id,
                    target_from=session_info.target_from,
                    client_name=session_info.client_name,
                    sender_id=session_info.sender_id,
                    reply_id=frame.rows[0].buttons[0].reply_id,
                    locale=session_info.locale,
                    tmp={},
                )
            )
            if not await SessionTaskManager.check(reply):
                raise RuntimeError("callback was not registered before platform send returned")
            return ["physical-message"]

    SessionTaskManager._callback_list.clear()
    try:
        with patch.object(PlatformAPI, "send_message", new=RacingJobQueueServer.client_send_message):
            finished = await msg.send_message(MessageChain.assign(Button("Choose", "1")), callback=callback)
        registered = list(SessionTaskManager._callback_list.values())
        return (
            called == 1
            and finished.message_id == ["physical-message"]
            and len(registered) == 1
            and "physical-message" in registered[0]["primary_ids"]
        )
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_send_failure_does_not_leave_callback():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.message.internal import Button
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.i18n import Locale

    class FailedJobQueueServer:
        @classmethod
        async def client_send_message(cls, session_info, chain, **kwargs):
            return []

    async def callback(_session):
        return None

    msg = MessageSession(
        SessionInfo(
            target_id="TEST|Group|callback-failed-send",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|callback-failed-send",
            bot_id="bot-fallback",
            locale=Locale("zh_cn"),
            support_button=True,
            tmp={},
        )
    )
    SessionTaskManager._callback_list.clear()
    try:
        with patch.object(PlatformAPI, "send_message", new=FailedJobQueueServer.client_send_message):
            finished = await msg.send_message(MessageChain.assign(Button("Choose", "1")), callback=callback)
        return finished.message_id == [] and not SessionTaskManager._callback_list
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_virtual_reply_id_triggers_callback():
    SessionTaskManager._callback_list.clear()
    called = False

    async def callback(_session):
        nonlocal called
        called = True

    msg = MockMessageSession("1")
    await msg.async_init("1")
    msg.session_info.reply_id = "virtual-reply"
    SessionTaskManager.add_callback(msg, "virtual-reply", callback)
    handled = await SessionTaskManager.check(msg)
    SessionTaskManager._callback_list.clear()
    return called and handled


async def _test_public_button_callback_accepts_other_sender():
    SessionTaskManager._callback_list.clear()
    called = False

    async def callback(_session):
        nonlocal called
        called = True

    owner = MockMessageSession("public-button-owner")
    await owner.async_init("public-button-owner")
    SessionTaskManager.add_callback(owner, "public-reply", callback, allow_all_reply_ids={"public-reply"})
    clicker = MockMessageSession("public-button-clicker")
    await clicker.async_init("public-button-clicker")
    clicker.session_info.reply_id = "public-reply"
    handled = await SessionTaskManager.check(clicker)
    SessionTaskManager._callback_list.clear()
    return called and handled


async def _test_callback_remains_active_across_aliases():
    SessionTaskManager._callback_list.clear()
    called = 0

    async def callback(_session):
        nonlocal called
        called += 1

    first = MockMessageSession("1")
    await first.async_init("1")
    first.session_info.reply_id = "physical-reply"

    second = MockMessageSession("1")
    await second.async_init("1")
    second.session_info.reply_id = "virtual-reply"

    SessionTaskManager.add_callback(first, ["physical-reply", "virtual-reply"], callback)
    await SessionTaskManager.check(first)
    await SessionTaskManager.check(second)

    remaining = bool(SessionTaskManager._callback_list)
    SessionTaskManager._callback_list.clear()
    return called == 2 and remaining


async def _test_callback_once_is_consumed_across_aliases():
    SessionTaskManager._callback_list.clear()
    called = 0

    async def callback(_session):
        nonlocal called
        called += 1

    first = MockMessageSession("1")
    await first.async_init("1")
    first.session_info.reply_id = "physical-reply"
    second = MockMessageSession("1")
    await second.async_init("1")
    second.session_info.reply_id = "virtual-reply"

    SessionTaskManager.add_callback(first, ["physical-reply", "virtual-reply"], callback, once=True)
    await SessionTaskManager.check(first)
    await SessionTaskManager.check(second)
    remaining = bool(SessionTaskManager._callback_list)
    SessionTaskManager._callback_list.clear()
    return called == 1 and not remaining


async def _test_shared_callback_fallback_is_not_guessed():
    SessionTaskManager._callback_list.clear()
    called = []

    async def first_callback(_session):
        called.append("first")

    async def second_callback(_session):
        called.append("second")

    reply = MockMessageSession("1")
    await reply.async_init("1")
    reply.session_info.reply_id = "shared-bot-id"

    SessionTaskManager.add_callback(reply, "message-one", first_callback, fallback_ids="shared-bot-id")
    SessionTaskManager.add_callback(reply, "message-two", second_callback, fallback_ids="shared-bot-id")
    ambiguous_handled = await SessionTaskManager.check(reply)
    both_remain = len(SessionTaskManager._callback_list) == 2

    reply.session_info.reply_id = "message-one"
    first_handled = await SessionTaskManager.check(reply)
    reply.session_info.reply_id = "shared-bot-id"
    fallback_still_ambiguous = not await SessionTaskManager.check(reply)

    remaining = len(SessionTaskManager._callback_list)
    SessionTaskManager._callback_list.clear()
    return (
        not ambiguous_handled
        and both_remain
        and first_handled
        and fallback_still_ambiguous
        and called == ["first"]
        and remaining == 2
    )


async def _test_pending_plain_callbacks_make_bot_fallback_ambiguous():
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.i18n import Locale

    entered = asyncio.Event()
    release_sends = asyncio.Event()
    call_count = 0
    called = []

    class BlockingQueueServer:
        @classmethod
        async def client_send_message(cls, session_info, chain, **kwargs):
            nonlocal call_count
            call_index = call_count
            call_count += 1
            if call_count == 2:
                entered.set()
            await release_sends.wait()
            return [f"physical-{call_index}"]

    async def first_callback(_session):
        called.append("first")

    async def second_callback(_session):
        called.append("second")

    session = SessionInfo(
        target_id="TEST|Group|pending-plain-callback",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|pending-plain-callback",
        bot_id="shared-bot-fallback",
        locale=Locale("zh_cn"),
        tmp={},
    )
    first = MessageSession(session)
    second = MessageSession(session)
    incoming = MessageSession(
        SessionInfo(
            target_id=session.target_id,
            target_from=session.target_from,
            client_name=session.client_name,
            sender_id=session.sender_id,
            reply_id="shared-bot-fallback",
            locale=session.locale,
            tmp={},
        )
    )
    SessionTaskManager._callback_list.clear()
    first_task = None
    second_task = None
    try:
        with patch.object(PlatformAPI, "send_message", new=BlockingQueueServer.client_send_message):
            first_task = asyncio.create_task(first.send_message("one", callback=first_callback))
            second_task = asyncio.create_task(second.send_message("two", callback=second_callback))
            await asyncio.wait_for(entered.wait(), timeout=0.5 * TIME_SCALE)
            ambiguous_handled = await SessionTaskManager.check(incoming)
            if ambiguous_handled or called or len(SessionTaskManager._callback_list) != 2:
                return False
            release_sends.set()
            await asyncio.gather(first_task, second_task)

        incoming.session_info.reply_id = "physical-0"
        first_handled = await SessionTaskManager.check(incoming)
        incoming.session_info.reply_id = "physical-1"
        second_handled = await SessionTaskManager.check(incoming)
        return first_handled and second_handled and called == ["first", "second"]
    finally:
        release_sends.set()
        pending = [task for task in (first_task, second_task) if task and not task.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        SessionTaskManager._callback_list.clear()


async def _test_callback_primary_id_beats_fallback():
    SessionTaskManager._callback_list.clear()
    called = []

    async def primary_callback(_session):
        called.append("primary")

    async def fallback_callback(_session):
        called.append("fallback")

    reply = MockMessageSession("1")
    await reply.async_init("1")
    reply.session_info.reply_id = "shared-id"
    SessionTaskManager.add_callback(reply, "shared-id", primary_callback)
    SessionTaskManager.add_callback(reply, "other-id", fallback_callback, fallback_ids="shared-id")
    try:
        handled = await SessionTaskManager.check(reply)
        return handled and called == ["primary"] and len(SessionTaskManager._callback_list) == 2
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_callback_ignores_missing_reply_id():
    SessionTaskManager._callback_list.clear()
    called = False

    async def callback(_session):
        nonlocal called
        called = True

    msg = MockMessageSession("1")
    await msg.async_init("1")
    msg.session_info.reply_id = None
    SessionTaskManager.add_callback(msg, "None", callback)
    await SessionTaskManager.check(msg)

    remaining = bool(SessionTaskManager._callback_list)
    SessionTaskManager._callback_list.clear()
    return not called and remaining


async def _test_callback_is_scoped_by_message_channel():
    SessionTaskManager._callback_list.clear()
    called = []

    async def first_callback(_session):
        called.append("first")

    async def second_callback(_session):
        called.append("second")

    async def make(target: str):
        msg = MockMessageSession("1")
        msg.session_info = await SessionInfo.assign(
            target_id=target,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|callback-scope",
            sender_from="TEST",
        )
        msg.session_info.reply_id = 42
        return msg

    first = await make("TEST|Group|callback-scope-one")
    second = await make("TEST|Group|callback-scope-two")
    first_key = SessionTaskManager.add_callback(first, "42", first_callback)
    SessionTaskManager.add_callback(second, "42", second_callback)
    try:
        handled_second = await SessionTaskManager.check(second)
        first_still_registered = first_key in SessionTaskManager._callback_list
        handled_first = await SessionTaskManager.check(first)
        return handled_second and handled_first and first_still_registered and called == ["second", "first"]
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_callback_finish_is_consumed_as_control_flow():
    from akaribot.core.constants import SessionFinished

    SessionTaskManager._callback_list.clear()
    msg = MockMessageSession("1")
    await msg.async_init("1")
    msg.session_info.reply_id = "finish-callback"

    async def callback(_session):
        raise SessionFinished([])

    SessionTaskManager.add_callback(msg, "finish-callback", callback)
    try:
        return await SessionTaskManager.check(msg) and bool(SessionTaskManager._callback_list)
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_callback_rejects_other_physical_sender():
    from akaribot.core.builtins.session.internal import MessageSession

    target_id = "TEST|Group|callback-owner"
    owner = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|callback-owner",
            sender_from="TEST",
            reply_id="owner-message",
        )
    )
    attacker = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|callback-attacker",
            sender_from="TEST",
            reply_id="owner-message",
        )
    )
    called = []

    async def callback(session):
        called.append(session.session_info.sender_id)

    SessionTaskManager._callback_list.clear()
    SessionTaskManager.add_callback(owner, "owner-message", callback)
    try:
        attacker_handled = await SessionTaskManager.check(attacker)
        still_registered = bool(SessionTaskManager._callback_list)
        owner_handled = await SessionTaskManager.check(owner)
        return (
            not attacker_handled
            and still_registered
            and owner_handled
            and called == [owner.session_info.sender_id]
            and bool(SessionTaskManager._callback_list)
        )
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_callback_ttl_checked_on_use():
    msg = MockMessageSession("1")
    await msg.async_init("1")
    msg.session_info.reply_id = "expired-callback"
    called = False

    async def callback(_session):
        nonlocal called
        called = True

    SessionTaskManager._callback_list.clear()
    callback_key = SessionTaskManager.add_callback(msg, "expired-callback", callback, timeout=10)
    SessionTaskManager._callback_list[callback_key]["ts"] -= 10
    try:
        handled = await SessionTaskManager.check(msg)
        return not handled and not called and not SessionTaskManager._callback_list
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_repeatable_callback_is_serialized():
    SessionTaskManager._callback_list.clear()
    entered = asyncio.Event()
    release = asyncio.Event()
    active = 0
    max_active = 0
    called = 0

    async def callback(_session):
        nonlocal active, max_active, called
        active += 1
        max_active = max(max_active, active)
        called += 1
        if called == 1:
            entered.set()
            await release.wait()
        active -= 1

    first = MockMessageSession("1")
    await first.async_init("1")
    first.session_info.reply_id = "repeatable-callback"
    second = MockMessageSession("1")
    await second.async_init("1")
    second.session_info.reply_id = "repeatable-callback"
    SessionTaskManager.add_callback(first, "repeatable-callback", callback)
    first_task = asyncio.create_task(SessionTaskManager.check(first))
    second_task = None
    try:
        await asyncio.wait_for(entered.wait(), timeout=0.5 * TIME_SCALE)
        second_task = asyncio.create_task(SessionTaskManager.check(second))
        await asyncio.sleep(0)
        if second_task.done():
            return False
        release.set()
        handled = await asyncio.gather(first_task, second_task)
        return handled == [True, True] and called == 2 and max_active == 1 and bool(SessionTaskManager._callback_list)
    finally:
        release.set()
        pending = [task for task in (first_task, second_task) if task and not task.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        SessionTaskManager._callback_list.clear()


async def _test_parser_rejects_blocked_wait_responder_before_task_check():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.parser.message import parser
    from akaribot.core.builtins.session.internal import MessageSession

    target_id = "TEST|Group|blocked-wait-responder"
    waiting = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|blocked-wait-owner",
            sender_from="TEST",
        )
    )
    incoming = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|blocked-wait-responder",
            sender_from="TEST",
            messages=MessageChain.assign("answer"),
        )
    )
    await incoming.session_info.sender_union_info.switch_identity(trust=False)
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(waiting, flag, all_=True, timeout=60)
    try:
        await parser(incoming)
        task_info = SessionTaskManager.get()[waiting.session_info.target_id]["all"][waiting]
        return not flag.is_set() and task_info["active"] and "result" not in task_info
    finally:
        SessionTaskManager._task_list.clear()


async def _test_wait_confirm_ignores_unrelated_message():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.session.internal import MessageSession, _is_confirmation_message

    target_id = "TEST|Group|confirm-fallthrough"
    sender_id = "TEST|confirm-fallthrough"
    owner = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
        )
    )
    incoming = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
            messages=MessageChain.assign("~version"),
        )
    )
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(owner, flag, matcher=_is_confirmation_message, timeout=60)
    try:
        handled = await SessionTaskManager.check(incoming, allow_wait_fallthrough=True)
        task_info = SessionTaskManager.get()[target_id][sender_id][owner]
        return not handled and task_info["active"] and "result" not in task_info
    finally:
        SessionTaskManager._task_list.clear()


async def _test_wait_next_message_allows_parser_fallthrough():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.session.internal import MessageSession

    class IncomingSession(MessageSession):
        async def hold(self):
            return None

    target_id = "TEST|Group|wait-next-fallthrough"
    sender_id = "TEST|wait-next-fallthrough"
    owner = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
        )
    )
    incoming = IncomingSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
            messages=MessageChain.assign("ordinary message"),
        )
    )
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(owner, flag, task_type="wait_next", timeout=60, allow_fallthrough=True)
    try:
        handled = await SessionTaskManager.check(incoming, allow_wait_fallthrough=True)
        task_info = SessionTaskManager.get()[target_id][sender_id][owner]
        return not handled and not task_info["active"] and task_info["result"] is incoming
    finally:
        SessionTaskManager._task_list.clear()


async def _test_command_message_skips_fallthrough_wait():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.session.internal import MessageSession

    class IncomingSession(MessageSession):
        async def hold(self):
            return None

    target_id = "TEST|Group|wait-next-command"
    sender_id = "TEST|wait-next-command"
    owner = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
        )
    )
    incoming = IncomingSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
            messages=MessageChain.assign("~help"),
        )
    )
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(owner, flag, task_type="wait_next", timeout=60, allow_fallthrough=True)
    try:
        handled = await SessionTaskManager.check(incoming, allow_wait_fallthrough=True, is_command_message=True)
        task_info = SessionTaskManager.get()[target_id][sender_id][owner]
        if handled or not task_info["active"] or "result" in task_info or flag.is_set():
            return False
        # 非命令消息仍应完成该等待，确保常规回答流程正常运行。
        handled = await SessionTaskManager.check(incoming, allow_wait_fallthrough=True)
        task_info = SessionTaskManager.get()[target_id][sender_id][owner]
        return not handled and not task_info["active"] and task_info["result"] is incoming
    finally:
        SessionTaskManager._task_list.clear()


async def _test_cancel_wait_wakes_pending_waiter():
    from akaribot.core.builtins.session.internal import MessageSession

    target_id = "TEST|Group|cancel-wait"
    sender_id = "TEST|cancel-wait"
    owner = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
        )
    )
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(owner, flag, task_type="wait_next", timeout=60, allow_fallthrough=True)
    try:
        if SessionTaskManager.cancel_wait(owner) != 1:
            return False
        await asyncio.wait_for(flag.wait(), timeout=0.5 * TIME_SCALE)
        return not SessionTaskManager.get()
    except TimeoutError:
        return False
    finally:
        SessionTaskManager._task_list.clear()


async def _test_parser_runs_command_during_fallthrough_wait():
    from akaribot.core.builtins.parser.args import parse_template
    from akaribot.core.builtins.parser.message import parser
    from akaribot.core.loader import ModulesManager
    from akaribot.core.types import Module
    from akaribot.core.types.module.component_meta import CommandMeta

    called = []

    async def probe(msg):
        called.append(True)
        await msg.finish()

    module = Module.assign(module_name="awne_probe", alias=None, recommend_modules=None, developers=None)
    module.base = True
    module._db_load = True
    module.command_list.add(CommandMeta(function=probe, command_template=parse_template(["{{I18N:awne.help.probe}}"])))
    ModulesManager.modules["awne_probe"] = module
    ModulesManager._return_cache.clear()

    owner = MockMessageSession("prompt")
    await owner.async_init("prompt")
    incoming = MockMessageSession("~awne_probe")
    await incoming.async_init("~awne_probe")
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(owner, flag, task_type="wait_next", timeout=60, allow_fallthrough=True)
    try:
        await parser(incoming)
        task_info = SessionTaskManager.get()["TEST|Console|0"]["TEST|0"][owner]
        # 命令继续正常执行，且未完成或取走该并行等待。
        return called == [True] and task_info["active"] and "result" not in task_info and not flag.is_set()
    finally:
        ModulesManager.modules.pop("awne_probe", None)
        ModulesManager._return_cache.clear()
        SessionTaskManager._task_list.clear()
        ExecutionLockList._list.clear()


async def _test_parser_rejects_banned_callback_responder_before_task_check():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.parser.message import parser
    from akaribot.core.builtins.session.internal import MessageSession

    target_id = "TEST|Group|banned-callback-responder"
    sender_id = "TEST|banned-callback-responder"
    registered = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
        )
    )
    incoming = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
            reply_id="banned-callback",
            messages=MessageChain.assign("answer"),
        )
    )
    called = False

    async def callback(_session):
        nonlocal called
        called = True

    await incoming.session_info.target_union_info.config_banned_user(incoming.session_info.sender_union_id)
    SessionTaskManager._callback_list.clear()
    callback_key = SessionTaskManager.add_callback(registered, "banned-callback", callback)
    try:
        await parser(incoming)
        return not called and callback_key in SessionTaskManager._callback_list
    finally:
        SessionTaskManager._callback_list.clear()


async def _test_reply_task_normalizes_integer_reply_id():
    SessionTaskManager._task_list.clear()
    waiting = MockMessageSession("prompt")
    await waiting.async_init("prompt")
    reply = MockMessageSession("reply")
    reply.session_info = waiting.session_info
    reply.session_info.reply_id = 123
    flag = asyncio.Event()
    SessionTaskManager.add_task(waiting, flag, reply=["123"])
    try:
        handled = await SessionTaskManager.check(reply)
        result = SessionTaskManager.get_result(waiting)
        return handled and flag.is_set() and result is reply
    finally:
        SessionTaskManager.remove_task(waiting)
        SessionTaskManager._task_list.clear()


async def _test_wait_next_message_registers_before_fast_reply():
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.constants import WaitCancelException

    class FastReplySession(MessageSession):
        async def send_message(self, *args, **kwargs):
            await SessionTaskManager.check(self)
            return object()

        async def end_typing(self):
            return None

    SessionTaskManager._task_list.clear()
    session_info = await SessionInfo.assign(
        target_id="TEST|Group|fast-reply",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|fast-reply",
        sender_from="TEST",
    )
    msg = FastReplySession(session_info)
    try:
        with patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)):
            result = await msg.wait_next_message("prompt", timeout=0.05 * TIME_SCALE)
            return result is msg
    except WaitCancelException:
        return False
    finally:
        SessionTaskManager._task_list.clear()


async def _test_wait_next_message_preserves_choice_rows():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.message.elements import ButtonFrameElement
    from akaribot.core.builtins.message.internal import ButtonFrame
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.utils.button import build_button_rows

    class CaptureSession(MessageSession):
        captured = None

        async def send_message(self, message_chain, *args, **kwargs):
            self.captured = message_chain
            await SessionTaskManager.check(self)
            return object()

        async def end_typing(self):
            return None

    SessionTaskManager._task_list.clear()
    session_info = await SessionInfo.assign(
        target_id="TEST|Group|choice-rows",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|choice-rows",
        sender_from="TEST",
    )
    session_info.support_button = True
    msg = CaptureSession(session_info)
    choices = [{f"Page {index}": str(index)} for index in range(1, 6)]
    message_chain = MessageChain.assign("prompt")
    message_chain.append(ButtonFrame(build_button_rows(choices)))
    try:
        with patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)):
            result = await msg.wait_next_message(message_chain, timeout=0.05 * TIME_SCALE)
            frames = [element for element in msg.captured.values if isinstance(element, ButtonFrameElement)]
            return (
                result is msg
                and len(frames) == 1
                and len(frames[0].rows) == 5
                and all(len(row.buttons) == 1 for row in frames[0].rows)
                and [row.buttons[0].show for row in frames[0].rows] == [f"Page {index}" for index in range(1, 6)]
            )
    finally:
        SessionTaskManager._task_list.clear()


async def _test_wait_confirm_any_message_retracts_prompt():
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.session.internal import MessageSession

    class Sent:
        message_id = ["long-regex-prompt"]

        async def delete(self):
            self.deleted = True

    for response in ("否", "任意消息"):
        sent = Sent()
        sent.deleted = False

        class FastCancelSession(MessageSession):
            async def send_message(self, *args, **kwargs):
                await SessionTaskManager.check(self)
                return sent

            async def end_typing(self):
                return None

        session_info = await SessionInfo.assign(
            target_id=f"TEST|Group|long-regex-cancel-{response}",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=f"TEST|long-regex-cancel-{response}",
            sender_from="TEST",
            messages=MessageChain.assign(response),
        )
        waiting = FastCancelSession(session_info)
        SessionTaskManager._task_list.clear()
        try:
            with patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)):
                confirmed = await waiting.wait_confirm("prompt", timeout=0.05 * TIME_SCALE, consume_any_message=True)
            if confirmed or not sent.deleted:
                return False
        finally:
            SessionTaskManager._task_list.clear()
    return True


async def _make_typing_wait_session(target: str):
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.session.internal import MessageSession

    class Sent:
        message_id = [f"{target}-prompt"]

        async def delete(self):
            return None

    target_id = f"TEST|Group|{target}"
    sender_id = f"TEST|{target}"
    incoming = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=sender_id,
            sender_from="TEST",
            messages=MessageChain.assign("是"),
        )
    )

    class RecordingWaitSession(MessageSession):
        async def send_message(self, *args, **kwargs):
            await SessionTaskManager.check(incoming)
            return Sent()

    return (
        RecordingWaitSession(
            await SessionInfo.assign(
                target_id=target_id,
                target_from="TEST|Group",
                client_name="TEST",
                sender_id=sender_id,
                sender_from="TEST",
            )
        ),
        incoming,
    )


async def _test_wait_confirm_restores_typing_prompt():
    msg, _incoming = await _make_typing_wait_session("typing-restore")
    calls = []
    SessionTaskManager._task_list.clear()
    try:
        with (
            patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)),
            patch.object(PlatformAPI, "start_typing", new=AsyncMock(side_effect=lambda *_args: calls.append("start"))),
            patch.object(PlatformAPI, "end_typing", new=AsyncMock(side_effect=lambda *_args: calls.append("end"))),
        ):
            await msg.start_typing()
            confirmed = await msg.wait_confirm("prompt", timeout=0.05 * TIME_SCALE)
        return confirmed and calls == ["start", "end", "start"]
    finally:
        SessionTaskManager._task_list.clear()


async def _test_wait_confirm_keeps_typing_off_without_active_prompt():
    msg, _incoming = await _make_typing_wait_session("typing-inactive")
    calls = []
    SessionTaskManager._task_list.clear()
    try:
        with (
            patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)),
            patch.object(PlatformAPI, "start_typing", new=AsyncMock(side_effect=lambda *_args: calls.append("start"))),
            patch.object(PlatformAPI, "end_typing", new=AsyncMock(side_effect=lambda *_args: calls.append("end"))),
        ):
            confirmed = await msg.wait_confirm("prompt", timeout=0.05 * TIME_SCALE)
        return confirmed and calls == []
    finally:
        SessionTaskManager._task_list.clear()


async def _test_waits_restore_typing_prompt_after_timeout():
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.constants import WaitCancelException

    class Sent:
        message_id = ["timeout-prompt"]

        async def delete(self):
            return None

    class TimeoutSession(MessageSession):
        async def send_message(self, *args, **kwargs):
            return Sent()

    session_info = await SessionInfo.assign(
        target_id="TEST|Group|typing-timeout",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|typing-timeout",
        sender_from="TEST",
        features=Features(support_quote=True),
    )
    waits = {
        "wait_confirm": lambda msg: msg.wait_confirm("prompt", timeout=0.01),
        "wait_next_message": lambda msg: msg.wait_next_message("prompt", timeout=0.01),
        "wait_anyone": lambda msg: msg.wait_anyone("prompt", timeout=0.01),
        "wait_reply": lambda msg: msg.wait_reply("prompt", timeout=0.01),
    }
    SessionTaskManager._task_list.clear()
    try:
        for name, wait in waits.items():
            msg = TimeoutSession(session_info)
            calls = []
            with (
                patch.object(
                    PlatformAPI, "start_typing", new=AsyncMock(side_effect=lambda *_args: calls.append("start"))
                ),
                patch.object(PlatformAPI, "end_typing", new=AsyncMock(side_effect=lambda *_args: calls.append("end"))),
            ):
                await msg.start_typing()
                try:
                    await wait(msg)
                except WaitCancelException:
                    pass
                else:
                    Logger.error(f"{name} should have timed out")
                    return False
            if calls != ["start", "end", "start"]:
                Logger.error(f"{name} typing sequence was {calls}")
                return False
        return True
    finally:
        SessionTaskManager._task_list.clear()


async def _test_wait_reply_registers_before_send_returns():
    from akaribot.core.builtins.session.internal import MessageSession

    check_task_holder = {}
    pending_reply_wait_started = asyncio.Event()

    class ObservedReplyReady:
        def __init__(self, event):
            self._event = event

        def is_set(self):
            return self._event.is_set()

        def set(self):
            self._event.set()

        async def wait(self):
            pending_reply_wait_started.set()
            await self._event.wait()

    class FastReplySession(MessageSession):
        async def send_message(self, *args, **kwargs):
            check_task_holder["task"] = asyncio.create_task(SessionTaskManager.check(incoming))
            await asyncio.wait_for(pending_reply_wait_started.wait(), timeout=5 * TIME_SCALE)
            return type("Sent", (), {"message_id": ["fast-reply-prompt"]})()

        async def end_typing(self):
            return None

    session_info = await SessionInfo.assign(
        target_id="TEST|Group|fast-reply-id",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|fast-reply-id",
        sender_from="TEST",
        features=Features(support_quote=True),
    )
    incoming = MessageSession(
        await SessionInfo.assign(
            target_id=session_info.target_id,
            target_from=session_info.target_from,
            client_name=session_info.client_name,
            sender_id=session_info.sender_id,
            sender_from=session_info.sender_from,
            reply_id="fast-reply-prompt",
        )
    )
    msg = FastReplySession(session_info)
    SessionTaskManager._task_list.clear()
    original_active_tasks = SessionTaskManager._active_tasks

    async def observe_active_tasks(cls, session):
        active_tasks = await original_active_tasks(session)
        if session is incoming:
            for waiting_session, task_info in active_tasks:
                if waiting_session is msg and not task_info["reply_ready"].is_set():
                    task_info["reply_ready"] = ObservedReplyReady(task_info["reply_ready"])
        return active_tasks

    try:
        with (
            patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)),
            patch.object(SessionTaskManager, "_active_tasks", new=classmethod(observe_active_tasks)),
        ):
            result = await msg.wait_reply("prompt", delete=False, timeout=5 * TIME_SCALE)
            handled = await check_task_holder["task"] if "task" in check_task_holder else False
            return (
                result is incoming and handled and pending_reply_wait_started.is_set() and not SessionTaskManager.get()
            )
    finally:
        check_task = check_task_holder.get("task")
        if check_task and not check_task.done():
            check_task.cancel()
        if check_task:
            await asyncio.gather(check_task, return_exceptions=True)
        SessionTaskManager._task_list.clear()


async def _test_ready_reply_is_not_blocked_by_earlier_pending_reply():
    from akaribot.core.builtins.session.internal import MessageSession

    class HeldIncoming(MessageSession):
        hold_calls = 0
        release_calls = 0

        async def hold(self):
            self.hold_calls += 1

        async def release(self):
            self.release_calls += 1

    target_id = "TEST|Group|pending-reply-order"
    first = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|pending-reply-order",
            sender_from="TEST",
        )
    )
    second = MessageSession(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=first.session_info.sender_id,
            sender_from="TEST",
        )
    )
    incoming = HeldIncoming(
        await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=first.session_info.sender_id,
            sender_from="TEST",
            reply_id="ready-target",
        )
    )
    first_flag = asyncio.Event()
    second_flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(first, first_flag, reply_pending=True, timeout=60)
    SessionTaskManager.add_task(second, second_flag, reply="ready-target", timeout=60)
    first_info = SessionTaskManager.get()[first.session_info.target_id][first.session_info.sender_id][first]
    second_info = SessionTaskManager.get()[second.session_info.target_id][second.session_info.sender_id][second]

    async def active_tasks(_cls, _session):
        return [(first, first_info), (second, second_info)]

    try:
        with patch.object(SessionTaskManager, "_active_tasks", new=classmethod(active_tasks)):
            handled = await SessionTaskManager.check(incoming)
        await second.release_execution_resources()
        return (
            handled
            and not first_flag.is_set()
            and first_info["active"]
            and second_flag.is_set()
            and second_info.get("result") is incoming
            and incoming.hold_calls == 1
            and incoming.release_calls == 1
        )
    finally:
        SessionTaskManager.remove_task(first)
        SessionTaskManager.remove_task(second)
        SessionTaskManager._task_list.clear()


async def _test_wait_reply_send_failure_unblocks_pending_parser():
    from akaribot.core.builtins.session.internal import MessageSession

    check_task_holder = {}

    class IncomingSession(MessageSession):
        hold_calls = 0

        async def hold(self):
            self.hold_calls += 1

    incoming = IncomingSession(
        await SessionInfo.assign(
            target_id="TEST|Group|reply-send-failure",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|reply-send-failure",
            sender_from="TEST",
            reply_id="unrelated-reply",
        )
    )

    class FailingReplySession(MessageSession):
        async def send_message(self, *args, **kwargs):
            check_task_holder["task"] = asyncio.create_task(SessionTaskManager.check(incoming))
            await asyncio.sleep(0)
            raise RuntimeError("send failed")

        async def end_typing(self):
            return None

    waiting = FailingReplySession(
        await SessionInfo.assign(
            target_id=incoming.session_info.target_id,
            target_from=incoming.session_info.target_from,
            client_name=incoming.session_info.client_name,
            sender_id=incoming.session_info.sender_id,
            sender_from=incoming.session_info.sender_from,
            features=Features(support_quote=True),
        )
    )
    SessionTaskManager._task_list.clear()
    try:
        try:
            await waiting.wait_reply("prompt", timeout=None)
        except RuntimeError:
            pass
        else:
            return False
        check_task = check_task_holder.get("task")
        check_result = await asyncio.wait_for(check_task, timeout=10) if check_task is not None else None
        return (
            check_task is not None
            and check_result is False
            and not SessionTaskManager.get()
            and incoming.hold_calls == 0
        )
    finally:
        check_task = check_task_holder.get("task")
        if check_task and not check_task.done():
            check_task.cancel()
        SessionTaskManager._task_list.clear()


async def _test_wait_reply_timeout_covers_pending_send():
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.constants import WaitCancelException

    check_task_holder = {}
    send_entered = asyncio.Event()
    never_finish = asyncio.Event()
    send_cancelled = False

    class IncomingSession(MessageSession):
        hold_calls = 0

        async def hold(self):
            self.hold_calls += 1

    incoming = IncomingSession(
        await SessionInfo.assign(
            target_id="TEST|Group|reply-send-timeout",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|reply-send-timeout",
            sender_from="TEST",
            reply_id="unrelated-reply",
        )
    )

    class BlockingReplySession(MessageSession):
        async def send_message(self, *args, **kwargs):
            nonlocal send_cancelled
            check_task_holder["task"] = asyncio.create_task(SessionTaskManager.check(incoming))
            send_entered.set()
            try:
                await never_finish.wait()
            except asyncio.CancelledError:
                send_cancelled = True
                raise

        async def end_typing(self):
            return None

    waiting = BlockingReplySession(
        await SessionInfo.assign(
            target_id=incoming.session_info.target_id,
            target_from=incoming.session_info.target_from,
            client_name=incoming.session_info.client_name,
            sender_id=incoming.session_info.sender_id,
            sender_from=incoming.session_info.sender_from,
            features=Features(support_quote=True),
        )
    )
    SessionTaskManager._task_list.clear()
    try:
        try:
            await asyncio.wait_for(waiting.wait_reply("prompt", timeout=0.05), timeout=10)
        except WaitCancelException:
            pass
        except asyncio.TimeoutError:
            return False
        else:
            return False

        check_task = check_task_holder.get("task")
        check_result = await asyncio.wait_for(check_task, timeout=10) if check_task is not None else None
        return (
            send_entered.is_set()
            and send_cancelled
            and check_task is not None
            and check_result is False
            and not SessionTaskManager.get()
            and incoming.hold_calls == 0
        )
    finally:
        never_finish.set()
        check_task = check_task_holder.get("task")
        if check_task and not check_task.done():
            check_task.cancel()
        SessionTaskManager._task_list.clear()


async def _test_wait_reply_none_timeout_keeps_pending_send():
    from akaribot.core.builtins.session.internal import MessageSession

    send_entered = asyncio.Event()
    never_finish = asyncio.Event()
    send_cancelled = False

    class BlockingReplySession(MessageSession):
        async def send_message(self, *args, **kwargs):
            nonlocal send_cancelled
            send_entered.set()
            try:
                await never_finish.wait()
            except asyncio.CancelledError:
                send_cancelled = True
                raise

        async def end_typing(self):
            return None

    waiting = BlockingReplySession(
        await SessionInfo.assign(
            target_id="TEST|Group|reply-no-timeout",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|reply-no-timeout",
            sender_from="TEST",
            features=Features(support_quote=True),
        )
    )
    SessionTaskManager._task_list.clear()
    wait_task = asyncio.create_task(waiting.wait_reply("prompt", timeout=None))
    try:
        await asyncio.wait_for(send_entered.wait(), timeout=0.2 * TIME_SCALE)
        await asyncio.sleep(0.05)
        still_pending = not wait_task.done() and bool(SessionTaskManager.get())
        wait_task.cancel()
        await asyncio.gather(wait_task, return_exceptions=True)
        return still_pending and send_cancelled and not SessionTaskManager.get()
    finally:
        never_finish.set()
        if not wait_task.done():
            wait_task.cancel()
            await asyncio.gather(wait_task, return_exceptions=True)
        SessionTaskManager._task_list.clear()


async def _test_cancelled_wait_reply_deletes_sent_prompt():
    from akaribot.core.builtins.session.internal import MessageSession

    send_returned = asyncio.Event()
    delete_calls = 0

    class Sent:
        message_id = ["cancelled-wait-reply-prompt"]

        async def delete(self):
            nonlocal delete_calls
            delete_calls += 1

    class DeletableReplySession(MessageSession):
        async def send_message(self, *args, **kwargs):
            send_returned.set()
            return Sent()

        async def end_typing(self):
            return None

    waiting = DeletableReplySession(
        await SessionInfo.assign(
            target_id="TEST|Group|reply-cancel-delete",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|reply-cancel-delete",
            sender_from="TEST",
            features=Features(support_quote=True),
        )
    )
    SessionTaskManager._task_list.clear()
    wait_task = asyncio.create_task(waiting.wait_reply("prompt", delete=True, timeout=None))
    try:
        await asyncio.wait_for(send_returned.wait(), timeout=0.2 * TIME_SCALE)
        await asyncio.sleep(0)
        wait_task.cancel()
        result = (await asyncio.gather(wait_task, return_exceptions=True))[0]
        return isinstance(result, asyncio.CancelledError) and delete_calls == 1 and not SessionTaskManager.get()
    finally:
        if not wait_task.done():
            wait_task.cancel()
            await asyncio.gather(wait_task, return_exceptions=True)
        SessionTaskManager._task_list.clear()


async def _test_wait_reply_committed_result_beats_timeout_observation():
    from akaribot.core.builtins.session.internal import MessageSession

    prompt_id = "committed-result-prompt"
    check_task_holder = {}

    class TimeoutAfterBody:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            if exc_type is None:
                raise TimeoutError
            return False

    class HeldIncoming(MessageSession):
        hold_calls = 0
        release_calls = 0

        async def hold(self):
            self.hold_calls += 1

        async def release(self):
            self.release_calls += 1

    waiting_info = await SessionInfo.assign(
        target_id="TEST|Group|reply-timeout-result-race",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|reply-timeout-result-race",
        sender_from="TEST",
        features=Features(support_quote=True),
    )
    incoming = HeldIncoming(
        await SessionInfo.assign(
            target_id=waiting_info.target_id,
            target_from=waiting_info.target_from,
            client_name=waiting_info.client_name,
            sender_id=waiting_info.sender_id,
            sender_from=waiting_info.sender_from,
            reply_id=prompt_id,
        )
    )

    class RacingReplySession(MessageSession):
        async def send_message(self, *args, **kwargs):
            check_task_holder["task"] = asyncio.create_task(SessionTaskManager.check(incoming))
            await asyncio.sleep(0)
            return type("Sent", (), {"message_id": [prompt_id]})()

        async def end_typing(self):
            return None

    waiting = RacingReplySession(waiting_info)
    SessionTaskManager._task_list.clear()
    try:
        with patch("akaribot.core.builtins.session.internal.asyncio.timeout", return_value=TimeoutAfterBody()):
            result = await waiting.wait_reply("prompt", timeout=0.1 * TIME_SCALE)
        handled = await check_task_holder["task"]
        await waiting.release_execution_resources()
        return (
            result is incoming
            and handled
            and incoming.hold_calls == 1
            and incoming.release_calls == 1
            and not SessionTaskManager.get()
        )
    finally:
        check_task = check_task_holder.get("task")
        if check_task and not check_task.done():
            check_task.cancel()
            await asyncio.gather(check_task, return_exceptions=True)
        SessionTaskManager._task_list.clear()


async def _test_wait_reply_delete_failure_does_not_mask_cancellation():
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.constants import WaitCancelException

    class Sent:
        message_id = ["failed-delete-wait-reply-prompt"]

        async def delete(self):
            raise RuntimeError("delete failed")

    class LostRegistrationSession(MessageSession):
        async def send_message(self, *args, **kwargs):
            SessionTaskManager.remove_task(self)
            return Sent()

        async def end_typing(self):
            return None

    waiting = LostRegistrationSession(
        await SessionInfo.assign(
            target_id="TEST|Group|reply-delete-failure",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|reply-delete-failure",
            sender_from="TEST",
            features=Features(support_quote=True),
        )
    )
    SessionTaskManager._task_list.clear()
    try:
        try:
            await waiting.wait_reply("prompt", delete=True, timeout=None)
        except WaitCancelException:
            return not SessionTaskManager.get()
        except RuntimeError:
            return False
        return False
    finally:
        SessionTaskManager._task_list.clear()


async def _test_wait_task_follows_sender_union_merge():
    target_id = "WAITMERGES|Group|1"
    sender_a = "WAITMERGES|A"
    sender_b = "WAITMERGES|B"
    waiting = await _make_held_session(target_id, sender_a, "WAITMERGES")
    other = await SenderUnionInfo.resolve_union(sender_b)
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(waiting, flag, timeout=60)
    try:
        merged = await waiting.session_info.sender_union_info.merge_union(other)
        incoming = await _make_held_session(target_id, sender_a, "WAITMERGES")
        handled = await SessionTaskManager.check(incoming)
        result = SessionTaskManager.get_result(waiting)
        await waiting.release_execution_resources()
        return (
            merged is not None
            and handled
            and flag.is_set()
            and result is incoming
            and incoming.hold_calls == 1
            and incoming.release_calls == 1
        )
    finally:
        SessionTaskManager.remove_task(waiting)
        SessionTaskManager._task_list.clear()


async def _test_wait_task_follows_sender_unbind_without_old_owner_takeover():
    target_id = "WAITUNBINDS|Group|1"
    sender_a = "WAITUNBINDS|A"
    sender_b = "WAITUNBINDS|B"
    sender_union = await SenderUnionInfo.resolve_union(sender_a)
    if not await sender_union.bind_id(sender_b):
        return False
    waiting = await _make_held_session(target_id, sender_b, "WAITUNBINDS")
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(waiting, flag, timeout=60)
    try:
        if not await sender_union.unbind_id(sender_b):
            return False
        old_owner = await _make_held_session(target_id, sender_a, "WAITUNBINDS")
        original_owner = await _make_held_session(target_id, sender_b, "WAITUNBINDS")
        old_handled = await SessionTaskManager.check(old_owner)
        original_handled = await SessionTaskManager.check(original_owner)
        await waiting.release_execution_resources()
        return (
            not old_handled
            and original_handled
            and flag.is_set()
            and old_owner.hold_calls == 0
            and original_owner.hold_calls == 1
            and original_owner.release_calls == 1
        )
    finally:
        SessionTaskManager.remove_task(waiting)
        SessionTaskManager._task_list.clear()


async def _test_wait_task_follows_target_merge_and_current_channel():
    target_a = "WAITMERGETA|Group|1"
    target_b = "WAITMERGETB|Group|2"
    sender_id = "WAITMERGET|USER"
    first_waiting = await _make_held_session(target_a, sender_id, "WAITMERGETA")
    target_b_union = await TargetUnionInfo.resolve_union(target_b)
    first_flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(first_waiting, first_flag, timeout=60)
    try:
        merged = await first_waiting.session_info.target_union_info.merge_union(target_b_union)
        if merged is None:
            return False
        separated = await _make_held_session(target_b, sender_id, "WAITMERGETB")
        original = await _make_held_session(target_a, sender_id, "WAITMERGETA")
        separated_handled = await SessionTaskManager.check(separated)
        original_handled = await SessionTaskManager.check(original)
        await first_waiting.release_execution_resources()
        if separated_handled or not original_handled or separated.hold_calls != 0:
            return False
        SessionTaskManager.remove_task(first_waiting)

        second_waiting = await _make_held_session(target_a, sender_id, "WAITMERGETA")
        second_flag = asyncio.Event()
        SessionTaskManager.add_task(second_waiting, second_flag, timeout=60)
        target_a_bind = await TargetUnionBind.get(target_id=target_a)
        await TargetUnionBind.filter(target_id=target_b).update(channel_id=target_a_bind.channel_id)
        shared = await _make_held_session(target_b, sender_id, "WAITMERGETB")
        shared_handled = await SessionTaskManager.check(shared)
        await second_waiting.release_execution_resources()
        SessionTaskManager.remove_task(second_waiting)
        return (
            first_flag.is_set()
            and second_flag.is_set()
            and shared_handled
            and original.hold_calls == 1
            and original.release_calls == 1
            and shared.hold_calls == 1
            and shared.release_calls == 1
        )
    finally:
        SessionTaskManager.remove_task(first_waiting)
        SessionTaskManager._task_list.clear()


async def _test_wait_task_follows_target_unbind_without_old_channel_takeover():
    target_a = "WAITUNBINDTA|Group|1"
    target_b = "WAITUNBINDTB|Group|2"
    sender_id = "WAITUNBINDT|USER"
    target_union = await TargetUnionInfo.resolve_union(target_a)
    if not await target_union.bind_id(target_b):
        return False
    await TargetUnionBind.filter(target_id=target_b).update(channel_id=1)
    waiting = await _make_held_session(target_b, sender_id, "WAITUNBINDTB")
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(waiting, flag, all_=True, timeout=60)
    try:
        if not await target_union.unbind_id(target_b):
            return False
        old_channel = await _make_held_session(target_a, sender_id, "WAITUNBINDTA")
        original_target = await _make_held_session(target_b, sender_id, "WAITUNBINDTB")
        old_handled = await SessionTaskManager.check(old_channel)
        original_handled = await SessionTaskManager.check(original_target)
        await waiting.release_execution_resources()
        return (
            not old_handled
            and original_handled
            and flag.is_set()
            and old_channel.hold_calls == 0
            and original_target.hold_calls == 1
            and original_target.release_calls == 1
        )
    finally:
        SessionTaskManager.remove_task(waiting, all_=True)
        SessionTaskManager._task_list.clear()


async def _test_reply_wait_is_scoped_to_physical_platform_context():
    target_a = "WAITREPLYSA|Group|1"
    target_b = "WAITREPLYSB|Group|2"
    sender_a = "WAITREPLYSA|USER"
    sender_b = "WAITREPLYSB|USER"
    target_union = await TargetUnionInfo.resolve_union(target_a)
    sender_union = await SenderUnionInfo.resolve_union(sender_a)
    if not await target_union.bind_id(target_b) or not await sender_union.bind_id(sender_b):
        return False
    await TargetUnionBind.filter(target_id=target_b).update(channel_id=1)
    waiting = await _make_held_session(target_a, sender_a, "WAITREPLYSA")
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(waiting, flag, reply="same-message-id", timeout=60)
    try:
        other_platform = await _make_held_session(
            target_b,
            sender_b,
            "WAITREPLYSB",
            reply_id="same-message-id",
        )
        original_platform = await _make_held_session(
            target_a,
            sender_a,
            "WAITREPLYSA",
            reply_id="same-message-id",
        )
        other_handled = await SessionTaskManager.check(other_platform)
        original_handled = await SessionTaskManager.check(original_platform)
        await waiting.release_execution_resources()
        return (
            not other_handled
            and original_handled
            and flag.is_set()
            and other_platform.hold_calls == 0
            and original_platform.hold_calls == 1
            and original_platform.release_calls == 1
        )
    finally:
        SessionTaskManager.remove_task(waiting)
        SessionTaskManager._task_list.clear()


async def _test_wait_task_physical_index_survives_refresh_after_topology_change():
    target_a = "WAITREFRESHA|Group|1"
    target_b = "WAITREFRESHB|Group|2"
    sender_a = "WAITREFRESHA|USER"
    sender_b = "WAITREFRESHB|USER"
    target_union = await TargetUnionInfo.resolve_union(target_a)
    sender_union = await SenderUnionInfo.resolve_union(sender_a)
    if not await target_union.bind_id(target_b) or not await sender_union.bind_id(sender_b):
        return False
    await TargetUnionBind.filter(target_id=target_b).update(channel_id=1)
    waiting = await _make_held_session(target_b, sender_b, "WAITREFRESHB")
    flag = asyncio.Event()
    SessionTaskManager._task_list.clear()
    SessionTaskManager.add_task(waiting, flag, reply_pending=True, timeout=60)
    try:
        if not await sender_union.unbind_id(sender_b):
            return False
        await TargetUnionBind.filter(target_id=target_b).update(channel_id=2)
        await waiting.session_info.refresh_info()
        reply_set = SessionTaskManager.set_task_reply(waiting, "stable-reply")
        removed = SessionTaskManager.remove_task(waiting)
        return (
            reply_set
            and removed is not None
            and removed["reply"] == ("stable-reply",)
            and removed["reply_ready"].is_set()
            and not SessionTaskManager.get()
        )
    finally:
        SessionTaskManager.remove_task(waiting)
        SessionTaskManager._task_list.clear()


async def _test_task_bg_check_timeout():
    try:
        SessionTaskManager._task_list.clear()

        msg = MockMessageSession("~test")
        await msg.async_init("~test")

        flag = asyncio.Event()
        SessionTaskManager.add_task(msg, flag, timeout=0)

        await asyncio.sleep(0.01)

        await SessionTaskManager.bg_check()

        task_list = SessionTaskManager.get()
        session_info = msg.session_info
        task_info = task_list[session_info.target_id][session_info.sender_id][msg]
        if task_info["active"]:
            return False

        if not flag.is_set():
            return False

        SessionTaskManager._task_list.clear()

        return True
    except Exception:
        return False


async def _test_one_message_completes_only_one_wait_task():
    SessionTaskManager._task_list.clear()
    first = MockMessageSession("first prompt")
    await first.async_init("first prompt")
    second = MockMessageSession("second prompt")
    await second.async_init("second prompt")
    incoming = MockMessageSession("answer")
    await incoming.async_init("answer")
    first_flag = asyncio.Event()
    second_flag = asyncio.Event()
    SessionTaskManager.add_task(first, first_flag, timeout=60)
    SessionTaskManager.add_task(second, second_flag, timeout=60)
    try:
        handled = await SessionTaskManager.check(incoming)
        channel_tasks = SessionTaskManager.get()[first.session_info.target_id][first.session_info.sender_id]
        return (
            handled
            and first_flag.is_set()
            and not second_flag.is_set()
            and channel_tasks[first].get("result") is incoming
            and "result" not in channel_tasks[second]
            and channel_tasks[second]["active"]
        )
    finally:
        SessionTaskManager._task_list.clear()


STRICT_CONFIRM_TOKEN = "A1B2C3"


def _test_normalize_confirm_token():
    from akaribot.core.builtins.message.internal import I18NContext
    from akaribot.core.builtins.session.internal import normalize_confirm_token

    class FakeLocale:
        def t(self, key, **kwargs):
            return f"{key}|{kwargs['name']}"

    session_info = SimpleNamespace(locale=FakeLocale())
    templated = normalize_confirm_token(session_info, I18NContext("my_module.message.token", name="口令"))
    literal = normalize_confirm_token(session_info, " 原文口令 ")
    return templated == "my_module.message.token|口令" and literal == "原文口令"


async def _make_strict_confirm_waiter(target_id: str, sender_id: str, reply: str):
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.session.internal import MessageSession

    class StrictConfirmSession(MessageSession):
        captured = None

        async def send_message(self, message_chain, *args, **kwargs):
            self.captured = message_chain
            await SessionTaskManager.check(self)
            return type("Sent", (), {"message_id": ["strict-confirm-prompt"]})()

        async def end_typing(self):
            return None

    session_info = await SessionInfo.assign(
        target_id=target_id,
        target_from="TEST|Group",
        client_name="TEST",
        sender_id=sender_id,
        sender_from="TEST",
        messages=MessageChain.assign(reply),
        features=Features(support_button=True, support_reaction=True),
    )
    return StrictConfirmSession(session_info)


async def _test_wait_confirm_strict_accepts_exact_reply():
    from akaribot.core.builtins.message.elements import ButtonFrameElement
    from akaribot.core.constants import WaitCancelException

    SessionTaskManager._task_list.clear()
    msg = await _make_strict_confirm_waiter("TEST|Group|strict-accept", "TEST|strict-accept", STRICT_CONFIRM_TOKEN)
    try:
        with patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)):
            result = await msg.wait_confirm(
                "prompt", confirm_token=STRICT_CONFIRM_TOKEN, delete=False, timeout=0.05 * TIME_SCALE
            )
    except WaitCancelException:
        return False
    finally:
        SessionTaskManager._task_list.clear()
    values = msg.captured.values
    return (
        result is True
        and getattr(values[-1], "key", None) == "message.wait.confirm.prompt.strict"
        and values[-1].kwargs["token"] == STRICT_CONFIRM_TOKEN
        and not any(isinstance(element, ButtonFrameElement) for element in values)
    )


async def _test_wait_confirm_strict_rejects_confirm_word():
    from akaribot.core.constants import WaitCancelException

    SessionTaskManager._task_list.clear()
    msg = await _make_strict_confirm_waiter("TEST|Group|strict-reject", "TEST|strict-reject", "是")
    try:
        with patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)):
            await msg.wait_confirm("prompt", confirm_token=STRICT_CONFIRM_TOKEN, delete=False, timeout=0.02)
    except WaitCancelException:
        return msg.captured is not None
    finally:
        SessionTaskManager._task_list.clear()
    return False


async def _test_wait_confirm_strict_ignores_no_confirm_config():
    from akaribot.core.config.base import CoreConfig
    from akaribot.core.constants import WaitCancelException

    SessionTaskManager._task_list.clear()
    msg = await _make_strict_confirm_waiter("TEST|Group|strict-no-confirm", "TEST|strict-no-confirm", "是")
    try:
        with (
            patch.object(CoreConfig, "no_confirm", True),
            patch.object(PlatformAPI, "hold_context", new=AsyncMock(return_value=None)),
        ):
            await msg.wait_confirm("prompt", confirm_token=STRICT_CONFIRM_TOKEN, delete=False, timeout=0.02)
    except WaitCancelException:
        return msg.captured is not None
    finally:
        SessionTaskManager._task_list.clear()
    return False


async def _make_confirm_session(response: str, *, support_button: bool = True) -> MockMessageSession:
    msg = MockMessageSession(["~test", response], is_ci=True)
    await msg.async_init("~test")
    msg.session_info.support_button = support_button
    return msg


async def _test_mock_strict_confirm_accepts_token():
    msg = await _make_confirm_session(STRICT_CONFIRM_TOKEN)
    result = await msg.wait_confirm(confirm_token=STRICT_CONFIRM_TOKEN, delete=False)
    return result is True and not msg.buttons and any(STRICT_CONFIRM_TOKEN in action for action in msg.action)


async def _test_mock_strict_confirm_rejects_other_reply():
    msg = await _make_confirm_session("是")
    result = await msg.wait_confirm(confirm_token=STRICT_CONFIRM_TOKEN, delete=False)
    return result is False


async def _test_parser_hot_path_sql_compression():
    from tortoise import connections

    from akaribot.core.builtins.converter import converter
    from akaribot.core.builtins.message.chain import MessageChain
    from akaribot.core.builtins.parser.message import parser
    from akaribot.core.builtins.session.internal import MessageSession
    from akaribot.core.database.models import UNION_SCOPE_SENDER, clear_union_cache

    target_id = "TEST|Group|hotpath-sql-compress"
    normal_sender_id = "TEST|hotpath-sql-normal"
    blocked_sender_id = "TEST|hotpath-sql-blocked"
    conn = connections.get("default")

    async def count_queries(coro):
        queries = []
        orig_exec = conn.execute_query
        orig_dict = conn.execute_query_dict

        async def _exec(sql, values=None):
            queries.append(sql)
            return await orig_exec(sql, values)

        async def _dict(sql, values=None):
            queries.append(sql)
            return await orig_dict(sql, values)

        with (
            patch.object(conn, "execute_query", side_effect=_exec),
            patch.object(conn, "execute_query_dict", side_effect=_dict),
        ):
            await coro
        return queries

    target = await TargetUnionInfo.resolve_union(target_id)
    normal_sender = await SenderUnionInfo.resolve_union(normal_sender_id)
    blocked_sender = await SenderUnionInfo.resolve_union(blocked_sender_id)
    await blocked_sender.edit_attr("blocked", True)
    try:
        # 进程内刚构建的会话在处理常规群聊消息时跳过刷新查询。
        fresh_info = await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=normal_sender_id,
            messages=MessageChain.assign("just chatting here"),
        )
        fresh_queries = await count_queries(parser(MessageSession(fresh_info)))
        if fresh_queries:
            return False

        # 跨进程反序列化的常规群聊消息在场景缓存命中时延后加载发送者 Union，查询次数保持为 0。
        ipc_payload = converter.unstructure(fresh_info)
        ipc_info = converter.structure(ipc_payload, SessionInfo)
        clear_union_cache(UNION_SCOPE_SENDER)
        ipc_chat_queries = await count_queries(parser(MessageSession(ipc_info)))
        if ipc_chat_queries:
            return False

        # 跨进程反序列化的被封禁发送者触发命令时，按需加载发送者 Union 并由入口策略拦截。
        blocked_info = await SessionInfo.assign(
            target_id=target_id,
            target_from="TEST|Group",
            client_name="TEST",
            sender_id=blocked_sender_id,
            messages=MessageChain.assign("~coin"),
        )
        blocked_ipc = converter.structure(converter.unstructure(blocked_info), SessionInfo)
        clear_union_cache(UNION_SCOPE_SENDER)
        sent = []
        with patch.object(
            PlatformAPI, "send_message", new=AsyncMock(side_effect=lambda *a, **k: sent.append(a) or ["1"])
        ):
            await parser(MessageSession(blocked_ipc))
        return len(sent) == 0 and isinstance(blocked_ipc.sender_union_info, SenderUnionInfo)
    finally:
        await blocked_sender.delete_union()
        await normal_sender.delete_union()
        await target.delete_union()


@func_case
async def test_features(tester: Tester):
    """akaribot.core.builtins.session 平台特性、上下文与会话状态刷新测试"""
    await tester.test(_test_features_inject_action_text, "support_action_text 注入测试")
    await tester.test(_test_check_bot_state_records_session_info, "BotState 写入 SessionInfo 测试")
    await tester.test(_test_release_context_tolerates_prior_platform_cleanup, "平台先清理后的上下文释放测试")
    await tester.test(_test_context_manager_typing_lifecycle, "ContextManager 输入状态任务生命周期与缺失校验测试")
    await tester.test(_test_hold_normalizes_remote_context_unavailable, "跨进程 hold 上下文缺失规范化测试")
    await tester.test(_test_session_refresh_updates_derived_union_state, "SessionInfo 刷新派生状态测试")
    await tester.test(_test_session_refresh_does_not_recreate_deleted_unions, "SessionInfo 刷新不重新创建已删除 Union")
    await tester.test(_test_parser_hot_path_sql_compression, "parser 常规群聊零查询与命令按需加载用户 Union 测试")

    return tester


async def _test_unrelated_lock_release_causes_zero_false_wakeups():
    ExecutionLockList._list.clear()
    ExecutionLockList._acquired_at.clear()
    ExecutionLockList._reservations.clear()
    ExecutionLockList._key_waiters.clear()
    owners = []
    contenders = []
    wait_tasks = []
    other_owner = None
    try:
        for index in range(20):
            owner, contender = await _make_lock_contenders(f"TEST|lock-isolation-{index}")
            if not await ExecutionLockList.acquire(owner):
                return False
            owners.append(owner)
            contenders.append(contender)
        other_owner, _ = await _make_lock_contenders("TEST|lock-isolation-unrelated")

        for contender in contenders:
            wait_tasks.append(asyncio.create_task(ExecutionLockList.acquire(contender, wait=True)))
        if not await _wait_until(
            lambda: all(f"TEST|lock-isolation-{index}" in ExecutionLockList._key_waiters for index in range(20))
        ):
            return False

        watched_senders = {f"TEST|lock-isolation-{index}" for index in range(20)}
        woken_senders: list[str] = []
        original_current_keys = ExecutionLockList._current_keys

        async def tracked_current_keys(msg):
            sender_id = ExecutionLockList._subject(msg).session_info.sender_id
            if sender_id in watched_senders:
                woken_senders.append(sender_id)
            return await original_current_keys(msg)

        with patch.object(ExecutionLockList, "_current_keys", side_effect=tracked_current_keys):
            for _ in range(3):
                if not await ExecutionLockList.acquire(other_owner):
                    return False
                ExecutionLockList.remove(other_owner)
            await asyncio.sleep(0.02)
            # 释放无关身份的租约时，20 个等待中的竞争者均保持休眠，0 次误唤醒。
            if woken_senders or any(task.done() for task in wait_tasks):
                return False

            ExecutionLockList.remove(owners[0])
            acquired = await asyncio.wait_for(wait_tasks[0], timeout=1 * TIME_SCALE)
            await asyncio.sleep(0.02)
            # 释放匹配租约后仅唤醒对应的竞争者，其余 19 个等待者仍无误唤醒。
            if not acquired or set(woken_senders) != {"TEST|lock-isolation-0"}:
                return False
            if any(task.done() for task in wait_tasks[1:]):
                return False
        return True
    finally:
        for task in wait_tasks:
            if not task.done():
                task.cancel()
        if wait_tasks:
            await asyncio.gather(*wait_tasks, return_exceptions=True)
        for msg in (*owners, *contenders):
            ExecutionLockList.remove(msg)
        if other_owner is not None:
            ExecutionLockList.remove(other_owner)
        ExecutionLockList._list.clear()
        ExecutionLockList._acquired_at.clear()
        ExecutionLockList._reservations.clear()
        ExecutionLockList._key_waiters.clear()


@func_case
async def test_execution_lock(tester: Tester):
    """akaribot.core.builtins.session.lock 模块 ExecutionLockList 测试"""
    await tester.test(_test_lock_add_remove, "ExecutionLockList 添加和移除测试")
    await tester.test(_test_lock_expires_after_timeout, "ExecutionLockList 持有超时自动解除测试")
    await tester.test(_test_waiting_acquire_wakes_on_lease_expiry, "等待中的命令在锁超时后解除阻塞测试")
    await tester.test(_test_unrelated_lock_release_causes_zero_false_wakeups, "释放无关执行锁零误唤醒测试")
    await tester.test(_test_lock_shared_by_bound_identities, "ExecutionLockList 绑定身份共享测试")
    await tester.test(_test_lock_non_owner_cannot_release, "ExecutionLockList 非所有者不能释放测试")
    await tester.test(_test_old_owner_cannot_release_reacquired_lock, "ExecutionLockList 旧所有者幂等释放测试")
    await tester.test(_test_lock_detects_union_merge_by_physical_bindings, "Union 合并后物理账号锁冲突测试")
    await tester.test(_test_wait_resume_reacquires_after_competing_command, "等待 continuation 安全重新获取锁测试")
    await tester.test(_test_cancelled_wait_leaves_no_task_or_lease, "取消等待清理等待对象与租约测试")
    await tester.test(
        _test_execution_lock_state_does_not_survive_session_serialization,
        "SessionInfo 序列化不复制租约所有权测试",
    )
    await tester.test(_test_partial_overlap_merge_reservations_do_not_deadlock, "部分重叠 merge reservation 仲裁测试")
    await tester.test(_test_active_sender_leases_are_barriered_before_merge, "活跃 Sender Union 合并 barrier 测试")
    await tester.test(_test_cross_user_wait_result_keeps_root_lock_subject, "跨用户等待结果保持原锁主体测试")
    await tester.test(
        _test_wait_result_session_releases_shared_lease,
        "等待结果会话再次等待时释放共享租约测试",
    )
    await tester.test(_test_wait_result_unknown_command_cleans_up_shared_lease, "等待结果未知命令清理共享租约测试")
    await tester.test(_test_sleep_waits_for_competing_lease_before_resuming, "sleep continuation 等待重新获取锁测试")
    await tester.test(_test_cancelled_sleep_reacquire_keeps_competing_lease, "取消 sleep 重新获取锁不破坏竞争租约")

    return tester


@func_case
async def test_session_task(tester: Tester):
    """akaribot.core.builtins.session.tasks 模块 SessionTaskManager 测试"""
    await tester.test(_test_send_message_binds_button_callback_reply_id, "按钮回调虚拟回复 ID 绑定测试")
    await tester.test(_test_button_callback_registered_before_send_returns, "按钮回调发送前注册测试")
    await tester.test(_test_send_failure_does_not_leave_callback, "回调发送失败清理测试")
    await tester.test(_test_virtual_reply_id_triggers_callback, "虚拟 reply_id 复用回调匹配测试")
    await tester.test(_test_public_button_callback_accepts_other_sender, "公开按钮回调允许其他用户测试")
    await tester.test(_test_callback_remains_active_across_aliases, "回调别名有效期内重复触发测试")
    await tester.test(_test_callback_once_is_consumed_across_aliases, "一次性回调别名核销测试")
    await tester.test(_test_shared_callback_fallback_is_not_guessed, "回调共享回退消歧测试")
    await tester.test(
        _test_pending_plain_callbacks_make_bot_fallback_ambiguous,
        "无按钮回调发送前注册与回退消歧测试",
    )
    await tester.test(_test_callback_primary_id_beats_fallback, "回调主 ID 优先于回退测试")
    await tester.test(_test_callback_ignores_missing_reply_id, "回调忽略无 reply_id 消息测试")
    await tester.test(_test_callback_is_scoped_by_message_channel, "回调按消息通道隔离测试")
    await tester.test(_test_callback_finish_is_consumed_as_control_flow, "回调正常结束控制流测试")
    await tester.test(_test_callback_rejects_other_physical_sender, "回调校验物理发送者身份测试")
    await tester.test(_test_callback_ttl_checked_on_use, "回调即时 TTL 测试")
    await tester.test(_test_repeatable_callback_is_serialized, "可重复回调串行执行测试")
    await tester.test(_test_parser_rejects_blocked_wait_responder_before_task_check, "全局屏蔽者不完成等待测试")
    await tester.test(_test_wait_confirm_ignores_unrelated_message, "确认等待忽略非确认消息测试")
    await tester.test(_test_wait_next_message_allows_parser_fallthrough, "下一条消息等待继续常规解析测试")
    await tester.test(_test_command_message_skips_fallthrough_wait, "命令消息不完成并行等待测试")
    await tester.test(_test_cancel_wait_wakes_pending_waiter, "取消等待任务唤醒等待对象测试")
    await tester.test(_test_parser_runs_command_during_fallthrough_wait, "并行等待期间命令正常执行测试")
    await tester.test(_test_parser_rejects_banned_callback_responder_before_task_check, "场景屏蔽者不执行回调测试")
    await tester.test(_test_reply_task_normalizes_integer_reply_id, "等待回复 ID 类型规范化测试")
    await tester.test(_test_wait_task_follows_sender_union_merge, "等待对象跟随 Sender Union 合并测试")
    await tester.test(
        _test_wait_task_follows_sender_unbind_without_old_owner_takeover,
        "等待对象跟随 Sender 解绑并隔离旧账号测试",
    )
    await tester.test(
        _test_wait_task_follows_target_merge_and_current_channel,
        "等待对象跟随 Target 合并与当前通道测试",
    )
    await tester.test(
        _test_wait_task_follows_target_unbind_without_old_channel_takeover,
        "等待对象跟随 Target 解绑并隔离旧场景测试",
    )
    await tester.test(
        _test_reply_wait_is_scoped_to_physical_platform_context,
        "wait_reply 物理平台场景隔离测试",
    )
    await tester.test(
        _test_wait_task_physical_index_survives_refresh_after_topology_change,
        "等待对象拓扑变化后稳定清理索引测试",
    )
    await tester.test(_test_task_bg_check_timeout, "SessionTaskManager.bg_check() 超时处理测试")
    await tester.test(_test_one_message_completes_only_one_wait_task, "单条输入仅完成 1 个等待任务")
    await tester.test(_test_inactive_wait_releases_context_acquired_during_hold, "失效等待对象释放已获取 context")
    await tester.test(
        _test_ready_reply_is_not_blocked_by_earlier_pending_reply, "前序等待未完成时，已就绪的回复可立即完成"
    )
    await tester.test(_test_wait_reply_send_failure_unblocks_pending_parser, "reply 发送失败解除 pending parser")

    return tester


@func_case
async def test_message_session_lifecycle(tester: Tester):
    """akaribot.core.builtins.session.internal 消息发送与等待生命周期测试。"""
    await tester.test(_test_wait_next_message_registers_before_fast_reply, "快速回复不丢失测试")
    await tester.test(_test_wait_next_message_preserves_choice_rows, "等待选项保留明确指定的按钮行测试")
    await tester.test(_test_wait_confirm_any_message_retracts_prompt, "确认否定或任意消息撤回提示测试")
    await tester.test(_test_wait_confirm_restores_typing_prompt, "确认成功后恢复输入提示测试")
    await tester.test(_test_wait_confirm_keeps_typing_off_without_active_prompt, "未展示提示时等待不触发输入状态测试")
    await tester.test(_test_waits_restore_typing_prompt_after_timeout, "等待超时后恢复输入提示测试")
    await tester.test(_test_wait_reply_registers_before_send_returns, "引用回复发送前注册测试")
    await tester.test(_test_wait_reply_timeout_covers_pending_send, "reply 发送阶段受统一超时约束测试")
    await tester.test(_test_wait_reply_none_timeout_keeps_pending_send, "reply 无限超时保留测试")
    await tester.test(_test_cancelled_wait_reply_deletes_sent_prompt, "reply 外部取消撤回提示测试")
    await tester.test(
        _test_wait_reply_committed_result_beats_timeout_observation,
        "reply 已提交结果优先于超时观察测试",
    )
    await tester.test(
        _test_wait_reply_delete_failure_does_not_mask_cancellation,
        "reply 撤回失败不覆盖取消测试",
    )
    await tester.test(_test_wait_result_context_release_retries_once, "等待结果 context 释放失败重试测试")
    await tester.test(_test_wait_confirm_can_preserve_merge_barrier, "冲突选择等待保持 merge barrier 测试")
    await tester.test(_test_parser_wait_result_keeps_root_merge_barrier, "真实 parser 保持根 merge barrier 测试")
    return tester


@func_case
async def test_strict_confirmation(tester: Tester):
    """akaribot.core.builtins.session.internal 严格确认测试"""
    await tester.test(_test_normalize_confirm_token, "严格确认口令规范化与 I18N 占位符解析")
    await tester.test(_test_wait_confirm_strict_accepts_exact_reply, "原样回复口令通过严格确认")
    await tester.test(_test_wait_confirm_strict_rejects_confirm_word, "确认词不能通过严格确认")
    await tester.test(_test_wait_confirm_strict_ignores_no_confirm_config, "no_confirm 配置不跳过严格确认")
    await tester.test(_test_mock_strict_confirm_accepts_token, "测试会话严格确认接受口令")
    await tester.test(_test_mock_strict_confirm_rejects_other_reply, "测试会话严格确认拒绝其他文本")

    return tester
