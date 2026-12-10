"""locale 命令的语言入口与协助翻译链接测试。"""

from types import SimpleNamespace

from core.builtins.message.chain import MessageChain
from core.builtins.message.elements import ActionTextElement, I18NContextElement, PlainElement, URLElement
from core.config.core import CoreConfig
from core.i18n import Locale, get_available_locales
from core.tester import func_case, Tester, mock_config
from modules.core.admin_tools.locale import (
    build_locale_list,
    build_locale_overview,
    build_translation_notice,
    get_weblate_api_url,
)


def _msg(support_action_text: bool = True):
    return SimpleNamespace(
        session_info=SimpleNamespace(
            locale=Locale("zh_cn"),
            prefixes=["~"],
            support_action_text=support_action_text,
        )
    )


def _test_locale_list_action_texts():
    msg = _msg()
    parts = build_locale_list(msg)
    if len(parts) != 1 or not isinstance(parts[0], I18NContextElement):
        return False
    langlist = parts[0].kwargs.get("langlist")
    if not isinstance(langlist, MessageChain):
        return False
    actions = [element for element in langlist.values if isinstance(element, ActionTextElement)]
    locales = get_available_locales()
    if len(actions) != len(locales) or len(langlist.values) != len(locales) * 2:
        return False
    for index, (action, lang) in enumerate(zip(actions, locales, strict=True)):
        if action.text.text != f"~setup locale {lang}" or action.show.text != Locale(lang).t("language"):
            return False
        separator = langlist.values[1 + index * 2]
        expected_separator = "\n" if index + 1 < len(locales) else " "
        if not isinstance(separator, PlainElement) or separator.text != expected_separator:
            return False
    return True


def _test_locale_list_plain_fallback():
    msg = _msg(support_action_text=False)
    parts = build_locale_list(msg)
    expected = "\n".join(["支持的语言列表：", *(Locale(lang).t("language") for lang in get_available_locales())])
    return (
        len(parts) == 1
        and isinstance(parts[0], I18NContextElement)
        and msg.session_info.locale.t(parts[0].key, **parts[0].kwargs) == expected
    )


def _test_locale_contribute_uses_url_element():
    parts = build_locale_overview(_msg(), "https://example.com/translate")
    contribute = parts[-1]
    if not isinstance(contribute, I18NContextElement):
        return False
    url = contribute.kwargs.get("url")
    return (
        isinstance(url, MessageChain)
        and len(url.values) == 1
        and isinstance(url.values[0], URLElement)
        and url.values[0].url == "https://example.com/translate"
        and url.values[0].trusted is True
    )


def _test_weblate_api_url_derivation():
    cases = (
        ("https://hosted.weblate.org/engage/akaribot", "https://hosted.weblate.org/api/projects/akaribot/languages/"),
        (
            "https://hosted.weblate.org/projects/akaribot/",
            "https://hosted.weblate.org/api/projects/akaribot/languages/",
        ),
        (
            "https://weblate.example.com/translate/foo/bar/zh_Hans/",
            "https://weblate.example.com/api/projects/foo/languages/",
        ),
        (
            "https://example.com/weblate/projects/foo/",
            "https://example.com/weblate/api/projects/foo/languages/",
        ),
        (
            "https://translate.example.com/engage/foo/",
            "https://translate.example.com/api/projects/foo/languages/",
        ),
        ("https://crowdin.com/project/akari-bot", None),
        ("https://hosted.weblate.org/", None),
        ("https://example.com/projects/foo/", None),
        ("http://[::1", None),
        ("", None),
        (None, None),
    )
    for locale_url, expected in cases:
        actual = get_weblate_api_url(locale_url)
        if actual != expected:
            return False
    return True


async def _test_translation_notice_disabled_for_non_weblate():
    with mock_config(CoreConfig, locale_url="https://crowdin.com/project/akari-bot"):
        return await build_translation_notice("ja_jp") is None


@func_case
async def test_locale_action_text(tester: Tester):
    await tester.test(_test_locale_list_action_texts, "语言列表 ActionText 测试")
    await tester.test(_test_locale_list_plain_fallback, "语言列表纯文本降级测试")
    await tester.test(_test_locale_contribute_uses_url_element, "协助翻译链接 Url 元素测试")
    await tester.test(_test_weblate_api_url_derivation, "Weblate 接口地址推导测试")
    await tester.test(_test_translation_notice_disabled_for_non_weblate, "非 Weblate 网址停用翻译进度测试")
    return tester
