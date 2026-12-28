"""配置入口的占位符统计单元测试（`entrypoints/config.py` 的 `placeholders` 子命令）。

概览页面与 `akaribot config placeholders` 共用同一份判定逻辑，按 core 的 `PLACEHOLDER_PATTERN`
逐表统计。注释与字符串中的同形文本不计入，损坏或无法读取的配置表归入 `failed`。用例在隔离子进程中运行
真实入口，检查计数边界与失败归类。

同时覆盖 `schema` 对适配器 `enable` 的配置注释查找。`schema` 与 `set` 的其余行为由配置文件
与 CLI 用例覆盖。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from akaribot.testing import HasI18N, Tester, func_case

ENTRYPOINT = "akaribot.core.entrypoints.config"

INSTANCE_CONFIG = """config_version = 6
default_locale = "zh_cn"

[config]
debug = false
ffmpeg_path = "<Replace me with str value>"
suffixed = "<Replace me with (str, int) value>"
note = "文档里的 <Replace me> 字样"
# 注释里的示例：<Replace me>
"""

SUFFIX_CONFIG = """[config]
plain = "<Replace me>"
typed = "<Replace me with (str, int) value>"
described = "<Replace me 的取值说明>"
"""

PARTNER_CONFIG = """[bot_telegram]
telegram_token = "<Replace me with str value>"
telegram_api_url = "https://api.telegram.org"
"""


@contextmanager
def _instance():
    root = Path(tempfile.mkdtemp(prefix="akari-config-entry-"))
    (root / "config").mkdir()
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


async def _has_error_i18n(text: str, key: str) -> bool:
    _, sep, detail = text.partition("：")
    if not sep or ": " not in detail:
        return False
    error_type, error = detail.split(": ", 1)
    return await HasI18N(key, error_type=error_type, error=error).match({"output": text})


def _run(root: Path, *args: str) -> tuple[int, dict]:
    env = dict(os.environ, AKARI_INSTANCE_DIR=str(root))
    # 引导代码可能为整个测试进程设置过配置目录，子进程必须仅使用当前的实例根目录。
    env.pop("AKARI_CONFIG_PATH", None)
    result = subprocess.run(
        [sys.executable, "-m", ENTRYPOINT, "placeholders", *args, "--json"],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    payload = json.loads(result.stdout) if result.stdout.strip() else {}
    return result.returncode, payload


async def _test_comment_and_string_are_not_counted():
    # 仅当配置项完整值等于占位标记时才计入统计，跳过注释与字符串内嵌文本。
    with _instance() as root:
        (root / "config" / "config.toml").write_text(INSTANCE_CONFIG, encoding="utf-8")
        code, payload = _run(root)
    return (
        code == 0
        and payload["tables"] == {"config": {"placeholder": 2, "total": 4}}
        and payload["count"] == 2
        and payload["scanned"] == ["config"]
        and payload["failed"] == {}
    )


async def _test_suffixed_marker_variants_are_counted():
    # 占位标记按 core 正则判定，无后缀、带后缀及带类型说明的写法均计入统计，并在同一表内逐项累计。
    with _instance() as root:
        (root / "config" / "config.toml").write_text(SUFFIX_CONFIG, encoding="utf-8")
        code, payload = _run(root)
    return code == 0 and payload["tables"]["config"] == {"placeholder": 3, "total": 3} and payload["count"] == 3


async def _test_broken_table_is_reported_not_skipped():
    # 单张配置表解析失败或编码非 UTF-8 时，仅将该表记录至 `failed`，其余配置表正常统计，命令退出码仍为 0。
    with _instance() as root:
        (root / "config" / "config.toml").write_text(SUFFIX_CONFIG, encoding="utf-8")
        (root / "config" / "broken.toml").write_text("not = = toml\n", encoding="utf-8")
        (root / "config" / "binary.toml").write_bytes(b"\xff\xfe\x00<Replace me>")
        code, payload = _run(root)
    return (
        code == 0
        and payload["count"] == 3
        and payload["scanned"] == ["config"]
        and set(payload["tables"]) == {"config"}
        and await _has_error_i18n(payload["failed"]["broken"], "entrypoint.config.error.parse_failed")
        and await _has_error_i18n(payload["failed"]["binary"], "entrypoint.config.error.read_failed")
    )


async def _test_missing_table_and_separator_are_rejected():
    # 表名仅用于拼接配置目录下的文件名，缺少文件与包含路径分隔符的表名各自保留 1 条原因说明。
    with _instance() as root:
        (root / "config" / "config.toml").write_text(SUFFIX_CONFIG, encoding="utf-8")
        code, payload = _run(root, "--tables", "config,absent,../outside")
    return (
        code == 0
        and payload["scanned"] == ["config"]
        and await _has_error_i18n(payload["failed"]["absent"], "entrypoint.config.error.read_failed")
        and await HasI18N("entrypoint.config.error.table_separator").match({"output": payload["failed"]["../outside"]})
        and "outside" not in payload["tables"]
    )


async def _test_default_scan_covers_every_table():
    # 未传入 `--tables` 参数时遍历配置目录下的全部配置表，逐表输出占位项与总项数，并汇总总数量。
    with _instance() as root:
        (root / "config" / "config.toml").write_text(SUFFIX_CONFIG, encoding="utf-8")
        (root / "config" / "bot_telegram.toml").write_text(PARTNER_CONFIG, encoding="utf-8")
        (root / "config" / "empty.toml").write_text('[empty]\nkey = "value"\n', encoding="utf-8")
        code, payload = _run(root)
    return (
        code == 0
        and payload["scanned"] == ["bot_telegram", "config", "empty"]
        and payload["tables"]["config"] == {"placeholder": 3, "total": 3}
        and payload["tables"]["bot_telegram"] == {"placeholder": 1, "total": 2}
        and payload["tables"]["empty"] == {"placeholder": 0, "total": 1}
        and payload["count"] == 4
        and payload["failed"] == {}
    )


async def _test_adapter_enable_comment_is_localized():
    # 实例配置文件的注释提取自 schema，缺少专属注释时采用各适配器共用的 `enable` 注释，避免输出 `{I18N:...}` 标记。
    with _instance() as root:
        (root / "config" / "config.toml").write_text('config_version = 6\ndefault_locale = "zh_cn"\n', encoding="utf-8")
        (root / "config" / "bot_demo-alt.toml").write_text("[bot_demo-alt]\nenable = false\n", encoding="utf-8")
        env = dict(os.environ, AKARI_INSTANCE_DIR=str(root))
        env.pop("AKARI_CONFIG_PATH", None)
        result = subprocess.run(
            [sys.executable, "-m", ENTRYPOINT, "schema", "--table", "bot_demo-alt", "--json"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
    rows = json.loads(result.stdout) if result.stdout.strip() else []
    comment = next((row["comment"] for row in rows if row["key"] == "enable"), None)
    return result.returncode == 0 and comment and "I18N" not in comment and "config.comments" not in comment


async def _test_sync_reloads_new_adapter_table():
    # 适配器配置模板在导入阶段写入磁盘。入口必须在读取 schema 前重新加载配置，
    # 避免首次安装阶段配置表尚不存在而导致配置补全流程失败。
    with _instance() as root:
        (root / "config" / "config.toml").write_text('config_version = 6\ndefault_locale = "zh_cn"\n', encoding="utf-8")
        fake = root / "fake-site"
        adapter = fake / "fakeadapter"
        adapter.mkdir(parents=True)
        (adapter / "__init__.py").write_text("", encoding="utf-8")
        (adapter / "manifest.toml").write_text(
            'schema = 1\nrequires_core_api = ">=1"\nconfig_table = "bot_demo"\n', encoding="utf-8"
        )
        (adapter / "config.py").write_text(
            "from pathlib import Path\n"
            "from akaribot.core.paths import Paths\n"
            "(Path(Paths.config) / 'bot_demo.toml').write_text("
            "'[bot_demo]\\nenable = false\\n[bot_demo_secret]\\ntoken = \"<Replace me with str value>\"\\n',"
            " encoding='utf-8')\n",
            encoding="utf-8",
        )
        dist = fake / "fake_adapter-0.1.0.dist-info"
        dist.mkdir()
        (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: fake-adapter\nVersion: 0.1.0\n", encoding="utf-8")
        (dist / "entry_points.txt").write_text("[akaribot.adapters]\ndemo = fakeadapter\n", encoding="utf-8")
        env = dict(os.environ, AKARI_INSTANCE_DIR=str(root), PYTHONPATH=str(fake))
        env.pop("AKARI_CONFIG_PATH", None)
        result = subprocess.run(
            [sys.executable, "-m", ENTRYPOINT, "sync", "--package", "fake-adapter"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
    return result.returncode == 0 and await HasI18N(
        "entrypoint.config.sync.row",
        package="fake-adapter",
        table="bot_demo",
        keys=2,
        placeholders=1,
    ).match({"output": result.stdout})


async def _test_sync_core_generates_localized_comments():
    # `config sync` 同步核心包时必须连接多语言快照，补全配置注释并翻译初始化阶段残留的 `{I18N:...}` 标记。
    skeleton = (
        "# {I18N:config.header.line.1}\n"
        'default_locale = "zh_cn" # {I18N:config.comments.default_locale}\n'
        "config_version = 6 # {I18N:config.comments.config_version}\n"
    )
    with _instance() as root:
        (root / "config" / "config.toml").write_text(skeleton, encoding="utf-8")
        env = dict(os.environ, AKARI_INSTANCE_DIR=str(root))
        env.pop("AKARI_CONFIG_PATH", None)
        result = subprocess.run(
            [sys.executable, "-m", ENTRYPOINT, "sync", "--package", "akari-bot-core", "--json"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        config_text = (root / "config" / "config.toml").read_text(encoding="utf-8")
        jobqueue_path = root / "config" / "jobqueue.toml"
        jobqueue_exists = jobqueue_path.exists()
        jobqueue_text = jobqueue_path.read_text(encoding="utf-8") if jobqueue_exists else ""
    payload = json.loads(result.stdout) if result.stdout.strip() else {}
    return (
        result.returncode == 0
        and payload.get("table") == "config"
        and payload.get("keys", 0) > 0
        and "{I18N:" not in config_text
        and "#" in config_text
        and jobqueue_exists
        and "{I18N:" not in jobqueue_text
        and "#" in jobqueue_text
        and "<Replace me" not in jobqueue_text
    )


async def _test_sync_batch_packages_in_single_process():
    # 单次子进程批量同步多个成员包时，按传入顺序返回结果列表，兼容无模板包与缺失包拒绝。
    with _instance() as root:
        (root / "config" / "config.toml").write_text('config_version = 6\ndefault_locale = "zh_cn"\n', encoding="utf-8")
        fake = root / "fake-site"
        adapter = fake / "fakeadapter"
        adapter.mkdir(parents=True)
        (adapter / "__init__.py").write_text("", encoding="utf-8")
        (adapter / "manifest.toml").write_text(
            'schema = 1\nrequires_core_api = ">=1"\nconfig_table = "bot_batch"\n', encoding="utf-8"
        )
        (adapter / "config.py").write_text(
            "from pathlib import Path\n"
            "from akaribot.core.paths import Paths\n"
            "(Path(Paths.config) / 'bot_batch.toml').write_text("
            "'[bot_batch]\\nenable = false\\n[bot_batch_secret]\\ntoken = \"<Replace me with str value>\"\\n',"
            " encoding='utf-8')\n",
            encoding="utf-8",
        )
        dist_a = fake / "fake_adapter-0.1.0.dist-info"
        dist_a.mkdir()
        (dist_a / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: fake-adapter\nVersion: 0.1.0\n", encoding="utf-8"
        )
        (dist_a / "entry_points.txt").write_text("[akaribot.adapters]\nbatch = fakeadapter\n", encoding="utf-8")

        plain_mod = fake / "fakeplain"
        plain_mod.mkdir(parents=True)
        (plain_mod / "__init__.py").write_text("", encoding="utf-8")
        (plain_mod / "manifest.toml").write_text('schema = 1\nrequires_core_api = ">=1"\n', encoding="utf-8")
        dist_b = fake / "fake_plain-0.1.0.dist-info"
        dist_b.mkdir()
        (dist_b / "METADATA").write_text("Metadata-Version: 2.1\nName: fake-plain\nVersion: 0.1.0\n", encoding="utf-8")
        (dist_b / "entry_points.txt").write_text("[akaribot.modules]\nplain = fakeplain\n", encoding="utf-8")

        env = dict(os.environ, AKARI_INSTANCE_DIR=str(root), PYTHONPATH=str(fake))
        env.pop("AKARI_CONFIG_PATH", None)
        ok = subprocess.run(
            [
                sys.executable,
                "-m",
                ENTRYPOINT,
                "sync",
                "--packages",
                "fake-adapter",
                "fake-plain",
                "fake-adapter",
                "--json",
            ],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        missing = subprocess.run(
            [sys.executable, "-m", ENTRYPOINT, "sync", "--packages", "fake-adapter", "no-such-dist", "--json"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
    payload = json.loads(ok.stdout) if ok.stdout.strip() else {}
    results = payload.get("results", [])
    return (
        ok.returncode == 0
        and len(results) == 2
        and results[0] == {"package": "fake-adapter", "table": "bot_batch", "keys": 2, "placeholders": ["token"]}
        and results[1] == {"package": "fake-plain", "table": None, "keys": 0, "placeholders": []}
        and missing.returncode == 2
        and "no-such-dist" in missing.stderr
    )


async def _test_global_only_table_placeholders_schema_and_set():
    global_content = '[registry]\nsources = ["https://global.example/registry.json"]\ncache_ttl = 3600.0\n'
    with _instance() as root:
        (root / "config" / "config.toml").write_text('config_version = 6\ndefault_locale = "zh_cn"\n', encoding="utf-8")
        global_file = root / "config" / "global" / "registry.global.toml"
        global_file.parent.mkdir(parents=True, exist_ok=True)
        global_file.write_text(global_content, encoding="utf-8")

        scan_code, scan_payload = _run(root)
        explicit_code, explicit_payload = _run(root, "--tables", "registry")
        env = dict(os.environ, AKARI_INSTANCE_DIR=str(root))
        env.pop("AKARI_CONFIG_PATH", None)
        schema_proc = subprocess.run(
            [sys.executable, "-m", ENTRYPOINT, "schema", "--table", "registry", "--json"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        set_proc = subprocess.run(
            [sys.executable, "-m", ENTRYPOINT, "set", "cache_ttl", "60", "--table", "registry", "--json"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        user_file = root / "config" / "registry.toml"
        user_text = user_file.read_text(encoding="utf-8") if user_file.is_file() else ""
        global_after = global_file.read_text(encoding="utf-8")

    schema_rows = json.loads(schema_proc.stdout) if schema_proc.stdout.strip() else []
    comments = {row["key"]: row["comment"] for row in schema_rows}
    return (
        scan_code == 0
        and scan_payload["scanned"] == ["config", "registry"]
        and scan_payload["tables"]["registry"] == {"placeholder": 0, "total": 2}
        and explicit_code == 0
        and explicit_payload["tables"]["registry"] == {"placeholder": 0, "total": 2}
        and schema_proc.returncode == 0
        and bool(comments.get("sources"))
        and bool(comments.get("cache_ttl"))
        and "I18N" not in comments["sources"]
        and "I18N" not in comments["cache_ttl"]
        and set_proc.returncode == 0
        and "cache_ttl = 60.0" in user_text
        and global_after == global_content
    )


@func_case
async def test_entrypoint_config(tester: Tester):
    """core.entrypoints.config 占位符统计入口测试"""
    await tester.test(_test_comment_and_string_are_not_counted, "注释与字符串中的同形文本不计入")
    await tester.test(_test_suffixed_marker_variants_are_counted, "带后缀的标记按项计入")
    await tester.test(_test_broken_table_is_reported_not_skipped, "解析失败与乱码配置表归入 failed")
    await tester.test(_test_missing_table_and_separator_are_rejected, "缺少配置表与包含分隔符的表名归入 failed")
    await tester.test(_test_default_scan_covers_every_table, "默认遍历配置目录下的全部表")
    await tester.test(_test_adapter_enable_comment_is_localized, "schema 给适配器 enable 输出已翻译的注释")
    await tester.test(_test_sync_reloads_new_adapter_table, "config sync 在导入新适配器后重新加载配置")
    await tester.test(_test_sync_core_generates_localized_comments, "config sync 补全核心配置并翻译注释")
    await tester.test(_test_sync_batch_packages_in_single_process, "config sync --packages 单进程批量同步多包")
    await tester.test(
        _test_global_only_table_placeholders_schema_and_set, "仅存在于 global 层的表支持统计、schema 与覆盖写入"
    )
    return tester
