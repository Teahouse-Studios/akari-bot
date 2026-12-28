"""``akaribot module available`` 可安装集合列举测试。

``add`` 仅接受包名，该命令将可安装包集合连同安装状态一并列出。
工作区模式下安装一律使用工作区源码，包注册表不包含工作区成员，因此可安装集合读取自工作区成员。
"""

import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from akaribot.cli import i18n
from akaribot.cli import venv as engine
from akaribot.cli.commands import module as module_command
from akaribot.cli.instance import PackageInfo
from rich.console import Console

from akaribot.testing import Tester, func_case


def _use_cli_locale() -> None:
    i18n.build_locale_snapshot(list(i18n.SUPPORTED_LOCALES), [i18n.locales_dir()], "akaribot-cli")
    i18n.connect_locale_snapshot("akaribot-cli")


def _workspace(tmp: Path) -> Path:
    root = tmp / "ws"
    specs = (
        ("akari-bot-core", "akaribot/core", None, None),
        ("akari-bot-module-dice", "akaribot/modules/dice", "dice", None),
        ("akari-bot-adapter-telegram", "akaribot/adapters/telegram", None, "telegram"),
    )
    for dist, import_dir, module_name, adapter_name in specs:
        package = root / "packages" / dist
        (package / import_dir).mkdir(parents=True)
        entry = ""
        if module_name:
            entry = f'\n[project.entry-points."akaribot.modules"]\n{module_name} = "{import_dir.replace("/", ".")}"\n'
        elif adapter_name:
            entry = f'\n[project.entry-points."akaribot.adapters"]\n{adapter_name} = "{import_dir.replace("/", ".")}"\n'
        (package / "pyproject.toml").write_text(
            f'[project]\nname = "{dist}"\nversion = "0.1.0"\n{entry}', encoding="utf-8"
        )
    return root


def _instance(tmp: Path, workspace_root: Path, *, installed: tuple[str, ...] = ()):
    root = tmp / "instance"
    root.mkdir(parents=True, exist_ok=True)
    (root / "akaribot.toml").write_text("", encoding="utf-8")
    instance = engine.Instance.detached(root, workspace_root=str(workspace_root), mode="workspace")
    instance.installed = lambda: {name: PackageInfo(dist=name, kind="module", name=name) for name in installed}
    return instance


def _run(instance, **kwargs) -> str:
    # 表格通过 `rich.console.Console` 输出，JSON 通过 `sys.stdout` 输出，2 路输出合并捕获。
    # 调宽显示宽度，避免表格截断长包名导致检查失真。
    buffer = io.StringIO()
    console = Console(file=buffer, width=200, force_terminal=False)
    with (
        patch.object(module_command, "require_instance", return_value=instance),
        patch.object(module_command, "console", console),
        contextlib.redirect_stdout(buffer),
    ):
        module_command.available(**kwargs)
    return buffer.getvalue()


def _dists(instance, **kwargs) -> list[str]:
    # 表格会按终端宽度截断长名称，检查包名仅能通过 JSON。
    payload = json.loads(_run(instance, as_json=True, **kwargs))
    return sorted(item["dist"] for item in payload)


def _test_workspace_mode_lists_local_members():
    with TemporaryDirectory(prefix="akari-available-") as raw:
        tmp = Path(raw)
        ws = _workspace(tmp)
        dists = _dists(_instance(tmp, ws))
    return dists == ["akari-bot-adapter-telegram", "akari-bot-module-dice"]


def _test_core_is_not_offered():
    with TemporaryDirectory(prefix="akari-available-") as raw:
        tmp = Path(raw)
        ws = _workspace(tmp)
        dists = _dists(_instance(tmp, ws))
    return "akari-bot-core" not in dists


def _test_installed_state_is_marked():
    with TemporaryDirectory(prefix="akari-available-") as raw:
        tmp = Path(raw)
        ws = _workspace(tmp)
        out = _run(_instance(tmp, ws, installed=("akari-bot-module-dice",)))
    return (
        i18n.t("cli.module.available.state_installed") in out and i18n.t("cli.module.available.state_available") in out
    )


def _test_kind_and_search_filters():
    with TemporaryDirectory(prefix="akari-available-") as raw:
        tmp = Path(raw)
        ws = _workspace(tmp)
        instance = _instance(tmp, ws)
        adapters = _dists(instance, kind="adapter")
        searched = _dists(instance, search="tele")
        both = _run(instance, kind="module", search="tele")
    return (
        adapters == ["akari-bot-adapter-telegram"]
        and searched == ["akari-bot-adapter-telegram"]
        and i18n.t("cli.module.available.none", search="tele") in both
    )


def _test_json_payload_shape():
    with TemporaryDirectory(prefix="akari-available-") as raw:
        tmp = Path(raw)
        ws = _workspace(tmp)
        out = _run(_instance(tmp, ws, installed=("akari-bot-module-dice",)), as_json=True)
    payload = json.loads(out)
    by_dist = {item["dist"]: item for item in payload}
    dice = by_dist["akari-bot-module-dice"]
    return (
        len(payload) == 2
        and dice["kind"] == "module"
        and dice["installed"] is True
        and by_dist["akari-bot-adapter-telegram"]["installed"] is False
        and dice["version"] == "0.1.0"
    )


def _test_no_match_reports_source_and_hint():
    with TemporaryDirectory(prefix="akari-available-") as raw:
        tmp = Path(raw)
        ws = _workspace(tmp)
        out = _run(_instance(tmp, ws), search="definitely_absent")
    return i18n.t("cli.module.available.none_hint") in out and str(ws) in out


def _test_registry_mode_uses_catalog():
    with TemporaryDirectory(prefix="akari-available-") as raw:
        tmp = Path(raw)
        root = tmp / "instance"
        root.mkdir(parents=True, exist_ok=True)
        (root / "akaribot.toml").write_text("", encoding="utf-8")
        instance = engine.Instance.detached(root, mode="installed")
        instance.installed = lambda: {}
        catalog = engine.RegistryCatalog.from_payload(
            {
                "core": {"dist": "akari-bot-core", "latest": "0.1.0"},
                "modules": [
                    {"name": "dice", "dist": "akari-bot-module-dice", "latest": "0.2.0", "summary": {"zh_cn": "骰子"}}
                ],
                "adapters": [],
            },
            source="test://registry.json",
        )
        with patch.object(module_command, "_load_catalog", return_value=catalog):
            out = _run(instance)
    return "akari-bot-module-dice" in out and "骰子" in out and "0.2.0" in out


def _test_default_registry_source_uses_new_domain():
    from akaribot.cli.instance import DEFAULT_REGISTRY_SOURCE

    return DEFAULT_REGISTRY_SOURCE == "https://bot.teahouse.team/registry.json"


def _test_registry_catalog_ttl_and_304_refresh():
    import time
    from types import SimpleNamespace
    import httpx

    url = "https://example.test/registry.json"
    other_url = "https://other.test/registry.json"
    payload = {"core": {"dist": "akari-bot-core", "latest": "0.3.2"}, "modules": [], "adapters": []}
    with TemporaryDirectory(prefix="akari-registry-ttl-") as raw:
        cache_dir = Path(raw)
        (cache_dir / "registry.json").write_text(json.dumps(payload), encoding="utf-8")
        stamp_path = cache_dir / "registry.stamp.json"
        stamp_path.write_text(json.dumps({"source": url, "etag": '"v1"', "fetched_at": time.time()}), encoding="utf-8")

        with patch.object(httpx, "get", side_effect=AssertionError("TTL 内不应发起网络请求")):
            fresh = engine.RegistryCatalog.load((url,), cache_dir=cache_dir, ttl=60.0)

        calls = []

        def _reply_304(target_url, headers=None, timeout=None, follow_redirects=None):
            calls.append((target_url, headers))
            return SimpleNamespace(status_code=304, headers={"etag": '"v2"'})

        with patch.object(httpx, "get", side_effect=_reply_304):
            revalidated = engine.RegistryCatalog.load((url,), cache_dir=cache_dir, ttl=0.0)
        refreshed_stamp = json.loads(stamp_path.read_text(encoding="utf-8"))

        new_payload = {"core": {"dist": "akari-bot-core", "latest": "0.4.0"}, "modules": [], "adapters": []}

        def _reply_200(target_url, headers=None, timeout=None, follow_redirects=None):
            calls.append((target_url, headers))
            return SimpleNamespace(
                status_code=200,
                headers={"etag": '"other"'},
                json=lambda: new_payload,
            )

        with patch.object(httpx, "get", side_effect=_reply_200):
            mismatched = engine.RegistryCatalog.load((other_url,), cache_dir=cache_dir, ttl=60.0)

    return (
        fresh.from_cache is True
        and fresh.source == url
        and revalidated.from_cache is True
        and calls == [(url, {"If-None-Match": '"v1"'}), (other_url, {})]
        and refreshed_stamp["etag"] == '"v2"'
        and isinstance(refreshed_stamp["fetched_at"], float)
        and mismatched.from_cache is False
        and mismatched.latest("akari-bot-core") == "0.4.0"
    )


def _test_init_plan_pins_core_from_catalog():
    from akaribot.cli.commands import init as init_command

    with TemporaryDirectory(prefix="akari-init-plan-") as raw:
        instance = engine.Instance.detached(Path(raw), mode="installed")
        pinned_catalog = engine.RegistryCatalog.from_payload(
            {"core": {"dist": "akari-bot-core", "latest": "0.3.2"}, "modules": [], "adapters": []},
            source="test://pinned",
        )
        empty_catalog = engine.RegistryCatalog.from_payload({"modules": [], "adapters": []}, source="test://empty")
        with patch.object(engine.RegistryCatalog, "load", return_value=pinned_catalog):
            pinned_targets = init_command._plan(instance, None, [], [], ["full"], False)
        with patch.object(engine.RegistryCatalog, "load", return_value=empty_catalog):
            fallback_targets = init_command._plan(instance, None, [], [], ["full"], False)
    return pinned_targets[0].specs == ("akari-bot-core[full]==0.3.2",) and fallback_targets[0].specs == (
        "akari-bot-core[full]",
    )


def _test_registry_config_layers_and_init_global_file():
    from akaribot.cli.instance import InstanceMeta
    from akaribot.cli.registry_config import load_registry_config, write_global_registry_config

    with TemporaryDirectory(prefix="akari-registry-layers-") as raw:
        root = Path(raw)
        defaults = load_registry_config(root)
        written = write_global_registry_config(root)
        written.write_text(
            '[registry]\nsources = ["https://global.test/registry.json"]\ncache_ttl = 120\n',
            encoding="utf-8",
        )
        # 目标已存在时保留原内容，明确覆盖时才还原包内默认值。
        write_global_registry_config(root)
        after_keep = load_registry_config(root)

        meta = InstanceMeta.create(root)
        has_section_on_create = "registry" in meta.doc
        queried_sources = meta.registry_sources
        has_section_after_read = "registry" in meta.doc

        meta_with_fallback = InstanceMeta.create(root, registry_sources=("https://meta.test/registry.json",))
        with_fallback = meta_with_fallback.registry_config

        user_path = root / "config" / "registry.toml"
        user_path.write_text(
            '[registry]\nsources = ["https://user.test/registry.json"]\ncache_ttl = 30\n',
            encoding="utf-8",
        )
        with_user = meta_with_fallback.registry_config

        user_path.unlink()
        after_remove_user = meta.registry_config

        write_global_registry_config(root, overwrite=True)
        after_overwrite = load_registry_config(root)

    return (
        defaults.sources == ("https://bot.teahouse.team/registry.json",)
        and defaults.cache_ttl == 3600.0
        and after_keep.sources == ("https://global.test/registry.json",)
        and after_keep.cache_ttl == 120.0
        and not has_section_on_create
        and queried_sources == ("https://global.test/registry.json",)
        and not has_section_after_read
        and with_fallback.sources == ("https://meta.test/registry.json",)
        and with_fallback.cache_ttl == 120.0
        and with_user.sources == ("https://user.test/registry.json",)
        and with_user.cache_ttl == 30.0
        and after_remove_user.sources == ("https://global.test/registry.json",)
        and after_remove_user.cache_ttl == 120.0
        and after_overwrite.sources == ("https://bot.teahouse.team/registry.json",)
        and after_overwrite.cache_ttl == 3600.0
    )


@func_case
async def test_module_available(tester: Tester):
    """cli.commands.module 可安装包列举测试"""
    _use_cli_locale()
    await tester.test(_test_workspace_mode_lists_local_members, "工作区模式列出工作区成员包")
    await tester.test(_test_core_is_not_offered, "可安装列表排除 core")
    await tester.test(_test_installed_state_is_marked, "区分已安装与可安装状态")
    await tester.test(_test_kind_and_search_filters, "按 --kind 与 --search 选项过滤结果")
    await tester.test(_test_json_payload_shape, "指定 --json 时输出完整结构字段")
    await tester.test(_test_no_match_reports_source_and_hint, "无匹配结果时说明来源与操作提示")
    await tester.test(_test_registry_mode_uses_catalog, "非工作区模式列出包注册表条目")
    await tester.test(_test_default_registry_source_uses_new_domain, "默认 registry 地址指向 bot.teahouse.team")
    await tester.test(_test_registry_catalog_ttl_and_304_refresh, "TTL 缓存命中与 304 刷新时间戳")
    await tester.test(_test_init_plan_pins_core_from_catalog, "init 按 registry 固定 core 版本并在缺失时回退")
    await tester.test(
        _test_registry_config_layers_and_init_global_file, "registry 分层配置合并、回退与全局默认文件写入"
    )
    return tester
