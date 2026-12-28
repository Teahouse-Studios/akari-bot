"""配置模板扫描的单元测试。"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import akaribot.core
from akaribot.core.builtins.config import CFGManager
from akaribot.core.builtins.config.scan import scan_config_templates
from akaribot.core.constants.version import config_version
from akaribot.core.paths import Paths
from akaribot.testing import func_case, Tester

MINIMAL_CONFIG = """# {I18N:config.header.line.1}
default_locale = "zh_cn"
config_version = 3

[config]
debug = false # {I18N:config.comments.config.debug}
legacy_probe = false # {I18N:config.comments.config.legacy_probe}

[secret]
db_path = "sqlite://database/save.db"
"""


@contextmanager
def _temp_config():
    original_path = CFGManager.config_path
    original_readonly = CFGManager.readonly

    tmp = Path(tempfile.mkdtemp(prefix="akari_cfg_scan_"))
    try:
        (tmp / "config.toml").write_text(MINIMAL_CONFIG, encoding="utf-8")
        CFGManager.switch_config_path(tmp)
        CFGManager.readonly = False
        yield tmp
    finally:
        CFGManager.readonly = original_readonly
        CFGManager.switch_config_path(original_path)
        shutil.rmtree(tmp, ignore_errors=True)


def _test_core_templates_are_grouped_into_domain_files():
    from akaribot.core.config.base import (
        CoreConfig as CompatibleCoreConfig,
        JobQueueConfig as CompatibleJobQueueConfig,
        S3Config as CompatibleS3Config,
        WebRenderConfig as CompatibleWebRenderConfig,
    )
    from akaribot.core.config.core import CoreConfig
    from akaribot.core.config.jobqueue import JobQueueConfig, JobQueueSecretConfig
    from akaribot.core.config.s3 import S3Config
    from akaribot.core.config.webrender import WebRenderConfig

    jobqueue_fields = JobQueueConfig.__config_fields__
    secret_fields = JobQueueSecretConfig.__config_fields__
    required_fields = {
        "jobqueue_backend",
        "jobqueue_node_id",
        "jobqueue_websocket_mode",
        "jobqueue_websocket_url",
        "jobqueue_websocket_queue_size",
    }
    return (
        CompatibleCoreConfig is CoreConfig
        and CompatibleJobQueueConfig is JobQueueConfig
        and CompatibleS3Config is S3Config
        and CompatibleWebRenderConfig is WebRenderConfig
        and "jobqueue_backend" not in CoreConfig.__config_fields__
        and required_fields <= set(jobqueue_fields)
        and all(field["table_name"] == "jobqueue" and not field["secret"] for field in jobqueue_fields.values())
        and all(field["table_name"] == "jobqueue" and field["secret"] for field in secret_fields.values())
        and bool(jobqueue_fields["jobqueue_backend"]["standalone_comment_keys"])
    )


def _run_fresh_config_scan() -> dict:
    # 2 个全新进程用例复用同一份冷启动模板扫描结果，并隔离 i18n 缓存目录以支持并发运行。
    tmp = Path(tempfile.mkdtemp(prefix="akari_cfg_fresh_"))
    try:
        current_config = MINIMAL_CONFIG.replace("config_version = 3", f"config_version = {config_version}")
        (tmp / "config.toml").write_text(current_config, encoding="utf-8")
        env = os.environ.copy()
        env["AKARI_CONFIG_PATH"] = str(tmp)
        env["AKARI_BOT_I18N_CACHE_DIR"] = str(tmp / "i18n")
        env.pop("AKARI_CONFIG_READONLY", None)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from akaribot.core.constants import lang_list; "
                    "from akaribot.core.i18n import build_locale_snapshot, collect_locale_paths, connect_locale_snapshot; "
                    "build_locale_snapshot(list(lang_list.keys()), collect_locale_paths(), 'akari-bot'); "
                    "connect_locale_snapshot('akari-bot'); "
                    "from akaribot.core.builtins.config.bootstrap import bootstrap_config; "
                    "bootstrap_config(); "
                    "from akaribot.core.builtins.config.scan import scan_config_templates; "
                    "from akaribot.core.config.jobqueue import bootstrap_jobqueue_config; "
                    "failed = scan_config_templates(); "
                    "bootstrap_jobqueue_config() if not failed else None; "
                    # 与守护进程启动的平台进程一致，模板导入完成后一律设置为只读状态。
                    "from akaribot.core.builtins.config import CFGManager; "
                    "CFGManager.readonly = True; "
                    "from akaribot.adapters.milky.config import MilkyConfig, MilkySecretConfig; "
                    "print('MILKY', failed, MilkyConfig.enable, MilkyConfig.qq_host, "
                    "repr(MilkySecretConfig.qq_access_token)); "
                    "raise SystemExit(bool(failed))"
                ),
            ],
            cwd=Paths.tests.parent,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        files = {
            name: (tmp / name).read_text(encoding="utf-8") if (tmp / name).is_file() else ""
            for name in ("config.toml", "jobqueue.toml", "s3.toml", "webrender.toml", "bot_milky.toml")
        }
        return {"returncode": result.returncode, "stdout": result.stdout, "files": files}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _test_fresh_process_generates_all_grouped_core_templates(snapshot: dict | None = None):
    from akaribot.core.config.jobqueue import JobQueueConfig

    scan = snapshot if snapshot is not None else _run_fresh_config_scan()
    files = scan["files"]
    core_values = tomllib.loads(files["config.toml"]) if files["config.toml"] else {}
    jobqueue_text = files["jobqueue.toml"]
    jobqueue_values = tomllib.loads(jobqueue_text) if jobqueue_text else {}
    s3_values = tomllib.loads(files["s3.toml"]) if files["s3.toml"] else {}
    webrender_values = tomllib.loads(files["webrender.toml"]) if files["webrender.toml"] else {}
    # core 内置的语言文件按照包位置定位。由于当前用例随包发布，按测试文件路径向上查找会在安装环境中定位错误。
    locale_path = Path(akaribot.core.__file__).resolve().parent / "locales" / "zh_cn.json"
    locale = json.loads(locale_path.read_text(encoding="utf-8"))
    comment_keys = JobQueueConfig.__config_fields__["jobqueue_backend"]["standalone_comment_keys"]
    jobqueue_lines = jobqueue_text.splitlines()
    expected_lines = [f"# {locale[key]}" for key in comment_keys]
    comment_positions = [jobqueue_lines.index(line) if line in jobqueue_lines else -1 for line in expected_lines]
    backend_line = 'jobqueue_backend = "websocket"'
    backend_positions = [i for i, line in enumerate(jobqueue_lines) if line.startswith(backend_line)]
    return (
        scan["returncode"] == 0
        and not any(key.startswith("jobqueue_") for key in core_values.get("config", {}))
        and not any(key.startswith("jobqueue_") for key in core_values.get("secret", {}))
        and jobqueue_values.get("jobqueue", {}).get("jobqueue_backend") == "websocket"
        and UUID(jobqueue_values["jobqueue"]["jobqueue_node_id"]).version == 4
        and jobqueue_values["jobqueue"]["jobqueue_websocket_mode"] == "embedded"
        and len(jobqueue_values["jobqueue_secret"]["jobqueue_websocket_token"]) >= 43
        and "s3_bucket" in s3_values.get("s3", {})
        and "remote_web_render_url" in webrender_values.get("webrender", {})
        and all(position >= 0 for position in comment_positions)
        and len(set(comment_positions)) == len(comment_positions)
        and comment_positions == sorted(comment_positions)
        and len(backend_positions) == 1
        and comment_positions[-1] < backend_positions[0]
    )


def _test_scan_covers_all_directories_with_config_templates():
    import akaribot.adapters as _adapters
    import akaribot.modules as _modules
    from akaribot.core.builtins.config.scan import iter_config_template_modules

    listed = set(iter_config_template_modules())
    expected = set()
    for package in (_adapters, _modules):
        # 命名空间包横跨多个包，必须遍历 `__path__` 的每一项，仅检查首项会遗漏成员包。
        for root in package.__path__:
            for entry in Path(root).iterdir():
                if entry.is_dir() and not entry.name.startswith((".", "_")) and (entry / "config.py").is_file():
                    expected.add(f"{package.__name__}.{entry.name}.config")
    # 按包枚举的代码依赖 `__init__.py`，缺少该文件的包会被跳过，其配置随之缺失（例如 `akaribot.adapters.milky`）。
    return bool(expected) and expected <= listed and "akaribot.adapters.milky.config" in listed


def _test_fresh_process_generates_bot_adapter_config(snapshot: dict | None = None):
    scan = snapshot if snapshot is not None else _run_fresh_config_scan()
    written = scan["files"]["bot_milky.toml"]
    values = tomllib.loads(written) if written else {}
    summary = [line for line in scan["stdout"].splitlines() if line.startswith("MILKY ")]
    return (
        scan["returncode"] == 0
        and summary == ["MILKY [] False http://127.0.0.1:8080 None"]
        and values.get("bot_milky", {}).get("enable") is False
        and values.get("bot_milky", {}).get("qq_host") == "http://127.0.0.1:8080"
        and values.get("bot_milky_secret", {}).get("qq_access_token") == "<Replace me with str value>"
        and "{I18N:" not in written
        and re.search(r"^qq_enable_listening_self_message = false #\s+\S", written, re.MULTILINE) is not None
    )


def _test_jobqueue_bootstrap_persists_missing_values_once():
    from akaribot.core.config.jobqueue import bootstrap_jobqueue_config

    generated_uuid = UUID("12345678-1234-4678-9234-567812345678")
    generated_token = "generated-jobqueue-token"
    with _temp_config() as tmp:
        CFGManager.edit_write("jobqueue_node_id", "  ", str, table_name="jobqueue")
        CFGManager.edit_write("jobqueue_websocket_token", "", str, secret=True, table_name="jobqueue")
        with (
            patch("akaribot.core.config.jobqueue.uuid4", return_value=generated_uuid) as uuid_factory,
            patch("akaribot.core.config.jobqueue.secrets.token_urlsafe", return_value=generated_token) as token_factory,
        ):
            first = bootstrap_jobqueue_config()
            second = bootstrap_jobqueue_config()

        with (tmp / "jobqueue.toml").open("rb") as jobqueue_file:
            values = tomllib.load(jobqueue_file)
        return (
            first == ("jobqueue_node_id", "jobqueue_websocket_token")
            and second == ()
            and uuid_factory.call_count == 1
            and token_factory.call_count == 1
            and values["jobqueue"]["jobqueue_node_id"] == str(generated_uuid)
            and values["jobqueue_secret"]["jobqueue_websocket_token"] == generated_token
        )


def _test_scan_writes_template_fields():
    from akaribot.core.builtins.config.decorator import on_config

    # 已由 `tester` 导入的配置模板不会再次执行 `process_config_class`，因此通过此处声明的模板验证补充行为。
    with _temp_config() as tmp:

        @on_config("config")
        class ScanProbeConfig:
            use_emote: bool = False

        del ScanProbeConfig
        written = (tmp / "config.toml").read_text(encoding="utf-8")
        return re.search(r"^use_emote = false #\s+\S", written, re.MULTILINE) is not None


def _test_standalone_comment_declaration_is_validated():
    from akaribot.core.builtins.config.decorator import on_config

    with _temp_config():
        try:

            @on_config("probe", standalone_comments={"missing": ("config.header.line.1",)})
            class UnknownFieldConfig:
                known: bool = True

            del UnknownFieldConfig
            return False
        except ValueError:
            pass

        try:

            @on_config("probe", standalone_comments={"known": ["config.header.line.1"]})
            class InvalidKeysConfig:
                known: bool = True

            del InvalidKeysConfig
            return False
        except TypeError:
            pass

        try:

            @on_config("probe", standalone_comments={"known": ()})
            class EmptyKeysConfig:
                known: bool = True

            del EmptyKeysConfig
            return False
        except TypeError:
            pass

        @on_config("probe", standalone_comments={"known": ("config.notes.not_found",)})
        class MissingLocaleConfig:
            known: bool = True

        return MissingLocaleConfig.known is True


def _test_scan_repairs_raw_i18n_comments():
    with _temp_config() as tmp:
        if scan_config_templates():
            return False
        written = (tmp / "config.toml").read_text(encoding="utf-8")
        return (
            "# https://toml.io/cn/v1.0.0" in written
            and re.search(r"^debug = false #\s+\S", written, re.MULTILINE) is not None
            and "legacy_probe = false" in written
            and "{I18N:" not in written
        )


def _test_importing_daemon_does_not_load_config():
    env = os.environ.copy()
    result = subprocess.run(
        [sys.executable, "-c", "import sys; import bot; print('akaribot.core.config' in sys.modules)"],
        cwd=Paths.tests.parent,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    return result.returncode == 0 and result.stdout.strip().endswith("False")


def _test_legacy_slower_schedule_migrates_to_multiplier():
    tmp = Path(tempfile.mkdtemp(prefix="akari_cfg_migrate_"))
    try:
        (tmp / "config.toml").write_text(
            'default_locale = "zh_cn"\nconfig_version = 4\n\n[config]\nslower_schedule = true\n',
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["AKARI_CONFIG_PATH"] = str(tmp)
        env["AKARI_BOT_I18N_CACHE_DIR"] = str(tmp / "i18n")
        env.pop("AKARI_CONFIG_READONLY", None)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    # 隔离进程中跳过迁移后的 3 秒提示停顿，仅验证配置持久化结果。
                    "from unittest.mock import patch\n"
                    "from akaribot.core.builtins.config.bootstrap import bootstrap_config\n"
                    "with patch('time.sleep'):\n"
                    "    bootstrap_config()\n"
                    "from akaribot.core.builtins.config import CFGManager\n"
                    "print(CFGManager.document('config')['config_version']); "
                    "print(CFGManager.document('config')['config']['schedule_interval_multiplier']); "
                    "print('slower_schedule' in CFGManager.document('config')['config'])"
                ),
            ],
            cwd=Paths.tests.parent,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        output = result.stdout.splitlines()
        return result.returncode == 0 and output[-3:] == ["6", "3.0", "False"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _test_legacy_allow_reload_base_is_removed():
    tmp = Path(tempfile.mkdtemp(prefix="akari_cfg_migrate_"))
    try:
        (tmp / "config.toml").write_text(
            'default_locale = "zh_cn"\nconfig_version = 5\n\n[config]\nallow_reload_base = true\n',
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["AKARI_CONFIG_PATH"] = str(tmp)
        env["AKARI_BOT_I18N_CACHE_DIR"] = str(tmp / "i18n")
        env.pop("AKARI_CONFIG_READONLY", None)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    # 隔离进程中跳过迁移后的 3 秒提示停顿，仅验证配置持久化结果。
                    "from unittest.mock import patch\n"
                    "from akaribot.core.builtins.config.bootstrap import bootstrap_config\n"
                    "with patch('time.sleep'):\n"
                    "    bootstrap_config()\n"
                    "from akaribot.core.builtins.config import CFGManager\n"
                    "print(CFGManager.document('config')['config_version']); "
                    "print('allow_reload_base' in CFGManager.document('config')['config'])"
                ),
            ],
            cwd=Paths.tests.parent,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        output = result.stdout.splitlines()
        return result.returncode == 0 and output[-2:] == ["6", "False"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _test_save_preserves_headers_and_key_order():
    sample = (
        "# https://toml.io/cn/v1.0.0\n# 注意：TOML 不是 Python。\n\n[module_demo]\n# 模块配置。\nzeta = 1\nalpha = 2\n"
    )
    with _temp_config() as tmp:
        demo = tmp / "module_demo.toml"
        demo.write_text(sample, encoding="utf-8")
        CFGManager.load()
        CFGManager.save()
        after_save = demo.read_bytes()
        CFGManager.write("debug", True, bool, False, "config")
        after_other_write = demo.read_bytes()
        return after_save == sample.encode("utf-8") and after_other_write == sample.encode("utf-8")


@func_case
async def test_config_scan(tester: Tester):
    """akaribot.core.builtins.config.scan 配置模板扫描测试"""
    fresh_scan = _run_fresh_config_scan()
    await tester.test(_test_core_templates_are_grouped_into_domain_files, "核心配置模板独立文件与兼容导入测试")
    await tester.test(
        lambda: _test_fresh_process_generates_all_grouped_core_templates(fresh_scan),
        "全新进程生成领域模板测试",
    )
    await tester.test(_test_scan_covers_all_directories_with_config_templates, "平台与模块模板枚举一致性测试")
    await tester.test(
        lambda: _test_fresh_process_generates_bot_adapter_config(fresh_scan),
        "全新进程生成平台适配器配置测试",
    )
    await tester.test(_test_jobqueue_bootstrap_persists_missing_values_once, "JobQueue 身份与密钥持久化初始化测试")
    await tester.test(_test_scan_writes_template_fields, "可写进程中模板补充字段测试")
    await tester.test(_test_standalone_comment_declaration_is_validated, "独立配置注释声明校验测试")
    await tester.test(_test_scan_repairs_raw_i18n_comments, "原始 i18n 配置注释修复测试")
    await tester.test(_test_importing_daemon_does_not_load_config, "守护进程延迟导入配置系统测试")
    await tester.test(_test_legacy_slower_schedule_migrates_to_multiplier, "旧 slower_schedule 布尔值迁移测试")

    await tester.test(_test_legacy_allow_reload_base_is_removed, "废弃的 allow_reload_base 迁移移除测试")
    await tester.test(_test_save_preserves_headers_and_key_order, "保存配置保留未修改文件的注释与键顺序")
    return tester
