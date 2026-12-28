import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
import html
import os
import re
from typing import Any

from akaribot.core.builtins.message.chain import MessageChain, MessageNodes, get_message_chain
from akaribot.core.builtins.message.elements import (
    ActionTextElement,
    BaseElement,
    ButtonFrameElement,
    CardElement,
    EmbedElement,
    I18NContextElement,
    ImageElement,
    MarkdownElement,
    MentionElement,
    PlainElement,
)
from akaribot.core.builtins.message.internal import Button
from akaribot.core.builtins.session.info import SessionInfo
from akaribot.core.builtins.session.bot_state import BotState
from akaribot.core.builtins.session.internal import MessageSession, I18NContext, normalize_confirm_token
from akaribot.core.builtins.utils import confirm_command
from akaribot.core.config.base import CoreConfig
from akaribot.core.constants.exceptions import SessionFinished
from akaribot.core.utils.button import bind_callback_reply_ids
from akaribot.testing.mock.environment import MockEnvironment

I18NCODE_PATTERN = re.compile(r"\{I18N:([^\s,{}]+)(?:,([^{}]*))?\}")


@dataclass(frozen=True)
class I18NRecord:
    """记录模拟会话发送消息前捕获的多语言键与参数。"""

    key: str
    kwargs: dict[str, Any] = field(default_factory=dict)


def _parse_i18ncode_kwargs(params_str: str | None) -> dict[str, Any]:
    if not params_str:
        return {}
    parsed: dict[str, Any] = {}
    for pair in params_str.split(","):
        if "=" not in pair:
            continue
        name, value = pair.split("=", 1)
        name = name.strip()
        if name:
            parsed[html.unescape(name)] = html.unescape(value)
    return parsed


def _scan_i18ncodes(text: str, records: list[I18NRecord]) -> None:
    for match in I18NCODE_PATTERN.finditer(text):
        key = html.unescape(match.group(1))
        records.append(I18NRecord(key=key, kwargs=_parse_i18ncode_kwargs(match.group(2))))


def _snapshot_i18n_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    # as_sendable() 会原地改写 I18NContextElement.kwargs 及其内嵌消息对象，因此先复制参数并深拷贝消息元素，保留原始值。
    return {
        name: deepcopy(value) if isinstance(value, (MessageChain, MessageNodes, BaseElement)) else value
        for name, value in kwargs.items()
    }


def _collect_into(obj: Any, records: list[I18NRecord]) -> None:
    if obj is None:
        return
    if isinstance(obj, I18NContextElement):
        records.append(I18NRecord(key=obj.key, kwargs=_snapshot_i18n_kwargs(obj.kwargs)))
        for value in obj.kwargs.values():
            _collect_into(value, records)
        return
    if isinstance(obj, ActionTextElement):
        _collect_into(obj.text, records)
        if obj.show is not None:
            _collect_into(obj.show, records)
        return
    if isinstance(obj, (PlainElement, MarkdownElement)):
        if obj.allow_parse:
            _scan_i18ncodes(obj.text, records)
        return
    if isinstance(obj, EmbedElement):
        for attr in ("title", "description", "author", "footer"):
            _collect_into(getattr(obj, attr), records)
        fields = obj.fields if isinstance(obj.fields, (list, tuple)) else ([obj.fields] if obj.fields else [])
        for embed_field in fields:
            _collect_into(getattr(embed_field, "name", None), records)
            _collect_into(getattr(embed_field, "value", None), records)
        return
    if isinstance(obj, CardElement):
        _collect_into(obj.title, records)
        _collect_into(obj.description, records)
        return
    if isinstance(obj, (MessageChain, MessageNodes)):
        for item in obj.values:
            _collect_into(item, records)
        return
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_into(item, records)
        return
    if isinstance(obj, str):
        _scan_i18ncodes(obj, records)


def collect_i18n_records(obj: Any) -> list[I18NRecord]:
    """收集消息对象在渲染前包含的全部多语言记录。

    :param obj: 待扫描的消息链、消息元素或文本。
    :return: 按出现顺序排列的多语言记录列表。
    """
    records: list[I18NRecord] = []
    _collect_into(obj, records)
    return records


def _require_message_chain(session_info, message_chain) -> MessageChain:
    message = get_message_chain(session_info, chain=message_chain)
    if not isinstance(message, MessageChain):
        raise TypeError("MockMessageSession only supports MessageChain")
    return message


def _require_message_chain(session_info, message_chain) -> MessageChain:
    message = get_message_chain(session_info, chain=message_chain)
    if not isinstance(message, MessageChain):
        raise TypeError("MockMessageSession only supports MessageChain")
    return message


class MockMessageSession(MessageSession):
    def __init__(
        self,
        trigger_msg: str | list[str] | tuple[str, ...] | None = None,
        parent_session=None,
        is_ci=False,
        environment: MockEnvironment | None = None,
    ):
        if isinstance(trigger_msg, (list, tuple)):
            self._script = list(trigger_msg)
            self.trigger_msg = self._script.pop(0) if self._script else ""
        else:
            self._script = []
            self.trigger_msg = trigger_msg or ""
        self.is_ci = is_ci
        self.parsed_msg = {}
        self.matched_msg = None
        self.sent = []
        self.action = []
        self.i18n: list[I18NRecord] = []
        # 单独记录随消息发送的按钮数据供测试检查，与 action 列表分离以免影响数量类检查。
        self.buttons = []
        self.parent_session = parent_session
        # 等待流程产生的回复会话沿用发起会话的环境，确保平台与权限配置在交互期间保持一致。
        self.environment = environment or getattr(parent_session, "environment", None) or MockEnvironment()

    async def async_init(self, msg):
        environment = self.environment
        self.session_info = await SessionInfo.assign(
            target_id=environment.target_id,
            client_name=environment.client_name,
            target_from=environment.target_from,
            sender_id=environment.sender_id,
            sender_from=environment.sender_from,
            sender_name=environment.sender_name,
            messages=MessageChain.assign(msg),
        )

    async def send_message(
        self,
        message_chain,
        quote=True,
        disable_secret_check=False,
        callback=None,
        callback_id=None,
        callback_timeout=1800,
        callback_once=False,
    ):
        message = _require_message_chain(self.session_info, message_chain)
        if callback:
            bind_callback_reply_ids(message, callback_id)
        records = collect_i18n_records(message)
        self.i18n.extend(records)
        parent = self.parent_session
        while parent is not None:
            parent.i18n.extend(records)
            parent = parent.parent_session
        for x in message.as_sendable(self.session_info):
            self.sent.append(x)
            if isinstance(x, PlainElement):
                self.action.append(x.text)
            elif isinstance(x, ImageElement):
                self.action.append(str(x))
            elif isinstance(x, MentionElement):
                self.action.append(f"<@{x.client}|{str(x.id)}>")
            elif isinstance(x, ButtonFrameElement):
                self.buttons.extend([{button.show: button.value for button in row.buttons} for row in x.rows])
            elif isinstance(x, BaseElement):
                self.action.append(str(x))

        if self.parent_session:
            self.parent_session.sent.extend(self.sent)
            self.parent_session.action.extend(self.action)

    async def finish(
        self,
        message_chain=None,
        quote=True,
        disable_secret_check=False,
        callback=None,
        callback_id=None,
        callback_timeout=1800,
        callback_once=False,
    ):
        if message_chain:
            await self.send_message(
                message_chain,
                callback=callback,
                callback_id=callback_id,
                callback_timeout=callback_timeout,
                callback_once=callback_once,
            )
        raise SessionFinished

    async def send_direct_message(
        self,
        message_chain,
        disable_secret_check=False,
    ):
        await self.send_message(message_chain)

    async def send_private_message(
        self,
        message_chain,
        user_id=None,
        disable_secret_check=False,
    ):
        user_id = user_id or self.session_info.sender_id
        self.action.append(f"(private message to {user_id})")
        await self.send_message(message_chain)
        return ["0"]

    async def delete(self, reason=None):
        self.action.append(f"(delete message{f': {reason}' if reason else ''})")

    async def restrict_member(self, user_id, duration=None, reason=None, wait=False):
        if isinstance(user_id, str):
            user_id = [user_id]

        for x in user_id:
            self.action.append(
                f"(restrict {x}{f' ({duration}s)' if duration else ''}{f': {reason}' if reason else ''})"
            )
        return None if wait else f"mock-task-{len(self.action)}"

    async def unrestrict_member(self, user_id, wait=False):
        if isinstance(user_id, str):
            user_id = [user_id]

        for x in user_id:
            self.action.append(f"(unrestrict {x})")
        return None if wait else f"mock-task-{len(self.action)}"

    async def kick_member(self, user_id, reason=None, wait=False):
        if isinstance(user_id, str):
            user_id = [user_id]

        for x in user_id:
            self.action.append(f"(kick {x}{f': {reason}' if reason else ''})")

    async def ban_member(self, user_id, reason=None):
        if isinstance(user_id, str):
            user_id = [user_id]

        for x in user_id:
            self.action.append(f"(ban {x}{f': {reason}' if reason else ''})")

    async def unban_member(self, user_id):
        if isinstance(user_id, str):
            user_id = [user_id]

        for x in user_id:
            self.action.append(f"(unban {x})")

    async def grant_permission_group(self, user_id, permission_group_id, reason=None, wait=False):
        user_ids = [user_id] if isinstance(user_id, str) else user_id
        permission_group_ids = [permission_group_id] if isinstance(permission_group_id, str) else permission_group_id
        for uid in user_ids:
            for group_id in permission_group_ids:
                self.action.append(f"(grant permission group {group_id} to {uid}{f': {reason}' if reason else ''})")
        return None if wait else f"mock-task-{len(self.action)}"

    async def revoke_permission_group(self, user_id, permission_group_id, reason=None, wait=False):
        user_ids = [user_id] if isinstance(user_id, str) else user_id
        permission_group_ids = [permission_group_id] if isinstance(permission_group_id, str) else permission_group_id
        for uid in user_ids:
            for group_id in permission_group_ids:
                self.action.append(f"(revoke permission group {group_id} from {uid}{f': {reason}' if reason else ''})")
        return None if wait else f"mock-task-{len(self.action)}"

    async def add_reaction(self, emoji):
        self.action.append(f"(add reaction {emoji})")

    async def remove_reaction(self, emoji):
        self.action.append(f"(remove reaction {emoji})")

    async def check_native_permission(self, user_id=None):
        """判断指定成员是否具有平台原生管理员权限。

        测试环境缺少平台成员数据，仅在当前环境具备管理员身份时将消息发送者视为管理员。
        """
        if user_id is not None and user_id != self.session_info.sender_id:
            return False
        return self.environment.admin

    async def check_bot_state(self) -> BotState:
        """Provide deterministic platform-state data to modules under the test parser."""
        info = self.session_info
        return BotState(
            available=True,
            joined=True,
            is_owner=True,
            is_admin=True,
            can_read_messages=True,
            can_read_all_messages=info.read_all_messages,
            can_send_messages=True,
            can_send_proactive_messages=True,
            can_manage_messages=info.support_manage,
            can_manage_members=info.support_manage,
            can_restrict_members=info.support_manage,
            can_react=info.support_reaction,
            can_send_private_messages=info.support_private_msg,
            raw={"platform": "test"},
        )

    checkBotState = check_bot_state

    async def handle_error_signal(self):
        pass

    async def hold(self):
        self.action.append("(holding context)")

    async def release(self):
        self.action.append("(release context)")

    async def start_typing(self):
        pass

    async def end_typing(self):
        pass

    async def wait_confirm(
        self,
        message_chain=None,
        quote=True,
        delete=True,
        timeout=120,
        append_instruction=True,
        no_confirm_action=True,
        release_execution_lock=True,
        consume_any_message=False,
        confirm_token=None,
    ):
        strict_mode = confirm_token is not None
        if CoreConfig.no_confirm and not strict_mode:
            return no_confirm_action
        token = normalize_confirm_token(self.session_info, confirm_token) if strict_mode else None

        if message_chain:
            message_chain = _require_message_chain(self.session_info, message_chain)
        else:
            message_chain = MessageChain.assign(I18NContext("core.message.confirm"))

        if strict_mode:
            message_chain.append(I18NContext("message.wait.confirm.prompt.strict", token=token))
        elif append_instruction:
            message_chain.append(I18NContext("message.wait.confirm.prompt"))

        if not strict_mode and self.session_info.support_button:
            message_chain.append(Button(self.session_info.locale.t("message.button.yes"), "confirm_yes"))
            message_chain.append(Button(self.session_info.locale.t("message.button.no"), "confirm_no"))
        await self.send_message(message_chain)
        try:
            confirm_prompt = "\n".join(
                [x.text if isinstance(x, PlainElement) else str(x) for x in message_chain.as_sendable()]
            )
            if self._script:
                result = self._script.pop(0)
                if delete:
                    await self.delete()
                if strict_mode:
                    return str(result).strip() == token
                if result in confirm_command:
                    return True
                return False

            if not self.is_ci:
                result = input(f"{confirm_prompt}\nConfirm: ")
                if delete:
                    await self.delete()
                if strict_mode:
                    return str(result).strip() == token
                if result in confirm_command:
                    return True
                return False
            raise IndexError("Input has been exhausted")
        except (EOFError, KeyboardInterrupt):
            os._exit(1)
        except Exception as e:
            raise e

    async def wait_next_message(
        self,
        message_chain=None,
        quote=True,
        delete=False,
        timeout=120,
        append_instruction=True,
    ):
        confirm_prompt = None
        if message_chain:
            message_chain = _require_message_chain(self.session_info, message_chain)
            if append_instruction:
                message_chain.append(I18NContext("message.wait.next_message.prompt"))
            await self.send_message(message_chain, quote)
            confirm_prompt = "\n".join(
                [x.text if isinstance(x, PlainElement) else str(x) for x in message_chain.as_sendable()]
            )
        try:
            if self._script:
                result = self._script.pop(0)
                if delete:
                    await self.delete()
                new_msg = MockMessageSession(parent_session=self, is_ci=self.is_ci)
                # 新消息共享同一脚本列表引用，保留原始会话中的剩余脚本。
                new_msg._script = self._script
                await new_msg.async_init(result)
                return new_msg

            if not self.is_ci:
                if confirm_prompt:
                    result = input(f"{confirm_prompt}\nSend: ")
                else:
                    result = input("Send: ")
                if delete:
                    await self.delete()
                new_msg = MockMessageSession(parent_session=self)
                await new_msg.async_init(result)
                return new_msg
            raise IndexError("Input has been exhausted")
        except (EOFError, KeyboardInterrupt):
            os._exit(1)
        except Exception as e:
            raise e

    async def wait_anyone(
        self,
        message_chain=None,
        quote=False,
        delete=False,
        timeout=120,
    ):
        confirm_prompt = None
        if message_chain:
            message_chain = _require_message_chain(self.session_info, message_chain)
            await self.send_message(message_chain, quote)
            confirm_prompt = "\n".join(
                [x.text if isinstance(x, PlainElement) else str(x) for x in message_chain.as_sendable()]
            )

        try:
            if self._script:
                result = self._script.pop(0)
                if delete:
                    await self.delete()
                new_msg = MockMessageSession(parent_session=self, is_ci=self.is_ci)
                # 新消息共享同一脚本列表引用，保留原始会话中的剩余脚本。
                new_msg._script = self._script
                await new_msg.async_init(result)
                return new_msg

            if not self.is_ci:
                if confirm_prompt:
                    result = input(f"{confirm_prompt}\nSend: ")
                else:
                    result = input("Send: ")
                if delete:
                    await self.delete()
                new_msg = MockMessageSession(parent_session=self)
                await new_msg.async_init(result)
                return new_msg
            raise IndexError("Input has been exhausted")
        except (EOFError, KeyboardInterrupt):
            os._exit(1)
        except Exception as e:
            raise e

    async def wait_reply(
        self,
        message_chain,
        quote=True,
        delete=False,
        timeout=120,
        all_=False,
        append_instruction=True,
    ):
        confirm_prompt = None
        if message_chain:
            message_chain = _require_message_chain(self.session_info, message_chain)
            if append_instruction:
                message_chain.append(I18NContext("message.wait.reply.prompt"))
            await self.send_message(message_chain, quote)
            confirm_prompt = "\n".join(
                [x.text if isinstance(x, PlainElement) else str(x) for x in message_chain.as_sendable()]
            )
        try:
            if self._script:
                result = self._script.pop(0)
                if delete:
                    await self.delete()
                new_msg = MockMessageSession(parent_session=self, is_ci=self.is_ci)
                # 新消息共享同一脚本列表引用，保留原始会话中的剩余脚本。
                new_msg._script = self._script
                await new_msg.async_init(result)
                return new_msg

            if not self.is_ci:
                if confirm_prompt:
                    result = input(f"{confirm_prompt}\nReply: ")
                else:
                    result = input("Reply: ")
                if delete:
                    await self.delete()
                new_msg = MockMessageSession(parent_session=self)
                await new_msg.async_init(result)
                return new_msg
            raise IndexError("Input has been exhausted")
        except (EOFError, KeyboardInterrupt):
            os._exit(1)
        except Exception as e:
            raise e

    async def sleep(self, s):
        await asyncio.sleep(s)

    async def check_permission(self):
        info = self.session_info
        if info.sender_union_info is not None and info.sender_union_info.superuser:
            return True
        if info.sender_union_id and info.sender_union_id in (info.custom_admins or []):
            return True
        return await self.check_native_permission()

    async def call_onebot_api(self, api_name, **kwargs):
        pass

    def __eq__(self, other):
        if isinstance(other, MockMessageSession):
            return self.session_info.session_id == other.session_info.session_id
        return False

    def __hash__(self):
        return hash(self.session_info.session_id)
