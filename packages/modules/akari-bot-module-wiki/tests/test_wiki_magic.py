import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from akaribot.core.builtins.bot import Bot
from akaribot.core.builtins.message.chain import MessageChain
from akaribot.core.builtins.message.elements import ImageElement, PlainElement, URLElement
from akaribot.core.builtins.message.internal import Plain
from akaribot.core.builtins.session.info import SessionInfo
from akaribot.core.builtins.session.internal import MessageSession
from akaribot.core.constants.exceptions import SessionFinished
from akaribot.core.i18n import Locale
from akaribot.core.loader import ModulesManager
from akaribot.testing import All, Contains, HasI18N, Match, Regex, Tester, func_case
from akaribot.modules.wiki.utils.magic import (
    MagicRegistry,
    MagicWordError,
    _REGISTRY_CACHE,
    expand_magic,
    extract_expressions,
    get_registry,
)
from akaribot.modules.wiki.utils.wikilib import InvalidWikiError, WikiInfo, WikiLib
from akaribot.modules.wiki.service.expressions import query_expressions

API = "https://example.org/api.php"
START_WIKI = "~wiki set https://zh.minecraft.wiki/api.php"


def _metadata():
    return {
        "query": {
            "variables": ["sitename", "currentyear", "pagename", "revisionid", "numberofarticles"],
            "functionhooks": [
                "expr",
                "if",
                "ifeq",
                "switch",
                "pagename",
                "fullurl",
                "urlencode",
                "anchorencode",
                "formatnum",
                "urldecode",
                "invoke",
                "padleft",
                "len",
                "replace",
                "var",
                "vardefine",
                "language",
                "bcp47",
                "formal",
                "loop",
                "dpl",
                "customwrite",
                "numberofarticles",
                "pagesize",
            ],
            "magicwords": [
                {"name": "sitename", "aliases": ["SITENAME", "站点名称"], "case-sensitive": ""},
                {"name": "currentyear", "aliases": ["CURRENTYEAR"], "case-sensitive": True},
                {"name": "pagename", "aliases": ["PAGENAME", "页名"], "case-sensitive": True},
                {"name": "revisionid", "aliases": ["REVISIONID"], "case-sensitive": True},
                {"name": "numberofarticles", "aliases": ["NUMBEROFARTICLES"], "case-sensitive": True},
                {"name": "expr", "aliases": ["expr", "计算式"], "case-sensitive": False},
                {"name": "if", "aliases": ["if", "如果"]},
                {"name": "ifeq", "aliases": ["ifeq"]},
                {"name": "switch", "aliases": ["switch"]},
                {"name": "fullurl", "aliases": ["FULLURL:", "完整URL:"]},
                {"name": "urlencode", "aliases": ["URLENCODE:"]},
                {"name": "anchorencode", "aliases": ["ANCHORENCODE", "锚编码"]},
                {"name": "formatnum", "aliases": ["FORMATNUM", "格式化数字"]},
                {"name": "urldecode", "aliases": ["urldecode", "URI解碼"]},
                {"name": "invoke", "aliases": ["invoke"]},
                {"name": "padleft", "aliases": ["PADLEFT:"]},
                {"name": "len", "aliases": ["len", "长度"]},
                {"name": "replace", "aliases": ["replace", "替换"]},
                {"name": "var", "aliases": ["var"]},
                {"name": "vardefine", "aliases": ["vardefine"]},
                {"name": "language", "aliases": ["#LANGUAGE", "#语言"]},
                {"name": "bcp47", "aliases": ["#bcp47"], "case-sensitive": True},
                {"name": "formal", "aliases": ["#FORMAL:"], "case-sensitive": True},
                {"name": "loop", "aliases": ["loop", "循环"]},
                {"name": "dpl", "aliases": ["dpl"]},
                {"name": "customwrite", "aliases": ["customwrite"]},
                {"name": "pagesize", "aliases": ["PAGESIZE"]},
            ],
        }
    }


def _registry():
    return MagicRegistry(_metadata()["query"], {"Template", "模板"})


def _wiki(api=API):
    wiki = WikiLib(api)
    wiki.wiki_info = WikiInfo(
        api=api,
        realurl="https://example.org",
        articlepath="https://example.org/wiki/$1",
        script="https://example.org/index.php",
        namespaces={"Template": 10, "模板": 10},
        is_allowed=True,
    )
    return wiki


def _node(text):
    return extract_expressions(text)[0]


def _test_aliases_and_template_conflicts():
    registry = _registry()
    for source, name in [
        ("{{SITENAME}}", "sitename"),
        ("{{站点名称}}", "sitename"),
        ("{{#计算式:2+2}}", "expr"),
        ("{{#EXPR:2+2}}", "expr"),
        ("{{完整URL:石头}}", "fullurl"),
        ("{{锚编码:Some section}}", "anchorencode"),
        ("{{FORMATNUM:1000}}", "formatnum"),
        ("{{#URI解碼:%41}}", "urldecode"),
    ]:
        assert registry.lookup(_node(source)).name == name
    for source in ["{{sitename}}", "{{Infobox|x=1}}", "{{Template:SITENAME}}", "{{模板:SITENAME}}", "{{FULLURL}}"]:
        assert registry.lookup(_node(source)) is None
    return True


def _test_outer_expressions_and_ignored_markup():
    text = "A {{#if:1|{{#expr:2+2}}|0}} B {{Infobox|name={{SITENAME}}}}"
    assert [str(node) for node in extract_expressions(text)] == [
        "{{#if:1|{{#expr:2+2}}|0}}",
        "{{Infobox|name={{SITENAME}}}}",
    ]
    for source in [
        "{{broken|{{SITENAME}}",
        "{{{x|{{SITENAME}}}}}",
        "<!-- {{SITENAME}} -->",
        "<nowiki>{{SITENAME}}</nowiki>",
        "<code>{{SITENAME}}</code>",
    ]:
        assert not extract_expressions(source), source
    return True


def _test_validation_and_context():
    registry = _registry()
    assert registry.validate("{{#if:1|{{#expr:2+2}}|0}}", None).name == "if"
    assert registry.validate("{{PAGENAME:Template:Info}}", None).name == "pagename"
    assert registry.validate("{{页名}}", "Help:Some page").needs_page
    cases = [
        ("{{PAGENAME}}", "page_required"),
        ("{{PAGENAME:}}", "page_required"),
        ("{{#invoke:Module|run}}", "unsupported"),
        ("{{PADLEFT:foo|10000000}}", "unsupported"),
        ("{{#if:1|{{Infobox}}|0}}", "unsupported"),
        ("{{#if:1|{{:Article}}|0}}", "unsupported"),
        ("{{#if:1|{{{x}}}|0}}", "unsupported"),
        ("{{#if:1|<b>Text</b>|0}}", "unsupported"),
        ("{{REVISIONID}}", "unsupported"),
        ("{{#unknown:1}}", "unsupported"),
        ("{{SITENAME}} {{CURRENTYEAR}}", "invalid"),
        ("{{#expr:2+2}", "invalid"),
        ("{{#if:1|" + "x" * 400 + "|0}}", "input_long"),
        ("{{#if:1|" * 6 + "x" + "|0}}" * 6, "input_long"),
    ]
    for source, key in cases:
        try:
            registry.validate(source, None)
        except MagicWordError as error:
            assert error.key.endswith("." + key), source
        else:
            raise AssertionError(source)
    return True


async def _test_registry_cache_and_invalid_response():
    _REGISTRY_CACHE.clear()
    wiki = _wiki()
    wiki.get_json = AsyncMock(return_value=_metadata())
    first = await get_registry(wiki)
    assert await get_registry(wiki) is first and wiki.get_json.await_count == 1
    assert wiki.get_json.await_args.kwargs["_no_login"] is True
    other = _wiki("https://other.org/api.php")
    other.get_json = AsyncMock(return_value=_metadata())
    assert await get_registry(other) is not first and other.get_json.await_count == 1
    _REGISTRY_CACHE[API].ts -= 43201
    assert await get_registry(wiki) is not first and wiki.get_json.await_count == 2
    _REGISTRY_CACHE.clear()
    wiki.get_json = AsyncMock(side_effect=[{}, _metadata()])
    try:
        await get_registry(wiki)
    except InvalidWikiError:
        pass
    else:
        return False
    assert isinstance(await get_registry(wiki), MagicRegistry) and wiki.get_json.await_count == 2
    _REGISTRY_CACHE.clear()
    return True


async def _test_expand_values_and_context():
    wiki = _wiki()
    wiki.get_json = AsyncMock(return_value={"expandtemplates": {"wikitext": "10"}})
    assert await expand_magic(wiki, _registry(), "{{#expr:2*3+4}}") == ("10", False)
    assert wiki.get_json.await_args.kwargs == {
        "_no_login": True,
        "action": "expandtemplates",
        "text": "{{#expr:2*3+4}}",
        "prop": "wikitext",
    }
    wiki.get_json = AsyncMock(return_value={"expandtemplates": {"wikitext": "Some page"}})
    assert await expand_magic(wiki, _registry(), "{{PAGENAME}}", "Help:Some page") == ("Some page", False)
    assert wiki.get_json.await_args.kwargs["title"] == "Help:Some page"
    wiki.get_json = AsyncMock(return_value={"expandtemplates": {"wikitext": "//example.org/wiki/Stone"}})
    assert await expand_magic(wiki, _registry(), "{{fullurl:Stone}}") == ("https://example.org/wiki/Stone", True)
    return True


async def _test_expansion_errors_and_bounds():
    cases = [
        ({"expandtemplates": {"wikitext": "<strong class='error'>Division by zero</strong>"}}, "evaluation_failed"),
        ({"expandtemplates": {"wikitext": "[[:Template:Missing]]"}}, "not_plain"),
        ({"expandtemplates": {"wikitext": "<table>Content</table>"}}, "not_plain"),
        ({"expandtemplates": {"wikitext": "x" * 201}}, "output_long"),
        ({"expandtemplates": {"wikitext": "1\n2\n3\n4"}}, "output_long"),
        ({"expandtemplates": {"wikitext": "10"}, "warnings": {"expandtemplates": "Bad title"}}, "context_failed"),
        ({"expandtemplates": {"wikitext": "\x7fUNIQ--opaque-QINU\x7f"}}, "not_plain"),
    ]
    wiki = _wiki()
    for response, key in cases:
        wiki.get_json = AsyncMock(return_value=response)
        try:
            await expand_magic(wiki, _registry(), "{{#expr:1/0}}")
        except MagicWordError as error:
            assert error.key.endswith("." + key)
            if key == "output_long" and isinstance(response["expandtemplates"]["wikitext"], str):
                assert error.content == response["expandtemplates"]["wikitext"]
        else:
            return False
    wiki.get_json = AsyncMock(
        return_value={"expandtemplates": {"wikitext": "https://example.org/index.php?action=edit"}}
    )
    try:
        await expand_magic(wiki, _registry(), "{{fullurl:Stone}}")
    except MagicWordError as error:
        assert error.key.endswith(".read_only_url")
    else:
        return False
    for response in ({"expandtemplates": {"wikitext": None}}, {"expandtemplates": None}, {}):
        wiki.get_json = AsyncMock(return_value=response)
        try:
            await expand_magic(wiki, _registry(), "{{SITENAME}}")
        except InvalidWikiError:
            pass
        else:
            return False
    wiki.get_json = AsyncMock(return_value={"expandtemplates": {"wikitext": ""}})
    assert await expand_magic(wiki, _registry(), "{{#if:|A|}}") == ("", False)
    wiki.get_json = AsyncMock()
    try:
        await expand_magic(wiki, _registry(), "{{#if:1|{{#invoke:Module|run}}|}}")
    except MagicWordError:
        assert not wiki.get_json.await_count
    else:
        return False
    return True


def _test_extension_aliases_and_read_only_validation():
    registry = _registry()
    for source, name in [
        ("{{#len:AkariBot}}", "len"),
        ("{{#长度:小可}}", "len"),
        ("{{#替换:AkariBot|Bot|Wiki}}", "replace"),
        ("{{#LANGUAGE:zh|en}}", "language"),
        ("{{#语言:zh}}", "language"),
        ("{{#bcp47:zh-cn}}", "bcp47"),
        ("{{#FORMAL:Du}}", "formal"),
        ("{{NUMBEROFARTICLES:R}}", "numberofarticles"),
        ("{{PAGESIZE:Main Page}}", "pagesize"),
        ("{{#if:{{#vardefine:sample|42}}|no|{{#var:sample}}}}", "if"),
    ]:
        assert registry.validate(source, None).name == name, source
    for source in ["{{#BCP47:zh-cn}}", "{{#formal:Du}}", "{{LANGUAGE:zh}}", "{{Template:len|abc}}"]:
        assert registry.lookup(_node(source)) is None, source
    for source in [
        "{{#循环:100|x}}",
        "{{#dpl:updaterules=replace}}",
        "{{#customwrite:page}}",
        "{{#replace:x|x|{{:Article}}}}",
        "{{#var:sample|{{#invoke:Example|main}}}}",
    ]:
        try:
            registry.validate(source, None)
        except MagicWordError as error:
            assert error.key.endswith(".unsupported")
        else:
            raise AssertionError(source)
    absent = _metadata()["query"]
    absent["functionhooks"] = [name for name in absent["functionhooks"] if name != "len"]
    assert MagicRegistry(absent).lookup(_node("{{#len:abc}}")) is None
    return True


def _test_site_variables_and_registry_isolation():
    query = _metadata()["query"]
    query["variables"] += ["sitebuild", "pagelanguage", "contentmodel"]
    query["functionhooks"] += ["contentmodel"]
    query["magicwords"] += [
        {"name": "sitebuild", "aliases": ["SITEBUILD", "站点构建版本"], "case-sensitive": True},
        {"name": "pagelanguage", "aliases": ["PAGELANGUAGE"], "case-sensitive": True},
        {"name": "contentmodel", "aliases": ["#contentmodel"], "case-sensitive": True},
    ]
    registry = MagicRegistry(query, {"Template", "模板"})
    assert registry.validate("{{站点构建版本}}", None).name == "sitebuild"
    assert registry.lookup(_node("{{sitebuild}}")) is None
    assert _registry().lookup(_node("{{SITEBUILD}}")) is None
    assert registry.validate("{{#contentmodel:Example}}", None).name == "contentmodel"
    for expression in ("{{PAGELANGUAGE}}", "{{#contentmodel}}"):
        try:
            registry.validate(expression, None)
        except MagicWordError as error:
            assert error.key.endswith(".page_required")
        else:
            return False
        assert registry.validate(expression, "Example").needs_page
    return True


async def _test_cancellation_is_not_swallowed():
    wiki = _wiki()
    wiki.get_json = AsyncMock(side_effect=asyncio.CancelledError)
    try:
        await expand_magic(wiki, _registry(), "{{SITENAME}}")
    except asyncio.CancelledError:
        return True
    return False


async def _route(
    text,
    *,
    magic_only=False,
    inline=False,
    page=None,
    registry=None,
    value="10",
    is_url=False,
    registry_error=None,
    expand_error=None,
    support_wait=False,
    support_image=False,
):
    session = MessageSession(
        session_info=SessionInfo(
            target_id="TEST|Group|magic",
            target_from="TEST|Group",
            client_name="TEST",
            sender_id="TEST|1",
            locale=Locale("zh_cn"),
            support_wait=support_wait,
            support_image=support_image,
        )
    )
    captured = {}

    async def finish(self, chain=None, **_):
        captured["messages"] = MessageChain.assign(chain)
        raise SessionFinished

    target = SimpleNamespace(api_link=API, headers={}, prefix="Configured:")

    async def prepare(wiki):
        wiki.wiki_info = _wiki().wiki_info
        if registry_error:
            raise registry_error
        return registry or _registry()

    with (
        patch("akaribot.modules.wiki.wiki.WikiTargetInfo.get_by_target_id", new=AsyncMock(return_value=target)),
        patch("akaribot.modules.wiki.service.availability.finish_if_wiki_blocked", new=AsyncMock()),
        patch("akaribot.modules.wiki.service.expressions.get_registry", new=prepare),
        patch(
            "akaribot.modules.wiki.service.expressions.expand_magic",
            new=AsyncMock(side_effect=expand_error, return_value=(value, is_url)),
        ) as expand,
        patch("akaribot.modules.wiki.service.query.query_pages", new=AsyncMock()) as templates,
        patch.object(MessageSession, "finish", new=finish),
    ):
        try:
            await query_expressions(session, text, magic_only=magic_only, inline=inline, page=page)
        except SessionFinished:
            pass
    return captured, expand, templates, session


async def _test_long_result_confirmation():
    long_result = "line 1\nline 2\nline 3\nline 4"
    with (
        patch.object(Bot.Info, "web_render_status", True),
        patch.object(MessageSession, "wait_confirm", new=AsyncMock(return_value=True)) as confirm,
        patch(
            "akaribot.modules.wiki.service.expressions.msgchain2image",
            new=AsyncMock(return_value=[ImageElement.assign("rendered")]),
        ) as render,
    ):
        captured, _, _, _ = await _route(
            "{{#expr:1+1}}",
            expand_error=MagicWordError("output_long", content=long_result),
            support_wait=True,
            support_image=True,
        )
    assert isinstance(captured["messages"].values[0], ImageElement)
    assert confirm.await_args.args[0].key == "wiki.message.magic.output_long.confirm"
    assert confirm.await_args.kwargs["no_confirm_action"] is False
    assert render.await_args.args[0].values[0].text == long_result
    return True


async def _test_long_result_rejection_and_url_policy():
    with (
        patch.object(Bot.Info, "web_render_status", True),
        patch.object(MessageSession, "wait_confirm", new=AsyncMock(return_value=False)) as confirm,
    ):
        captured, _, _, _ = await _route(
            "{{#expr:1+1}}",
            expand_error=MagicWordError("output_long", content="long result"),
            support_wait=True,
            support_image=True,
        )
    assert captured["messages"].values[0].key == "wiki.message.magic.output_long"
    assert confirm.await_count == 1

    with (
        patch.object(Bot.Info, "web_render_status", True),
        patch.object(MessageSession, "wait_confirm", new=AsyncMock(return_value=True)) as confirm,
        patch("akaribot.modules.wiki.service.expressions.msgchain2image", new=AsyncMock()) as render,
    ):
        captured, _, _, _ = await _route(
            "{{#fullurl:Stone}}",
            expand_error=MagicWordError("output_long", content="https://example.org/" * 50, is_url=True),
            support_wait=True,
            support_image=True,
        )
    assert captured["messages"].values[0].key == "wiki.message.magic.output_long"
    assert not confirm.await_count and not render.await_count

    with (
        patch.object(Bot.Info, "web_render_status", True),
        patch.object(MessageSession, "wait_confirm", new=AsyncMock(return_value=True)),
        patch("akaribot.modules.wiki.service.expressions.msgchain2image", new=AsyncMock(return_value=False)),
    ):
        captured, _, _, _ = await _route(
            "{{#expr:1+1}}",
            expand_error=MagicWordError("output_long", content="long result"),
            support_wait=True,
            support_image=True,
        )
    assert captured["messages"].values[0].key == "wiki.message.magic.output_long_unavailable"
    return True


async def _test_routing_templates_and_magic():
    messages, expand, templates, _ = await _route("{{Infobox|name={{SITENAME}}}}", inline=True)
    assert not expand.await_count and not messages
    assert templates.await_args.args[1] == ["Infobox"]
    messages, expand, templates, _ = await _route("{{模板:SITENAME}}")
    assert not expand.await_count and templates.await_args.args[1] == ["SITENAME"]
    messages, expand, templates, _ = await _route("{{站点名称}}")
    assert expand.await_count == 1 and not templates.await_count and messages["messages"].to_str() == "10"
    messages, expand, templates, _ = await _route("{{Infobox}} {{#expr:1+1}}", inline=True)
    assert expand.await_count == 1 and templates.await_args.kwargs["preset_message"].to_str() == "10"
    return True


async def _test_explicit_shorthand_and_context():
    messages, expand, templates, _ = await _route("#expr:2*3+4", magic_only=True)
    assert expand.await_args.args[2] == "{{#expr:2*3+4}}" and not templates.await_count
    _, expand, _, _ = await _route("{{PAGENAME}}", magic_only=True, page="Help:Some page")
    assert expand.await_args.args[3] == "Help:Some page"
    return True


async def _test_output_is_literal_and_url_policy():
    payload = "[KE:image,path=https://example.org/remote.png] {I18N:message.success}"
    captured, _, _, session = await _route("{{#if:1|Text|}}", value=payload)
    chain = captured["messages"]
    assert isinstance(chain.values[0], PlainElement) and not chain.values[0].allow_parse
    rendered = chain.as_sendable(session.session_info)
    assert len(rendered) == 1 and isinstance(rendered.values[0], PlainElement) and rendered.values[0].text == payload
    captured, _, _, _ = await _route("{{fullurl:Other}}", value="https://other.org/wiki/Other", is_url=True)
    assert isinstance(captured["messages"].values[0], URLElement)
    assert captured["messages"].values[0].trusted is None
    return True


async def _test_inline_batch_limit_and_registry_failure():
    captured, expand, _, _ = await _route("{{SITENAME}} {{CURRENTYEAR}} {{#expr:1+1}} {{#expr:2+2}}", inline=True)
    assert expand.await_count == 3 and len(captured["messages"]) == 3
    assert all(isinstance(item, PlainElement) and not item.allow_parse for item in captured["messages"])
    assert captured["messages"].values[0].text == "SITENAME = 10"
    _, expand, templates, _ = await _route("{{Infobox}}", inline=True, registry_error=InvalidWikiError("Unavailable"))
    assert not expand.await_count and templates.await_args.args[1] == ["Infobox"]
    captured, expand, templates, _ = await _route("{{SITENAME}}", registry_error=InvalidWikiError("Unavailable"))
    assert not expand.await_count and not templates.await_count
    assert captured["messages"].values[0].key == "wiki.message.magic.unavailable"
    return True


@func_case
async def test_wiki_magic(tester: Tester):
    for function, note in [
        (_test_aliases_and_template_conflicts, "站点别名、大小写与明确指定的模板命名空间识别"),
        (_test_outer_expressions_and_ignored_markup, "仅识别外层表达式，忽略注释、代码和参数占位符"),
        (_test_validation_and_context, "限制嵌套与普通模板展开，页面变量要求上下文"),
        (_test_registry_cache_and_invalid_response, "能力缓存按 API 隔离，过期和异常响应重新请求"),
        (_test_expand_values_and_context, "只读展开传递完整表达式与页面上下文，生成绝对链接"),
        (_test_expansion_errors_and_bounds, "区分求值错误、复杂与长结果、空值及无效响应"),
        (_test_cancellation_is_not_swallowed, "求值取消正确传播"),
        (_test_routing_templates_and_magic, "普通模板保持文档查询，魔术字和混合消息正确分流"),
        (_test_explicit_shorthand_and_context, "命令入口支持简写表达式和页面上下文"),
        (_test_output_is_literal_and_url_policy, "输出结果按纯文本处理，外站链接遵循 URL 策略"),
        (_test_inline_batch_limit_and_registry_failure, "内联结果合并限量，能力发现失败保留普通模板查询"),
        (
            _test_extension_aliases_and_read_only_validation,
            "按站点注册启用扩展、井号别名与大小写规则，拒绝有副作用的函数",
        ),
        (_test_site_variables_and_registry_isolation, "站点扩展变量按 API 隔离，页面属性要求明确上下文"),
        (_test_long_result_confirmation, "长文本结果确认后转换为图片发送"),
        (_test_long_result_rejection_and_url_policy, "长文本拒绝确认与长链接保持短提示"),
    ]:
        await tester.test(function, note)
    return tester


@func_case
async def test_wiki_magic_commands(tester: Tester):
    """wiki magic 命令入口集成测试。"""
    _REGISTRY_CACHE.clear()
    await tester.integrate(START_WIKI, HasI18N("wiki.message.set.success"), "绑定查询站点")
    for command, expected in [
        ("~wiki magic {{#expr:2 * 3 + 4}}", Match("10")),
        ("~wiki magic #expr:2*3+4", Match("10")),
        ('~wiki magic {{PAGENAME}} -p "Help:Some page"', Match("Some page")),
        ("~wiki {{SITENAME}}", Match("Minecraft Wiki")),
        ("~wiki {{#if:1| magic |none}}", Match("magic")),
        ("~wiki magic #len:AkariBot", Match("8")),
        ("~wiki magic {{#if:{{#vardefine:sample|42}}|no|{{#var:sample}}}}", Match("42")),
        ("~wiki magic {{#language:zh|en}}", Match("中文")),
        ("~wiki magic {{#bcp47:zh-cn}}", Match("zh-Hans-CN")),
        ("~wiki magic {{PAGENAME}}", HasI18N("wiki.message.magic.page_required")),
        ("~wiki magic {{#expr:1/0}}", HasI18N("wiki.message.magic.evaluation_failed")),
        ("~wiki magic {{#invoke:Example|main}}", HasI18N("wiki.message.magic.unsupported")),
    ]:
        await tester.integrate(command, expected, command)
    return tester


@func_case
async def test_wiki_magic_inline(tester: Tester):
    """wiki-inline 魔术字与模板分流集成测试。"""
    _REGISTRY_CACHE.clear()
    await tester.integrate(START_WIKI, HasI18N("wiki.message.set.success"), "绑定内联查询站点")
    await tester.integrate(["~module enable wiki-inline", "是"], Contains("wiki-inline"), "启用 Wiki 内联查询")
    modules = ModulesManager.return_modules_list()
    cases = [
        ("{{#expr:2*3+4}}", Match("10")),
        ("{{站点名称}}", Match("Minecraft Wiki")),
        ("{{#长度:AkariBot}}", Match("8")),
        ("{{#language:zh|en}}", Match("中文")),
        ("{{完整URL:石头}}", Contains("https://zh.minecraft.wiki/w/")),
        ("{{PAGENAME}}", HasI18N("wiki.message.magic.page_required")),
        ("{{SITENAME}} {{CURRENTYEAR}}", All(Contains("SITENAME = Minecraft Wiki"), Regex(r"CURRENTYEAR = \d{4}"))),
    ]
    with patch.object(
        ModulesManager, "return_modules_list", return_value={key: modules[key] for key in ("wiki", "wiki-inline")}
    ):
        for command, expected in cases:
            await tester.integrate(command, expected, command)

        async def template_query(msg, titles, **kwargs):
            assert kwargs["template"] is True
            message = kwargs.get("preset_message") or MessageChain.create()
            message.append(Plain("Template:" + titles[0]))
            await msg.finish(message)

        with patch("akaribot.modules.wiki.service.query.query_pages", new=template_query):
            for command, expected in [
                ("{{Infobox|name={{SITENAME}}}}", Match("Template:Infobox")),
                ("{{Template:SITENAME}}", Match("Template:SITENAME")),
                ("~wiki {{Template:SITENAME}}", Match("Template:SITENAME")),
                ("{{SITENAME}} {{Infobox}}", All(Contains("Minecraft Wiki"), Contains("Template:Infobox"))),
            ]:
                await tester.integrate(command, expected, command)

        async def page_query(msg, title, **kwargs):
            assert title == "List of magic words" and kwargs["lang"] == "en"
            await msg.finish(Plain(title))

        with (
            patch("akaribot.modules.wiki.service.query.query_pages", new=page_query),
            patch("akaribot.modules.wiki.wiki.query_pages", new=page_query),
        ):
            await tester.integrate(
                "~wiki List of magic words -l en",
                Match("List of magic words"),
                "页面名称包含 magic 时执行常规查询",
            )
    return tester
