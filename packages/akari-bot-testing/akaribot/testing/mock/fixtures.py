"""HTTP Fixture 工具，用于从本机文件加载模拟响应数据。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from akaribot.core.paths import Paths
from akaribot.testing.mock.http import HTTPMock, MockHTTPResponse, digest_request_body

# 默认录制数据目录，用于兼容未明确传入 fixture_dir 的调用方。
FIXTURE_DIR = Paths.tests / "fixtures" / "http"


def _resolve_repo_root() -> Path | None:
    explicit = os.environ.get("AKARI_REPO_ROOT")
    if explicit:
        return Path(explicit).expanduser().resolve()
    candidate = Paths.tests.parent
    if (candidate / "packages").is_dir():
        return candidate
    for parent in Path(__file__).resolve().parents:
        if (parent / "packages").is_dir() and (parent / "pyproject.toml").is_file():
            return parent
    return None


def discover_fixture_dirs(kind: str) -> list[Path]:
    """发现全部存在的指定类型 Fixture 目录。

    :param kind: Fixture 子目录名称，例如 ``"http"`` 或 ``"webrender"``。
    :return: 按路径排序且去重后的目录列表。
    """
    candidates: list[Path] = []
    default_dir = Paths.tests / "fixtures" / kind
    if default_dir.is_dir():
        candidates.append(default_dir)
    repo_root = _resolve_repo_root()
    if repo_root is not None:
        for pattern in (f"packages/*/tests/fixtures/{kind}", f"packages/*/*/tests/fixtures/{kind}"):
            candidates.extend(path for path in repo_root.glob(pattern) if path.is_dir())
    unique = {path.resolve() for path in candidates}
    return sorted(unique)


def _url_to_filename(url: str, method: str | None = None, body_digest: str | None = None) -> str:
    key = url
    if method:
        key = f"{method.upper()} {key}"
    if body_digest:
        key = f"{key}#{body_digest}"
    url_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    try:
        from urllib.parse import urlparse

        parsed = urlparse(url)
        domain = parsed.hostname or "unknown"
        domain = domain.replace(".", "_")[:30]
    except Exception:
        domain = "unknown"
    return f"{domain}_{url_hash}.json"


def save_fixture(
    url: str,
    status_code: int,
    text: str,
    headers: dict | None = None,
    content: bytes = b"",
    json_data: Any = None,
    method: str | None = None,
    request_body: Any = None,
    fixture_dir: Path | None = None,
) -> Path:
    """保存一个 HTTP 响应至 Fixture 文件。

    :param url: 请求的 URL。
    :param status_code: HTTP 状态码。
    :param text: 响应文本。
    :param headers: 响应标头。
    :param content: 原始二进制内容（可选）。
    :param json_data: 解析后的 JSON 数据（用于 ``fmt="json"`` 的请求）。
    :param method: 请求方法，回放时用于区分同一 URL 上的不同方法。
    :param request_body: 请求体，回放时用于区分同一 URL 上请求体不同的调用。
    :param fixture_dir: 目标 Fixture 目录，省略时写入 ``FIXTURE_DIR``。
    :return: 保存的文件路径。
    """
    target_dir = fixture_dir or FIXTURE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    body_digest = digest_request_body(request_body)
    filepath = target_dir / _url_to_filename(url, method, body_digest)

    data = {
        "url": url,
        "status_code": status_code,
        "headers": headers or {},
    }
    if method:
        data["method"] = method.upper()
    if body_digest:
        data["request_body_digest"] = body_digest
    if content:
        data["content_base64"] = base64.b64encode(content).decode("ascii")
    if json_data is not None:
        data["json_data"] = json_data

    # text 与 json_data 对 JSON 接口而言是同一内容的 2 种表示形式，同时写入磁盘会导致
    # 大响应的录制文件体积翻倍。此时仅保留 json_data，读取时再还原生成 text。
    if json_data is None or text != json.dumps(json_data, ensure_ascii=False):
        data["text"] = text

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    return filepath


_registered_dirs: dict[Path, int] = {}


def _load_http_fixture_dir(target_dir: Path) -> int:
    resolved_dir = target_dir.resolve()
    # 录制数据在同一进程内不变，重复注册会导致匹配列表随入口数量持续膨胀。
    if resolved_dir in _registered_dirs:
        return _registered_dirs[resolved_dir]

    count = 0
    for filepath in target_dir.glob("*.json"):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)

            url = data.get("url", "")
            if not url:
                continue

            content_bytes = b""
            if "content_base64" in data:
                content_bytes = base64.b64decode(data["content_base64"])

            text = data.get("text")
            if text is None and "json_data" in data:
                # 保存时省略了与 json_data 重复的 text，此处还原，
                # 以便直接读取响应正文的调用方仍能获取内容。
                text = json.dumps(data["json_data"], ensure_ascii=False)

            response = MockHTTPResponse(
                status_code=data.get("status_code", 200),
                text=text or "",
                headers=data.get("headers", {}),
                content=content_bytes,
            )

            # 填充 json_data 以确保 fmt="json" 的请求能够正确返回。
            if "json_data" in data:
                response._json = data["json_data"]
            elif data.get("text"):
                try:
                    response._json = json.loads(data["text"])
                except (json.JSONDecodeError, TypeError):
                    # text 不是有效的 JSON 或类型不匹配时，保持 _json 未设置，调用方仍可通过 text 或 content 读取内容。
                    pass

            HTTPMock.register_exact(
                url,
                response,
                method=data.get("method"),
                body_digest=data.get("request_body_digest"),
            )
            count += 1
        except Exception:
            continue

    _registered_dirs[resolved_dir] = count
    return count


def load_http_fixtures(fixture_dir: Path | None = None) -> int:
    """从 Fixture 目录加载全部模拟响应并注册至 HTTPMock。

    同一目录仅注册一次，重复调用仅重置回放策略。未指定目录时自动扫描仓库内全部 HTTP Fixture 目录。

    :param fixture_dir: Fixture 目录路径，省略时自动发现全部成员包与默认 HTTP Fixture 目录。
    :return: 加载的 Fixture 数量。
    """
    if fixture_dir is not None:
        if not fixture_dir.exists():
            return 0
        target_dirs = [fixture_dir]
    else:
        target_dirs = discover_fixture_dirs("http")
        if not target_dirs:
            return 0

    # 未录制的 URL 访问真实网络会触发重试与超时（默认 3 次 × 20 秒），既拖慢执行又受外部状态影响，
    # 因此默认禁止联网，录制新数据时通过环境变量放行。
    # 每次调用均重置策略，防止中途停用 HTTP 模拟的用例波及后续入口。
    HTTPMock.enable(strict=os.environ.get("AKARI_TEST_ALLOW_LIVE_HTTP") != "1")

    return sum(_load_http_fixture_dir(target_dir) for target_dir in target_dirs)


def list_fixtures(fixture_dir: Path | None = None) -> list[dict]:
    """列出全部已保存的 Fixture。

    :param fixture_dir: Fixture 目录路径，省略时扫描自动发现的全部 HTTP Fixture 目录。
    :return: Fixture 信息列表。
    """
    if fixture_dir is not None:
        target_dirs = [fixture_dir] if fixture_dir.exists() else []
    else:
        target_dirs = discover_fixture_dirs("http")

    fixtures = []
    for target_dir in target_dirs:
        for filepath in sorted(target_dir.glob("*.json")):
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                fixtures.append(
                    {
                        "file": filepath.name,
                        "url": data.get("url", ""),
                        "status_code": data.get("status_code", 200),
                        "text_length": len(data.get("text", "")),
                    }
                )
            except Exception:
                continue

    return fixtures


__all__ = ["save_fixture", "load_http_fixtures", "list_fixtures", "discover_fixture_dirs", "FIXTURE_DIR"]
