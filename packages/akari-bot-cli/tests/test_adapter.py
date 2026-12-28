"""``akaribot adapter`` 实例移除与平台列表测试，验证实例移除仅删除配置文件，且 ``list --json`` 返回完整的已安装平台列表。

当前实现仅删除配置文件，场景与用户数据保留在数据库中，因此不提供 ``--purge-data`` 选项，避免调用方误认为数据已被清除。
"""

import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from rich.console import Console
from typer.testing import CliRunner

from akaribot.cli import i18n
from akaribot.cli.commands import adapter as adapter_command
from akaribot.testing import Tester, func_case

CLIENT_NAME = "Telegram"
CONFIG_TEXT = "[bot_telegram]\nenable = true\n"


def _use_cli_locale() -> None:
    i18n.build_locale_snapshot(list(i18n.SUPPORTED_LOCALES), [i18n.locales_dir()], "akaribot-cli")
    i18n.connect_locale_snapshot("akaribot-cli")


def _make_instance(root: Path):
    (root / "config").mkdir(parents=True)
    (root / "akaribot.toml").write_text("", encoding="utf-8")
    (root / "config" / "bot_telegram.toml").write_text(CONFIG_TEXT, encoding="utf-8")
    return SimpleNamespace(root=root)


def _run_remove(instance, **kwargs) -> str:
    # 涉及 core 的数据读取（包注册表与配置结构）均由模拟对象接管，此命令仅读写配置文件。
    buffer = io.StringIO()
    console = Console(file=buffer, width=400, force_terminal=False)
    with (
        patch.dict(os.environ, {adapter_command.CONFIG_ENV: ""}),
        patch.object(adapter_command, "open_instance", return_value=instance),
        patch.object(adapter_command, "fetch_adapters", return_value=adapter_command.AdapterRegistry()),
        patch.object(adapter_command, "Console", lambda *args, **options: console),
    ):
        adapter_command.instance_remove(**kwargs)
    return buffer.getvalue()


def _test_remove_deletes_config_and_keeps_data():
    with TemporaryDirectory(prefix="akari-adapter-remove-") as raw:
        root = Path(raw) / "instance"
        instance = _make_instance(root)
        config = root / "config" / "bot_telegram.toml"
        out = _run_remove(instance, platform="telegram", instance_id=None, dry_run=False)
        removed = not config.exists()
    return (
        removed
        and i18n.t("cli.adapter.instance.remove.file_removed", path=config) in out
        and i18n.t("cli.adapter.instance.remove.keep_hint", client_name=CLIENT_NAME) in out
        and i18n.t("cli.adapter.instance.remove.recheck") in out
    )


def _test_dry_run_keeps_config():
    with TemporaryDirectory(prefix="akari-adapter-remove-") as raw:
        root = Path(raw) / "instance"
        instance = _make_instance(root)
        config = root / "config" / "bot_telegram.toml"
        out = _run_remove(instance, platform="telegram", instance_id=None, dry_run=True)
        kept = config.exists()
    return kept and i18n.t("cli.adapter.instance.remove.dry_run") in out


def _test_purge_data_is_not_an_option():
    runner = CliRunner()
    helped = runner.invoke(adapter_command.app, ["instance", "remove", "--help"])
    rejected = runner.invoke(adapter_command.app, ["instance", "remove", "telegram", "--purge-data"])
    # 说明段落由 locales 提供，此处仅以选项表作为“该选项是否存在”的判断依据。
    options_block = helped.stdout.split("Options", 1)[-1]
    return (
        helped.exit_code == 0
        and "--purge-data" not in options_block
        and "--yes" not in options_block
        and rejected.exit_code != 0
        and "No such option" in rejected.output
    )


def _test_list_json_reports_installed_platforms():
    # 界面新增实例时，仅能通过 JSON 获取尚未配置实例的已安装平台。
    registry = adapter_command.AdapterRegistry(
        adapters={name: adapter_command.InstalledAdapter(name=name) for name in ("telegram", "kook")},
        available=True,
    )
    with TemporaryDirectory(prefix="akari-adapter-list-") as raw:
        instance = _make_instance(Path(raw) / "instance")
        with (
            patch.dict(os.environ, {adapter_command.CONFIG_ENV: ""}),
            patch.object(adapter_command, "open_instance", return_value=instance),
            patch.object(adapter_command, "fetch_adapters", return_value=registry),
        ):
            result = CliRunner().invoke(adapter_command.app, ["list", "--json"])
    payload = json.loads(result.stdout)
    return (
        result.exit_code == 0
        and payload["installed_platforms"] == ["kook", "telegram"]
        and [row["platform"] for row in payload["instances"]] == ["telegram"]
    )


def _test_peers_json_reports_snapshot():
    ok_call = adapter_command.CoreCall(
        argv=("python", "-m", "akaribot.core.entrypoints.peers", "--json"),
        returncode=0,
        stdout=json.dumps({"peers": [{"peer_id": "Telegram|1", "online": True}], "available": True, "note": ""}),
        stderr="",
    )
    with TemporaryDirectory(prefix="akari-adapter-peers-") as raw:
        instance = _make_instance(Path(raw) / "instance")
        with (
            patch.object(adapter_command, "open_instance", return_value=instance),
            patch.object(adapter_command, "spawn_core", return_value=ok_call),
        ):
            ok_res = CliRunner().invoke(adapter_command.app, ["peers", "--json"])
        with (
            patch.object(adapter_command, "open_instance", return_value=instance),
            patch.object(adapter_command, "spawn_core", side_effect=adapter_command.CoreCallError("db missing")),
        ):
            fail_res = CliRunner().invoke(adapter_command.app, ["peers", "--json"])
    ok_payload = json.loads(ok_res.stdout)
    fail_payload = json.loads(fail_res.stdout)
    return (
        ok_res.exit_code == 0
        and ok_payload["available"] is True
        and len(ok_payload["peers"]) == 1
        and fail_res.exit_code == 0
        and fail_payload["available"] is False
        and "db missing" in fail_payload["note"]
    )


def _test_list_prints_flat_layout_note():
    registry = adapter_command.AdapterRegistry(
        adapters={"telegram": adapter_command.InstalledAdapter(name="telegram")},
        available=True,
    )
    buffer = io.StringIO()
    console = Console(file=buffer, width=400, force_terminal=False)
    with TemporaryDirectory(prefix="akari-adapter-list-note-") as raw:
        instance = _make_instance(Path(raw) / "instance")
        with (
            patch.dict(os.environ, {adapter_command.CONFIG_ENV: ""}),
            patch.object(adapter_command, "open_instance", return_value=instance),
            patch.object(adapter_command, "fetch_adapters", return_value=registry),
            patch.object(adapter_command, "Console", lambda *args, **options: console),
        ):
            adapter_command.list_instances(json_output=False)
    output = buffer.getvalue()
    note = i18n.t("cli.adapter.list.legacy_note")
    return note in output and "请勿手动移至 config/adapters/" in output


@func_case
async def test_adapter_instance_remove(tester: Tester):
    """cli.commands.adapter 实例移除仅删除配置测试"""
    _use_cli_locale()
    await tester.test(_test_remove_deletes_config_and_keeps_data, "默认仅删除配置文件")
    await tester.test(_test_dry_run_keeps_config, "指定 --dry-run 时保留原有配置文件")
    await tester.test(_test_purge_data_is_not_an_option, "传入 --purge-data 时作为无效选项被拒绝")
    await tester.test(_test_list_json_reports_installed_platforms, "list --json 列出全部已安装平台")
    await tester.test(_test_peers_json_reports_snapshot, "peers --json 返回节点快照并在不可用时回退为空状态")
    await tester.test(_test_list_prints_flat_layout_note, "list 文本输出展示扁平布局提示文案")
    return tester
