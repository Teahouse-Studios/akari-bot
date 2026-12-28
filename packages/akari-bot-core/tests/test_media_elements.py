"""媒体元素读写与 media 工具错误处理单元测试。"""

import base64
import os
import tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image as PILImage
from tenacity import RetryError

from akaribot.core.builtins.converter import converter
from akaribot.core.builtins.message.chain import MessageChain
from akaribot.core.builtins.message.elements import AudioElement, ImageElement, VideoElement
from akaribot.core.builtins.types import MessageElement
from akaribot.core.services.media import resolve_media_base64, resolve_media_path
from akaribot.testing import Tester, func_case


def _inner_exception(error: BaseException) -> BaseException:
    while isinstance(error, RetryError):
        inner = error.last_attempt.exception()
        if inner is None:
            break
        error = inner
    return error


def _png_bytes() -> bytes:
    buffer = BytesIO()
    PILImage.new("RGB", (2, 2), "red").save(buffer, format="PNG")
    return buffer.getvalue()


class _FakeResponse:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self):
        return None


class _FakeClient:
    def __init__(self, content: bytes):
        self.content = content

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def get(self, *_args, **_kwargs):
        return _FakeResponse(self.content)


async def _test_image_element_missing_file_raises() -> bool:
    try:
        await ImageElement.assign("missing-image-fixture.png").get()
    except FileNotFoundError:
        return True
    return False


async def _test_image_element_get_image_accepts_png() -> bool:
    content = _png_bytes()
    with patch("akaribot.core.builtins.message.elements.httpx.AsyncClient", return_value=_FakeClient(content)):
        path = await ImageElement.assign("https://example.com/image.png").get()
    try:
        return Path(path).is_file() and Path(path).read_bytes() == content
    finally:
        Path(path).unlink(missing_ok=True)


async def _test_image_element_get_image_rejects_non_image() -> bool:
    client = _FakeClient(b"<html>hotlink protection</html>")
    with patch("akaribot.core.builtins.message.elements.httpx.AsyncClient", return_value=client):
        try:
            await ImageElement.assign("https://example.com/blocked.png").get()
        except Exception as error:
            # get_image 包含重试装饰器，最内层异常为格式校验失败。
            return isinstance(_inner_exception(error), ValueError)
    return False


async def _test_resolve_media_path_skips_failed_download() -> bool:
    element = ImageElement.assign("https://example.com/blocked.png")
    with patch(
        "akaribot.core.builtins.message.elements.ImageElement.get",
        new=AsyncMock(side_effect=ValueError("not a recognized image file")),
    ):
        return await resolve_media_path(element) is None


async def _test_resolve_media_path_for_local_media_files() -> bool:
    created = []
    try:
        for element_type, suffix in ((AudioElement, ".mp3"), (VideoElement, ".mp4")):
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as media_file:
                media_file.write(b"media fixture")
                media_path = media_file.name
            created.append(media_path)
            if await resolve_media_path(element_type.assign(media_path)) != media_path:
                return False
        return True
    finally:
        for media_path in created:
            os.unlink(media_path)


async def _test_resolve_media_path_skips_missing_or_empty_media_files() -> bool:
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as empty_file:
        empty_path = empty_file.name
    try:
        return (
            await resolve_media_path(AudioElement.assign("missing-audio-fixture.mp3")) is None
            and await resolve_media_path(VideoElement.assign(empty_path)) is None
        )
    finally:
        os.unlink(empty_path)


async def _test_resolve_media_base64_encodes_file_content() -> bool:
    content = _png_bytes()
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as image_file:
        image_file.write(content)
        image_path = image_file.name
    try:
        encoded = await resolve_media_base64(ImageElement.assign(image_path))
        return encoded == base64.b64encode(content).decode("UTF-8")
    finally:
        os.unlink(image_path)


async def _test_resolve_media_base64_returns_none_for_unavailable_media() -> bool:
    return (
        await resolve_media_base64(ImageElement.assign("missing-image-fixture.png")) is None
        and await resolve_media_base64(AudioElement.assign("missing-audio-fixture.mp3")) is None
    )


async def _test_converter_strips_image_cached_b64_when_backed() -> bool:
    content = _png_bytes()
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as image_file:
        image_file.write(content)
        image_path = image_file.name
    try:
        local_image = ImageElement.assign(image_path)
        encoded = await local_image.get_base64()
        assert local_image.cached_b64 == encoded

        direct = converter.unstructure(local_image)
        polymorphic = converter.unstructure(local_image, MessageElement)
        chain_data = converter.unstructure(MessageChain.assign(local_image), MessageChain)
        remote_image = ImageElement(path="https://example.com/demo.png", need_get=True, cached_b64=encoded)
        remote_data = converter.unstructure(remote_image)

        return (
            direct["cached_b64"] is None
            and polymorphic["cached_b64"] is None
            and chain_data["values"][0]["cached_b64"] is None
            and remote_data["cached_b64"] is None
            # 序列化剥离仅作用于导出副本，发送进程原对象的缓存保持不变。
            and local_image.cached_b64 == encoded
        )
    finally:
        os.unlink(image_path)


def _test_converter_preserves_image_cached_b64_for_memory_only() -> bool:
    memory_image = ImageElement(path="", cached_b64="PURE_MEMORY_BASE64")
    direct = converter.unstructure(memory_image)
    polymorphic = converter.unstructure(memory_image, MessageElement)
    restored = converter.structure(polymorphic, MessageElement)
    return (
        direct["cached_b64"] == "PURE_MEMORY_BASE64"
        and polymorphic["cached_b64"] == "PURE_MEMORY_BASE64"
        and isinstance(restored, ImageElement)
        and restored.cached_b64 == "PURE_MEMORY_BASE64"
    )


async def _test_download_image_blocks_private_ip_without_retry() -> bool:
    from types import SimpleNamespace

    import httpx

    import akaribot.core.utils.http as http_module
    from akaribot.core.builtins.message.media_io import download_image

    original_client = httpx.AsyncClient
    created = 0

    def tracked_client(*args, **kwargs):
        nonlocal created
        created += 1
        kwargs["transport"] = httpx.MockTransport(lambda _req: httpx.Response(200, content=_png_bytes()))
        return original_client(*args, **kwargs)

    with (
        patch.object(
            http_module, "CoreConfig", SimpleNamespace(allow_request_private_ip=False, private_ip_allowlist=[])
        ),
        patch("httpx.AsyncClient", tracked_client),
    ):
        try:
            await download_image("http://127.0.0.1/secret.png")
            return False
        except http_module.PrivateIPBlockedError:
            return created == 1


@func_case
async def test_media_elements(tester: Tester):
    """媒体元素与 media 工具的错误处理测试。"""
    await tester.test(_test_image_element_missing_file_raises, "本地图片缺失时 ImageElement.get 抛出 FileNotFoundError")
    await tester.test(_test_image_element_get_image_accepts_png, "响应体为图片时下载并写入磁盘")
    await tester.test(_test_image_element_get_image_rejects_non_image, "响应体非图片时下载失败且不写入磁盘")
    await tester.test(_test_download_image_blocks_private_ip_without_retry, "download_image 立即拦截内网地址且不重试")
    await tester.test(_test_resolve_media_path_skips_failed_download, "resolve_media_path 跳过下载失败图片")
    await tester.test(_test_resolve_media_path_for_local_media_files, "resolve_media_path 解析本地音视频")
    await tester.test(
        _test_resolve_media_path_skips_missing_or_empty_media_files, "resolve_media_path 跳过缺失或空音视频"
    )
    await tester.test(_test_resolve_media_base64_encodes_file_content, "resolve_media_base64 编码文件内容")
    await tester.test(
        _test_resolve_media_base64_returns_none_for_unavailable_media, "resolve_media_base64 对不可用元素返回 None"
    )
    await tester.test(
        _test_converter_strips_image_cached_b64_when_backed, "带路径或地址的 ImageElement 序列化时剥离 cached_b64"
    )
    await tester.test(
        _test_converter_preserves_image_cached_b64_for_memory_only, "纯内存 ImageElement 序列化时保留 cached_b64"
    )
    return tester
