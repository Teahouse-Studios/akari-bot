"""Wiki 上游错误以 ExternalException 返回核心的回归测试。"""

from unittest.mock import AsyncMock, patch

from akaribot.core.constants.exceptions import ExternalException
from akaribot.testing import Tester, func_case
from akaribot.modules.wiki.utils.wikilib import InvalidWikiError, WikiAPIError, WikiInfo, WikiLib

API = "https://example.org/api.php"


def _wiki() -> WikiLib:
    wiki = WikiLib(API)
    wiki.wiki_info = WikiInfo(
        api=API,
        articlepath="https://example.org/wiki/$1",
        script="https://example.org/w/index.php",
        is_allowed=True,
    )
    return wiki


async def _test_fetch_failures_raise_external_exception():
    wiki = _wiki()
    errors = (ExternalException("Request timeout"), ValueError("403[KE:Image,path=https://http.cat/403.jpg]"))
    for error in errors:
        with patch("akaribot.modules.wiki.utils.wikilib.get_url", new=AsyncMock(side_effect=error)):
            try:
                await wiki.get_json_from_api(API, action="query")
            except ExternalException:
                pass
            else:
                return False
    return True


async def _test_api_error_is_external_invalid_wiki_error():
    wiki = _wiki()
    with patch(
        "akaribot.modules.wiki.utils.wikilib.get_url", new=AsyncMock(return_value={"error": {"code": "maxlag"}})
    ):
        try:
            await wiki.get_json(action="query", titles="Target")
        except WikiAPIError as error:
            return isinstance(error, ExternalException) and error.code == "maxlag"
    return False


async def _test_malformed_page_response_raises_external_exception():
    wiki = _wiki()

    async def get_json(_wiki, **kwargs):
        if kwargs.get("action") == "parse":
            return {"parse": {"headhtml": "<html><body></body></html>", "sections": []}}
        return {"query": {"pages": {"1": {"title": "Target"}}}}

    wiki.get_json = get_json
    try:
        await wiki.parse_page_info("Target")
    except ExternalException as error:
        return not isinstance(error, InvalidWikiError)
    return False


async def _test_malformed_search_response_raises_external_exception():
    wiki = _wiki()
    wiki.get_json = AsyncMock(return_value={"query": {}})
    try:
        await wiki.search_page("Target")
    except ExternalException:
        return True
    return False


async def _test_malformed_siteinfo_raises_external_invalid_wiki_error():
    wiki = _wiki()
    try:
        await wiki.rearrange_siteinfo({"query": {"general": {}}}, API)
    except InvalidWikiError as error:
        return isinstance(error, ExternalException)
    return False


@func_case
async def test_wiki_external_error(tester: Tester):
    """wiki 上游错误以 ExternalException 返回测试。"""
    await tester.test(_test_fetch_failures_raise_external_exception, "请求失败转为 ExternalException")
    await tester.test(
        _test_api_error_is_external_invalid_wiki_error, "API 错误保留 InvalidWikiError 且属于 ExternalException"
    )
    await tester.test(
        _test_malformed_page_response_raises_external_exception,
        "页面响应缺少字段时转为 ExternalException",
    )
    await tester.test(
        _test_malformed_search_response_raises_external_exception,
        "搜索响应结构异常时转为 ExternalException",
    )
    await tester.test(
        _test_malformed_siteinfo_raises_external_invalid_wiki_error,
        "站点信息结构异常时转为 InvalidWikiError（ExternalException）",
    )
    return tester
