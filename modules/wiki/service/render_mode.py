from core.builtins.session.internal import MessageSession
from ..utils.wikilib import QueryInfo

WIKI_RENDER_MODE_KEY = "wiki_render_mode"
WIKI_MESSAGE_STYLE_KEY = "wiki_message_style"


def resolve_render_mode(session: MessageSession | QueryInfo) -> str:
    if not isinstance(session, MessageSession):
        return "auto"
    target_union = session.session_info.target_union_info
    configured = (target_union.target_data or {}).get(WIKI_RENDER_MODE_KEY) if target_union else None
    if resolve_message_style(session) == "card" and configured != "off":
        return "auto"
    if configured not in {"button", "auto", "off"}:
        return "button" if session.session_info.support_button else "auto"
    if configured == "button" and not session.session_info.support_button:
        return "auto"
    return configured


def resolve_message_style(session: MessageSession | QueryInfo) -> str:
    if (
        not isinstance(session, MessageSession)
        or session.session_info.client_name != "QQBot"
        or not session.session_info.support_card
    ):
        return "text"
    target_union = session.session_info.target_union_info
    configured = (target_union.target_data or {}).get(WIKI_MESSAGE_STYLE_KEY) if target_union else None
    if configured not in {"text", "card"}:
        return "text"
    return configured
