"""modules.ai.tools.fetch_webpage 网页抓取单元测试。"""

import functools
import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import orjson

from core.constants.exceptions import ExternalException
from core.tester import func_case, Tester

fetch_webpage_module = importlib.import_module("modules.ai.tools.fetch_webpage")

URL = "https://example.test/article"
ARTICLE_HTML = """<html><head><title>Example</title><style>body{color:red}</style>
<script>var a=1;</script></head><body><nav>Home About</nav><article>
<h1>Akari Bot</h1>
<p>Akari Bot 是一个跨平台聊天机器人框架，支持多种平台适配。</p>
<p>它通过 JobQueue 在多个进程之间通信。</p>
</article></body></html>"""
JS_ONLY_HTML = '<html><body><div id="app"></div><script>render()</script></body></html>'
LONG_HTML = (
    "<html><body><article><h1>Long</h1>"
    + "".join(f"<p>第 {i} 段：Akari Bot 的长篇正文内容，用于验证分段读取是否连续完整。</p>" for i in range(600))
    + "</article></body></html>"
)


def _web_render_stub(html=None, error=None):
    source = AsyncMock(return_value=html) if error is None else AsyncMock(side_effect=error)
    return SimpleNamespace(source=source)


def _payload(result: str) -> dict:
    return orjson.loads(result.splitlines()[0])


def _fresh(func):
    # 正文缓存为模块级状态，各子测试使用相同 URL，需在执行前清空以免互相影响。
    @functools.wraps(func)
    async def wrapper():
        fetch_webpage_module._cache.clear()
        return await func()

    return wrapper


@_fresh
async def _test_lightweight_path_is_preferred():
    render = _web_render_stub(ARTICLE_HTML)
    with (
        patch.object(fetch_webpage_module, "get_url", new=AsyncMock(return_value=ARTICLE_HTML)),
        patch.object(fetch_webpage_module, "web_render", new=render),
    ):
        result = await fetch_webpage_module.fetch_webpage(URL)
    payload = _payload(result)
    assert payload["url"] == URL
    assert "Akari Bot" in payload["content"] and "JobQueue" in payload["content"]
    assert "<" not in payload["content"]
    assert "next_index" not in payload
    assert render.source.await_count == 0
    return True


@_fresh
async def _test_webrender_fallback_after_lightweight_failure():
    render = _web_render_stub(ARTICLE_HTML)
    with (
        patch.object(fetch_webpage_module, "get_url", new=AsyncMock(side_effect=ExternalException("Request timeout"))),
        patch.object(fetch_webpage_module, "private_ip_check", new=AsyncMock()),
        patch.object(fetch_webpage_module, "web_render", new=render),
    ):
        result = await fetch_webpage_module.fetch_webpage(URL)
    content = _payload(result)["content"]
    assert "Akari Bot" in content and "JobQueue" in content
    assert render.source.await_count == 1
    return True


@_fresh
async def _test_webrender_fallback_when_content_empty():
    render = _web_render_stub(ARTICLE_HTML)
    with (
        patch.object(fetch_webpage_module, "get_url", new=AsyncMock(return_value=JS_ONLY_HTML)),
        patch.object(fetch_webpage_module, "private_ip_check", new=AsyncMock()),
        patch.object(fetch_webpage_module, "web_render", new=render),
    ):
        result = await fetch_webpage_module.fetch_webpage(URL)
    assert "Akari Bot" in _payload(result)["content"]
    assert render.source.await_count == 1
    return True


@_fresh
async def _test_webrender_skipped_for_non_public_url():
    render = _web_render_stub(error=AssertionError("WebRender should not be used"))
    with (
        patch.object(fetch_webpage_module, "get_url", new=AsyncMock(side_effect=ValueError("private IP"))),
        patch.object(fetch_webpage_module, "private_ip_check", new=AsyncMock(side_effect=ValueError("private IP"))),
        patch.object(fetch_webpage_module, "web_render", new=render),
    ):
        result = await fetch_webpage_module.fetch_webpage(URL)
    assert result == fetch_webpage_module.FETCH_FAILED_MESSAGE
    assert render.source.await_count == 0
    return True


@_fresh
async def _test_no_content_reports_message():
    render = _web_render_stub(JS_ONLY_HTML)
    with (
        patch.object(fetch_webpage_module, "get_url", new=AsyncMock(return_value=JS_ONLY_HTML)),
        patch.object(fetch_webpage_module, "private_ip_check", new=AsyncMock()),
        patch.object(fetch_webpage_module, "web_render", new=render),
    ):
        result = await fetch_webpage_module.fetch_webpage(URL)
    assert result == fetch_webpage_module.NO_CONTENT_MESSAGE
    assert render.source.await_count == 1
    return True


@_fresh
async def _test_paged_reading_is_complete_and_cached():
    expected = fetch_webpage_module._to_plain_text(LONG_HTML)
    assert len(expected) > fetch_webpage_module.DEFAULT_LENGTH
    get_url = AsyncMock(return_value=LONG_HTML)
    render = _web_render_stub(error=AssertionError("WebRender should not be used"))
    pieces = []
    with (
        patch.object(fetch_webpage_module, "get_url", new=get_url),
        patch.object(fetch_webpage_module, "web_render", new=render),
    ):
        start = 0
        for _ in range(100):
            payload = _payload(await fetch_webpage_module.fetch_webpage(URL, start_index=start))
            assert payload["start_index"] == start
            assert payload["total_length"] == len(expected)
            pieces.append(payload["content"])
            if "next_index" not in payload:
                break
            assert payload["next_index"] > start
            start = payload["next_index"]
        past_end = await fetch_webpage_module.fetch_webpage(URL, start_index=len(expected))
    assert len(pieces) > 1
    assert "".join(pieces) == expected
    assert get_url.await_count == 1
    assert "past the end" in past_end
    return True


@func_case
async def test_ai_fetch_webpage(tester: Tester):
    """modules.ai.tools.fetch_webpage: 轻量优先、WebRender 回退、正文清洗与分段读取测试"""
    await tester.test(_test_lightweight_path_is_preferred, "优先使用内置 HTTP 请求")
    await tester.test(_test_webrender_fallback_after_lightweight_failure, "轻量请求失败后回退 WebRender")
    await tester.test(_test_webrender_fallback_when_content_empty, "轻量请求无正文时回退 WebRender")
    await tester.test(_test_webrender_skipped_for_non_public_url, "非公网地址不回退 WebRender")
    await tester.test(_test_no_content_reports_message, "两条路径均无正文时返回提示")
    await tester.test(_test_paged_reading_is_complete_and_cached, "分段读取连续完整且翻页复用缓存")
    return tester
