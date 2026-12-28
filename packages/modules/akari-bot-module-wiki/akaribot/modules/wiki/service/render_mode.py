from akaribot.core.api import MessageSession
from ..utils.wikilib import QueryInfo

WIKI_RENDER_MODE_KEY = "wiki_render_mode"
WIKI_MESSAGE_STYLE_KEY = "wiki_message_style"
WIKI_RENDER_MODE_BUTTON = "button"
WIKI_RENDER_MODE_AUTO = "auto"
WIKI_RENDER_MODE_OFF = "off"
WIKI_MESSAGE_STYLE_TEXT = "text"
WIKI_MESSAGE_STYLE_CARD = "card"


def resolve_render_mode(session: MessageSession | QueryInfo) -> str:
    if not isinstance(session, MessageSession):
        return WIKI_RENDER_MODE_AUTO
    target_union = session.session_info.target_union_info
    configured = (target_union.target_data or {}).get(WIKI_RENDER_MODE_KEY) if target_union else None
    if resolve_message_style(session) == WIKI_MESSAGE_STYLE_CARD and configured != WIKI_RENDER_MODE_OFF:
        return WIKI_RENDER_MODE_AUTO
    if configured not in {WIKI_RENDER_MODE_BUTTON, WIKI_RENDER_MODE_AUTO, WIKI_RENDER_MODE_OFF}:
        return WIKI_RENDER_MODE_BUTTON if session.session_info.support_button else WIKI_RENDER_MODE_AUTO
    if configured == WIKI_RENDER_MODE_BUTTON and not session.session_info.support_button:
        return WIKI_RENDER_MODE_AUTO
    return configured


def resolve_message_style(session: MessageSession | QueryInfo) -> str:
    if (
        not isinstance(session, MessageSession)
        or session.session_info.client_name != "QQBot"
        or not session.session_info.support_card
    ):
        return WIKI_MESSAGE_STYLE_TEXT
    target_union = session.session_info.target_union_info
    configured = (target_union.target_data or {}).get(WIKI_MESSAGE_STYLE_KEY) if target_union else None
    if configured not in {WIKI_MESSAGE_STYLE_TEXT, WIKI_MESSAGE_STYLE_CARD}:
        return WIKI_MESSAGE_STYLE_TEXT
    return configured
