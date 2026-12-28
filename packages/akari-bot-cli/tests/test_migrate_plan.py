"""``migrate legacy`` 的安装候选与跳过诊断测试。

旧版单仓库的 ``modules/`` 包含全部官方模块，按目录安装会引入未启用模块及其冗余依赖，并混淆“未映射”与“未启用”2 类诊断。

因此安装候选仅读取旧数据库中 ``module_status.load = 1`` 的记录，目录仅用于诊断，无法读取数据库时不得回退为安装全部目录。
"""

import sqlite3
import tempfile
from pathlib import Path

from akaribot.cli.commands.migrate import LegacyProject, _enabled_modules, _plan_migration
from akaribot.cli.venv import RegistryCatalog, RegistryEntry
from akaribot.testing import Tester, func_case

# 模拟旧版 modules/ 目录下的官方模块集合，测试用例仅启用 dice 与 wiki 系列模块。
ALL_DIRS = (
    "dice",
    "wiki",
    "wikilog",
    "maimai",
    "phigros",
    "cytoid",
    "wordle",
    "color",
    "coin",
    "random",
    "bilibili",
    "github",
    "tweet",
    "ncmusic",
    "ip",
    "whois",
    "idlist",
    "exchange_rate",
    "convert",
    "chemical_code",
    "emojimix",
    "twenty_four",
    "mcv",
    "mcv_rss",
    "mcmod",
    "mcplayer",
    "mcserver",
    "minecraft_news",
    "mojang_status",
    "nintendo_err",
    "oba",
    "threedsdb",
    "wolframalpha",
    "mkey",
    "mod_dl",
    "bugtracker",
    "image",
    "nbnhhsh",
    "arcaea",
    "arcaea_rss",
    "ai",
    "captcha",
)


def _catalog() -> RegistryCatalog:
    # 未加载的模块也需要在包注册表中建立映射，避免因无法匹配映射而被跳过。
    # 这样用例才能区分“按启用状态筛选”与“因缺少映射而未匹配”。
    entries = {}
    for name in ("dice", "wiki", "maimai", "phigros"):
        provides = ("wiki", "wikilog") if name == "wiki" else (name,)
        entries[f"akari-bot-module-{name}"] = RegistryEntry(
            name=name,
            dist=f"akari-bot-module-{name}",
            kind="module",
            provides_modules=provides,
            legacy_module_map=provides,
        )
    entries["akari-bot-module-threedsdb"] = RegistryEntry(
        name="threedsdb",
        dist="akari-bot-module-threedsdb",
        kind="module",
        provides_modules=("3dsdb",),
        legacy_module_map=("3dsdb",),
    )
    return RegistryCatalog(entries=entries)


def _legacy(enabled: tuple[str, ...], *, readable: bool, builtin: tuple[str, ...] = ()) -> LegacyProject:
    return LegacyProject(
        root=Path("/nonexistent-legacy"),
        module_dirs=ALL_DIRS,
        enabled_modules=enabled,
        builtin_modules=builtin,
        module_status_readable=readable,
    )


def _test_only_loaded_modules_are_installed():
    plan = _plan_migration(_legacy(("dice", "wiki", "wikilog"), readable=True), _index(), _catalog())
    return plan.module_dists == ["akari-bot-module-dice", "akari-bot-module-wiki"]


def _test_wiki_family_collapses_to_one_distribution():
    plan = _plan_migration(_legacy(("dice", "wiki", "wikilog"), readable=True), _index(), _catalog())
    names = [name for name, _, _ in plan.modules]
    return names == ["dice", "wiki", "wikilog"] and len(plan.module_dists) == 2


def _test_unloaded_directories_are_reported_not_installed():
    plan = _plan_migration(_legacy(("dice",), readable=True), _index(), _catalog())
    return (
        plan.module_dists == ["akari-bot-module-dice"]
        and plan.unmapped == []
        and len(plan.skipped) == len(ALL_DIRS) - 1
        and "wiki" in plan.skipped
        and "maimai" in plan.skipped
    )


def _test_unreadable_database_installs_nothing():
    plan = _plan_migration(_legacy((), readable=False), _index(), _catalog())
    return plan.module_dists == [] and plan.status_readable is False and len(plan.skipped) == len(ALL_DIRS)


def _test_readable_but_empty_database_also_installs_nothing():
    plan = _plan_migration(_legacy((), readable=True), _index(), _catalog())
    return plan.module_dists == [] and plan.status_readable is True and len(plan.skipped) == len(ALL_DIRS)


def _index() -> dict[str, str]:
    index: dict[str, str] = {}
    for entry in _catalog().entries.values():
        for name in (*entry.provides_modules, *entry.legacy_module_map):
            index.setdefault(name.replace("-", "_"), entry.dist)
    return index


def _test_enabled_modules_reads_load_flag():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "save.db"
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE module_status (module_name TEXT, load INTEGER)")
            conn.executemany("INSERT INTO module_status VALUES (?, ?)", [("dice", 1), ("maimai", 0), ("wiki", 1)])
        names, readable = _enabled_modules((path,))
    return names == ("dice", "wiki") and readable is True


def _test_missing_status_table_is_reported_unreadable():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "save.db"
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE other (x INTEGER)")
        names, readable = _enabled_modules((path,))
    return names == () and readable is False


def _test_absent_database_is_reported_unreadable():
    names, readable = _enabled_modules((Path("/nonexistent") / "save.db",))
    return names == () and readable is False


def _test_builtin_modules_excluded_from_unmapped():
    plan = _plan_migration(
        _legacy(("about", "dice", "custom_mod"), readable=True, builtin=("about", "help")),
        _index(),
        _catalog(),
    )
    return (
        plan.builtin_modules == ["about"]
        and plan.module_dists == ["akari-bot-module-dice"]
        and plan.unmapped == ["custom_mod"]
    )


def _test_aliased_module_dir_not_marked_skipped():
    plan = _plan_migration(_legacy(("3dsdb",), readable=True), _index(), _catalog())
    return (
        plan.module_dists == ["akari-bot-module-threedsdb"] and "threedsdb" not in plan.skipped and plan.unmapped == []
    )


@func_case
async def test_migrate_plan(tester: Tester):
    """cli.commands.migrate 迁移候选与跳过诊断测试"""
    await tester.test(_test_only_loaded_modules_are_installed, "仅安装旧数据库中已启用的模块")
    await tester.test(_test_wiki_family_collapses_to_one_distribution, "wiki 系列模块合并去重为单个包")
    await tester.test(_test_unloaded_directories_are_reported_not_installed, "未加载的模块目录归入跳过清单")
    await tester.test(_test_unreadable_database_installs_nothing, "数据库不可读时不安装任何常规模块")
    await tester.test(_test_readable_but_empty_database_also_installs_nothing, "数据库可读但无启用记录时同样不安装模块")
    await tester.test(_test_enabled_modules_reads_load_flag, "仅读取 load = 1 的记录")
    await tester.test(_test_missing_status_table_is_reported_unreadable, "缺少 module_status 数据表时判定为不可读")
    await tester.test(_test_absent_database_is_reported_unreadable, "缺少数据库文件时判定为不可读")
    await tester.test(
        _test_builtin_modules_excluded_from_unmapped, "核心内置模块归入 builtin_modules 且未列入 unmapped"
    )
    await tester.test(_test_aliased_module_dir_not_marked_skipped, "目录名与注册名称不一致时未列入跳过清单")
    return tester
