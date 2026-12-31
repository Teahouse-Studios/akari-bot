"""将旧版 AkariBot 项目迁移至新实例目录。

迁移过程对旧项目目录全程只读。旧配置使用 ``tomllib`` 读取，旧数据库使用 ``sqlite3`` 以只读方式读取，
数据库版本号转换则交由 ``akaribot.core.entrypoints.db`` 子进程执行。
"""

from __future__ import annotations

import ast
import json
import shutil
import sqlite3
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Mapping

import tomlkit
import typer
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from rich.markdown import Markdown
from rich.table import Table

from akaribot.cli import i18n
from akaribot.cli.registry_config import write_global_registry_config
from akaribot.cli import venv as engine
from akaribot.cli.instance import (
    DEFAULT_LOCALE,
    DEFAULT_VENV,
    INSTANCE_META_FILENAME,
    CliError,
    Instance,
    InstanceMeta,
    explain_process_failure,
    extract_json,
    is_windows,
    now_iso,
    system_python,
)
from akaribot.cli.module_ops import install_package
from akaribot.cli.ui import console, fail, ok, step, warn

app = typer.Typer(help=i18n.t("cli.migrate.help"), no_args_is_help=True)

# 判定为旧版项目必须同时包含以下 3 项与下方的 OLD_CONFIG_FILE。
REQUIRED_ENTRIES = ("bot.py", "core", "modules")
OLD_CONFIG_FILE = "config/config.toml"
OLD_CONFIG_DIR = "config"
OLD_DATABASE_DIR = "database"
OLD_MODULES_DIR = "modules"
CORE_MODULE_DIR = "core"
ADAPTER_DIST_PREFIX = "akari-bot-adapter-"

# 旧 assets 与根目录状态文件到新实例 data 布局的对照，仅在目标缺失时回退复制。
ASSET_MOVES = (
    ("assets/private", "data/private"),
    ("assets/union_merge_logs", "data/union_merge_logs"),
    ("assets/bad_words", "data/filter_words"),
    ("assets/retired", "data/retired"),
    ("assets/config_store_bak", "data/config_store_bak"),
    ("assets/url_audit/allowlist/user.txt", "data/url_audit/allowlist/user.txt"),
    ("assets/url_audit/blocklist/user.txt", "data/url_audit/blocklist/user.txt"),
    ("matrix_store", "data/private/matrix/matrix_store"),
)

IGNORED_COPY_FILENAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
IGNORED_COPY_DIRNAMES = frozenset({"__pycache__"})


@dataclass
class LegacyProject:
    """旧项目的只读视图。

    :param root: 旧项目根目录。
    :param config_files: 旧项目下的 ``config/*.toml`` 配置文件列表。
    :param database_files: SQLite 主数据库文件，快照同时包含已提交的预写日志（WAL）数据。
    :param database_file: 配置指定的主数据库文件。
    :param module_dirs: ``modules/`` 下的模块目录名。
    :param enabled_modules: 旧数据库 ``module_status`` 中 ``load = 1`` 的模块名称。
    :param builtin_modules: 旧项目 ``modules/core/`` 下注册的内置模块名称。
    :param module_status_readable: 旧数据库是否至少有一个文件读取成功，为 ``False`` 时需要人工确认已启用的模块。
    :param adapters: 旧配置中 ``enable = true`` 的平台名称。
    :param locale: 旧配置的 ``default_locale``。
    :param db_path: 旧配置的 ``db_path``。
    :param config_failures: 解析失败的配置文件说明。
    """

    root: Path
    config_files: tuple[Path, ...] = ()
    database_files: tuple[Path, ...] = ()
    database_file: Path | None = None
    module_dirs: tuple[str, ...] = ()
    enabled_modules: tuple[str, ...] = ()
    builtin_modules: tuple[str, ...] = ()
    module_status_readable: bool = False
    adapters: tuple[str, ...] = ()
    locale: str = DEFAULT_LOCALE
    db_path: str = ""
    config_failures: tuple[str, ...] = ()


@dataclass
class MigrationPlan:
    """迁移计划，记录模块映射结果与待安装的包。

    :param modules: ``(旧模块名称, 新分发名, 名称来源)`` 三元组。
    :param builtin_modules: 属于 ``akari-bot-core`` 的内置模块名称。
    :param unmapped: 无对应包的旧模块名称。
    :param skipped: 旧 ``modules/`` 中存在目录，但旧数据库显示从未加载的模块名称。
    :param status_readable: 旧数据库是否可读。为 ``False`` 时无法判断被跳过模块的启用状态，需要人工确认。
    :param adapters: 由旧配置推导出的适配器分发名。
    :param missing_adapters: registry 中无对应条目的适配器分发名。
    """

    modules: list[tuple[str, str, str]] = field(default_factory=list)
    builtin_modules: list[str] = field(default_factory=list)
    unmapped: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    status_readable: bool = False
    adapters: list[str] = field(default_factory=list)
    missing_adapters: list[str] = field(default_factory=list)

    @property
    def module_dists(self) -> list[str]:
        """去重后的模块包名，保持首次出现顺序。"""
        return list(dict.fromkeys(dist for _, dist, _ in self.modules))


@dataclass
class CopyTally:
    """一类内容的复制结果，供报告计数。

    :param name: 类别名称，例如“配置文件”。
    :param copied: 本次复制或计划复制的相对路径。
    :param unchanged: 目标已存在且内容一致、可跳过复制的相对路径。
    :param kept: 目标已存在且内容不同、因此保留原有目标文件的相对路径。
    :param missing: 旧项目中未找到的条目。
    """

    name: str
    copied: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass
class MigrationLog:
    """迁移过程记录，用于生成迁移报告。"""

    tallies: list[CopyTally] = field(default_factory=list)
    installed: list[str] = field(default_factory=list)
    install_skipped: list[str] = field(default_factory=list)
    install_planned: list[str] = field(default_factory=list)
    install_skip_reason: str = ""
    install_failed: list[tuple[str, str]] = field(default_factory=list)
    placeholders: list[tuple[str, int]] = field(default_factory=list)
    credential_files: list[str] = field(default_factory=list)
    database_note: str = ""
    db_result: str = ""
    # 数据库转换状态可选 none、done、failed 或 skipped，报告的人工核对清单仅依据此状态判断。
    db_status: str = "none"


def _legacy_key(name: str) -> str:
    return name.strip().lower().replace("-", "_")


def _inspect(root: Path, *, dry_run: bool = False) -> LegacyProject:
    if not root.exists():
        raise CliError(i18n.t("cli.migrate.error.project_missing", path=root))
    if not root.is_dir():
        raise CliError(i18n.t("cli.migrate.error.project_not_dir", path=root))
    missing = [name for name in REQUIRED_ENTRIES if not (root / name).exists()]
    if not (root / OLD_CONFIG_FILE).is_file():
        missing.append(OLD_CONFIG_FILE)
    if missing:
        raise CliError(
            i18n.t(
                "cli.migrate.error.not_legacy",
                path=root,
                missing=i18n.t("cli.common.list_separator").join(missing),
            )
        )

    _require_stopped(root)
    with _source_lock(root, required=not dry_run):
        return _inspect_stopped(root)


def _inspect_stopped(root: Path) -> LegacyProject:
    library = _read_config_facts(root)
    if library.failures:
        raise CliError(
            i18n.t(
                "cli.migrate.error.config_unreadable",
                errors=i18n.t("cli.common.clause_separator").join(library.failures),
            )
        )
    primary = _sqlite_database_file(root, library.db_path)
    database_dir = root / OLD_DATABASE_DIR
    files = {path.resolve() for path in database_dir.glob("*.db") if path.is_file()}
    if primary.is_file():
        files.add(primary)
    database_files = tuple(sorted(files))
    enabled_modules, status_readable = _enabled_modules(database_files)
    return LegacyProject(
        root=root,
        config_files=library.config_files,
        database_files=database_files,
        database_file=primary,
        module_dirs=_module_dirs(root / OLD_MODULES_DIR),
        enabled_modules=enabled_modules,
        builtin_modules=_builtin_modules(root / OLD_MODULES_DIR / CORE_MODULE_DIR),
        module_status_readable=status_readable,
        adapters=library.adapters,
        locale=library.locale,
        db_path=library.db_path,
        config_failures=library.failures,
    )


@dataclass
class _ConfigFacts:
    config_files: tuple[Path, ...]
    adapters: tuple[str, ...]
    locale: str
    db_path: str
    failures: tuple[str, ...]


def _table_base_name(table: str) -> str:
    return table.removesuffix("_secret")


def _read_config_facts(root: Path) -> _ConfigFacts:
    raw_files = sorted(path for path in (root / OLD_CONFIG_DIR).glob("*.toml") if path.is_file())
    parsed: list[tuple[Path, Mapping[str, Any]]] = []
    failures: list[str] = []
    main: Mapping[str, Any] = {}
    canonical_tables: set[str] = set()
    for path in raw_files:
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            failures.append(i18n.t("cli.migrate.error.config_item", path=path.relative_to(root), error=exc))
            continue
        parsed.append((path, data))
        if path.name == "config.toml":
            main = data
            for table, value in data.items():
                if isinstance(value, Mapping):
                    canonical_tables.add(table)
            continue
        for table, value in data.items():
            if isinstance(value, Mapping) and (table == path.stem or _table_base_name(table) == path.stem):
                canonical_tables.add(table)
                canonical_tables.add(_table_base_name(table))

    config_files: list[Path] = []
    adapters: list[str] = []
    for path, data in parsed:
        table_names = [table for table, value in data.items() if isinstance(value, Mapping)]
        if path.name != "config.toml" and table_names:
            matches_stem = any(table == path.stem or _table_base_name(table) == path.stem for table in table_names)
            duplicates_canonical = any(
                table in canonical_tables or _table_base_name(table) in canonical_tables for table in table_names
            )
            # 跳过重复定义规范配置表的备份文件（例如 `bot_matrix_.toml`），防止覆盖正式配置或迁入过期登录信息。
            if not matches_stem and duplicates_canonical:
                continue
        config_files.append(path)
        for table in table_names:
            if not table.startswith("bot_"):
                continue
            platform = table[len("bot_") :]
            value = data[table]
            # 带实例 ID 的表（`bot_telegram-alt`）是生成产物，且配置表名必须与文件名主干一致。
            if platform and "-" not in platform and table == path.stem and value.get("enable") is True:
                adapters.append(platform)
    secret = main.get("secret") if isinstance(main.get("secret"), Mapping) else {}
    return _ConfigFacts(
        config_files=tuple(config_files),
        adapters=tuple(sorted(set(adapters))),
        locale=str(main.get("default_locale") or DEFAULT_LOCALE),
        db_path=str(secret.get("db_path") or ""),
        failures=tuple(failures),
    )


def _require_stopped(root: Path) -> None:
    if Instance.detached(root).is_running():
        raise CliError(i18n.t("cli.migrate.error.running", path=root))


@contextmanager
def _source_lock(root: Path, *, required: bool = True):
    path = root / ".bot.lock"
    if not path.is_file():
        if required:
            raise CliError(i18n.t("cli.migrate.error.source_lock_missing", path=path))
        _require_stopped(root)
        yield
        return
    with path.open("rb+") as handle:
        try:
            if is_windows():
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise CliError(i18n.t("cli.migrate.error.running", path=root)) from exc
        try:
            yield
        finally:
            if is_windows():
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _sqlite_database_file(root: Path, link: str) -> Path:
    value = link or "sqlite://database/save.db"
    scheme, separator, address = value.partition("://")
    if not separator or scheme.split("+", 1)[0] != "sqlite":
        raise CliError(i18n.t("cli.migrate.error.external_database"))
    filename = address.partition("?")[0]
    if not filename or filename == ":memory:":
        raise CliError(i18n.t("cli.migrate.error.memory_database"))
    path = Path(filename).expanduser()
    return (path if path.is_absolute() else root / path).resolve()


def _builtin_modules(core_dir: Path) -> tuple[str, ...]:
    if not core_dir.is_dir():
        return ()
    found: set[str] = set()
    for path in sorted(core_dir.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name != "module":
                continue
            literal = next(
                (arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)),
                None,
            )
            keyword = next(
                (
                    item.value.value
                    for item in node.keywords
                    if item.arg == "module_name"
                    and isinstance(item.value, ast.Constant)
                    and isinstance(item.value.value, str)
                ),
                None,
            )
            value = literal if literal is not None else keyword
            if value:
                found.add(value)
    return tuple(sorted(found))


def _module_dirs(modules_root: Path) -> tuple[str, ...]:
    if not modules_root.is_dir():
        return ()
    names: list[str] = []
    for child in sorted(modules_root.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")) or child.name == CORE_MODULE_DIR:
            continue
        if (child / "__init__.py").is_file():
            names.append(child.name)
    return tuple(names)


def _enabled_modules(database_files: tuple[Path, ...]) -> tuple[tuple[str, ...], bool]:
    # 必须区分读取失败与“读取成功但无启用项”。读取失败时要求人工确认，
    # 避免按空清单安装而遗漏原有模块。
    names: list[str] = []
    readable = False
    for path in database_files:
        try:
            with _read_database_copy(path) as conn:
                rows = conn.execute("SELECT module_name FROM module_status WHERE load = 1").fetchall()
        except (OSError, sqlite3.Error):
            continue
        readable = True
        names.extend(str(row[0]) for row in rows if row and row[0])
    return tuple(dict.fromkeys(names)), readable


@contextmanager
def _read_database_copy(path: Path):
    # SQLite 的只读 WAL 连接仍可改写共享内存文件，因此读取操作使用已停止源数据库的临时副本。
    with TemporaryDirectory(prefix="akari-legacy-db-") as temporary:
        copied = Path(temporary) / path.name
        shutil.copy2(path, copied)
        wal = path.with_name(path.name + "-wal")
        if wal.is_file():
            shutil.copy2(wal, copied.with_name(copied.name + "-wal"))
        with sqlite3.connect(f"{copied.as_uri()}?mode=ro", uri=True) as conn:
            yield conn


def _target_root(project_root: Path, instance: Path | None) -> Path:
    if instance is not None:
        return instance.expanduser().resolve()
    return (project_root.parent / f"{project_root.name}-instance").resolve()


def _load_catalog(workspace_root: Path | None, *, offline: bool) -> engine.RegistryCatalog:
    roots: list[Path] = []
    if workspace_root is not None:
        roots.append(workspace_root)
    else:
        detected = engine.find_workspace_root(Path.cwd())
        if detected is not None:
            roots.append(detected)
    for root in roots:
        path = root / "registry.json"
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CliError(i18n.t("cli.migrate.error.registry_parse", path=path, error=exc)) from exc
        return engine.RegistryCatalog.from_payload(payload, source=str(path))
    try:
        return engine.RegistryCatalog.load(offline=offline)
    except CliError as exc:
        raise CliError(i18n.t("cli.migrate.error.registry_load", error=exc)) from exc


def _legacy_index(catalog: engine.RegistryCatalog) -> dict[str, str]:
    index: dict[str, str] = {}
    for entry in catalog.entries.values():
        if entry.kind != "module":
            continue
        for name in (*entry.provides_modules, *entry.legacy_module_map):
            key = _legacy_key(name)
            if key and key not in index:
                index[key] = entry.dist
    return index


def _dir_index(catalog: engine.RegistryCatalog) -> dict[str, str]:
    index: dict[str, str] = {}
    for entry in catalog.entries.values():
        if entry.kind != "module":
            continue
        for name in (entry.name, *entry.provides_modules, *entry.legacy_module_map):
            key = _legacy_key(name)
            if key and key not in index:
                index[key] = entry.dist
    return index


def _plan_migration(legacy: LegacyProject, index: dict[str, str], catalog: engine.RegistryCatalog) -> MigrationPlan:
    # 安装候选仅选取旧数据库 `module_status.load = 1` 的模块。若按 `modules/` 目录生成清单，
    # 会将未启用的官方模块连同大型依赖一并安装至新实例，也会混淆“未映射”与“未启用”2 类提示。
    known_adapters = {engine.canonical(entry.dist) for entry in catalog.entries.values() if entry.kind == "adapter"}
    core_entry = catalog.entries.get(engine.canonical("akari-bot-core"))
    builtin_keys = {_legacy_key(name) for name in legacy.builtin_modules}
    if core_entry is not None:
        builtin_keys.update(_legacy_key(name) for name in (*core_entry.provides_modules, *core_entry.legacy_module_map))
    dir_index = _dir_index(catalog)
    plan = MigrationPlan(status_readable=legacy.module_status_readable)
    for platform in legacy.adapters:
        dist = f"{ADAPTER_DIST_PREFIX}{platform}"
        plan.adapters.append(dist)
        if engine.canonical(dist) not in known_adapters:
            plan.missing_adapters.append(dist)
    for name in sorted(set(legacy.enabled_modules)):
        key = _legacy_key(name)
        if key in builtin_keys:
            plan.builtin_modules.append(name)
            continue
        dist = index.get(key)
        if dist:
            plan.modules.append((name, dist, i18n.t("cli.migrate.source.database")))
        else:
            plan.unmapped.append(name)
    enabled_keys = {_legacy_key(name) for name in legacy.enabled_modules}
    selected_dists = set(plan.module_dists)
    plan.skipped = sorted(
        name
        for name in legacy.module_dirs
        if _legacy_key(name) not in enabled_keys and dir_index.get(_legacy_key(name)) not in selected_dists
    )
    return plan


def _prepare_instance(
    root: Path, legacy: LegacyProject, *, workspace_root: Path | None, managed: bool, force: bool
) -> Instance:
    if (root / INSTANCE_META_FILENAME).is_file():
        instance = Instance(root)
        if instance.is_running():
            raise CliError(i18n.t("cli.migrate.error.running", path=root))
        console.print(i18n.t("cli.migrate.reuse_instance", path=root))
        return instance
    if root.exists() and any(root.iterdir()) and not force:
        raise CliError(i18n.t("cli.migrate.error.target_not_empty", path=root))
    created = Instance.create_dirs(root)
    meta = InstanceMeta.create(
        root,
        locale=legacy.locale,
        mode="workspace" if workspace_root else "installed",
        venv=DEFAULT_VENV if managed else "",
        workspace_root=str(workspace_root) if workspace_root else "",
    )
    meta.save()
    write_global_registry_config(root, overwrite=force)
    ok(i18n.t("cli.migrate.instance_created", root=root, count=len(created), locale=legacy.locale))
    return Instance(root)


def _copy_file(
    source: Path,
    target: Path,
    *,
    force: bool,
    dry_run: bool,
    tally: CopyTally,
    rel: str,
    compare: bool = True,
) -> None:
    _require_plain_target(target)
    if target.is_file():
        if compare and not force and target.read_bytes() == source.read_bytes():
            tally.unchanged.append(rel)
            return
        if not force:
            tally.kept.append(rel)
            return
    if dry_run:
        tally.copied.append(rel)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".migration.tmp")
    _require_plain_target(temporary)
    temporary.unlink(missing_ok=True)
    try:
        shutil.copy2(source, temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    tally.copied.append(rel)


def _require_plain_target(path: Path) -> None:
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise CliError(i18n.t("cli.migrate.error.symlink_target", path=path))
    if path.exists() and not path.is_file():
        raise CliError(i18n.t("cli.migrate.error.target_not_file", path=path))


def _copy_tree(source: Path, target: Path, *, force: bool, dry_run: bool, tally: CopyTally, rel: str) -> None:
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        relative_path = path.relative_to(source)
        if (
            path.name in IGNORED_COPY_FILENAMES
            or path.suffix == ".pyc"
            or any(part in IGNORED_COPY_DIRNAMES for part in relative_path.parts)
        ):
            continue
        relative = relative_path.as_posix()
        _copy_file(
            path,
            target / relative,
            force=force,
            dry_run=dry_run,
            tally=tally,
            rel=f"{rel}/{relative}",
        )


def _database_target(legacy: LegacyProject, instance: Instance, source: Path) -> Path:
    directory = (legacy.root / OLD_DATABASE_DIR).resolve()
    relative = source.relative_to(directory) if source.is_relative_to(directory) else Path("external") / source.name
    target = instance.root / OLD_DATABASE_DIR / relative
    _require_plain_target(target)
    same_file = target.exists() and source.exists() and target.samefile(source)
    if not target.resolve().is_relative_to(instance.root) or target.resolve() == source.resolve() or same_file:
        raise CliError(i18n.t("cli.migrate.error.database_target", path=target))
    return target


def _snapshot_database(source: Path, target: Path, *, force: bool, dry_run: bool, tally: CopyTally, rel: str) -> None:
    if target.exists() and not force:
        tally.kept.append(rel)
        return
    if dry_run:
        tally.copied.append(rel)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".migration.tmp")
    temporary.unlink(missing_ok=True)
    try:
        with _read_database_copy(source) as origin:
            with sqlite3.connect(temporary) as destination:
                origin.backup(destination)
        for suffix in ("-wal", "-shm"):
            target.with_name(target.name + suffix).unlink(missing_ok=True)
        temporary.replace(target)
    except (OSError, sqlite3.Error) as exc:
        raise CliError(i18n.t("cli.migrate.error.database_snapshot", path=source, error=exc)) from exc
    finally:
        temporary.unlink(missing_ok=True)
    tally.copied.append(rel)


def _check_existing_database(legacy: LegacyProject, instance: Instance, *, force: bool) -> bool:
    path = instance.config_dir / "config.toml"
    _require_plain_target(path)
    if force or not path.is_file():
        return True
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CliError(i18n.t("cli.migrate.error.target_config_invalid", path=path, error=exc)) from exc
    secret = document.get("secret") or {}
    if not isinstance(secret, Mapping):
        raise CliError(i18n.t("cli.migrate.error.database_conflict", path=path, expected="[secret]"))
    target = _sqlite_database_file(instance.root, str(secret.get("db_path") or ""))
    alias = target.exists() and any(source.exists() and target.samefile(source) for source in legacy.database_files)
    if not target.is_relative_to(instance.root) or target in legacy.database_files or alias:
        raise CliError(i18n.t("cli.migrate.error.database_target", path=target))
    source = legacy.database_file or _sqlite_database_file(legacy.root, legacy.db_path)
    expected = _database_target(legacy, instance, source)
    if target != expected:
        raise CliError(i18n.t("cli.migrate.error.database_conflict", path=target, expected=expected))
    return False


def _bind_database(legacy: LegacyProject, instance: Instance, *, dry_run: bool, required: bool) -> None:
    source = legacy.database_file or _sqlite_database_file(legacy.root, legacy.db_path)
    target = _database_target(legacy, instance, source)
    if dry_run or not required:
        return
    path = instance.config_dir / "config.toml"
    document = tomlkit.parse(path.read_text(encoding="utf-8"))
    if "secret" not in document:
        document["secret"] = tomlkit.table()
    query = legacy.db_path.partition("?")[2]
    document["secret"]["db_path"] = f"sqlite://{target.relative_to(instance.root).as_posix()}" + (
        f"?{query}" if query else ""
    )
    temporary = path.with_name(path.name + ".migration.tmp")
    _require_plain_target(temporary)
    temporary.unlink(missing_ok=True)
    temporary.write_text(tomlkit.dumps(document), encoding="utf-8")
    temporary.replace(path)


def _copy_payload(legacy: LegacyProject, instance: Instance, *, force: bool, dry_run: bool, log: MigrationLog) -> None:
    with _source_lock(legacy.root, required=not dry_run):
        _copy_locked_payload(legacy, instance, force=force, dry_run=dry_run, log=log)


def _copy_locked_payload(
    legacy: LegacyProject, instance: Instance, *, force: bool, dry_run: bool, log: MigrationLog
) -> None:
    _sqlite_database_file(legacy.root, legacy.db_path)
    facts = _read_config_facts(legacy.root)
    if facts.failures or facts.db_path != legacy.db_path or facts.locale != legacy.locale:
        raise CliError(i18n.t("cli.migrate.error.source_changed"))
    bind_required = _check_existing_database(legacy, instance, force=force)
    config = CopyTally(i18n.t("cli.migrate.tally.config"))
    log.tallies.append(config)
    for path in legacy.config_files:
        _copy_file(
            path,
            instance.config_dir / path.name,
            force=force,
            dry_run=dry_run,
            tally=config,
            rel=f"config/{path.name}",
        )

    database = CopyTally(i18n.t("cli.migrate.tally.database"))
    log.tallies.append(database)
    for path in legacy.database_files:
        target = _database_target(legacy, instance, path)
        _snapshot_database(
            path,
            target,
            force=force,
            dry_run=dry_run,
            tally=database,
            rel=target.relative_to(instance.root).as_posix(),
        )
    _bind_database(legacy, instance, dry_run=dry_run, required=bind_required)

    runtime = CopyTally(i18n.t("cli.migrate.tally.runtime"))
    log.tallies.append(runtime)
    data = legacy.root / "data"
    if data.is_dir():
        _copy_tree(data, instance.root / "data", force=force, dry_run=dry_run, tally=runtime, rel="data")
    for source_rel, target_rel in ASSET_MOVES:
        source = legacy.root / source_rel
        if not source.exists():
            runtime.missing.append(source_rel)
            continue
        target = instance.root / target_rel
        if source.is_dir():
            _copy_tree(source, target, force=False, dry_run=dry_run, tally=runtime, rel=target_rel)
        else:
            _copy_file(source, target, force=False, dry_run=dry_run, tally=runtime, rel=target_rel)

    for name in legacy.module_dirs:
        source = legacy.root / OLD_MODULES_DIR / name / "data"
        if source.is_dir():
            target_rel = f"data/module/{name}"
            _copy_tree(source, instance.root / target_rel, force=force, dry_run=dry_run, tally=runtime, rel=target_rel)


def _resolve_target(name: str, *, kind: str, workspace_root: Path | None) -> engine.InstallTarget:
    try:
        return engine.resolve_target(name, workspace_root=workspace_root, dist=name, kind=kind)
    except CliError as exc:
        raise CliError(i18n.t("cli.migrate.error.resolve", name=name, error=exc)) from exc


def _batch_api_compatible(
    instance: Instance, targets: list[engine.InstallTarget], installed: Mapping[str, Any]
) -> bool:
    # 待安装集合包含 core 时，安装完成后 core 会切换至新版本，因此跳过安装前的 API 兼容性检查。
    if engine.CORE_DIST not in installed or any(engine.canonical(t.dist) == engine.CORE_DIST for t in targets):
        return True
    api_version = instance.api_version()
    if api_version is None:
        return True
    for target in targets:
        if not target.requires_core_api:
            continue
        try:
            specifier = SpecifierSet(target.requires_core_api)
        except InvalidSpecifier:
            continue
        if not specifier.contains(str(api_version)):
            return False
    return True


def _install_individually(
    instance: Instance,
    pending: list[engine.InstallTarget],
    *,
    force: bool,
    dry_run: bool,
    verbose: bool,
    log: MigrationLog,
) -> None:
    for target in pending:
        try:
            install_package(instance, target, force=force, dry_run=dry_run, verbose=verbose)
            log.installed.append(target.dist)
        except typer.Exit as exc:
            # 安装流程失败时会自行回滚并以非零退出码退出，迁移流程继续执行。失败项记录至报告，便于人工重试。
            log.install_failed.append((target.dist, i18n.t("cli.migrate.report.install_exit_code", code=exc.exit_code)))
            warn(i18n.t("cli.migrate.install_failed", dist=target.dist))


def _install_batch(
    instance: Instance,
    pending: list[engine.InstallTarget],
    *,
    installed: Mapping[str, Any],
    force: bool,
    verbose: bool,
    log: MigrationLog,
) -> bool:
    if not force and not _batch_api_compatible(instance, pending, installed):
        return False
    specs = list(dict.fromkeys(spec for target in pending for spec in target.specs))
    runner = engine.CommandRunner(dry_run=False, verbose=verbose)
    try:
        runner.run_checked(
            engine.install_argv(instance.python, specs),
            what=i18n.t("cli.migrate.what_install_batch", count=len(pending)),
            env=engine.uv_environment(instance),
            stream=True,
        )
    except CliError as exc:
        warn(i18n.t("cli.migrate.batch_install_fallback", error=exc))
        return False
    instance.invalidate()
    dists = [target.dist for target in pending]
    failed: set[str] = set()
    try:
        engine.config_sync_many(instance, dists)
    except CliError as exc:
        warn(i18n.t("cli.migrate.batch_config_sync_fallback", error=exc))
        for target in pending:
            try:
                engine.config_sync(instance, target.dist)
            except CliError as item_exc:
                failed.add(target.dist)
                log.install_failed.append((target.dist, str(item_exc)))
                warn(str(item_exc))
    for target in pending:
        if target.dist not in failed:
            log.installed.append(target.dist)
    return True


def _install_packages(
    instance: Instance,
    targets: list[tuple[str, str]],
    *,
    workspace_root: Path | None,
    force: bool,
    dry_run: bool,
    verbose: bool,
    log: MigrationLog,
) -> None:
    installed: Mapping[str, Any] = {}
    if not force:
        try:
            installed = instance.installed()
        except CliError:
            installed = {}
    pending: list[engine.InstallTarget] = []
    for kind, dist in targets:
        try:
            target = _resolve_target(dist, kind=kind, workspace_root=workspace_root)
        except CliError as exc:
            log.install_failed.append((dist, str(exc)))
            warn(i18n.t("cli.migrate.resolve_failed", dist=dist, error=exc))
            continue
        if not force and engine.canonical(target.dist) in installed:
            # `install_skipped` 条目会直接写入迁移报告，此处附带状态说明。
            log.install_skipped.append(i18n.t("cli.migrate.report.already_installed_item", dist=target.dist))
            ok(i18n.t("cli.migrate.already_installed", dist=target.dist))
            continue
        pending.append(target)
    if not pending:
        return
    if (
        not dry_run
        and len(pending) > 1
        and _install_batch(instance, pending, installed=installed, force=force, verbose=verbose, log=log)
    ):
        return
    _install_individually(instance, pending, force=force, dry_run=dry_run, verbose=verbose, log=log)


def _convert_database(instance: Instance, legacy: LegacyProject, *, log: MigrationLog) -> None:
    if legacy.db_path and not legacy.db_path.startswith("sqlite"):
        log.db_result = i18n.t("cli.migrate.db.non_sqlite", path=legacy.db_path)
        log.db_status = "skipped"
        return
    if not instance.python_exists:
        log.db_result = i18n.t("cli.migrate.db.no_python")
        log.db_status = "skipped"
        return
    try:
        proc = instance.run_core_capture("db", "upgrade", "--json", timeout=None)
    except CliError as exc:
        log.db_result = i18n.t("cli.migrate.db.skipped", error=exc)
        log.db_status = "skipped"
        return
    if proc.returncode != 0:
        log.db_result = explain_process_failure(proc, i18n.t("cli.migrate.db.convert_failed"))
        log.db_status = "failed"
        warn(log.db_result)
        return
    applied = 0
    try:
        payload = extract_json(proc.stdout or "")
    except CliError:
        payload = None
    if isinstance(payload, Mapping) and isinstance(payload.get("applied"), list):
        applied = len(payload["applied"])
    log.db_result = i18n.t("cli.migrate.db.done", applied=applied)
    log.db_status = "done"
    ok(log.db_result)


def _adapter_config_enabled(path: Path) -> bool:
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    for table, value in document.items():
        if table.startswith("bot_") and not table.endswith("_secret") and isinstance(value, Mapping):
            if value.get("enable") is True:
                return True
    return False


def _scan_placeholders(instance: Instance, log: MigrationLog) -> None:
    counts: dict[str, int] = {}
    for path in sorted(instance.config_dir.glob("*.toml")):
        count = engine.count_placeholders([path])
        if count:
            counts[path.name] = count
            log.placeholders.append((f"config/{path.name}", count))
    log.credential_files = sorted(
        name for name in counts if name.startswith("bot_") and _adapter_config_enabled(instance.config_dir / name)
    )


def _render_report(
    legacy: LegacyProject, instance: Instance, plan: MigrationPlan, log: MigrationLog, *, dry_run: bool
) -> str:
    lines: list[str] = [
        i18n.t("cli.migrate.report.title"),
        "",
        i18n.t("cli.migrate.report.generated_at", time=now_iso()),
        i18n.t("cli.migrate.report.old_project", path=legacy.root),
        i18n.t("cli.migrate.report.new_instance", path=instance.root),
        i18n.t("cli.migrate.report.mode", mode=i18n.t(f"cli.migrate.report.mode_{'dry_run' if dry_run else 'real'}")),
        "",
        i18n.t("cli.migrate.report.copy_heading"),
        "",
        i18n.t("cli.migrate.report.copy_header"),
        i18n.t("cli.migrate.report.copy_sep"),
    ]
    for tally in log.tallies:
        lines.append(
            i18n.t(
                "cli.migrate.report.copy_row",
                name=tally.name,
                copied=len(tally.copied),
                unchanged=len(tally.unchanged),
                kept=len(tally.kept),
                missing=len(tally.missing),
            )
        )
    lines += ["", i18n.t("cli.migrate.report.modules_heading"), ""]
    if plan.modules:
        lines += [i18n.t("cli.migrate.report.modules_header"), i18n.t("cli.migrate.report.modules_sep")]
        for name, dist, source in plan.modules:
            lines.append(i18n.t("cli.migrate.report.modules_row", name=name, dist=dist, source=source))
        lines += ["", i18n.t("cli.migrate.report.modules_note")]
    else:
        lines.append(i18n.t("cli.migrate.report.no_modules"))
    if plan.skipped:
        items = i18n.t("cli.common.list_separator").join(f"`{name}`" for name in plan.skipped)
        lines += ["", i18n.t("cli.migrate.report.skipped", items=items)]
    lines += ["", i18n.t("cli.migrate.report.adapters_heading"), ""]
    if plan.adapters:
        for dist in plan.adapters:
            note = i18n.t("cli.migrate.report.adapter_missing") if dist in plan.missing_adapters else ""
            lines.append(i18n.t("cli.migrate.report.adapter_item", dist=dist, note=note))
    else:
        lines.append(i18n.t("cli.migrate.report.no_adapters"))
    lines += ["", i18n.t("cli.migrate.report.install_heading"), ""]
    if log.installed:
        items = i18n.t("cli.common.list_separator").join(f"`{dist}`" for dist in log.installed)
        lines.append(i18n.t("cli.migrate.report.installed", items=items))
    if log.install_skipped:
        items = i18n.t("cli.common.list_separator").join(f"`{item}`" for item in log.install_skipped)
        lines.append(i18n.t("cli.migrate.report.install_skipped", items=items))
    if log.install_planned:
        items = i18n.t("cli.common.list_separator").join(f"`{item}`" for item in log.install_planned)
        key = (
            "cli.migrate.report.install_planned_dry_run"
            if log.install_skip_reason == "dry_run"
            else "cli.migrate.report.install_deferred_skip"
        )
        lines.append(i18n.t(key, items=items))
    if log.install_failed:
        for dist, reason in log.install_failed:
            lines.append(i18n.t("cli.migrate.report.install_failed_item", dist=dist, reason=reason))
    if not (log.installed or log.install_skipped or log.install_planned or log.install_failed):
        lines.append(i18n.t("cli.migrate.report.nothing_installed"))
    lines += [
        "",
        i18n.t("cli.migrate.report.db_result", result=log.db_result or i18n.t("cli.migrate.db.not_run")),
        "",
        i18n.t("cli.migrate.report.manual_heading"),
        "",
    ]
    manual: list[str] = []
    if not plan.status_readable:
        # 数据库无法读取时无法确认已启用模块，此时将目录清单列入报告待人工核对。
        manual.append(i18n.t("cli.migrate.report.manual_status_unreadable"))
    if plan.unmapped:
        items = i18n.t("cli.common.list_separator").join(f"`{name}`" for name in plan.unmapped)
        manual.append(i18n.t("cli.migrate.report.manual_unmapped", items=items))
    if plan.missing_adapters:
        items = i18n.t("cli.common.list_separator").join(f"`{dist}`" for dist in plan.missing_adapters)
        manual.append(i18n.t("cli.migrate.report.manual_missing_adapters", items=items))
    if log.install_failed:
        items = i18n.t("cli.common.list_separator").join(f"`{dist}`" for dist, _ in log.install_failed)
        manual.append(i18n.t("cli.migrate.report.manual_install_failed", items=items))
    if log.credential_files:
        items = i18n.t("cli.common.list_separator").join(f"`config/{name}`" for name in log.credential_files)
        manual.append(i18n.t("cli.migrate.report.manual_credentials", items=items))
    if log.placeholders:
        total = sum(count for _, count in log.placeholders)
        items = i18n.t("cli.common.list_separator").join(f"`{path}`" for path, _ in log.placeholders)
        manual.append(i18n.t("cli.migrate.report.manual_placeholders", total=total, items=items))
    if legacy.config_failures:
        items = i18n.t("cli.common.list_separator").join(f"`{name}`" for name in legacy.config_failures)
        manual.append(i18n.t("cli.migrate.report.manual_config_failures", items=items))
    if log.database_note:
        manual.append(log.database_note)
    if log.db_status in ("skipped", "failed"):
        manual.append(i18n.t("cli.migrate.report.manual_db_result", result=log.db_result))
    if manual:
        lines += [i18n.t("cli.migrate.report.manual_item", item=item) for item in manual]
    else:
        lines.append(i18n.t("cli.migrate.report.manual_none"))
    lines += [
        "",
        i18n.t("cli.migrate.report.multi_heading"),
        "",
        i18n.t("cli.migrate.report.multi_note"),
        "",
    ]
    return "\n".join(lines)


def _print_plan(legacy: LegacyProject, target: Path, plan: MigrationPlan) -> None:
    table = Table(title=i18n.t("cli.migrate.plan.title"), show_header=False, padding=(0, 2))
    table.add_row(i18n.t("cli.migrate.plan.old"), str(legacy.root))
    table.add_row(i18n.t("cli.migrate.plan.new"), str(target))
    separator = i18n.t("cli.common.list_separator")
    none = i18n.t("cli.migrate.none")
    table.add_row(i18n.t("cli.migrate.plan.adapters"), separator.join(plan.adapters) or none)
    table.add_row(i18n.t("cli.migrate.plan.modules"), separator.join(plan.module_dists) or none)
    table.add_row(i18n.t("cli.migrate.plan.skipped"), separator.join(plan.skipped) or none)
    table.add_row(i18n.t("cli.migrate.plan.unmapped"), separator.join(plan.unmapped) or none)
    console.print(table)


@app.command("legacy", help=i18n.t("cli.migrate.legacy.help"))
def legacy(
    project: Annotated[Path, typer.Argument(help=i18n.t("cli.migrate.legacy.arg_project"))],
    instance: Annotated[
        Path | None,
        typer.Option("--instance", "-I", help=i18n.t("cli.migrate.legacy.option_instance")),
    ] = None,
    workspace_root: Annotated[
        Path | None,
        typer.Option("--workspace-root", "--dev", help=i18n.t("cli.migrate.legacy.option_workspace_root")),
    ] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help=i18n.t("cli.migrate.legacy.option_dry_run"))] = False,
    skip_install: Annotated[
        bool, typer.Option("--skip-install", help=i18n.t("cli.migrate.legacy.option_skip_install"))
    ] = False,
    no_venv: Annotated[bool, typer.Option("--no-venv", help=i18n.t("cli.migrate.legacy.option_no_venv"))] = False,
    force: Annotated[bool, typer.Option("--force", help=i18n.t("cli.migrate.legacy.option_force"))] = False,
    offline: Annotated[bool, typer.Option("--offline", help=i18n.t("cli.migrate.legacy.option_offline"))] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help=i18n.t("cli.migrate.legacy.option_verbose"))] = False,
) -> None:
    """将旧版项目迁移为新实例，依次迁移配置与数据、安装映射后的适配器与模块并转换数据库版本。

    旧项目目录全程只读。迁移过程具备幂等性，已完成的步骤会自动跳过。迁移报告输出至新实例根目录的
    ``migration-report.md``。
    """
    root = project.expanduser().resolve()
    step(1, 6, i18n.t("cli.migrate.step.inspect"))
    try:
        legacy_project = _inspect(root, dry_run=dry_run)
    except CliError as exc:
        fail(str(exc))
    ok(
        i18n.t(
            "cli.migrate.inspected",
            root=root,
            configs=len(legacy_project.config_files),
            databases=len(legacy_project.database_files),
            modules=len(legacy_project.module_dirs),
            enabled=len(legacy_project.enabled_modules),
        )
    )
    for failure in legacy_project.config_failures:
        warn(i18n.t("cli.migrate.config_failure", error=failure))

    target = _target_root(root, instance)
    if target == root or target.is_relative_to(root):
        fail(i18n.t("cli.migrate.error.target_inside", path=target))
    if workspace_root is not None:
        workspace_root = workspace_root.expanduser().resolve()
        if not (workspace_root / "packages").is_dir():
            fail(i18n.t("cli.migrate.error.not_workspace", path=workspace_root))

    step(2, 6, i18n.t("cli.migrate.step.mapping"))
    try:
        catalog = _load_catalog(workspace_root, offline=offline)
    except CliError as exc:
        fail(str(exc))
    index = _legacy_index(catalog)
    if not index:
        fail(i18n.t("cli.migrate.error.no_mapping"))
    plan = _plan_migration(legacy_project, index, catalog)
    _print_plan(legacy_project, target, plan)
    if plan.unmapped:
        unmapped = i18n.t("cli.common.list_separator").join(plan.unmapped)
        warn(i18n.t("cli.migrate.unmapped", modules=unmapped))

    managed = not no_venv
    log = MigrationLog()
    if dry_run:
        instance = Instance.detached(
            target,
            locale=legacy_project.locale,
            venv=DEFAULT_VENV if managed else "",
            workspace_root=str(workspace_root) if workspace_root else "",
            mode="workspace" if workspace_root else "installed",
        )
        console.print(i18n.t("cli.migrate.dry_run_create", path=target))
    else:
        step(3, 6, i18n.t("cli.migrate.step.create"))
        try:
            instance = _prepare_instance(
                target, legacy_project, workspace_root=workspace_root, managed=managed, force=force
            )
        except CliError as exc:
            fail(str(exc))

    step(4, 6, i18n.t("cli.migrate.step.copy"))
    try:
        _copy_payload(legacy_project, instance, force=force, dry_run=dry_run, log=log)
    except (CliError, OSError, tomlkit.exceptions.ParseError) as exc:
        fail(str(exc))
    for tally in log.tallies:
        console.print(
            i18n.t(
                "cli.migrate.copy_line",
                name=tally.name,
                copied=len(tally.copied),
                unchanged=len(tally.unchanged),
                kept=len(tally.kept),
            )
        )

    step(5, 6, i18n.t("cli.migrate.step.install"))
    missing_adapters = set(plan.missing_adapters)
    targets: list[tuple[str, str]] = [("core", "akari-bot-core")]
    targets.extend(("adapter", dist) for dist in plan.adapters if dist not in missing_adapters)
    targets.extend(("module", dist) for dist in plan.module_dists)
    if dry_run or skip_install:
        reason = "dry-run" if dry_run else "--skip-install"
        console.print(i18n.t("cli.migrate.skip_install", reason=reason, count=len(targets)))
        log.install_planned.extend(dist for _, dist in targets)
        log.install_skip_reason = "dry_run" if dry_run else "skip_install"
    else:
        if managed and not instance.venv_dir.exists():
            runner = engine.CommandRunner(dry_run=False, verbose=verbose)
            try:
                runner.run_checked(
                    engine.create_venv_argv(instance.venv_dir, python=str(system_python())),
                    what=i18n.t("cli.venv_engine.what_create_venv"),
                    env=engine.uv_environment(instance),
                )
            except CliError as exc:
                fail(i18n.t("cli.migrate.venv_failed", error=exc))
        _install_packages(
            instance,
            targets,
            workspace_root=workspace_root,
            force=force,
            dry_run=False,
            verbose=verbose,
            log=log,
        )

    if dry_run:
        log.db_result = i18n.t("cli.migrate.db.not_run_dry_run")
        log.db_status = "none"
    elif skip_install:
        log.db_result = i18n.t("cli.migrate.db.not_run_skip_install")
        log.db_status = "skipped"
        _scan_placeholders(instance, log)
    else:
        _convert_database(instance, legacy_project, log=log)
        _scan_placeholders(instance, log)

    report = _render_report(legacy_project, instance, plan, log, dry_run=dry_run)
    step(6, 6, i18n.t("cli.migrate.step.report"))
    if dry_run:
        console.print(Markdown(report))
        console.print(i18n.t("cli.migrate.dry_run_no_write"))
        return
    report_path = instance.root / "migration-report.md"
    _require_plain_target(report_path)
    report_path.write_text(report, encoding="utf-8")
    ok(i18n.t("cli.migrate.report_written", path=report_path))
    if log.install_failed or plan.unmapped or plan.missing_adapters or not plan.status_readable:
        console.print(i18n.t("cli.migrate.next_steps_manual"))
    else:
        console.print(i18n.t("cli.migrate.next_steps", path=instance.root))
