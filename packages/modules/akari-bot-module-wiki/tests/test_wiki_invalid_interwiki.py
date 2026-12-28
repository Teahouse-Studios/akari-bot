"""Wiki 站点异常提示单元测试。

InvalidWikiError 的回退分支必须将异常对象转换为消息元素。消息链仅接受消息元素，直接并入会再次抛出异常，使站点的 InterWiki 配置错误变为未捕获异常。

此处覆盖会话入口这一可实际触发的查询路径。
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from akaribot.core.builtins.message.elements import PlainElement
from akaribot.core.builtins.session.features import Features
from akaribot.core.builtins.session.info import SessionInfo
from akaribot.core.builtins.session.internal import MessageSession
from akaribot.core.constants.exceptions import SessionFinished
from akaribot.testing import func_case, Tester
from akaribot.modules.wiki.utils.wikilib import InvalidWikiError, WikiLib
from akaribot.modules.wiki.service.query import query_pages

INVALID_IW_MESSAGE = "站点设置的 Interwiki 无效，请联系站点管理员解决此问题。"


def _texts(message_chain) -> str:
    return "".join(x.text for x in message_chain if isinstance(x, PlainElement))


async def _query_with_invalid_wiki(inline_mode: bool) -> dict:
    session_info = await SessionInfo.assign(
        target_id=f"TEST|Group|wiki_invalid_iw_{int(inline_mode)}",
        target_from="TEST|Group",
        client_name="TEST",
        sender_id="TEST|1",
        features=Features(),
    )
    session = MessageSession(session_info=session_info)
    captured = {}

    async def _send_message(self, message_chain=None, **kwargs):
        captured["sent"] = message_chain
        raise SessionFinished

    target_stub = SimpleNamespace(api_link="https://example.com/api.php", interwikis={}, headers={}, prefix=None)

    with (
        patch.object(WikiLib, "parse_page_info", new=AsyncMock(side_effect=InvalidWikiError(INVALID_IW_MESSAGE))),
        patch("akaribot.modules.wiki.wiki.WikiTargetInfo.get_by_target_id", new=AsyncMock(return_value=target_stub)),
        patch.object(MessageSession, "hold", new=AsyncMock()),
        patch.object(MessageSession, "release", new=AsyncMock()),
        patch.object(MessageSession, "send_message", new=_send_message),
    ):
        try:
            await query_pages(session, title="Test", inline_mode=inline_mode)
        except SessionFinished:
            pass
    return captured


async def _test_command_query_reports_detail():
    captured = await _query_with_invalid_wiki(inline_mode=False)
    return "sent" in captured and INVALID_IW_MESSAGE in _texts(captured["sent"])


@func_case
async def test_wiki_invalid_interwiki(tester: Tester):
    """Wiki 站点 InterWiki 无效时的提示测试。"""
    await tester.test(_test_command_query_reports_detail, "命令查询返回异常详情")
    return tester
