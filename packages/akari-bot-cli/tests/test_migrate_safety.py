import json
import sqlite3
import tempfile
import tomllib
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from akaribot.cli import i18n
from akaribot.cli.commands import migrate
from akaribot.cli.instance import CliError, Instance, InstanceMeta
from akaribot.cli.venv import RegistryCatalog, RegistryEntry
from akaribot.testing import Tester, func_case


def _legacy(root: Path, *, database: Path | None = None, link: str | None = None):
    root = root.resolve()
    for name in ("core", "modules", "config", "database"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "bot.py").touch()
    (root / ".bot.lock").touch()
    database = database or root / "database" / "save.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE module_status (module_name TEXT, load INTEGER)")
        connection.execute("INSERT INTO module_status VALUES ('dice', 1)")
        connection.execute("CREATE TABLE marker (value TEXT)")
        connection.execute("INSERT INTO marker VALUES ('source')")
    config = 'default_locale = "en_us"\nconfig_version = 6\n[config]\n[secret]\n'
    config += "db_path = " + json.dumps(link or f"sqlite://{database}") + "\n"
    (root / "config" / "config.toml").write_text(config, encoding="utf-8")
    return root


def _contents(root: Path):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _instance(root: Path):
    Instance.create_dirs(root)
    InstanceMeta.create(root, venv="").save()
    return Instance(root)


def _copy(legacy: migrate.LegacyProject, instance: Instance, *, force: bool = False, dry_run: bool = False):
    log = migrate.MigrationLog()
    migrate._copy_payload(legacy, instance, force=force, dry_run=dry_run, log=log)
    return log


def _target_database(instance: Instance):
    config = tomllib.loads((instance.config_dir / "config.toml").read_text(encoding="utf-8"))
    return migrate._sqlite_database_file(instance.root, config["secret"]["db_path"])


def _catalog():
    entry = RegistryEntry(name="dice", dist="akari-bot-module-dice", kind="module", provides_modules=("dice",))
    return RegistryCatalog(entries={entry.dist: entry})


def _test_top_level_locale_and_secret_database():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        legacy = migrate._inspect(root)
        return legacy.locale == "en_us" and legacy.database_file == root / "database" / "save.db"


def _test_current_data_and_historical_fallback():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        contents = {
            "data/private/default/state.txt": "private",
            "data/filter_words/custom.txt": "filter",
            "data/url_audit/allowlist/user.txt": "current",
            "data/retired/accounts.json": "retired",
            "data/union_merge_logs/log.json": "union",
            "assets/url_audit/allowlist/user.txt": "historical",
            "assets/private/default/extra.txt": "extra",
            "modules/dice/data/state.txt": "module",
            "modules/dice/__init__.py": "",
        }
        for name, value in contents.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8")
        before = _contents(root)
        instance = _instance(Path(temporary) / "new")
        _copy(migrate._inspect(root), instance, force=True)
        copied = _contents(instance.root)
        return (
            all(copied[Path(name)].decode() == value for name, value in contents.items() if name.startswith("data/"))
            and copied[Path("data/private/default/extra.txt")] == b"extra"
            and copied[Path("data/module/dice/state.txt")] == b"module"
            and before == _contents(root)
        )


def _test_wal_snapshot_keeps_source_files_unchanged():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        database = root / "database" / "save.db"
        with sqlite3.connect(database) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA wal_autocheckpoint=0")
            connection.execute("INSERT INTO marker VALUES ('wal')")
            connection.commit()
            before = _contents(root)
            instance = _instance(Path(temporary) / "new")
            _copy(migrate._inspect(root), instance)
            with sqlite3.connect(_target_database(instance)) as destination:
                rows = destination.execute("SELECT value FROM marker ORDER BY rowid").fetchall()
            return rows == [("source",), ("wal",)] and before == _contents(root)


def _test_absolute_database_isolated_before_upgrade():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        before = _contents(root)
        instance = _instance(Path(temporary) / "new")
        _copy(migrate._inspect(root), instance)
        completed = instance.run_core_capture(
            "db", "upgrade", "--package", "akari-bot-core", "--json", AKARI_CONFIG_PATH=str(instance.config_dir)
        )
        with sqlite3.connect(_target_database(instance)) as destination:
            migrated = destination.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        return completed.returncode == 0 and migrated > 0 and before == _contents(root)


def _test_custom_external_sqlite_file_is_copied():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        database = Path(temporary) / "shared" / "custom.sqlite"
        root = _legacy(Path(temporary) / "old", database=database)
        before = database.read_bytes()
        instance = _instance(Path(temporary) / "new")
        _copy(migrate._inspect(root), instance)
        target = _target_database(instance)
        with sqlite3.connect(target) as destination:
            destination.execute("INSERT INTO marker VALUES ('target')")
        return target == instance.root / "database/external/custom.sqlite" and database.read_bytes() == before


def _test_external_backend_rejected_before_writes():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old", link="mysql://user:secret@db.example/source")
        target = Path(temporary) / "new"
        before = _contents(root)
        with patch.object(migrate, "_load_catalog") as catalog, patch.object(migrate, "_install_packages") as install:
            result = CliRunner().invoke(migrate.app, [str(root), "--instance", str(target)])
        return (
            result.exit_code != 0
            and not target.exists()
            and not catalog.called
            and not install.called
            and (before == _contents(root))
        )


def _test_running_source_rejected_before_writes():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        target = Path(temporary) / "new"
        with patch.object(Instance, "is_running", return_value=True), patch.object(migrate, "_load_catalog") as catalog:
            result = CliRunner().invoke(migrate.app, [str(root), "--instance", str(target)])
        return result.exit_code != 0 and not target.exists() and not catalog.called


def _test_skip_install_does_not_upgrade():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        target = Path(temporary) / "new"
        with (
            patch.object(migrate, "_load_catalog", return_value=_catalog()),
            patch.object(migrate, "_convert_database") as upgrade,
            patch.object(migrate, "_install_packages") as install,
        ):
            result = CliRunner().invoke(migrate.app, [str(root), "--instance", str(target), "--skip-install"])
        return (
            result.exit_code == 0
            and not upgrade.called
            and not install.called
            and (_target_database(Instance(target)).is_relative_to(target.resolve()))
        )


def _test_dry_run_is_read_only():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        target = Path(temporary) / "new"
        before = _contents(root)
        with patch.object(migrate, "_load_catalog", return_value=_catalog()):
            result = CliRunner().invoke(migrate.app, [str(root), "--instance", str(target), "--dry-run"])
        return result.exit_code == 0 and not target.exists() and before == _contents(root)


def _test_existing_target_database_is_preserved():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        legacy = migrate._inspect(root)
        instance = _instance(Path(temporary) / "new")
        _copy(legacy, instance)
        database = _target_database(instance)
        with sqlite3.connect(database) as destination:
            destination.execute("INSERT INTO marker VALUES ('target')")
        _copy(legacy, instance)
        with sqlite3.connect(database) as destination:
            rows = destination.execute("SELECT value FROM marker ORDER BY rowid").fetchall()
        return rows == [("source",), ("target",)]


def _test_database_symlink_to_source_is_rejected():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        instance = _instance(Path(temporary) / "new")
        target = instance.root / "database" / "save.db"
        try:
            target.symlink_to(root / "database" / "save.db")
        except OSError:
            return True
        try:
            _copy(migrate._inspect(root), instance)
        except CliError:
            return True
        return False


def _test_source_lock_held_during_snapshot():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        legacy = migrate._inspect(root)
        instance = _instance(Path(temporary) / "new")
        snapshot = migrate._snapshot_database
        held = []

        def observe(*args, **kwargs):
            held.append(Instance.detached(root).is_running())
            return snapshot(*args, **kwargs)

        with patch.object(migrate, "_snapshot_database", side_effect=observe):
            _copy(legacy, instance)
        return held == [True] and not Instance.detached(root).is_running()


def _test_missing_source_lock_does_not_create_files():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        (root / ".bot.lock").unlink()
        before = _contents(root)
        target = Path(temporary) / "new"
        result = CliRunner().invoke(migrate.app, [str(root), "--instance", str(target)])
        return result.exit_code != 0 and not target.exists() and before == _contents(root)


def _test_target_configuration_database_preserved():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        legacy = migrate._inspect(root)
        instance = _instance(Path(temporary) / "new")
        _copy(legacy, instance)
        config = instance.config_dir / "config.toml"
        before = config.read_bytes()
        _copy(legacy, instance)
        return config.read_bytes() == before


def _test_conflicting_target_database_rejected_before_copy():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        legacy = migrate._inspect(root)
        instance = _instance(Path(temporary) / "new")
        (instance.config_dir / "config.toml").write_text(
            '[secret]\ndb_path = "sqlite://database/custom.db"\n', encoding="utf-8"
        )
        before = _contents(instance.root)
        try:
            _copy(legacy, instance)
        except CliError:
            return before == _contents(instance.root)
        return False


def _test_target_data_symlink_cannot_write_source():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        path = root / "data" / "private" / "state.txt"
        path.parent.mkdir(parents=True)
        path.write_text("source", encoding="utf-8")
        legacy = migrate._inspect(root)
        instance = _instance(Path(temporary) / "new")
        try:
            (instance.root / "data" / "private").symlink_to(path.parent, target_is_directory=True)
        except OSError:
            return True
        before = _contents(root)
        try:
            _copy(legacy, instance, force=True)
        except CliError:
            return before == _contents(root)
        return False


def _test_target_database_hardlink_cannot_modify_source():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        instance = _instance(Path(temporary) / "new")
        source = root / "database" / "save.db"
        target = instance.root / "database" / "save.db"
        try:
            target.hardlink_to(source)
        except OSError:
            return True
        before = _contents(root)
        try:
            _copy(migrate._inspect(root), instance)
        except CliError:
            return before == _contents(root)
        return False


def _test_duplicate_backup_config_skipped_and_cannot_override():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        (root / "config" / "bot_matrix.toml").write_text(
            '[bot_matrix]\nenable = true\n[bot_matrix_secret]\ntoken = "a"\n',
            encoding="utf-8",
        )
        (root / "config" / "bot_matrix_.toml").write_text(
            '[bot_matrix]\nenable = false\n[bot_matrix_secret]\ntoken = "old"\n',
            encoding="utf-8",
        )
        legacy = migrate._inspect(root)
        instance = _instance(Path(temporary) / "new")
        _copy(legacy, instance)
        return (
            legacy.adapters == ("matrix",)
            and (instance.config_dir / "bot_matrix.toml").is_file()
            and not (instance.config_dir / "bot_matrix_.toml").exists()
        )


def _test_matrix_store_fallback_and_ignored_junk_files():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        files = {
            "matrix_store/next_batch.txt": "root-batch",
            "assets/i18n_cache/old.db": "stale-i18n",
            "data/.DS_Store": "junk",
            "data/private/default/__pycache__/a.pyc": "bytecode",
            "data/private/default/keep.txt": "ok",
        }
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        instance = _instance(Path(temporary) / "new")
        _copy(migrate._inspect(root), instance, force=True)
        copied = _contents(instance.root)
        return (
            copied.get(Path("data/private/matrix/matrix_store/next_batch.txt")) == b"root-batch"
            and copied.get(Path("data/private/default/keep.txt")) == b"ok"
            and not any(p.parts[:2] == ("data", "i18n_cache") for p in copied)
            and Path("data/.DS_Store") not in copied
            and not any(p.suffix == ".pyc" for p in copied)
        )


def _test_inspect_detects_builtin_core_modules():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        target = root / "modules" / "core" / "common_tools" / "help.py"
        target.parent.mkdir(parents=True)
        target.write_text(
            'from x import module\nhelp_mod = module("help")\nabout = module(module_name="about")\n', encoding="utf-8"
        )
        legacy = migrate._inspect(root)
        return legacy.builtin_modules == ("about", "help")


def _test_scan_placeholders_only_flags_enabled_adapters():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        instance = _instance(Path(temporary) / "new")
        (instance.config_dir / "bot_telegram.toml").write_text(
            '[bot_telegram]\nenable = true\n[bot_telegram_secret]\ntoken = "<Replace me with str value>"\n',
            encoding="utf-8",
        )
        (instance.config_dir / "bot_matrix.toml").write_text(
            '[bot_matrix]\nenable = false\n[bot_matrix_secret]\ntoken = "<Replace me with str value>"\n',
            encoding="utf-8",
        )
        log = migrate.MigrationLog()
        migrate._scan_placeholders(instance, log)
        return log.credential_files == ["bot_telegram.toml"] and len(log.placeholders) == 2


def _test_dry_run_report_skips_missing_adapter_and_uses_planned_label():
    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        root = _legacy(Path(temporary) / "old")
        (root / "config" / "bot_api.toml").write_text("[bot_api]\nenable = true\n", encoding="utf-8")
        target = Path(temporary) / "new"
        captured: list[list[tuple[str, str]]] = []

        def fake_install(_instance, targets, **_kwargs):
            captured.append(list(targets))

        with (
            patch.object(migrate, "_load_catalog", return_value=_catalog()),
            patch.object(migrate, "_install_packages", side_effect=fake_install),
            patch.object(migrate, "_convert_database"),
        ):
            dry_result = CliRunner().invoke(migrate.app, [str(root), "--instance", str(target), "--dry-run"])
            real_result = CliRunner().invoke(migrate.app, [str(root), "--instance", str(target), "--no-venv"])
        report_text = (
            (target / "migration-report.md").read_text(encoding="utf-8")
            if (target / "migration-report.md").is_file()
            else ""
        )
        # Rich Markdown 会将列表项前缀 `- ` 渲染为项目符号，断言仅核对正文片段。
        planned_label = (
            i18n.t("cli.migrate.report.install_planned_dry_run", items="__items__")
            .split("__items__", 1)[0]
            .lstrip("- ")
        )
        installed_skip_label = (
            i18n.t("cli.migrate.report.install_skipped", items="__items__").split("__items__", 1)[0].lstrip("- ")
        )
        return (
            dry_result.exit_code == 0
            and planned_label in dry_result.output
            and installed_skip_label not in dry_result.output
            and real_result.exit_code == 0
            and len(captured) == 1
            and all(dist != "akari-bot-adapter-api" for _, dist in captured[0])
            and "akari-bot-adapter-api" in report_text
        )


def _test_install_packages_batches_and_deduplicates_specs():
    from akaribot.cli import venv as venv_engine

    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        instance = _instance(Path(temporary) / "new")
        log = migrate.MigrationLog()
        resolved = {
            "akari-bot-core": venv_engine.InstallTarget(
                dist="akari-bot-core", specs=("--editable=/ws/core",), source="workspace"
            ),
            "akari-bot-module-dice": venv_engine.InstallTarget(
                dist="akari-bot-module-dice",
                specs=("--editable=/ws/core", "--editable=/ws/dice"),
                source="workspace",
            ),
        }
        install_calls: list[list[str]] = []
        sync_calls: list[list[str]] = []

        class _Runner:
            def __init__(self, **_kwargs):
                pass

            def run_checked(self, argv, **_kwargs):
                install_calls.append(list(argv))

        with (
            patch.object(instance, "installed", return_value={}),
            patch.object(migrate, "_resolve_target", side_effect=lambda name, **_kw: resolved[name]),
            patch.object(venv_engine, "CommandRunner", _Runner),
            patch.object(
                venv_engine, "config_sync_many", side_effect=lambda _inst, dists: sync_calls.append(list(dists))
            ),
            patch.object(migrate, "install_package") as single_install,
        ):
            migrate._install_packages(
                instance,
                [("core", "akari-bot-core"), ("module", "akari-bot-module-dice")],
                workspace_root=Path("/ws"),
                force=False,
                dry_run=False,
                verbose=False,
                log=log,
            )
        return (
            len(install_calls) == 1
            and install_calls[0][-2:] == ["--editable=/ws/core", "--editable=/ws/dice"]
            and sync_calls == [["akari-bot-core", "akari-bot-module-dice"]]
            and not single_install.called
            and log.installed == ["akari-bot-core", "akari-bot-module-dice"]
            and log.install_failed == []
        )


def _test_install_packages_batch_install_failure_falls_back():
    from akaribot.cli import venv as venv_engine

    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        instance = _instance(Path(temporary) / "new")
        log = migrate.MigrationLog()
        resolved = {
            "akari-bot-module-a": venv_engine.InstallTarget(dist="akari-bot-module-a", specs=("a",), source="registry"),
            "akari-bot-module-b": venv_engine.InstallTarget(dist="akari-bot-module-b", specs=("b",), source="registry"),
        }
        attempted: list[str] = []

        class _FailingRunner:
            def __init__(self, **_kwargs):
                pass

            def run_checked(self, argv, **_kwargs):
                raise CliError("batch failed")

        def fake_single(_inst, target, **_kwargs):
            attempted.append(target.dist)
            if target.dist == "akari-bot-module-b":
                raise migrate.typer.Exit(1)

        with (
            patch.object(instance, "installed", return_value={}),
            patch.object(migrate, "_resolve_target", side_effect=lambda name, **_kw: resolved[name]),
            patch.object(venv_engine, "CommandRunner", _FailingRunner),
            patch.object(migrate, "install_package", side_effect=fake_single),
        ):
            migrate._install_packages(
                instance,
                [("module", "akari-bot-module-a"), ("module", "akari-bot-module-b")],
                workspace_root=None,
                force=False,
                dry_run=False,
                verbose=False,
                log=log,
            )
        return (
            attempted == ["akari-bot-module-a", "akari-bot-module-b"]
            and log.installed == ["akari-bot-module-a"]
            and [dist for dist, _ in log.install_failed] == ["akari-bot-module-b"]
        )


def _test_install_packages_batch_config_sync_failure_falls_back_only_sync():
    from akaribot.cli import venv as venv_engine

    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        instance = _instance(Path(temporary) / "new")
        log = migrate.MigrationLog()
        resolved = {
            "akari-bot-module-a": venv_engine.InstallTarget(dist="akari-bot-module-a", specs=("a",), source="registry"),
            "akari-bot-module-b": venv_engine.InstallTarget(dist="akari-bot-module-b", specs=("b",), source="registry"),
        }
        install_calls = 0
        synced: list[str] = []

        class _OkRunner:
            def __init__(self, **_kwargs):
                pass

            def run_checked(self, argv, **_kwargs):
                nonlocal install_calls
                install_calls += 1

        def fake_sync(_inst, dist):
            synced.append(dist)
            if dist == "akari-bot-module-b":
                raise CliError("bad template")

        with (
            patch.object(instance, "installed", return_value={}),
            patch.object(migrate, "_resolve_target", side_effect=lambda name, **_kw: resolved[name]),
            patch.object(venv_engine, "CommandRunner", _OkRunner),
            patch.object(venv_engine, "config_sync_many", side_effect=CliError("sync failed")),
            patch.object(venv_engine, "config_sync", side_effect=fake_sync),
            patch.object(migrate, "install_package") as single_install,
        ):
            migrate._install_packages(
                instance,
                [("module", "akari-bot-module-a"), ("module", "akari-bot-module-b")],
                workspace_root=None,
                force=False,
                dry_run=False,
                verbose=False,
                log=log,
            )
        return (
            install_calls == 1
            and not single_install.called
            and synced == ["akari-bot-module-a", "akari-bot-module-b"]
            and log.installed == ["akari-bot-module-a"]
            and log.install_failed == [("akari-bot-module-b", "bad template")]
        )


def _test_convert_database_runs_full_upgrade():
    import subprocess

    with tempfile.TemporaryDirectory(prefix="akari-migrate-") as temporary:
        instance = _instance(Path(temporary) / "new")
        legacy = migrate.LegacyProject(root=Path(temporary) / "old", db_path="sqlite://database/save.db")
        log = migrate.MigrationLog()
        calls: list[tuple[str, ...]] = []

        def fake_capture(entrypoint, *args, **_kwargs):
            calls.append((entrypoint, *args))
            return subprocess.CompletedProcess(
                [entrypoint, *args],
                0,
                json.dumps(
                    {"applied": [["core", "0006_push_priority"], ["akari-bot-module-captcha", "0001_reminder_stage"]]}
                ),
                "",
            )

        with (
            patch.object(Instance, "python_exists", True),
            patch.object(instance, "run_core_capture", side_effect=fake_capture),
        ):
            migrate._convert_database(instance, legacy, log=log)
        return (
            calls == [("db", "upgrade", "--json")]
            and log.db_status == "done"
            and log.db_result == i18n.t("cli.migrate.db.done", applied=2)
        )


@func_case
async def test_migrate_safety(tester: Tester):
    i18n.build_locale_snapshot(list(i18n.SUPPORTED_LOCALES), [i18n.locales_dir()], "akaribot-cli")
    i18n.connect_locale_snapshot("akaribot-cli")
    await tester.test(_test_top_level_locale_and_secret_database, "读取顶层语言与密钥数据库地址")
    await tester.test(_test_current_data_and_historical_fallback, "迁移现行 data 与历史回退资源且保留源文件")
    await tester.test(_test_wal_snapshot_keeps_source_files_unchanged, "SQLite 快照包含 WAL 且源文件不变")
    await tester.test(_test_absolute_database_isolated_before_upgrade, "绝对数据库地址隔离后升级仅作用于副本")
    await tester.test(_test_custom_external_sqlite_file_is_copied, "外部 SQLite 文件复制到目标实例")
    await tester.test(_test_external_backend_rejected_before_writes, "外部数据库在写入与安装前被拒绝")
    await tester.test(_test_running_source_rejected_before_writes, "运行中的源项目在写入前被拒绝")
    await tester.test(_test_skip_install_does_not_upgrade, "仅复制文件时不安装依赖或升级数据库")
    await tester.test(_test_dry_run_is_read_only, "迁移试运行保持源目录与目标目录不变")
    await tester.test(_test_existing_target_database_is_preserved, "重复迁移保留目标数据库")
    await tester.test(_test_database_symlink_to_source_is_rejected, "目标数据库符号链接指向源数据库时拒绝迁移")
    await tester.test(_test_source_lock_held_during_snapshot, "数据库快照期间持有源项目排他锁")
    await tester.test(_test_missing_source_lock_does_not_create_files, "缺少源锁时拒绝迁移并跳过创建目标目录")
    await tester.test(_test_target_configuration_database_preserved, "重复迁移保持目标数据库配置不变")
    await tester.test(_test_conflicting_target_database_rejected_before_copy, "目标数据库冲突在复制前被拒绝")
    await tester.test(_test_target_data_symlink_cannot_write_source, "目标数据符号链接无法写入源项目")
    await tester.test(_test_target_database_hardlink_cannot_modify_source, "目标数据库硬链接无法修改源数据库")
    await tester.test(
        _test_duplicate_backup_config_skipped_and_cannot_override, "重复表名备份配置被跳过且保留正式配置的启用状态"
    )
    await tester.test(
        _test_matrix_store_fallback_and_ignored_junk_files,
        "回退迁移 matrix_store 并忽略系统杂项文件、字节码缓存与过期缓存",
    )
    await tester.test(_test_inspect_detects_builtin_core_modules, "通过 AST 识别旧项目内置模块名称")
    await tester.test(
        _test_scan_placeholders_only_flags_enabled_adapters, "仅将已启用适配器的占位符计入缺失登录信息的文件列表"
    )
    await tester.test(
        _test_dry_run_report_skips_missing_adapter_and_uses_planned_label, "试运行报告展示计划安装标签且跳过缺失适配器"
    )
    await tester.test(
        _test_install_packages_batches_and_deduplicates_specs, "批量安装时合并并去重安装参数，仅执行 1 次配置同步"
    )
    await tester.test(
        _test_install_packages_batch_install_failure_falls_back, "批量安装失败时回退至逐包安装并单独记录失败项"
    )
    await tester.test(
        _test_install_packages_batch_config_sync_failure_falls_back_only_sync, "批量配置同步失败时仅回退至逐包同步"
    )
    await tester.test(_test_convert_database_runs_full_upgrade, "数据库转换执行全量 upgrade 并统计已应用迁移")
    return tester
