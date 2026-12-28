"""配置只读约束与授权写入的单元测试。"""

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from akaribot.core.builtins.config import CFGManager
from akaribot.core.constants.exceptions import ConfigOperationError
from akaribot.testing import func_case, Tester

# 最小可用的配置文件内容，包含配置表之外的顶层键，以及常规配置表与密钥表各 1 项。
MINIMAL_CONFIG = """default_locale = "zh_cn"
config_version = 3

[config]
debug = false

[secret]
db_path = "sqlite://database/save.db"
"""


@contextmanager
def _temp_config(readonly: bool):
    original_path = CFGManager.config_path
    original_readonly = CFGManager.readonly

    tmp = Path(tempfile.mkdtemp(prefix="akari_cfg_readonly_"))
    try:
        (tmp / "config.toml").write_text(MINIMAL_CONFIG, encoding="utf-8")
        CFGManager.switch_config_path(tmp)
        CFGManager.readonly = readonly
        yield tmp
    finally:
        CFGManager.readonly = original_readonly
        CFGManager.switch_config_path(original_path)
        shutil.rmtree(tmp, ignore_errors=True)


def _test_readonly_write_raises():
    with _temp_config(readonly=True):
        before = CFGManager.document("config")["config"].get("debug")
        try:
            CFGManager.write("debug", True, bool, False, "config")
        except ConfigOperationError:
            return CFGManager.document("config")["config"].get("debug") == before
        return False


def _test_readonly_delete_raises():
    with _temp_config(readonly=True):
        try:
            CFGManager.delete("debug", "config")
        except ConfigOperationError:
            return "debug" in CFGManager.document("config")["config"]
        return False


def _test_readonly_save_raises():
    with _temp_config(readonly=True):
        try:
            CFGManager.save()
        except ConfigOperationError:
            return True
        return False


def _test_readonly_get_missing_key_with_default_raises():
    with _temp_config(readonly=True):
        try:
            CFGManager.get("brand_new_key", "fallback", str, False, "config")
        except ConfigOperationError:
            return True
        return False


def _test_readonly_get_missing_key_without_default_returns_none():
    with _temp_config(readonly=True):
        return CFGManager.get("another_new_key", None, str, False, "config") is None


def _test_readonly_load_still_works():
    with _temp_config(readonly=True) as tmp:
        path = tmp / "config.toml"
        path.write_text(path.read_text(encoding="utf-8").replace("debug = false", "debug = true"), encoding="utf-8")
        CFGManager.load()
        return CFGManager.document("config")["config"]["debug"] is True


def _test_edit_write_succeeds_in_readonly():
    with _temp_config(readonly=True) as tmp:
        CFGManager.edit_write("debug", True, bool, False, "config")
        return "debug = true" in (tmp / "config.toml").read_text(encoding="utf-8")


def _test_edit_delete_succeeds_in_readonly():
    with _temp_config(readonly=True) as tmp:
        deleted = CFGManager.edit_delete("debug", "config")
        return deleted and "debug" not in (tmp / "config.toml").read_text(encoding="utf-8")


def _test_writable_scope_restores_readonly():
    with _temp_config(readonly=True):
        CFGManager.edit_write("debug", True, bool, False, "config")
        if CFGManager._allow_write_depth != 0:
            return False
        try:
            CFGManager.write("debug", False, bool, False, "config")
        except ConfigOperationError:
            return True
        return False


def _test_writable_process_can_write():
    with _temp_config(readonly=False) as tmp:
        CFGManager.write("debug", True, bool, False, "config")
        return "debug = true" in (tmp / "config.toml").read_text(encoding="utf-8")


def _test_readonly_template_registers_without_writing():
    from akaribot.core.builtins.config.decorator import on_config

    with _temp_config(readonly=True) as tmp:
        before = (tmp / "config.toml").read_text(encoding="utf-8")

        @on_config("probe", "module")
        class ProbeConfig:
            probe_value: int = 42

        fields_registered = set(ProbeConfig.__config_fields__) == {"probe_value"}
        no_new_file = not (tmp / "module_probe.toml").exists()
        unchanged = (tmp / "config.toml").read_text(encoding="utf-8") == before
        return fields_registered and no_new_file and unchanged


def _test_mock_config_updates_unfrozen_runtime_values():
    from types import SimpleNamespace

    from akaribot.core import smtp
    from akaribot.core.builtins.bot import Bot
    from akaribot.core.builtins.session.info import SessionInfo
    from akaribot.core.builtins.session.internal import confirm_prompt_key
    from akaribot.core.builtins.utils import command_prefix, confirm_command
    from akaribot.core.config import network
    from akaribot.core.config.base import BaseConfig, CoreConfig, CoreSecretConfig
    from akaribot.core.config.s3 import S3Config, S3SecretConfig
    from akaribot.core.database import link as db_link_module
    from akaribot.core.utils import s3 as s3_module
    from akaribot.core.utils.random import Random, SecureRandom, _RandomBackend, _SecretsBackend
    from akaribot.testing import mock_config

    with (
        mock_config(
            BaseConfig,
            default_locale="en_us",
        ),
        mock_config(
            CoreConfig,
            command_prefix=["!", "！"],
            confirm_command=["ok"],
            base_superuser="QQ|42",
            quick_confirm=False,
            use_secrets_random=True,
            proxy_disable_ssl=True,
        ),
        mock_config(
            CoreSecretConfig,
            proxy="http://127.0.0.1:7890",
            db_path="sqlite://:memory:",
        ),
        mock_config(S3Config, s3_endpoint_url="", s3_bucket=""),
        mock_config(S3SecretConfig, s3_access_key="", s3_secret_key=""),
    ):
        prefix_ok = command_prefix[0] == "!" and list(command_prefix) == ["!", "！"]
        confirm_ok = "ok" in confirm_command and "⭕" in confirm_command
        su_ok = Bot.base_superuser_list == ["QQ|42"]
        rand_secrets_ok = Random.use_secrets is True and isinstance(Random._backend, _SecretsBackend)
        net_ok = (
            network.get_proxy() == "http://127.0.0.1:7890"
            and network.proxy == "http://127.0.0.1:7890"
            and network.get_ssl_verify() is False
            and network.ssl_verify is False
        )
        db_ok = db_link_module.db_type == "sqlite" and db_link_module.get_db_link().startswith("sqlite://:memory:?")
        session_locale_ok = (
            SessionInfo(target_id="TEST|1", target_from="TEST", client_name="TEST").locale.locale == "en_us"
        )
        quick_ok = (
            confirm_prompt_key(SimpleNamespace(support_button=False, support_reaction=True, client_name="QQ"))
            == "message.wait.confirm.prompt"
        )
        smtp_ok = smtp._default_locale().locale == "en_us"
        s3_ok = s3_module.get_default_storage() is None

    with mock_config(CoreConfig, use_secrets_random=False):
        rand_std_ok = (
            Random.use_secrets is False
            and isinstance(Random._backend, _RandomBackend)
            and SecureRandom.use_secrets is True
        )

    return all(
        (
            prefix_ok,
            confirm_ok,
            su_ok,
            rand_secrets_ok,
            rand_std_ok,
            net_ok,
            db_ok,
            session_locale_ok,
            quick_ok,
            smtp_ok,
            s3_ok,
        )
    )


@func_case
async def test_config_readonly(tester: Tester):
    """core.config 配置只读约束测试"""
    await tester.test(_test_readonly_write_raises, "只读时 write 抛出异常测试")
    await tester.test(_test_readonly_delete_raises, "只读时 delete 抛出异常测试")
    await tester.test(_test_readonly_save_raises, "只读时 save 抛出异常测试")
    await tester.test(_test_readonly_get_missing_key_with_default_raises, "只读时读取缺失键且带默认值抛出异常测试")
    await tester.test(
        _test_readonly_get_missing_key_without_default_returns_none, "只读时读取缺失键且无默认值返回 None 测试"
    )
    await tester.test(_test_readonly_load_still_works, "只读时 load 正常测试")
    await tester.test(_test_edit_write_succeeds_in_readonly, "edit_write 授权写入测试")
    await tester.test(_test_edit_delete_succeeds_in_readonly, "edit_delete 授权删除测试")
    await tester.test(_test_writable_scope_restores_readonly, "授权作用域退出后恢复只读测试")
    await tester.test(_test_writable_process_can_write, "非只读进程写入正常测试")
    await tester.test(_test_readonly_template_registers_without_writing, "只读时模板注册不写入配置文件测试")
    await tester.test(_test_mock_config_updates_unfrozen_runtime_values, "mock_config 动态覆盖全部已解冻配置项测试")

    return tester
