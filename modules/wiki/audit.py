from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.component import module
from core.utils.url_audit import GlobalURLAllowlist, GlobalURLBlocklist, URLRuleError
from .service.availability import ensure_wiki_available, resolve_cached_wiki_api

aud = module(
    "wiki-audit",
    required_superuser=True,
    alias=["wiki_audit", "wau"],
    desc="{I18N:wiki.help.wiki-audit.desc}",
    doc=True,
)


def _url_rule_error(msg: Bot.MessageSession, list_name: str, error: URLRuleError):
    reason = msg.session_info.locale.t(f"core.message.url-audit.{list_name}.error.reason.{error.reason}")
    return I18NContext(f"core.message.url-audit.{list_name}.error.invalid", reason=reason)


def _url_rule_details(msg: Bot.MessageSession, rules) -> str:
    return "\n".join(
        f"[{msg.session_info.locale.t(f'core.message.url-audit.allowlist.source.{rule.source}')}] {rule.serialized}"
        for rule in rules
    )


@aud.command(
    [
        "trust <wikiurl> {{I18N:wiki.help.wiki-audit.trust}}",
        "block <wikiurl> {{I18N:wiki.help.wiki-audit.block}}",
    ]
)
async def _(msg: Bot.MessageSession, wikiurl: str):
    api_url = (await ensure_wiki_available(msg, wikiurl, error_action="add")).api
    is_block = bool(msg.parsed_msg.get("block", False))
    list_name = "blocklist" if is_block else "allowlist"
    rule_list = GlobalURLBlocklist if is_block else GlobalURLAllowlist

    try:
        added = rule_list.add_user_rule(api_url)
    except URLRuleError as exc:
        await msg.finish(_url_rule_error(msg, list_name, exc))

    await msg.finish(
        I18NContext(
            f"core.message.url-audit.{list_name}.add.{'success' if added else 'exists'}",
            rule=api_url,
        )
    )


@aud.command(
    [
        "distrust <wikiurl> {{I18N:wiki.help.wiki-audit.distrust}}",
        "unblock <wikiurl> {{I18N:wiki.help.wiki-audit.unblock}}",
    ]
)
async def _(msg: Bot.MessageSession, wikiurl: str):
    api_url = await resolve_cached_wiki_api(wikiurl)
    is_unblock = bool(msg.parsed_msg.get("unblock", False))
    list_name = "blocklist" if is_unblock else "allowlist"
    rule_list = GlobalURLBlocklist if is_unblock else GlobalURLAllowlist
    try:
        removed = rule_list.remove_user_rule(api_url)
    except URLRuleError as exc:
        await msg.finish(_url_rule_error(msg, list_name, exc))
    await msg.finish(
        I18NContext(
            f"core.message.url-audit.{list_name}.remove.{'success' if removed else 'missing'}",
            rule=api_url,
        )
    )


@aud.command("query <wikiurl> {{I18N:wiki.help.wiki-audit.query}}")
async def _(msg: Bot.MessageSession, wikiurl: str):
    api_url = (await ensure_wiki_available(msg, wikiurl, error_action="query")).api
    matches = GlobalURLAllowlist.matching_rules(api_url)
    if not matches:
        await msg.finish(I18NContext("core.message.url-audit.allowlist.query.denied", url=api_url))
    await msg.finish(
        I18NContext(
            "core.message.url-audit.allowlist.query.allowed",
            url=api_url,
            rules=_url_rule_details(msg, matches),
        )
    )
