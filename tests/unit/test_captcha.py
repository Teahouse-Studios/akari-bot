"""QQBot 入群验证码模块单元测试。"""

import asyncio

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core.builtins.message.elements import ButtonFrameElement, I18NContextElement, ImageElement
from core.builtins.session.features import Features
from core.builtins.session.info import EventInfo, SessionInfo
from core.builtins.session.internal import MessageSession
from core.builtins.utils import command_prefix
from core.config.core import CoreConfig
from core.constants.exceptions import SessionFinished
from core.database.models import SenderUnionInfo, TargetUnionInfo
from core.queue.errors import RpcRemoteError
from core.tester import Tester, func_case, mock_config
from modules.captcha import (
    CAPTCHA_BUTTON_ROWS,
    CAPTCHA_BUTTONS_PER_ROW,
    CAPTCHA_CHOICE_COUNT,
    CAPTCHA_EMOTE_ANSWER_OFFSET,
    CAPTCHA_EMOTE_DIR,
    CAPTCHA_EMOTES,
    captcha_emote_name,
    kick as process_kick,
    make_emote_choices,
    member_joined,
    member_left,
    timeout as process_timeout,
    token as process_token,
)
from modules.captcha.database.models import CaptchaChallenge, CaptchaTrust
from modules.captcha.service import (
    CAPTCHA_DEFAULT_TIMEOUT_MINUTES,
    CAPTCHA_KICK_DELAY_SECONDS,
    CAPTCHA_KICK_KEY,
    CAPTCHA_TIMEOUT_KEY,
    KICK_DISABLED,
    KICK_FAILED,
    KICK_REMOVED,
    kick_challenge_member,
    process_pending_challenges,
    trust_challenge,
    verification_id,
)

MYSQL_MAX_INDEX_BYTES = 3072
UTF8MB4_MAX_BYTES_PER_CHAR = 4


def _test_captcha_indexes_fit_mysql_limit():
    for model in (CaptchaTrust, CaptchaChallenge):
        for field in model._meta.fields_map.values():
            if not (getattr(field, "index", False) or getattr(field, "unique", False) or getattr(field, "pk", False)):
                continue
            max_length = getattr(field, "max_length", None)
            if max_length and max_length * UTF8MB4_MAX_BYTES_PER_CHAR > MYSQL_MAX_INDEX_BYTES:
                return False

        for index in model._meta.indexes:
            if not isinstance(index, tuple):
                continue
            index_bytes = sum(
                (getattr(model._meta.fields_map[field_name], "max_length", 0) or 0) * UTF8MB4_MAX_BYTES_PER_CHAR
                for field_name in index
            )
            if index_bytes > MYSQL_MAX_INDEX_BYTES:
                return False
    return True


def _test_token_command_registered_under_captcha():
    from core.loader import ModulesManager

    captcha_module = ModulesManager.modules.get("captcha")
    # 独立 token 模块已并入 captcha，命令需声明免启用才能在私聊直接使用。
    if captcha_module is None or "token" in ModulesManager.modules:
        return False
    matches = [meta for meta in captcha_module.command_list.set if meta.available_without_enable]
    return (
        len(matches) == 1
        and matches[0].function is process_token
        and matches[0].available_for == ["QQBot"]
        and "QQBot" in captcha_module.available_for
    )


def _test_emote_choices_are_valid():
    if len(CAPTCHA_EMOTES) < CAPTCHA_CHOICE_COUNT:
        return False
    answer = CAPTCHA_EMOTE_ANSWER_OFFSET
    choices = make_emote_choices(answer)
    return (
        len(choices) == CAPTCHA_CHOICE_COUNT
        and len(set(choices)) == CAPTCHA_CHOICE_COUNT
        and answer in choices
        and all(captcha_emote_name(choice) in CAPTCHA_EMOTES for choice in choices)
        and all((CAPTCHA_EMOTE_DIR / f"{name}.gif").is_file() for name in CAPTCHA_EMOTES)
    )


async def _test_captcha_event_and_private_token():
    target_id = "QQBot|Group|captcha_test"
    sender_id = "QQBot|captcha_user"
    target = await TargetUnionInfo.get_by_target_id(target_id)
    await target.edit_target_data("command_prefix", ["!"])
    group_session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    restrict = AsyncMock(return_value=None)
    sent_messages = []

    async def send_message(_self, message, **_kwargs):
        sent_messages.append(message)
        return SimpleNamespace(message_id=["verification-message"])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=group_session)),
        patch.object(MessageSession, "restrict_member", new=restrict),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)
        await member_joined(event)

    challenge_id = verification_id(group_session.target_union_id, group_session.sender_union_id)
    challenge = await CaptchaChallenge.get(challenge_id=challenge_id)
    frame = next((element for element in sent_messages[0] if isinstance(element, ButtonFrameElement)), None)
    prompt = next((element for element in sent_messages[0] if isinstance(element, I18NContextElement)), None)
    button_values = [button.value for row in frame.rows for button in row.buttons] if frame else []
    rendered_prompt = group_session.locale.t(prompt.key, **prompt.kwargs) if prompt else ""
    if (
        challenge.status != "pending"
        or len(challenge.choices) != CAPTCHA_CHOICE_COUNT
        or challenge.answer not in challenge.choices
        or restrict.await_count != 1
        or frame is None
        or len(button_values) != CAPTCHA_CHOICE_COUNT
        or len(frame.rows) != CAPTCHA_BUTTON_ROWS
        or any(len(row.buttons) != CAPTCHA_BUTTONS_PER_ROW for row in frame.rows)
        or any(button.small for row in frame.rows for button in row.buttons)
        or any(not value.startswith(f"!captcha token {challenge.token} ") for value in button_values)
        or prompt is None
        or prompt.kwargs["command"] != f"{command_prefix[0]}captcha token {challenge.token}"
        or f"```\n{command_prefix[0]}captcha token {challenge.token}\n```" not in rendered_prompt
        or event.prefixes[0] != "!"
    ):
        return False

    private_session = await SessionInfo.assign(
        target_id="QQBot|C2C|captcha_user",
        target_from="QQBot|C2C",
        client_name="QQBot",
        sender_id=group_session.sender_id,
        sender_from="QQBot",
        is_private=True,
    )
    msg = MessageSession(session_info=private_session)
    origin = AsyncMock()
    origin.unrestrict_member.return_value = None
    responses = []

    async def finish(_self, message=None, **_kwargs):
        responses.append(message)
        raise SessionFinished

    with (
        patch("modules.captcha.get_origin_session", new=AsyncMock(return_value=origin)),
        patch("modules.captcha.notify_origin", new=AsyncMock()),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token)
        except SessionFinished:
            pass

    await challenge.refresh_from_db()
    return (
        challenge.status == "verified"
        and await CaptchaTrust.exists(trust_id=challenge_id)
        and origin.unrestrict_member.await_count == 1
        and bool(responses)
    )


async def _test_challenge_prompt_reports_timeout_minutes():
    target_id = "QQBot|Group|captcha_prompt_timeout"
    sender_id = "QQBot|captcha_prompt_timeout_user"
    target = await TargetUnionInfo.get_by_target_id(target_id)
    await target.edit_target_data(CAPTCHA_TIMEOUT_KEY, 15)
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    sent = []

    async def send_message(_self, message, **_kwargs):
        sent.append(message)
        return SimpleNamespace(message_id=["verification-message"])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=AsyncMock(return_value=None)),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    prompts = [
        element
        for message in sent
        for element in message
        if isinstance(element, I18NContextElement) and element.key == "captcha.message.challenge"
    ]
    return [prompt.kwargs.get("minutes") for prompt in prompts] == [15]


async def _test_wrong_button_marks_challenge_failed():
    target_id = "QQBot|Group|captcha_wrong_answer"
    sender_id = "QQBot|captcha_wrong_answer_user"
    group_session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )

    async def send_message(_self, _message, **_kwargs):
        return SimpleNamespace(message_id=["verification-message"])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=group_session)),
        patch.object(MessageSession, "restrict_member", new=AsyncMock(return_value=None)),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    challenge_id = verification_id(group_session.target_union_id, group_session.sender_union_id)
    challenge = await CaptchaChallenge.get(challenge_id=challenge_id)
    msg = MessageSession(session_info=group_session)
    notify = AsyncMock()
    origin = AsyncMock()
    sent = []

    async def send_message(_self, message=None, **_kwargs):
        sent.append(message)
        return SimpleNamespace(message_id=["wrong-answer"])

    async def finish(_self, _message=None, **_kwargs):
        raise SessionFinished

    wrong_answer = next(value for value in range(1, 101) if value != challenge.answer)
    with (
        patch("modules.captcha.get_origin_session", new=AsyncMock(return_value=origin)),
        patch("modules.captcha.notify_origin", new=notify),
        patch.object(MessageSession, "send_message", new=send_message),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token, wrong_answer)
        except SessionFinished:
            pass

    await challenge.refresh_from_db()
    return (
        challenge.status == "failed"
        and notify.await_count == 0
        and [message.key for message in sent] == ["token.message.incorrect"]
        and origin.unrestrict_member.await_count == 0
        and origin.kick_member.await_count == 0
    )


async def _test_preparing_challenge_resumes_after_restart():
    target_id = "QQBot|Group|captcha_resume"
    sender_id = "QQBot|captcha_resume_user"
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    challenge_id = verification_id(session.target_union_id, session.sender_union_id)
    challenge = await CaptchaChallenge.create(
        challenge_id=challenge_id,
        target_union_id=session.target_union_id,
        sender_union_id=session.sender_union_id,
        target_id=target_id,
        sender_id=sender_id,
        token="resume-token",
        answer=42,
        choices=[1, 21, 42, 63, 84],
        status="preparing",
    )

    async def send_message(_self, _message, **_kwargs):
        return SimpleNamespace(message_id=["verification-message"])

    restrict = AsyncMock(return_value=None)
    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=restrict),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    await challenge.refresh_from_db()
    return (
        challenge.status == "pending"
        and challenge.token == "resume-token"
        and len(challenge.choices) == CAPTCHA_CHOICE_COUNT
        and challenge.answer in challenge.choices
        and restrict.await_count == 1
    )


async def _test_delivery_failure_marks_error_after_successful_unrestrict():
    target_id = "QQBot|Group|captcha-delivery-cleanup-success"
    sender_id = "QQBot|captcha-delivery-cleanup-success-user"
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    unrestrict = AsyncMock(return_value=None)

    async def send_message(_self, _message, **_kwargs):
        return SimpleNamespace(message_id=[])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=AsyncMock(return_value=None)),
        patch.object(MessageSession, "unrestrict_member", new=unrestrict),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    challenge = await CaptchaChallenge.get(
        challenge_id=verification_id(session.target_union_id, session.sender_union_id)
    )
    return challenge.status == "error" and unrestrict.await_count == 1


async def _test_delivery_failure_keeps_active_status_when_unrestrict_fails():
    target_id = "QQBot|Group|captcha-delivery-cleanup-failed"
    sender_id = "QQBot|captcha-delivery-cleanup-failed-user"
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    unrestrict = AsyncMock(side_effect=RpcRemoteError("platform rejected unrestrict"))

    async def send_message(_self, _message, **_kwargs):
        return SimpleNamespace(message_id=[])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=AsyncMock(return_value=None)),
        patch.object(MessageSession, "unrestrict_member", new=unrestrict),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    challenge = await CaptchaChallenge.get(
        challenge_id=verification_id(session.target_union_id, session.sender_union_id)
    )
    return challenge.status == "failed" and unrestrict.await_count == 1


async def _test_emote_captcha_uses_localized_buttons():
    target_id = "QQBot|Group|captcha_emote"
    sender_id = "QQBot|captcha_emote_user"
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(
            support_button=True,
            support_image=True,
            support_markdown=True,
            read_all_messages=True,
        ),
    )
    session.bot_name = "测试机器人"
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    sent_messages = []

    async def send_message(_self, message, **_kwargs):
        sent_messages.append((_self.session_info.support_markdown, message if isinstance(message, list) else [message]))
        return SimpleNamespace(message_id=["emote-verification-message"])

    with (
        mock_config(CoreConfig, use_emote=True),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=AsyncMock(return_value=None)),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    challenge_id = verification_id(session.target_union_id, session.sender_union_id)
    challenge = await CaptchaChallenge.get(challenge_id=challenge_id)
    image_markdown, image_message = sent_messages[0]
    prompt_markdown, message = sent_messages[1]
    welcome = next(
        (
            element
            for element in message
            if isinstance(element, I18NContextElement) and element.key == "captcha.message.emote_welcome"
        ),
        None,
    )
    prompt = next(
        (
            element
            for element in message
            if isinstance(element, I18NContextElement) and element.key == "captcha.message.emote_challenge"
        ),
        None,
    )
    image = next((element for element in image_message if isinstance(element, ImageElement)), None)
    frame = next((element for element in message if isinstance(element, ButtonFrameElement)), None)
    emote_name = captcha_emote_name(challenge.answer)
    buttons = [button for row in frame.rows for button in row.buttons] if frame else []
    expected_labels = [session.locale.t(f"captcha.emote.{captcha_emote_name(choice)}") for choice in challenge.choices]
    rendered_prompt = session.locale.t(prompt.key, **prompt.kwargs) if prompt else ""
    rendered_welcome = session.locale.t(welcome.key) if welcome else ""

    return (
        challenge.status == "pending"
        and len(sent_messages) == 2
        and emote_name in CAPTCHA_EMOTES
        and not image_markdown
        and prompt_markdown
        and session.support_markdown
        and welcome is not None
        and welcome.key == "captcha.message.emote_welcome"
        and rendered_welcome
        and rendered_welcome != welcome.key
        and prompt is not None
        and prompt.kwargs["bot_name"] == "测试机器人"
        and f"```\n{command_prefix[0]}captcha token {challenge.token}\n```" in rendered_prompt
        and image is not None
        and image.path == str(CAPTCHA_EMOTE_DIR / f"{emote_name}.gif")
        and [button.show for button in buttons] == expected_labels
        and [int(button.value.rsplit(maxsplit=1)[1]) for button in buttons] == challenge.choices
        and len(frame.rows) == CAPTCHA_BUTTON_ROWS
        and all(len(row.buttons) == CAPTCHA_BUTTONS_PER_ROW for row in frame.rows)
        and all(not button.small for button in buttons)
    )


async def _test_emote_captcha_restores_markdown_after_send_error():
    target_id = "QQBot|Group|captcha-emote-markdown-error"
    sender_id = "QQBot|captcha-emote-markdown-error-user"
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(
            support_button=True,
            support_image=True,
            support_markdown=False,
            read_all_messages=True,
        ),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )

    with (
        mock_config(CoreConfig, use_emote=True),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=AsyncMock(return_value=None)),
        patch.object(MessageSession, "send_message", new=AsyncMock(side_effect=RuntimeError("send failed"))),
    ):
        try:
            await member_joined(event)
        except RuntimeError:
            pass
        else:
            return False

    return session.support_markdown is False


async def _test_member_left_removes_verification_records():
    target_id = "QQBot|Group|captcha_member_left"
    sender_id = "QQBot|captcha_member_left_user"
    event = await EventInfo.assign(
        event_name="member_left",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    challenge_id = "opaque-migrated-captcha-member-left"
    await CaptchaChallenge.create(
        challenge_id=challenge_id,
        target_union_id=event.target_union_id,
        sender_union_id=event.sender_union_id,
        target_id=target_id,
        sender_id=sender_id,
        token="member-left-token",
        answer=42,
        choices=[1, 21, 42, 63, 84],
        status="pending",
    )
    await CaptchaTrust.create(
        trust_id=challenge_id,
        target_union_id=event.target_union_id,
        sender_union_id=event.sender_union_id,
    )

    await member_left(event)
    await member_left(event)

    return not await CaptchaChallenge.exists(challenge_id=challenge_id) and not await CaptchaTrust.exists(
        target_union_id=event.target_union_id,
        sender_union_id=event.sender_union_id,
    )


async def _test_sender_union_merge_migrates_captcha_references():
    target = await TargetUnionInfo.resolve_union("QQBot|Group|captcha-merge-sender-target")
    keep = await SenderUnionInfo.resolve_union("QQBot|captcha-merge-sender-keep")
    other = await SenderUnionInfo.resolve_union("QQBot|captcha-merge-sender-other")
    old_trust_id = verification_id(target.union_id, other.union_id)
    challenge = await CaptchaChallenge.create(
        challenge_id=old_trust_id,
        target_union_id=target.union_id,
        sender_union_id=other.union_id,
        target_id="QQBot|Group|captcha-merge-sender-target",
        sender_id="QQBot|captcha-merge-sender-other",
        token="captcha-merge-sender-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    await CaptchaTrust.create(
        trust_id=old_trust_id,
        target_union_id=target.union_id,
        sender_union_id=other.union_id,
    )

    merged = await keep.merge_union(other)
    await challenge.refresh_from_db()
    new_trust_id = verification_id(target.union_id, merged.union_id)
    return (
        challenge.sender_union_id == merged.union_id
        and challenge.challenge_id == old_trust_id
        and await CaptchaTrust.exists(
            trust_id=new_trust_id,
            target_union_id=target.union_id,
            sender_union_id=merged.union_id,
        )
        and not await CaptchaTrust.exists(trust_id=old_trust_id)
    )


async def _test_sender_unbind_moves_active_challenge_only():
    target = await TargetUnionInfo.resolve_union("QQBot|Group|captcha-unbind-sender-target")
    kept_id = "QQBot|captcha-unbind-sender-kept"
    split_id = "QQBot|captcha-unbind-sender-split"
    sender = await SenderUnionInfo.resolve_union(kept_id)
    if not await sender.bind_id(split_id):
        return False

    old_trust_id = verification_id(target.union_id, sender.union_id)
    active = await CaptchaChallenge.create(
        challenge_id="captcha-unbind-sender-active",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id="QQBot|Group|captcha-unbind-sender-target",
        sender_id=split_id,
        token="captcha-unbind-sender-active-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    sibling = await CaptchaChallenge.create(
        challenge_id="captcha-unbind-sender-sibling",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id="QQBot|Group|captcha-unbind-sender-target",
        sender_id=kept_id,
        token="captcha-unbind-sender-sibling-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    verified = await CaptchaChallenge.create(
        challenge_id="captcha-unbind-sender-verified",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id="QQBot|Group|captcha-unbind-sender-target",
        sender_id=split_id,
        token="captcha-unbind-sender-verified-token",
        answer=42,
        choices=[42],
        status="verified",
    )
    await CaptchaTrust.create(
        trust_id=old_trust_id,
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
    )

    split = await sender.unbind_id(split_id)
    if not split:
        return False
    await active.refresh_from_db()
    await sibling.refresh_from_db()
    await verified.refresh_from_db()
    return (
        active.sender_union_id == split.union_id
        and sibling.sender_union_id == sender.union_id
        and verified.sender_union_id == sender.union_id
        and await CaptchaTrust.exists(trust_id=old_trust_id, sender_union_id=sender.union_id)
        and not await CaptchaTrust.exists(sender_union_id=split.union_id)
    )


async def _test_sender_unbind_during_member_join_preserves_challenge_migration():
    target_id = "QQBot|Group|captcha-concurrent-unbind-sender-target"
    kept_id = "QQBot|captcha-concurrent-unbind-sender-kept"
    split_id = "QQBot|captcha-concurrent-unbind-sender-split"
    sender = await SenderUnionInfo.resolve_union(kept_id)
    if not await sender.bind_id(split_id):
        return False
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=split_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=split_id,
        sender_from="QQBot",
    )
    result = {}

    async def restrict_member(_self, _user_id, _duration=None, **_kwargs):
        result["split"] = await sender.unbind_id(split_id)
        return None

    async def send_message(_self, _message, **_kwargs):
        return SimpleNamespace(message_id=["verification-message"])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=restrict_member),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    split = result.get("split")
    challenge = await CaptchaChallenge.get_or_none(sender_id=split_id)
    return bool(split and challenge and challenge.status == "pending" and challenge.sender_union_id == split.union_id)


async def _test_sender_unbind_during_token_moves_trust_to_current_union():
    target_id = "QQBot|Group|captcha-token-unbind-sender-target"
    kept_id = "QQBot|captcha-token-unbind-sender-kept"
    split_id = "QQBot|captcha-token-unbind-sender-split"
    target = await TargetUnionInfo.resolve_union(target_id)
    sender = await SenderUnionInfo.resolve_union(kept_id)
    if not await sender.bind_id(split_id):
        return False
    challenge = await CaptchaChallenge.create(
        challenge_id="captcha-token-unbind-sender-challenge",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id=target_id,
        sender_id=split_id,
        token="captcha-token-unbind-sender-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    token_session = await SessionInfo.assign(
        target_id="QQBot|C2C|captcha-token-unbind-sender",
        target_from="QQBot|C2C",
        client_name="QQBot",
        sender_id=split_id,
        sender_from="QQBot",
        is_private=True,
    )
    msg = MessageSession(session_info=token_session)
    origin = AsyncMock()
    result = {}

    async def unrestrict_member(_user_id, **_kwargs):
        result["split"] = await sender.unbind_id(split_id)
        return None

    async def finish(_self, message=None, **_kwargs):
        result["finish"] = message.key if isinstance(message, I18NContextElement) else None
        raise SessionFinished

    origin.unrestrict_member.side_effect = unrestrict_member
    notify = AsyncMock()
    with (
        patch("modules.captcha.get_origin_session", new=AsyncMock(return_value=origin)),
        patch("modules.captcha.notify_origin", new=notify),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token)
        except SessionFinished:
            pass

    split = result.get("split")
    await challenge.refresh_from_db()
    return bool(
        split
        and challenge.status == "verified"
        and challenge.sender_union_id == split.union_id
        and await CaptchaTrust.exists(
            trust_id=verification_id(target.union_id, split.union_id),
            target_union_id=target.union_id,
            sender_union_id=split.union_id,
        )
        and not await CaptchaTrust.exists(sender_union_id=sender.union_id)
        and result.get("finish") == "token.message.success"
        and notify.await_count == 1
    )


async def _test_token_does_not_report_success_when_trust_fails():
    target_id = "QQBot|Group|captcha-token-trust-failed-target"
    sender_id = "QQBot|captcha-token-trust-failed-sender"
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    challenge = await CaptchaChallenge.create(
        challenge_id="captcha-token-trust-failed-challenge",
        target_union_id=session.target_union_id,
        sender_union_id=session.sender_union_id,
        target_id=target_id,
        sender_id=sender_id,
        token="captcha-token-trust-failed-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    msg = MessageSession(session_info=session)
    origin = AsyncMock()
    origin.unrestrict_member.return_value = None
    result = {}

    async def finish(_self, message=None, **_kwargs):
        result["finish"] = message.key if isinstance(message, I18NContextElement) else None
        raise SessionFinished

    notify = AsyncMock()
    with (
        patch("modules.captcha.get_origin_session", new=AsyncMock(return_value=origin)),
        patch("modules.captcha.trust_challenge", new=AsyncMock(return_value=False)),
        patch("modules.captcha.notify_origin", new=notify),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token)
        except SessionFinished:
            pass

    await challenge.refresh_from_db()
    return (
        challenge.status == "pending"
        and result.get("finish") == "token.message.unavailable"
        and notify.await_count == 0
    )


async def _test_trust_challenge_rolls_back_partial_persistence():
    target = await TargetUnionInfo.resolve_union("QQBot|Group|captcha-trust-rollback-target")
    sender = await SenderUnionInfo.resolve_union("QQBot|captcha-trust-rollback-sender")
    challenge = await CaptchaChallenge.create(
        challenge_id="captcha-trust-rollback-challenge",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id="QQBot|Group|captcha-trust-rollback-target",
        sender_id="QQBot|captcha-trust-rollback-sender",
        token="captcha-trust-rollback-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    trust_id = verification_id(target.union_id, sender.union_id)

    with (
        patch.object(CaptchaChallenge, "save", new=AsyncMock(side_effect=RuntimeError("save failed"))),
        patch("modules.captcha.service.Logger.exception"),
    ):
        succeeded = await trust_challenge(challenge)

    fresh = await CaptchaChallenge.get(challenge_id=challenge.challenge_id)
    return (
        not succeeded
        and challenge.status == "pending"
        and fresh.status == "pending"
        and fresh.verified_at is None
        and not await CaptchaTrust.exists(trust_id=trust_id)
    )


async def _test_member_left_rolls_back_partial_cleanup():
    target_id = "QQBot|Group|captcha-member-left-rollback-target"
    sender_id = "QQBot|captcha-member-left-rollback-sender"
    event = await EventInfo.assign(
        event_name="member_left",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    challenge = await CaptchaChallenge.create(
        challenge_id="captcha-member-left-rollback-challenge",
        target_union_id=event.target_union_id,
        sender_union_id=event.sender_union_id,
        target_id=target_id,
        sender_id=sender_id,
        token="captcha-member-left-rollback-token",
        answer=42,
        choices=[42],
        status="verified",
    )
    trust = await CaptchaTrust.create(
        trust_id=verification_id(event.target_union_id, event.sender_union_id),
        target_union_id=event.target_union_id,
        sender_union_id=event.sender_union_id,
    )

    class FailingDelete:
        def using_db(self, _connection):
            return self

        async def delete(self):
            raise RuntimeError("delete failed")

    with patch.object(CaptchaTrust, "filter", return_value=FailingDelete()):
        try:
            await member_left(event)
        except RuntimeError:
            pass
        else:
            return False

    return await CaptchaChallenge.exists(challenge_id=challenge.challenge_id) and await CaptchaTrust.exists(
        trust_id=trust.trust_id
    )


async def _test_member_left_waits_for_sender_unbind_and_cleans_current_challenge():
    target_id = "QQBot|Group|captcha-member-left-unbind-target"
    kept_id = "QQBot|captcha-member-left-unbind-kept"
    split_id = "QQBot|captcha-member-left-unbind-split"
    sender = await SenderUnionInfo.resolve_union(kept_id)
    if not await sender.bind_id(split_id):
        return False
    event = await EventInfo.assign(
        event_name="member_left",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=split_id,
        sender_from="QQBot",
    )
    challenge = await CaptchaChallenge.create(
        challenge_id="captcha-member-left-unbind-challenge",
        target_union_id=event.target_union_id,
        sender_union_id=event.sender_union_id,
        target_id=target_id,
        sender_id=split_id,
        token="captcha-member-left-unbind-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    old_trust_id = verification_id(event.target_union_id, event.sender_union_id)
    await CaptchaTrust.create(
        trust_id=old_trust_id,
        target_union_id=event.target_union_id,
        sender_union_id=event.sender_union_id,
    )
    entered = asyncio.Event()
    release = asyncio.Event()
    original_handler = CaptchaChallenge.migrate_unbound_union_reference

    async def blocking_handler(cls, scope, platform_id, from_union, to_union):
        await original_handler(scope, platform_id, from_union, to_union)
        entered.set()
        await release.wait()

    with patch.object(
        CaptchaChallenge,
        "migrate_unbound_union_reference",
        new=classmethod(blocking_handler),
    ):
        unbind_task = asyncio.create_task(sender.unbind_id(split_id))
        await asyncio.wait_for(entered.wait(), timeout=2)
        left_task = asyncio.create_task(member_left(event))
        await asyncio.sleep(0)
        waited_for_unbind = not left_task.done()
        release.set()
        split, _ = await asyncio.gather(unbind_task, left_task)

    return bool(
        waited_for_unbind
        and split
        and event.sender_union_id == split.union_id
        and not await CaptchaChallenge.exists(challenge_id=challenge.challenge_id)
        and await CaptchaTrust.exists(trust_id=old_trust_id, sender_union_id=sender.union_id)
        and not await CaptchaTrust.exists(sender_union_id=split.union_id)
    )


async def _test_target_union_merge_migrates_captcha_references():
    sender = await SenderUnionInfo.resolve_union("QQBot|captcha-merge-target-sender")
    keep = await TargetUnionInfo.resolve_union("QQBot|Group|captcha-merge-target-keep")
    other = await TargetUnionInfo.resolve_union("QQBot|Group|captcha-merge-target-other")
    old_trust_id = verification_id(other.union_id, sender.union_id)
    challenge = await CaptchaChallenge.create(
        challenge_id=old_trust_id,
        target_union_id=other.union_id,
        sender_union_id=sender.union_id,
        target_id="QQBot|Group|captcha-merge-target-other",
        sender_id="QQBot|captcha-merge-target-sender",
        token="captcha-merge-target-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    await CaptchaTrust.create(
        trust_id=old_trust_id,
        target_union_id=other.union_id,
        sender_union_id=sender.union_id,
    )

    merged = await keep.merge_union(other)
    await challenge.refresh_from_db()
    new_trust_id = verification_id(merged.union_id, sender.union_id)
    return (
        challenge.target_union_id == merged.union_id
        and challenge.challenge_id == old_trust_id
        and await CaptchaTrust.exists(
            trust_id=new_trust_id,
            target_union_id=merged.union_id,
            sender_union_id=sender.union_id,
        )
        and not await CaptchaTrust.exists(trust_id=old_trust_id)
    )


async def _test_target_unbind_moves_active_challenge_only():
    sender = await SenderUnionInfo.resolve_union("QQBot|captcha-unbind-target-sender")
    kept_id = "QQBot|Group|captcha-unbind-target-kept"
    split_id = "QQBot|Group|captcha-unbind-target-split"
    target = await TargetUnionInfo.resolve_union(kept_id)
    if not await target.bind_id(split_id):
        return False

    old_trust_id = verification_id(target.union_id, sender.union_id)
    active = await CaptchaChallenge.create(
        challenge_id="captcha-unbind-target-active",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id=split_id,
        sender_id="QQBot|captcha-unbind-target-sender",
        token="captcha-unbind-target-active-token",
        answer=42,
        choices=[42],
        status="failed",
    )
    sibling = await CaptchaChallenge.create(
        challenge_id="captcha-unbind-target-sibling",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id=kept_id,
        sender_id="QQBot|captcha-unbind-target-sender",
        token="captcha-unbind-target-sibling-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    verified = await CaptchaChallenge.create(
        challenge_id="captcha-unbind-target-verified",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id=split_id,
        sender_id="QQBot|captcha-unbind-target-sender",
        token="captcha-unbind-target-verified-token",
        answer=42,
        choices=[42],
        status="verified",
    )
    await CaptchaTrust.create(
        trust_id=old_trust_id,
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
    )

    split = await target.unbind_id(split_id)
    if not split:
        return False
    await active.refresh_from_db()
    await sibling.refresh_from_db()
    await verified.refresh_from_db()
    return (
        active.target_union_id == split.union_id
        and sibling.target_union_id == target.union_id
        and verified.target_union_id == target.union_id
        and await CaptchaTrust.exists(trust_id=old_trust_id, target_union_id=target.union_id)
        and not await CaptchaTrust.exists(target_union_id=split.union_id)
    )


async def _test_target_unbind_during_member_join_preserves_challenge_migration():
    kept_id = "QQBot|Group|captcha-concurrent-unbind-target-kept"
    split_id = "QQBot|Group|captcha-concurrent-unbind-target-split"
    sender_id = "QQBot|captcha-concurrent-unbind-target-sender"
    target = await TargetUnionInfo.resolve_union(kept_id)
    if not await target.bind_id(split_id):
        return False
    session = await SessionInfo.assign(
        target_id=split_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=split_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    result = {}

    async def restrict_member(_self, _user_id, _duration=None, **_kwargs):
        result["split"] = await target.unbind_id(split_id)
        return None

    async def send_message(_self, _message, **_kwargs):
        return SimpleNamespace(message_id=["verification-message"])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=restrict_member),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    split = result.get("split")
    challenge = await CaptchaChallenge.get_or_none(target_id=split_id)
    return bool(split and challenge and challenge.status == "pending" and challenge.target_union_id == split.union_id)


async def _test_target_unbind_during_token_moves_trust_to_current_union():
    kept_id = "QQBot|Group|captcha-token-unbind-target-kept"
    split_id = "QQBot|Group|captcha-token-unbind-target-split"
    sender_id = "QQBot|captcha-token-unbind-target-sender"
    target = await TargetUnionInfo.resolve_union(kept_id)
    if not await target.bind_id(split_id):
        return False
    sender = await SenderUnionInfo.resolve_union(sender_id)
    challenge = await CaptchaChallenge.create(
        challenge_id="captcha-token-unbind-target-challenge",
        target_union_id=target.union_id,
        sender_union_id=sender.union_id,
        target_id=split_id,
        sender_id=sender_id,
        token="captcha-token-unbind-target-token",
        answer=42,
        choices=[42],
        status="pending",
    )
    token_session = await SessionInfo.assign(
        target_id="QQBot|C2C|captcha-token-unbind-target",
        target_from="QQBot|C2C",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        is_private=True,
    )
    msg = MessageSession(session_info=token_session)
    origin = AsyncMock()
    result = {}

    async def unrestrict_member(_user_id, **_kwargs):
        result["split"] = await target.unbind_id(split_id)
        return None

    async def finish(_self, message=None, **_kwargs):
        result["finish"] = message.key if isinstance(message, I18NContextElement) else None
        raise SessionFinished

    origin.unrestrict_member.side_effect = unrestrict_member
    notify = AsyncMock()
    with (
        patch("modules.captcha.get_origin_session", new=AsyncMock(return_value=origin)),
        patch("modules.captcha.notify_origin", new=notify),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token)
        except SessionFinished:
            pass

    split = result.get("split")
    await challenge.refresh_from_db()
    return bool(
        split
        and challenge.status == "verified"
        and challenge.target_union_id == split.union_id
        and await CaptchaTrust.exists(
            trust_id=verification_id(split.union_id, sender.union_id),
            target_union_id=split.union_id,
            sender_union_id=sender.union_id,
        )
        and not await CaptchaTrust.exists(target_union_id=target.union_id)
        and result.get("finish") == "token.message.success"
        and notify.await_count == 1
    )


def _test_kick_command_registered_under_captcha():
    from core.loader import ModulesManager

    captcha_module = ModulesManager.modules.get("captcha")
    if captcha_module is None:
        return False
    matches = [meta for meta in captcha_module.command_list.set if meta.function is process_kick]
    return (
        len(matches) == 1
        and matches[0].required_admin
        and matches[0].available_for == ["QQBot|Group"]
        and not matches[0].available_without_enable
    )


async def _prepare_pending_challenge(target_id: str, sender_id: str):
    group_session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )

    async def send_message(_self, _message, **_kwargs):
        return SimpleNamespace(message_id=["verification-message"])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=group_session)),
        patch.object(MessageSession, "restrict_member", new=AsyncMock(return_value=None)),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    challenge = await CaptchaChallenge.get(
        challenge_id=verification_id(group_session.target_union_id, group_session.sender_union_id)
    )
    target = await TargetUnionInfo.get_by_target_id(target_id)
    return group_session, target, challenge


async def _age_challenge(challenge: CaptchaChallenge, seconds: float):
    await CaptchaChallenge.filter(challenge_id=challenge.challenge_id).update(
        updated_at=datetime.now(UTC) - timedelta(seconds=seconds)
    )


async def _test_kick_command_sets_target_setting():
    target_id = "QQBot|Group|captcha_kick_toggle"
    sender_id = "QQBot|captcha_kick_toggle_user"
    group_session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    target = await TargetUnionInfo.get_by_target_id(target_id)
    msg = MessageSession(session_info=group_session)
    responses = []

    async def finish(_self, message=None, **_kwargs):
        responses.append(message)
        raise SessionFinished

    states = []
    with patch.object(MessageSession, "finish", new=finish):
        for status in (True, False):
            try:
                await process_kick(msg, status=status)
            except SessionFinished:
                pass
            await target.refresh_from_db()
            states.append((target.target_data or {}).get(CAPTCHA_KICK_KEY))

    return states == [True, False] and [response.key for response in responses] == [
        "captcha.message.kick.enable",
        "captcha.message.kick.disable",
    ]


async def _test_kick_challenge_member_follows_target_setting():
    group_session, target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_kick_member", "QQBot|captcha_kick_member_user"
    )
    origin = SimpleNamespace(kick_member=AsyncMock(return_value=None))
    with patch("modules.captcha.service.get_origin_session", new=AsyncMock(return_value=origin)):
        skipped = await kick_challenge_member(challenge)
        await target.edit_target_data(CAPTCHA_KICK_KEY, True)
        removed = await kick_challenge_member(challenge)

    return (
        skipped == KICK_DISABLED
        and removed == KICK_REMOVED
        and origin.kick_member.await_count == 1
        and origin.kick_member.await_args.args[0] == group_session.sender_id
        and origin.kick_member.await_args.kwargs["wait"] is True
    )


async def _test_wrong_answer_kicks_member_after_prompt_in_group():
    group_session, target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_wrong_kick", "QQBot|captcha_wrong_kick_user"
    )
    await target.edit_target_data(CAPTCHA_KICK_KEY, True)
    msg = MessageSession(session_info=group_session)
    notify = AsyncMock()
    order = []
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        order.append("sleep")

    async def fake_kick(_challenge):
        order.append("kick")
        return KICK_REMOVED

    async def send_message(_self, message=None, **_kwargs):
        order.append("send")
        return SimpleNamespace(message_id=["wrong-answer"])

    async def finish(_self, message=None, **_kwargs):
        raise SessionFinished

    wrong_answer = next(value for value in range(1, 101) if value != challenge.answer)
    with (
        patch("modules.captcha.kick_challenge_member", new=fake_kick),
        patch("modules.captcha.notify_origin", new=notify),
        patch("modules.captcha.asyncio.sleep", new=fake_sleep),
        patch.object(MessageSession, "send_message", new=send_message),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token, wrong_answer)
        except SessionFinished:
            pass

    await challenge.refresh_from_db()
    return (
        challenge.status == "failed"
        and order == ["send", "sleep", "kick"]
        and sleeps == [CAPTCHA_KICK_DELAY_SECONDS]
        and notify.await_count == 0
    )


async def _test_wrong_answer_sends_single_message_without_kick():
    group_session, _target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_wrong_single", "QQBot|captcha_wrong_single_user"
    )
    msg = MessageSession(session_info=group_session)
    notify = AsyncMock()
    sent = []
    kicked = AsyncMock()

    async def send_message(_self, message=None, **_kwargs):
        sent.append(message)
        return SimpleNamespace(message_id=["wrong-answer"])

    async def finish(_self, message=None, **_kwargs):
        raise SessionFinished

    wrong_answer = next(value for value in range(1, 101) if value != challenge.answer)
    with (
        patch("modules.captcha.kick_challenge_member", new=kicked),
        patch("modules.captcha.notify_origin", new=notify),
        patch.object(MessageSession, "send_message", new=send_message),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token, wrong_answer)
        except SessionFinished:
            pass

    return (
        notify.await_count == 0
        and kicked.await_count == 0
        and [message.key for message in sent] == ["token.message.incorrect"]
    )


async def _test_token_reports_timeout_status():
    group_session, _target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_token_timeout", "QQBot|captcha_token_timeout_user"
    )
    await CaptchaChallenge.filter(challenge_id=challenge.challenge_id).update(status="timeout")
    msg = MessageSession(session_info=group_session)
    responses = []

    async def finish(_self, message=None, **_kwargs):
        responses.append(message)
        raise SessionFinished

    with patch.object(MessageSession, "finish", new=finish):
        try:
            await process_token(msg, challenge.token)
        except SessionFinished:
            pass

    return [response.key for response in responses] == ["token.message.timeout"]


async def _test_timeout_command_registered_under_captcha():
    from core.loader import ModulesManager

    captcha_module = ModulesManager.modules.get("captcha")
    if captcha_module is None:
        return False
    matches = [meta for meta in captcha_module.command_list.set if meta.function is process_timeout]
    return (
        len(matches) == 1
        and matches[0].required_admin
        and matches[0].available_for == ["QQBot|Group"]
        and not matches[0].available_without_enable
    )


async def _test_timeout_command_sets_and_reports_value():
    target_id = "QQBot|Group|captcha_timeout_command"
    group_session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id="QQBot|captcha_timeout_command_user",
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    target = await TargetUnionInfo.get_by_target_id(target_id)
    msg = MessageSession(session_info=group_session)
    responses = []

    async def finish(_self, message=None, **_kwargs):
        responses.append(message)
        raise SessionFinished

    states = []
    with patch.object(MessageSession, "finish", new=finish):
        for minutes in (5, None, CAPTCHA_DEFAULT_TIMEOUT_MINUTES):
            try:
                if minutes is None:
                    await process_timeout(msg)
                else:
                    await process_timeout(msg, minutes)
            except SessionFinished:
                pass
            await target.refresh_from_db()
            states.append((target.target_data or {}).get(CAPTCHA_TIMEOUT_KEY))

    return (
        states == [5, 5, None]
        and [response.key for response in responses]
        == ["captcha.message.timeout.set", "captcha.message.timeout.current", "captcha.message.timeout.set"]
        and responses[1].kwargs["minutes"] == 5
    )


async def _test_timeout_command_rejects_out_of_range():
    target_id = "QQBot|Group|captcha_timeout_invalid"
    group_session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id="QQBot|captcha_timeout_invalid_user",
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    target = await TargetUnionInfo.get_by_target_id(target_id)
    msg = MessageSession(session_info=group_session)
    responses = []

    async def finish(_self, message=None, **_kwargs):
        responses.append(message)
        raise SessionFinished

    with patch.object(MessageSession, "finish", new=finish):
        try:
            await process_timeout(msg, 0)
        except SessionFinished:
            pass

    await target.refresh_from_db()
    return [response.key for response in responses] == ["captcha.message.timeout.invalid"] and (
        CAPTCHA_TIMEOUT_KEY not in (target.target_data or {})
    )


async def _test_reminder_sent_at_percentage_stages():
    _group_session, _target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_reminder", "QQBot|captcha_reminder_user"
    )
    origin = SimpleNamespace(
        kick_member=AsyncMock(return_value=None),
        send_message=AsyncMock(return_value=None),
    )
    timeout_seconds = CAPTCHA_DEFAULT_TIMEOUT_MINUTES * 60
    stages = []
    with patch("modules.captcha.service.get_origin_session", new=AsyncMock(return_value=origin)):
        for percent in (5, 10, 30, 50, 80, 90):
            await _age_challenge(challenge, timeout_seconds * percent / 100)
            await process_pending_challenges()
            await challenge.refresh_from_db()
            stages.append(challenge.reminder_stage)

    keys = [call.args[0][1].key for call in origin.send_message.await_args_list]
    return stages == [0, 1, 1, 2, 2, 3] and keys == ["captcha.message.reminder"] * 3


async def _test_reminder_uses_target_timeout():
    _group_session, target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_reminder_timeout", "QQBot|captcha_reminder_timeout_user"
    )
    await target.edit_target_data(CAPTCHA_TIMEOUT_KEY, 10)
    origin = SimpleNamespace(
        kick_member=AsyncMock(return_value=None),
        send_message=AsyncMock(return_value=None),
    )
    with patch("modules.captcha.service.get_origin_session", new=AsyncMock(return_value=origin)):
        await _age_challenge(challenge, 61)
        await process_pending_challenges()

    await challenge.refresh_from_db()
    return (
        challenge.reminder_stage == 1
        and origin.send_message.await_count == 1
        and origin.send_message.await_args.args[0][1].kwargs["minutes"] == 9
    )


async def _test_timeout_moves_member_when_enabled():
    _group_session, target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_timeout_kick", "QQBot|captcha_timeout_kick_user"
    )
    await target.edit_target_data(CAPTCHA_KICK_KEY, True)
    await _age_challenge(challenge, CAPTCHA_DEFAULT_TIMEOUT_MINUTES * 60 + 60)
    origin = SimpleNamespace(kick_member=AsyncMock(return_value=None), send_message=AsyncMock(return_value=None))
    with patch("modules.captcha.service.get_origin_session", new=AsyncMock(return_value=origin)):
        await process_pending_challenges()

    await challenge.refresh_from_db()
    return (
        challenge.status == "kicked"
        and origin.kick_member.await_count == 1
        and origin.send_message.await_count == 1
        and origin.send_message.await_args.args[0].key == "captcha.message.timeout_kicked"
    )


async def _test_timeout_marks_expired_without_kick():
    _group_session, _target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_timeout_skip", "QQBot|captcha_timeout_skip_user"
    )
    await _age_challenge(challenge, CAPTCHA_DEFAULT_TIMEOUT_MINUTES * 60 + 60)
    origin = SimpleNamespace(kick_member=AsyncMock(return_value=None), send_message=AsyncMock(return_value=None))
    with patch("modules.captcha.service.get_origin_session", new=AsyncMock(return_value=origin)):
        await process_pending_challenges()

    await challenge.refresh_from_db()
    return (
        challenge.status == "timeout" and origin.kick_member.await_count == 0 and origin.send_message.await_count == 0
    )


async def _test_timeout_kick_failure_notifies_admin():
    _group_session, target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_timeout_fail", "QQBot|captcha_timeout_fail_user"
    )
    await target.edit_target_data(CAPTCHA_KICK_KEY, True)
    await _age_challenge(challenge, CAPTCHA_DEFAULT_TIMEOUT_MINUTES * 60 + 60)
    origin = SimpleNamespace(
        kick_member=AsyncMock(side_effect=Exception("rpc failure")),
        send_message=AsyncMock(return_value=None),
    )
    with patch("modules.captcha.service.get_origin_session", new=AsyncMock(return_value=origin)):
        await process_pending_challenges()

    await challenge.refresh_from_db()
    return (
        challenge.status == "timeout"
        and origin.send_message.await_count == 1
        and origin.send_message.await_args.args[0].key == "captcha.message.timeout_kick_failed"
    )


async def _test_wrong_answer_reports_kick_failure():
    group_session, target, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_wrong_kick_fail", "QQBot|captcha_wrong_kick_fail_user"
    )
    await target.edit_target_data(CAPTCHA_KICK_KEY, True)
    # 在私聊验证时来源会话是群聊，提示发到群里，结果只回给发起验证的成员。
    private_session = await SessionInfo.assign(
        target_id="QQBot|captcha_wrong_kick_fail_private",
        target_from="QQBot",
        client_name="QQBot",
        sender_id="QQBot|captcha_wrong_kick_fail_user",
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    msg = MessageSession(session_info=private_session)
    notify = AsyncMock()
    sent = []

    async def send_message(_self, message=None, **_kwargs):
        sent.append(message)
        return SimpleNamespace(message_id=["wrong-answer"])

    async def finish(_self, message=None, **_kwargs):
        raise SessionFinished

    async def no_sleep(_seconds):
        return None

    wrong_answer = next(value for value in range(1, 101) if value != challenge.answer)
    with (
        patch("modules.captcha.kick_challenge_member", new=AsyncMock(return_value=KICK_FAILED)),
        patch("modules.captcha.notify_origin", new=notify),
        patch("modules.captcha.asyncio.sleep", new=no_sleep),
        patch.object(MessageSession, "send_message", new=send_message),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token, wrong_answer)
        except SessionFinished:
            pass

    return [call.args[1] for call in notify.await_args_list] == [
        "captcha.message.failed_kicked",
        "captcha.message.failed_kick_failed",
    ] and [message.key for message in sent] == ["token.message.incorrect_kicked"]


async def _test_restrict_platform_error_marks_challenge_failed():
    target_id = "QQBot|Group|captcha_restrict_platform_error"
    sender_id = "QQBot|captcha_restrict_platform_error_user"
    session = await SessionInfo.assign(
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    event = await EventInfo.assign(
        event_name="member_joined",
        target_id=target_id,
        target_from="QQBot|Group",
        client_name="QQBot",
        sender_id=sender_id,
        sender_from="QQBot",
    )
    sent = []

    async def restrict_member(_self, _user_id, _duration=None, **_kwargs):
        # 平台拒绝（如机器人不是群管理员）会以原始异常类型回到模块进程。
        raise PermissionError("机器人不是群管理员")

    async def send_message(_self, message, **_kwargs):
        sent.append(message)
        return SimpleNamespace(message_id=["permission-error"])

    with (
        mock_config(CoreConfig, use_emote=False),
        patch("core.builtins.bot.Bot.fetch_target", new=AsyncMock(return_value=session)),
        patch.object(MessageSession, "restrict_member", new=restrict_member),
        patch.object(MessageSession, "send_message", new=send_message),
    ):
        await member_joined(event)

    challenge = await CaptchaChallenge.get_or_none(
        challenge_id=verification_id(session.target_union_id, session.sender_union_id)
    )
    return bool(
        challenge
        and challenge.status == "failed"
        and [message.key for message in sent if isinstance(message, I18NContextElement)]
        == ["captcha.message.permission_error"]
    )


async def _test_token_reports_platform_unrestrict_error():
    _, _, challenge = await _prepare_pending_challenge(
        "QQBot|Group|captcha_unrestrict_platform_error", "QQBot|captcha_unrestrict_platform_error_user"
    )
    session = await SessionInfo.assign(
        target_id="QQBot|captcha_unrestrict_platform_error_private",
        target_from="QQBot",
        client_name="QQBot",
        sender_id=challenge.sender_id,
        sender_from="QQBot",
        features=Features(support_button=True, read_all_messages=True),
    )
    msg = MessageSession(session_info=session)
    origin = AsyncMock()
    origin.unrestrict_member.side_effect = PermissionError("机器人不是群管理员")
    result = {}

    async def finish(_self, message=None, **_kwargs):
        result["finish"] = message.key if isinstance(message, I18NContextElement) else None
        raise SessionFinished

    with (
        patch("modules.captcha.get_origin_session", new=AsyncMock(return_value=origin)),
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await process_token(msg, challenge.token, challenge.answer)
        except SessionFinished:
            pass

    return result.get("finish") == "token.message.unrestrict_failed"


@func_case
async def test_captcha(tester: Tester):
    """captcha：验证码生成、场景前缀、事件幂等及私聊解禁。"""
    await tester.test(_test_captcha_indexes_fit_mysql_limit, "验证码数据库索引兼容 MySQL 长度限制")
    await tester.test(_test_emote_choices_are_valid, "表情验证码选项与资源映射")
    await tester.test(_test_token_command_registered_under_captcha, "token 命令并入 captcha 且免启用")
    await tester.test(_test_captcha_event_and_private_token, "入群事件、场景前缀与私聊 token 验证")
    await tester.test(_test_challenge_prompt_reports_timeout_minutes, "验证提示带出场景超时时长")
    await tester.test(_test_wrong_button_marks_challenge_failed, "错误按钮使验证失败")
    await tester.test(_test_preparing_challenge_resumes_after_restart, "重启后继续未完成的验证挑战")
    await tester.test(
        _test_delivery_failure_marks_error_after_successful_unrestrict,
        "验证码投递失败且解禁成功后标记普通错误",
    )
    await tester.test(
        _test_delivery_failure_keeps_active_status_when_unrestrict_fails,
        "验证码投递失败且解禁失败时保留活跃状态",
    )
    await tester.test(_test_emote_captcha_uses_localized_buttons, "表情验证码图片、机器人名称及按钮本地化")
    await tester.test(
        _test_emote_captcha_restores_markdown_after_send_error,
        "表情验证码发送异常恢复 Markdown 能力",
    )
    await tester.test(_test_member_left_removes_verification_records, "退群事件清除对应的验证记录")
    await tester.test(_test_sender_union_merge_migrates_captcha_references, "用户 Union 合并迁移验证码引用")
    await tester.test(_test_sender_unbind_moves_active_challenge_only, "用户 Union 解绑迁移活跃验证码引用")
    await tester.test(
        _test_sender_unbind_during_member_join_preserves_challenge_migration,
        "入群处理中用户解绑不回写旧 Union",
    )
    await tester.test(
        _test_sender_unbind_during_token_moves_trust_to_current_union,
        "token 解禁期间用户解绑后信任写入新 Union",
    )
    await tester.test(
        _test_token_does_not_report_success_when_trust_fails,
        "信任落库失败时 token 不伪报成功",
    )
    await tester.test(_test_trust_challenge_rolls_back_partial_persistence, "信任与挑战状态原子落库测试")
    await tester.test(_test_member_left_rolls_back_partial_cleanup, "退群验证记录原子清理测试")
    await tester.test(
        _test_member_left_waits_for_sender_unbind_and_cleans_current_challenge,
        "退群与用户解绑并发时清理当前挑战",
    )
    await tester.test(_test_target_union_merge_migrates_captcha_references, "场景 Union 合并迁移验证码引用")
    await tester.test(_test_target_unbind_moves_active_challenge_only, "场景 Union 解绑迁移活跃验证码引用")
    await tester.test(
        _test_target_unbind_during_member_join_preserves_challenge_migration,
        "入群处理中场景解绑不回写旧 Union",
    )
    await tester.test(
        _test_target_unbind_during_token_moves_trust_to_current_union,
        "token 解禁期间场景解绑后信任写入新 Union",
    )
    await tester.test(_test_kick_command_registered_under_captcha, "kick 命令注册为群管理开关")
    await tester.test(_test_kick_command_sets_target_setting, "kick 命令按参数设置场景移出设置")
    await tester.test(_test_kick_challenge_member_follows_target_setting, "验证失败移出成员遵循场景设置")
    await tester.test(_test_wrong_answer_kicks_member_after_prompt_in_group, "群内验证失败时提示一条并在提示后移出")
    await tester.test(_test_wrong_answer_sends_single_message_without_kick, "未开启移出时群内只提示一条")
    await tester.test(_test_token_reports_timeout_status, "超时验证码提示已失效")
    await tester.test(_test_wrong_answer_reports_kick_failure, "移出失败时告知管理员检查权限")
    await tester.test(_test_restrict_platform_error_marks_challenge_failed, "平台拒绝禁言时不抛出异常并提示权限问题")
    await tester.test(_test_token_reports_platform_unrestrict_error, "平台拒绝解禁时提示解禁失败")
    await tester.test(_test_timeout_command_registered_under_captcha, "timeout 命令注册为群管理命令")
    await tester.test(_test_timeout_command_sets_and_reports_value, "timeout 命令设置并回显超时时长")
    await tester.test(_test_timeout_command_rejects_out_of_range, "timeout 命令拒绝越界时长")
    await tester.test(_test_reminder_sent_at_percentage_stages, "按 10%/50%/90% 分阶段提醒未验证成员")
    await tester.test(_test_reminder_uses_target_timeout, "提醒与超时按场景配置的时长计算")
    await tester.test(_test_timeout_moves_member_when_enabled, "超时未验证移出成员")
    await tester.test(_test_timeout_marks_expired_without_kick, "未开启时超时只标记不移出成员")
    await tester.test(_test_timeout_kick_failure_notifies_admin, "超时移出失败时提示管理员")

    return tester
