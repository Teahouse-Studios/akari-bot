"""akaribot.core.services.dirty_check 内容审核系统单元测试。"""

import json
import urllib.parse
from unittest.mock import patch

import orjson

from akaribot.testing import func_case, Tester


def _test_parse_data_clean():
    try:
        from akaribot.core.services.dirty_check import parse_data

        result = parse_data("Hello World", {})
        return result["status"] is True and result["content"] == "Hello World"
    except Exception:
        return False


def _test_parse_data_protects_at_code():
    try:
        from akaribot.core.services.dirty_check import parse_data

        dirty = {"RiskLevel": "high", "Result": [{"Confidence": 100, "RiskWords": "BADWORD", "Label": "mock"}]}
        # AT 码的合法形式是 `<AT:client|id>`（参见 `core/builtins/message/mention.py`），
        # 中间的额外字段为展示名称，与 `client`、`id` 一并跳过过滤。
        code = "<AT:TEST|123|BADWORD>"

        inside_only = parse_data(f"hello {code} world", dirty)
        outside_too = parse_data(f"hello BADWORD {code} world", dirty)

        return (
            inside_only["status"] is True
            and inside_only["content"] == f"hello {code} world"
            # 跳过过滤仅限 AT 码内部，AT 码之外的同一个词仍应被替换。
            and outside_too["status"] is False
            and code in outside_too["content"]
            and outside_too["content"].count("BADWORD") == 1
        )
    except Exception:
        return False


def _test_parse_data_protects_ke_i18n_structure():
    try:
        from akaribot.core.services.dirty_check import parse_data

        dirty = {"RiskLevel": "high", "Result": [{"Confidence": 100, "RiskWords": "BADWORD", "Label": "mock"}]}

        ke = parse_data("hello [KE:element,key=BADWORD] world", dirty)
        i18n = parse_data("hello {I18N:msg.example,param=BADWORD} world", dirty)

        return (
            ke["status"] is False
            and "BADWORD" not in ke["content"]
            and "[KE:element,key=" in ke["content"]
            and ke["content"].endswith("] world")
            and i18n["status"] is False
            and "BADWORD" not in i18n["content"]
            and "{I18N:msg.example,param=" in i18n["content"]
            and "} world" in i18n["content"]
        )
    except Exception:
        return False


async def _test_check_no_keys():
    try:
        from akaribot.core.services.dirty_check import check, dirty_check_enabled

        with (
            patch("akaribot.core.services.dirty_check.access_key_id", ""),
            patch("akaribot.core.services.dirty_check.access_key_secret", ""),
        ):
            if dirty_check_enabled() is not False:
                return False
            results = await check("Hello World")
            if len(results) != 1 or results[0]["status"] is not True or results[0]["content"] != "Hello World":
                return False
        with (
            patch("akaribot.core.services.dirty_check.access_key_id", "id"),
            patch("akaribot.core.services.dirty_check.access_key_secret", "secret"),
        ):
            return dirty_check_enabled() is True
    except Exception:
        return False


async def _test_check_bool_clean_is_false():
    try:
        with (
            patch("akaribot.core.services.dirty_check.access_key_id", ""),
            patch("akaribot.core.services.dirty_check.access_key_secret", ""),
        ):
            from akaribot.core.services.dirty_check import check_bool

            return (await check_bool("Hello World")) is False
    except Exception:
        return False


async def _test_check_bool_dirty_is_true():
    try:
        from akaribot.core.services.dirty_check import check_bool

        async def _redacted(*args, **kwargs):
            return [{"content": "<ALL REDACTED:test>", "status": False, "original": "test"}]

        with patch("akaribot.core.services.dirty_check.check", _redacted):
            return (await check_bool("test")) is True
    except Exception:
        return False


async def _test_aliyun_split_cache_preserves_result():
    try:
        import akaribot.core.services.dirty_check as dirty_check
        from akaribot.core.database.local import DirtyWordCache

        class FakeResponse:
            status_code = 200
            text = ""

            def __init__(self, data):
                self.data = data

            def json(self):
                return self.data

        class FakeClient:
            calls = 0

            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, *args, **kwargs):
                type(self).calls += 1
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                content = json.loads(query["ServiceParameters"][0])["content"]
                if content.startswith("bad"):
                    data = {
                        "RiskLevel": "high",
                        "Result": [{"Confidence": 100, "RiskWords": "bad", "Label": "mock"}],
                    }
                else:
                    data = {"RiskLevel": "none", "Result": []}
                return FakeResponse({"Code": 200, "Data": data})

        text = "bad" + "a" * 597 + "z"
        namespace = f"{dirty_check.ALIYUN_BACKEND}:moderation-plus-v2"
        hash_id = DirtyWordCache.make_hash(text, namespace)
        await DirtyWordCache.filter(hash_id=hash_id).delete()

        with (
            patch.object(dirty_check, "access_key_id", "id"),
            patch.object(dirty_check, "access_key_secret", "secret"),
            patch.object(dirty_check, "use_textscan_v1", False),
            patch.object(dirty_check.httpx, "AsyncClient", FakeClient),
        ):
            first = await dirty_check.check(text, force=True)
            second = await dirty_check.check(text, force=True)
            cache = await DirtyWordCache.check(text, namespace=namespace)

        return (
            first[0]["status"] is False
            and second[0]["status"] is False
            and FakeClient.calls == 2
            and cache is not None
            and len(cache.result[dirty_check.ALIYUN_SPLIT_CACHE_KEY]) == 2
            and cache.result[dirty_check.ALIYUN_SPLIT_LENGTHS_KEY] == [600, 1]
        )
    except Exception:
        return False


def _test_split_text_natural_break():
    try:
        from akaribot.core.services.dirty_check import split_text

        text = "a" * 590 + "。" + "b" * 20
        chunks = split_text(text, 600)

        return (
            split_text("short", 600) == ["short"]
            and "".join(chunks) == text
            and max(len(chunk) for chunk in chunks) <= 600
            and chunks[0] == "a" * 590 + "。"
        )
    except Exception:
        return False


async def _test_aliyun_v1_splits_long_text():
    try:
        import akaribot.core.services.dirty_check as dirty_check
        from akaribot.core.database.local import DirtyWordCache

        class FakeResponse:
            def __init__(self, data):
                self.status_code = 200
                self.content = orjson.dumps(data)

        class FakeClient:
            calls = 0
            task_lengths = []

            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, *args, **kwargs):
                type(self).calls += 1
                tasks = orjson.loads(kwargs["content"])["tasks"]
                type(self).task_lengths = [len(task["content"]) for task in tasks]
                data = []
                for task in tasks:
                    content = task["content"]
                    results = []
                    if "BADWORD" in content:
                        results.append(
                            {
                                "rate": 100,
                                "details": [{"label": "mock", "contexts": [{"context": "BADWORD"}]}],
                            }
                        )
                    data.append({"content": content, "results": results})
                return FakeResponse({"code": 200, "data": data})

        text = "a" * dirty_check.TEXTSCAN_V1_CHUNK_SIZE + "BADWORD" + "b" * 100
        namespace = f"{dirty_check.ALIYUN_BACKEND}:textscan-v1"
        hash_id = DirtyWordCache.make_hash(text, namespace)
        await DirtyWordCache.filter(hash_id=hash_id).delete()

        with (
            patch.object(dirty_check, "access_key_id", "id"),
            patch.object(dirty_check, "access_key_secret", "secret"),
            patch.object(dirty_check, "use_textscan_v1", True),
            patch.object(dirty_check.httpx, "AsyncClient", FakeClient),
        ):
            first = await dirty_check.check(text, force=True)
            second = await dirty_check.check(text, force=True)
            cache = await DirtyWordCache.check(text, namespace=namespace)

        return (
            first[0]["original"] == text
            and first[0]["status"] is False
            and "BADWORD" not in first[0]["content"]
            and first[0]["content"].startswith(text[: dirty_check.TEXTSCAN_V1_CHUNK_SIZE])
            and second[0]["status"] is False
            and FakeClient.calls == 1
            and max(FakeClient.task_lengths) <= dirty_check.TEXTSCAN_V1_CHUNK_SIZE
            and cache is not None
            and len(cache.result[dirty_check.ALIYUN_SPLIT_CACHE_KEY]) == 2
            and cache.result[dirty_check.ALIYUN_SPLIT_LENGTHS_KEY]
            == [dirty_check.TEXTSCAN_V1_CHUNK_SIZE, len(text) - dirty_check.TEXTSCAN_V1_CHUNK_SIZE]
        )
    except Exception:
        return False


def _test_aliyun_cache_namespace_isolated():
    try:
        import akaribot.core.services.dirty_check as dirty_check

        with patch.object(dirty_check, "use_textscan_v1", True):
            v1_namespace = dirty_check.dirty_word_cache_namespace(dirty_check.ALIYUN_BACKEND)
        with patch.object(dirty_check, "use_textscan_v1", False):
            v2_namespace = dirty_check.dirty_word_cache_namespace(dirty_check.ALIYUN_BACKEND)
        return v1_namespace != v2_namespace
    except Exception:
        return False


def _test_config_flags_read_dynamically():
    import akaribot.core.services.dirty_check as dirty_check
    from akaribot.core.config.base import CoreConfig, CoreSecretConfig
    from akaribot.testing import mock_config

    with (
        mock_config(CoreSecretConfig, check_access_key_id="dyn-key", check_access_key_secret="dyn-secret"),
        mock_config(CoreConfig, check_use_textscan_v1=True),
    ):
        first = (
            dirty_check.access_key_id == "dyn-key"
            and dirty_check.access_key_secret == "dyn-secret"
            and dirty_check.use_textscan_v1 is True
            and dirty_check.dirty_word_cache_namespace(dirty_check.ALIYUN_BACKEND).endswith(":textscan-v1")
        )
    with mock_config(CoreConfig, check_use_textscan_v1=False):
        second = dirty_check.dirty_word_cache_namespace(dirty_check.ALIYUN_BACKEND).endswith(":moderation-plus-v2")
    return first and second


@func_case
async def test_dirty_check(tester: Tester):
    """akaribot.core.services.dirty_check 内容审核系统测试"""
    await tester.test(_test_parse_data_clean, "parse_data 正常文本测试")
    await tester.test(_test_parse_data_protects_at_code, "parse_data 跳过 AT 码过滤测试")
    await tester.test(_test_parse_data_protects_ke_i18n_structure, "parse_data KE/I18N 结构与 value 过滤测试")
    await tester.test(_test_check_no_keys, "check 无密钥跳过测试")
    await tester.test(_test_check_bool_clean_is_false, "check_bool 合规返回 False 测试")
    await tester.test(_test_check_bool_dirty_is_true, "check_bool 不合规返回 True 测试")
    await tester.test(_test_aliyun_split_cache_preserves_result, "阿里云长文本分片缓存测试")
    await tester.test(_test_split_text_natural_break, "split_text 自然断点分片测试")
    await tester.test(_test_aliyun_v1_splits_long_text, "阿里云 v1 超长文本分片测试")
    await tester.test(_test_aliyun_cache_namespace_isolated, "阿里云缓存版本隔离测试")
    await tester.test(_test_config_flags_read_dynamically, "审核配置动态读取不冻结测试")
    return tester
