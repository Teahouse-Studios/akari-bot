import re

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import I18NContext, Markdown, Plain
from core.builtins.session.internal import MessageSession
from ..utils.disambiguation import (
    build_disambiguation_table,
    build_disambiguation_text,
    is_disambiguation_overlong,
)
from ..utils.wikilib import MAX_RESEARCH_SUGGESTIONS, PageInfo, QueryInfo


def _build_disambiguation_output(msg: Bot.MessageSession, page: PageInfo, interwiki_prefix: str) -> MessageChain:
    blocks = page.disambiguation_blocks
    command_prefix = msg.session_info.prefixes[0]
    if is_disambiguation_overlong(blocks):
        if (
            msg.session_info.client_name == "QQBot"
            and msg.session_info.support_markdown_extension
            and msg.session_info.support_action_text
        ):
            return build_disambiguation_table(
                blocks,
                command_prefix,
                msg.session_info.locale.t("wiki.message.disambiguation.table.header"),
                interwiki_prefix,
            )
        return MessageChain.create()
    return build_disambiguation_text(blocks, command_prefix, interwiki_prefix)


def _build_not_found_choice_prompt(
    title: str,
    possible_titles: list[str],
    preferred_title: str,
    support_button: bool,
) -> MessageChain:
    possible_titles = possible_titles[:MAX_RESEARCH_SUGGESTIONS]
    prompt = MessageChain.assign(I18NContext("wiki.message.not_found.autofix.choice", title=title))
    preferred_number = str(possible_titles.index(preferred_title) + 1) if preferred_title in possible_titles else "1"
    if not support_button:
        for index, possible_title in enumerate(possible_titles, start=1):
            prompt.append(Plain(f"{index}. {possible_title}"))
        prompt.append(
            I18NContext(
                "wiki.message.not_found.autofix.choice.prompt",
                number=preferred_number,
            )
        )
        prompt.append(I18NContext("message.wait.next_message.prompt"))
    return prompt


def _normalize_page_name(pagename: str) -> str:
    if match := re.fullmatch(r"\[{1,2}\s*(.*?)\s*\]{1,2}", pagename):
        return match.group(1).split("|", 1)[0].strip()
    if match := re.fullmatch(r"\{{1,2}\s*(.*?)\s*\}{1,2}", pagename):
        title = match.group(1).split("|", 1)[0].strip()
        return f"Template:{title}"
    return pagename


def _format_page_desc(desc: str, session: Bot.MessageSession | QueryInfo):
    if isinstance(session, MessageSession) and session.session_info.support_markdown:
        lines = desc.splitlines() or [""]
        # Markdown 元素后再拼接其它元素时，这个尾换行会与 MessageChain
        # 的分隔换行组成空行，避免 QQ 手机端把下一行吞进引用块。
        return Markdown("\n".join(f"> {line}" if line else ">" for line in lines) + "\n")
    return Plain(desc)
