import asyncio
import os

from core.builtins.message.chain import get_message_chain, MessageChain
from core.builtins.message.elements import ButtonFrameElement, PlainElement, ImageElement, MentionElement, BaseElement
from core.builtins.message.internal import Button
from core.builtins.session.info import SessionInfo
from core.builtins.session.bot_state import BotState
from core.builtins.session.internal import MessageSession, I18NContext, normalize_confirm_token
from core.builtins.utils import confirm_command
from core.config.core import CoreConfig
from core.constants.exceptions import SessionFinished
from core.tester.mock.environment import MockEnvironment
from core.utils.button import bind_callback_reply_ids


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
        # 记录随消息下发的按钮数据，供测试断言使用；不计入 action 以免影响数量类断言。
        self.buttons = []
        self.parent_session = parent_session
        # 等待产生的回复会话沿用发起会话的环境，平台与权限设定才不会在中途丢失。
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
        """测试环境不提供平台成员数据，仅在具备管理员身分时把发话者视为管理员。"""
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
                # 新消息共享同一个脚本列表引用，不清空原始会话的脚本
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
                # 新消息共享同一个脚本列表引用，不清空原始会话的脚本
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
                # 新消息共享同一个脚本列表引用，不清空原始会话的脚本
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
