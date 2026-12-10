import time
from collections import OrderedDict

import orjson
import trafilatura

from core.logger import Logger
from core.utils.html2text import HTML2Text
from core.utils.http import get_url, private_ip_check
from core.utils.web_render import web_render, SourceOptions

DEFAULT_LENGTH = 8000
MAX_LENGTH = 32768
CACHE_SIZE = 32
CACHE_TTL = 600
# 在窗口末尾的这一比例范围内寻找换行作为切分点，避免截断段落。
BOUNDARY_RATIO = 0.2

FETCH_FAILED_MESSAGE = (
    "Unable to fetch this URL. The page may be unreachable, blocked, or on a restricted address. "
    "Do not retry the same URL."
)
NO_CONTENT_MESSAGE = (
    "The page was fetched, but it contains no readable text. It may require a login or consist mainly of media."
)

REFERENCE_HINT = (
    "\n\n"
    "Citation format: if your answer uses information from this page, "
    "put `[ref:<url>]` immediately after the sentence it supports, "
    "replacing `<url>` with the exact `url` value above. "
    "Cite the page only if you actually used it."
)
CONTINUE_HINT = (
    "\n\nThis is only part of the page. If you need more, call `fetch_webpage` again "
    "with the same `url` and `start_index` set to `next_index`. Stop once you have enough information."
)


fetch_webpage_desc = {
    "type": "function",
    "function": {
        "name": "fetch_webpage",
        "description": "Fetch a web page and return its main content as plain text, without HTML, links, or images. "
        "Use it to read a page the user linked, or to get details that a search snippet does not cover. "
        "Long pages are returned in segments: the result includes `total_length`, and `next_index` "
        "when more content remains. Read further segments only when needed.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Full URL of the page, including `http://` or `https://`."},
                "start_index": {
                    "type": "integer",
                    "description": "Character offset to start reading from. Use `next_index` from a previous result.",
                    "default": 0,
                    "minimum": 0,
                },
                "max_length": {
                    "type": "integer",
                    "description": "Maximum number of characters to return.",
                    "default": DEFAULT_LENGTH,
                    "minimum": 1000,
                    "maximum": MAX_LENGTH,
                },
            },
            "required": ["url"],
        },
    },
}

_cache: OrderedDict[str, tuple[float, str]] = OrderedDict()


def _cache_get(url: str) -> str | None:
    entry = _cache.get(url)
    if entry is None:
        return None
    ts, text = entry
    if time.monotonic() - ts > CACHE_TTL:
        _cache.pop(url, None)
        return None
    _cache.move_to_end(url)
    return text


def _cache_set(url: str, text: str):
    _cache[url] = (time.monotonic(), text)
    _cache.move_to_end(url)
    while len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)


def _to_plain_text(html: str) -> str:
    # 优先抽取正文，正文识别失败时转为无标记的纯文本，保证模型拿不到 HTML 标记。
    try:
        text = trafilatura.extract(html, include_comments=False) or ""
    except Exception as e:
        Logger.debug(f"Trafilatura extraction failed: {e}")
        text = ""
    if not text.strip():
        converter = HTML2Text(bodywidth=0)
        converter.ignore_links = True
        converter.ignore_images = True
        converter.ignore_emphasis = True
        text = converter.handle(html)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _slice(text: str, start: int, length: int) -> tuple[str, int]:
    end = start + length
    if end >= len(text):
        return text[start:], len(text)
    cut = text.rfind("\n", end - int(length * BOUNDARY_RATIO), end)
    if cut > start:
        end = cut + 1
    return text[start:end], end


async def _fetch_lightweight(url: str) -> str | None:
    try:
        html = await get_url(url, timeout=5, attempt=1)
    except Exception as e:
        Logger.debug(f"Fetch failed for {url}: {e}")
        return None
    return html or None


async def _fetch_rendered(url: str) -> str | None:
    # WebRender 由机器人自身发起请求，需补做内网校验，否则会绕过 get_url 的地址限制。
    try:
        await private_ip_check(url)
    except ValueError as e:
        Logger.debug(f"WebRender fetch rejected for {url}: {e}")
        return None
    try:
        html = await web_render.source(
            SourceOptions(url=url, raw_text=True, stealth=True, wait_until="domcontentloaded")
        )
    except Exception as e:
        Logger.debug(f"WebRender fetch failed for {url}: {e}")
        return None
    return html or None


async def _load_text(url: str) -> tuple[str, bool]:
    fetched = False
    for fetch in (_fetch_lightweight, _fetch_rendered):
        html = await fetch(url)
        if not html:
            continue
        fetched = True
        text = _to_plain_text(html)
        if text:
            return text, True
    return "", fetched


async def fetch_webpage(url: str, start_index: int = 0, max_length: int = DEFAULT_LENGTH):
    try:
        start_index = max(0, int(start_index or 0))
        max_length = min(max(1000, int(max_length or DEFAULT_LENGTH)), MAX_LENGTH)

        text = _cache_get(url)
        if text is None:
            text, fetched = await _load_text(url)
            if not text:
                return NO_CONTENT_MESSAGE if fetched else FETCH_FAILED_MESSAGE
            _cache_set(url, text)

        total = len(text)
        if start_index >= total:
            return f"`start_index` {start_index} is past the end of the page (total_length {total})."

        content, end = _slice(text, start_index, max_length)
        result = {
            "url": url,
            "content": content,
            "start_index": start_index,
            "total_length": total,
        }
        hint = REFERENCE_HINT
        if end < total:
            result["next_index"] = end
            hint = CONTINUE_HINT + hint
        return orjson.dumps(result).decode("utf-8") + hint
    except Exception:
        return FETCH_FAILED_MESSAGE


__all__ = ["fetch_webpage", "fetch_webpage_desc", "DEFAULT_LENGTH"]
