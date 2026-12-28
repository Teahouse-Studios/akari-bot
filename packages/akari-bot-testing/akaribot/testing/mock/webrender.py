"""WebRender 模拟工具，用于为依赖无界面浏览器的模块提供模拟对象。"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import urlparse

from akaribot.core.logger import Logger
from akaribot.core.paths import Paths
from akaribot.testing.mock.fixtures import discover_fixture_dirs

# 默认录制数据目录，用于兼容未明确传入 fixture_dir 的调用方。
FIXTURE_DIR = Paths.tests / "fixtures" / "webrender"

# 1 × 1 透明 PNG 的 base64 文本。截图方法固定返回 base64 字符串供调用方（例如 cb64imglst）直接解码，
# 因此占位图片必须采用相同格式。
PLACEHOLDER_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


_registered_dirs: dict[Path, int] = {}


def _url_to_filename(url: str) -> str:
    url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    try:
        domain = (urlparse(url).hostname or "unknown").replace(".", "_")[:30]
    except Exception:
        domain = "unknown"
    return f"{domain}_{url_hash}.json"


def save_webrender_fixture(url: str, text: str, fixture_dir: Path | None = None) -> Path:
    """保存一份 WebRender 录制数据。

    :param url: 请求的 URL。
    :param text: 渲染生成的源码。
    :param fixture_dir: 目标 Fixture 目录，省略时写入 ``FIXTURE_DIR``。
    :return: 保存的文件路径。
    """
    target_dir = fixture_dir or FIXTURE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    filepath = target_dir / _url_to_filename(url)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump({"url": url, "text": text}, f, ensure_ascii=False, indent=2)
    return filepath


class WebRenderMock:
    """``web_render`` 数据获取方法的模拟管理器。"""

    SCREENSHOT_METHODS = (
        "element_screenshot",
        "page_screenshot",
        "section_screenshot",
        "legacy_screenshot",
    )
    PATCHED_METHODS = ("source", "get_raw", *SCREENSHOT_METHODS)

    _responses: dict[str, str] = {}
    _originals: dict[str, object] = {}
    _enabled = False

    @classmethod
    def register(cls, url: str, text: str):
        """注册一条 URL 到源码的映射。

        :param url: 精确的请求 URL。
        :param text: 该 URL 对应的源码。
        """
        cls._responses[url] = text

    @classmethod
    def clear(cls):
        """清除全部已注册的录制数据。"""
        cls._responses.clear()
        _registered_dirs.clear()

    @classmethod
    def get(cls, url: str) -> str | None:
        """按 URL 获取录制数据。

        :param url: 请求的 URL。
        :return: 对应源码，未注册时返回 None。
        """
        return cls._responses.get(url)

    @classmethod
    def is_enabled(cls) -> bool:
        return cls._enabled

    @classmethod
    def enable(cls):
        """接管 ``web_render`` 的数据获取方法。"""
        if cls._enabled:
            return
        from akaribot.core.utils.web_render import web_render

        cls._originals = {name: getattr(web_render, name) for name in cls.PATCHED_METHODS}

        async def _mocked_source(options, *args, **kwargs):
            url = getattr(options, "url", None)
            text = cls.get(url) if isinstance(url, str) else None
            if text is None:
                Logger.warning(f"WebRenderMock: no source fixture for {url}")
            return text

        async def _mocked_get_raw(options, *args, **kwargs):
            url = getattr(options, "url", None)
            text = cls.get(url) if isinstance(url, str) else None
            if text is None:
                Logger.warning(f"WebRenderMock: no raw fixture for {url}")
                return None
            return {
                "status": 200,
                "content_type": "application/octet-stream",
                "data": base64.b64encode(text.encode("utf-8")).decode(),
            }

        async def _mocked_screenshot(options, *args, **kwargs):
            return [PLACEHOLDER_PNG_B64]

        web_render.source = _mocked_source
        web_render.get_raw = _mocked_get_raw
        for name in cls.SCREENSHOT_METHODS:
            setattr(web_render, name, _mocked_screenshot)
        cls._enabled = True

    @classmethod
    def disable(cls):
        """恢复被接管的真实方法。"""
        if not cls._enabled:
            return
        from akaribot.core.utils.web_render import web_render

        for name, original in cls._originals.items():
            setattr(web_render, name, original)
        cls._originals = {}
        cls._enabled = False


def _load_webrender_fixture_dir(target_dir: Path) -> int:
    resolved_dir = target_dir.resolve()
    # 录制数据在同一进程内不变，复用已读取结果以避免重复遍历磁盘文件。
    if resolved_dir in _registered_dirs:
        return _registered_dirs[resolved_dir]

    count = 0
    for filepath in target_dir.glob("*.json"):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            url = data.get("url")
            if not url:
                continue
            WebRenderMock.register(url, data.get("text", ""))
            count += 1
        except Exception:
            continue

    _registered_dirs[resolved_dir] = count
    return count


def load_webrender_fixtures(fixture_dir: Path | None = None) -> int:
    """加载全部 WebRender 录制数据并接管 ``web_render`` 的数据获取方法。

    同一目录仅读取一次，重复调用仅重新接管模拟方法。未指定目录时自动扫描仓库内全部 WebRender Fixture 目录。

    :param fixture_dir: 录制数据目录，省略时自动发现全部成员包与默认 WebRender Fixture 目录。
    :return: 加载的录制数据数量。
    """
    if fixture_dir is not None:
        if not fixture_dir.exists():
            return 0
        target_dirs = [fixture_dir]
    else:
        target_dirs = discover_fixture_dirs("webrender")
        if not target_dirs:
            return 0

    total = sum(_load_webrender_fixture_dir(target_dir) for target_dir in target_dirs)
    if total:
        WebRenderMock.enable()
    return total


__all__ = [
    "WebRenderMock",
    "discover_fixture_dirs",
    "load_webrender_fixtures",
    "save_webrender_fixture",
    "FIXTURE_DIR",
]
