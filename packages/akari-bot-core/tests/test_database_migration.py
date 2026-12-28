"""数据库迁移框架测试。"""

import shutil
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import orjson
import tortoise.context as tortoise_context
from tortoise import Tortoise
from tortoise.context import TortoiseContext

from akaribot.core.database import fetch_module_db
from akaribot.core.database.legacy import LATEST_LEGACY_VERSION, LEGACY_MAP, convert_legacy_version
from akaribot.core.database.migration import (
    MigrationContext,
    MigrationError,
    MigrationModule,
    MigrationRunner,
    core_migrations_dir,
    load_migration,
    order_migrations,
)
from akaribot.core.database.models import DBVersion, SchemaMigration
from akaribot.core.registry import PackageRegistry
from akaribot.testing import Tester, func_case
from akaribot.core.utils.url_audit import GlobalURLAllowlist, GlobalURLBlocklist, URLRuleError

# 样本数据库随 core 包提供，与当前用例属于同一成员包，按照测试文件位置定位即可。
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "db"

MAIMAI_PACKAGE = "akari-bot-module-maimai"
DIVING_TABLE = "module_maimai_diving_prober_bind_info"
LXNS_TABLE = "module_maimai_lxns_prober_bind_info"


class _isolated_db:
    # 样本数据库与测试进程内置数据库不可共用连接，升级会修改表结构，必须使用独立文件副本。
    _models_cache: list[str] | None = None

    def __init__(self, path: Path) -> None:
        self.path = path
        self.context = TortoiseContext()
        self.token = None

    async def __aenter__(self):
        if _isolated_db._models_cache is None:
            _isolated_db._models_cache = ["akaribot.core.database.models"] + fetch_module_db()
        self.token = tortoise_context._current_context.set(self.context)
        await self.context.init(
            config={
                "connections": {"default": f"sqlite://{self.path}"},
                "apps": {
                    "models": {
                        "models": _isolated_db._models_cache,
                        "default_connection": "default",
                    }
                },
            },
            _enable_global_fallback=False,
        )
        await Tortoise.get_connection("default").execute_script(
            "PRAGMA synchronous = OFF; PRAGMA journal_mode = MEMORY;"
        )
        return self

    async def __aexit__(self, *exc):
        await self.context.close_connections()
        tortoise_context._current_context.reset(self.token)


def _patch_rule_paths(root: Path) -> None:
    allowlist = root / "allowlist"
    blocklist = root / "blocklist"
    GlobalURLAllowlist.directory = allowlist
    GlobalURLAllowlist.builtin_path = allowlist / "global.txt"
    GlobalURLAllowlist.user_path = allowlist / "user.txt"
    GlobalURLBlocklist.directory = blocklist
    GlobalURLBlocklist.builtin_path = blocklist / "global.txt"
    GlobalURLBlocklist.user_path = blocklist / "user.txt"


def _total_revisions(discovered: dict[str, list[MigrationModule]]) -> int:
    return sum(len(modules) for modules in discovered.values())


async def _test_discovery_covers_legacy_map():
    discovered = await MigrationRunner.discover()
    expected = {(package, revision) for entries in LEGACY_MAP.values() for package, revision in entries}
    actual = {(package, module.revision) for package, modules in discovered.items() for module in modules}
    order = MigrationRunner._order(discovered, None)
    # 历史版本号仅记录至 `LATEST_LEGACY_VERSION`，后续追加的迁移记录（revision）通过常规升级流程执行，因此按包含关系检查。
    return (
        expected <= actual
        and ("akari-bot-module-captcha", "0001_reminder_stage") in actual
        and order[0] == "core"
        and set(order) == set(discovered)
        and len(order) == 6
    )


async def _noop_upgrade(ctx: MigrationContext) -> None:
    pass


def _module(revision: str, depends_on: str | None = None) -> MigrationModule:
    return MigrationModule(
        package="demo",
        revision=revision,
        path=Path(f"{revision}.py"),
        checksum="",
        depends_on=depends_on,
        upgrade=_noop_upgrade,
    )


async def _test_revision_order_follows_dependencies():
    ordered = order_migrations(
        "demo",
        [_module("0003_c", "0002_b"), _module("0001_a"), _module("0002_b", "0001_a")],
    )
    if [module.revision for module in ordered] != ["0001_a", "0002_b", "0003_c"]:
        return False

    failures = 0
    for candidates in (
        [_module("0001_a"), _module("0001_a")],
        [_module("0001_a", "0009_missing")],
        [_module("0001_a", "0002_b"), _module("0002_b", "0001_a")],
    ):
        try:
            order_migrations("demo", candidates)
        except MigrationError:
            failures += 1
    return failures == 3


async def _test_migration_context_ddl_helpers():
    ctx = MigrationContext(Tortoise.get_connection("default"))
    await ctx.execute('DROP TABLE IF EXISTS "migration_probe";')
    await ctx.execute('CREATE TABLE "migration_probe" ("id" INTEGER PRIMARY KEY, "legacy_id" VARCHAR(512) NOT NULL);')
    try:
        checks = [
            await ctx.has_table("migration_probe"),
            await ctx.has_column("migration_probe", "legacy_id"),
            not await ctx.has_index("migration_probe", "legacy_id"),
        ]
        await ctx.create_index("migration_probe", ["legacy_id"], "idx_migration_probe_legacy")
        checks.append(await ctx.has_index("migration_probe", "legacy_id"))
        await ctx.add_column("migration_probe", "added", "VARCHAR(32)")
        checks.append(await ctx.has_column("migration_probe", "added"))
        checks.append(await ctx.column_is_nullable("migration_probe", "added"))
        await ctx.rename_column("migration_probe", "legacy_id", "union_id", "VARCHAR(512) NOT NULL")
        checks.append(
            await ctx.has_column("migration_probe", "union_id")
            and not await ctx.has_column("migration_probe", "legacy_id")
        )
        await ctx.drop_column("migration_probe", "added")
        checks.append(not await ctx.has_column("migration_probe", "added"))
        await ctx.rename_table("migration_probe", "migration_probe_renamed")
        checks.append(await ctx.has_table("migration_probe_renamed"))
        await ctx.execute_script(
            'INSERT INTO "migration_probe_renamed" ("id", "union_id") VALUES (1, \'value;with;semicolons\');'
        )
        checks.append(
            (await ctx.fetch_all('SELECT "union_id" FROM "migration_probe_renamed";'))[0]["union_id"]
            == "value;with;semicolons"
        )
        return all(checks)
    finally:
        await ctx.execute('DROP TABLE IF EXISTS "migration_probe";')
        await ctx.execute('DROP TABLE IF EXISTS "migration_probe_renamed";')


async def _test_new_database_applies_all_revisions():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "fresh.db"):
            await Tortoise.generate_schemas(safe=True)
            converted = await convert_legacy_version()
            discovered = await MigrationRunner.discover()
            applied = await MigrationRunner.upgrade()
            pending = await MigrationRunner.pending()
            stamped = await SchemaMigration.all().count()
            return (
                converted is None
                and len(applied) == _total_revisions(discovered)
                and pending == {}
                and stamped == _total_revisions(discovered)
            )


V1_SHAPED_TARGET = """
CREATE TABLE "target_info" (
    "target_id" VARCHAR(512) PRIMARY KEY,
    "blocked" BOOLEAN NOT NULL,
    "muted" BOOLEAN NOT NULL,
    "locale" VARCHAR(32) NOT NULL,
    "modules" JSON NOT NULL DEFAULT '[]',
    "custom_admins" JSON NOT NULL DEFAULT '[]',
    "target_data" JSON NOT NULL DEFAULT '{}'
);
"""

V1_SHAPED_ANALYTICS = """
CREATE TABLE "analytics_data" (
    "id" INTEGER PRIMARY KEY,
    "module_name" VARCHAR(512) NOT NULL,
    "module_type" VARCHAR(512) NOT NULL,
    "target_id" VARCHAR(512) NOT NULL,
    "sender_id" VARCHAR(512) NOT NULL,
    "command" TEXT,
    "timestamp" DATETIME DEFAULT CURRENT_TIMESTAMP
);
"""


async def _test_core_revisions_upgrade_v1_shaped_tables():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "v1_shaped.db"):
            conn = Tortoise.get_connection("default")
            await Tortoise.generate_schemas(safe=True)
            await conn.execute_query('DROP TABLE IF EXISTS "target_info";')
            await conn.execute_query(V1_SHAPED_TARGET)
            await conn.execute_query(
                'INSERT INTO "target_info" ("target_id","blocked","muted","locale") '
                "VALUES ('target|9',0,0,'zh_cn');"
            )
            await conn.execute_query('DROP TABLE IF EXISTS "analytics_data";')
            await conn.execute_query(V1_SHAPED_ANALYTICS)
            await conn.execute_query(
                'INSERT INTO "analytics_data" ("id","module_name","module_type","target_id","sender_id") '
                "VALUES (1,'wiki','command','target|9','sender|9');"
            )
            applied = await MigrationRunner.upgrade(package="core")
            targets = await conn.execute_query_dict('SELECT "union_id" FROM "target_union_info";')
            analytics = await conn.execute_query_dict('SELECT "sender_id" FROM "analytics_data";')
            columns = {
                row["name"]: row["notnull"]
                for row in await conn.execute_query_dict('PRAGMA table_info("analytics_data");')
            }
            return (
                [revision for _, revision in applied]
                == [
                    "0001_initial",
                    "0002_banned_users_and_nullable_sender",
                    "0003_union_core",
                    "0005_rebuild_job_queues",
                    "0006_push_priority",
                ]
                and [row["union_id"] for row in targets] == ["target|9"]
                and [row["sender_id"] for row in analytics] == ["sender|9"]
                and columns["sender_id"] == 0
            )


async def _columns(conn, table: str) -> set[str]:
    return {row["name"] for row in await conn.execute_query_dict(f'PRAGMA table_info("{table}");')}


async def _indexes(conn, table: str) -> set[tuple[str, ...]]:
    result = set()
    for index in await conn.execute_query_dict(f'PRAGMA index_list("{table}");'):
        columns = await conn.execute_query_dict(f'PRAGMA index_info("{index["name"]}");')
        result.add(tuple(column["name"] for column in columns))
    return result


async def _verify_latest_fixture_state(conn, version: int) -> bool:
    ctx = MigrationContext(conn)
    analytics_cols = {
        row["name"]: row["notnull"] for row in await conn.execute_query_dict('PRAGMA table_info("analytics_data");')
    }
    target_rows = await conn.execute_query_dict('SELECT "banned_users", "target_data" FROM "target_union_info";')
    target_data = [
        orjson.loads(row["target_data"]) if isinstance(row["target_data"], (str, bytes)) else row["target_data"]
        for row in target_rows
    ]
    job_cols = await _columns(conn, "job_queues")
    job_indexes = await _indexes(conn, "job_queues")
    diving_cols = await _columns(conn, DIVING_TABLE)
    lxns_cols = await _columns(conn, LXNS_TABLE)
    phigros_cols = await _columns(conn, "module_phigros_bind_info")
    cytoid_cols = await _columns(conn, "module_cytoid_bind_info")
    wiki_cols = await _columns(conn, "module_wiki_target_set_info")
    wikilog_cols = await _columns(conn, "module_wikilog_target_set_info")
    target_bind_cols = await _columns(conn, "target_union_bind")
    captcha_cols = await _columns(conn, "module_captcha_challenge")
    senders = sorted(
        row["union_id"] for row in await conn.execute_query_dict('SELECT "union_id" FROM "sender_union_info";')
    )
    sender_binds = sorted(
        row["sender_id"] for row in await conn.execute_query_dict('SELECT "sender_id" FROM "sender_union_bind";')
    )
    target_binds = sorted(
        row["target_id"] for row in await conn.execute_query_dict('SELECT "target_id" FROM "target_union_bind";')
    )
    url_rules_migrated = True
    if version <= 3:
        url_rules_migrated = GlobalURLAllowlist.is_allowed(
            "https://allowed.example/api.php"
        ) and GlobalURLBlocklist.is_blocked("https://blocked.example/api.php")
    return (
        senders == ["sender|1", "sender|2"]
        and sender_binds == ["sender|1", "sender|2"]
        and target_binds == ["target|1"]
        and {"channel_id", "push_priority"} <= target_bind_cols
        and bool(target_rows)
        and all("bots_id" not in item for item in target_data)
        and analytics_cols.get("sender_id") == 0
        and {"target_union_id", "sender_union_id"} <= set(analytics_cols)
        and "target_client" not in job_cols
        and {"target_peer", "correlation_id", "claimed_by"} <= job_cols
        and {("target_peer", "status"), ("status", "timestamp")} <= job_indexes
        and {"union_id", "refresh_token", "subject"} <= diving_cols
        and {"union_id", "refresh_token"} <= lxns_cols
        and "friend_code" not in lxns_cols
        and {"union_id", "is_international"} <= phigros_cols
        and "union_id" in cytoid_cols
        and "union_id" in wiki_cols
        and "union_id" in wikilog_cols
        and not await ctx.has_table("module_wiki_allow_list")
        and not await ctx.has_table("module_wiki_block_list")
        and "reminder_stage" in captcha_cols
        and url_rules_migrated
    )


async def _test_legacy_fixtures_reach_latest_schema():
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        results = []
        for version in range(1, LATEST_LEGACY_VERSION + 1):
            _patch_rule_paths(root / f"rules_v{version}")
            GlobalURLAllowlist.clear_cache()
            GlobalURLBlocklist.clear_cache()
            path = root / f"upgrade_v{version}.db"
            # 仅复制文件内容，避免包目录为只读时继承源样本数据库的只读权限。
            shutil.copyfile(FIXTURES / f"legacy_v{version}.db", path)
            async with _isolated_db(path):
                conn = Tortoise.get_connection("default")
                await Tortoise.generate_schemas(safe=True)
                discovered = await MigrationRunner.discover()
                total = _total_revisions(discovered)
                converted = await convert_legacy_version()
                await MigrationRunner.upgrade()
                pending_after = await MigrationRunner.pending()
                stamped = await SchemaMigration.all().count()
                legacy = await DBVersion.first()
                state_ok = await _verify_latest_fixture_state(conn, version)
                converted_again = await convert_legacy_version()
                applied_again = await MigrationRunner.upgrade()
                results.append(
                    converted == version
                    and converted_again is None
                    and not applied_again
                    and pending_after == {}
                    and stamped == total
                    and legacy is not None
                    and legacy.version == version
                    and state_ok
                )
        GlobalURLAllowlist.clear_cache()
        GlobalURLBlocklist.clear_cache()
        return all(results)


async def _downgrade_maimai_oauth(conn) -> None:
    await conn.execute_query(f'ALTER TABLE "{DIVING_TABLE}" DROP COLUMN "refresh_token";')
    await conn.execute_query(f'ALTER TABLE "{DIVING_TABLE}" DROP COLUMN "subject";')
    await conn.execute_query(f'ALTER TABLE "{LXNS_TABLE}" DROP COLUMN "refresh_token";')
    await conn.execute_query(f'ALTER TABLE "{LXNS_TABLE}" ADD COLUMN "friend_code" VARCHAR(512) NOT NULL DEFAULT \'\';')


async def _maimai_oauth_columns(conn) -> tuple[bool, bool]:
    diving = {row["name"] for row in await conn.execute_query_dict(f'PRAGMA table_info("{DIVING_TABLE}");')}
    lxns = {row["name"] for row in await conn.execute_query_dict(f'PRAGMA table_info("{LXNS_TABLE}");')}
    return {"refresh_token", "subject"} <= diving, "friend_code" in lxns


async def _test_missing_module_package_is_skipped():
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        registry_dirs = PackageRegistry.migration_dirs()

        def without_maimai():
            return [entry for entry in registry_dirs if entry[0] != MAIMAI_PACKAGE]

        outcomes = []
        for absent in (True, False):
            path = root / f"skip_{absent}.db"
            # 仅复制文件内容，避免包目录为只读时继承源样本数据库的只读权限。
            shutil.copyfile(FIXTURES / f"legacy_v{LATEST_LEGACY_VERSION}.db", path)
            patcher = patch.object(PackageRegistry, "migration_dirs", new=classmethod(lambda cls: without_maimai()))
            if absent:
                patcher.start()
            try:
                async with _isolated_db(path):
                    conn = Tortoise.get_connection("default")
                    await Tortoise.generate_schemas(safe=True)
                    await SchemaMigration.filter(package=MAIMAI_PACKAGE).delete()
                    await _downgrade_maimai_oauth(conn)
                    discovered = await MigrationRunner.discover()
                    applied = await MigrationRunner.upgrade()
                    oauth_present, friend_code_present = await _maimai_oauth_columns(conn)
                    touched = any(package == MAIMAI_PACKAGE for package, _ in applied)
                    outcomes.append((MAIMAI_PACKAGE in discovered, touched, oauth_present, friend_code_present))
            finally:
                if absent:
                    patcher.stop()

        return outcomes[0] == (False, False, False, True) and outcomes[1] == (True, True, True, False)


async def _test_checksum_mismatch_only_warns():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "checksum.db"):
            await Tortoise.generate_schemas(safe=True)
            await SchemaMigration.create(package="core", revision="0001_initial", checksum="0" * 64)
            applied = await MigrationRunner.upgrade()
            recorded = await SchemaMigration.get(package="core", revision="0001_initial")
            return ("core", "0001_initial") not in applied and recorded.checksum == "0" * 64 and bool(applied)


async def _test_stamp_is_idempotent():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "stamp.db"):
            await Tortoise.generate_schemas(safe=True)
            await MigrationRunner.stamp("core", ["0001_initial"])
            await MigrationRunner.stamp("core", ["0001_initial"])
            checks = [await SchemaMigration.filter(package="core", revision="0001_initial").count() == 1]
            await MigrationRunner.stamp("absent-package", ["0001_initial"])
            row = await SchemaMigration.get(package="absent-package", revision="0001_initial")
            checks.append(row.checksum is None)
            return all(checks)


async def _test_downgrade_requires_entry_and_known_target():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "downgrade.db"):
            await Tortoise.generate_schemas(safe=True)
            await MigrationRunner.stamp("core", ["0005_rebuild_job_queues"])
            checks = []
            for target in ("0003_union_core", "0009_missing"):
                try:
                    await MigrationRunner.downgrade("core", to=target)
                except MigrationError:
                    checks.append(True)
                else:
                    checks.append(False)
            return all(checks)


async def _test_sqlite_upgrade_and_stamp_roll_back_together():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "atomic.db"):
            await Tortoise.generate_schemas(safe=True)
            conn = Tortoise.get_connection("default")

            async def upgrade(ctx):
                await ctx.execute('CREATE TABLE "migration_atomic_marker" (value TEXT);')

            migration = replace(_module("0001_atomic"), upgrade=upgrade)
            with patch.object(SchemaMigration, "create", AsyncMock(side_effect=RuntimeError("stamp failed"))):
                try:
                    await MigrationRunner._apply(migration)
                except RuntimeError:
                    pass
                else:
                    return False
            tables = await conn.execute_query_dict(
                "SELECT name FROM sqlite_master WHERE name = 'migration_atomic_marker';"
            )
            if tables or await SchemaMigration.filter(package="demo").exists():
                return False
            await MigrationRunner._apply(migration)
            return (
                bool(
                    await conn.execute_query_dict(
                        "SELECT name FROM sqlite_master WHERE name = 'migration_atomic_marker';"
                    )
                )
                and await SchemaMigration.filter(package="demo", revision="0001_atomic").exists()
            )


async def _test_sqlite_downgrade_and_stamp_roll_back_together():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "atomic_down.db"):
            await Tortoise.generate_schemas(safe=True)
            conn = Tortoise.get_connection("default")
            await conn.execute_query('CREATE TABLE "migration_atomic_marker" (value TEXT);')
            await SchemaMigration.create(package="demo", revision="0001_atomic", checksum="")

            async def downgrade(ctx):
                await ctx.execute('DROP TABLE "migration_atomic_marker";')

            migration = replace(_module("0001_atomic"), downgrade=downgrade)
            query = SchemaMigration.filter(package="demo", revision="0001_atomic")
            with (
                patch.object(SchemaMigration, "filter", return_value=query),
                patch.object(type(query), "delete", AsyncMock(side_effect=RuntimeError("delete stamp failed"))),
            ):
                try:
                    await MigrationRunner._run(migration, downgrade, reverting=True)
                except RuntimeError:
                    pass
                else:
                    return False
            return (
                bool(
                    await conn.execute_query_dict(
                        "SELECT name FROM sqlite_master WHERE name = 'migration_atomic_marker';"
                    )
                )
                and await SchemaMigration.filter(package="demo", revision="0001_atomic").exists()
            )


async def _test_sqlite_rebuild_revisions_remain_atomic():
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "atomic_rebuild.db"):
            await Tortoise.generate_schemas(safe=True)
            conn = Tortoise.get_connection("default")
            await conn.execute_query(V1_SHAPED_TARGET)
            await conn.execute_query('DROP TABLE "analytics_data";')
            await conn.execute_query(V1_SHAPED_ANALYTICS)
            before = {
                table: await conn.execute_query_dict(f'PRAGMA table_info("{table}");')
                for table in ("target_info", "analytics_data", "job_queues")
            }
            for revision in ("0002_banned_users_and_nullable_sender", "0005_rebuild_job_queues"):
                migration = load_migration("core", core_migrations_dir() / f"{revision}.py")
                with patch.object(SchemaMigration, "create", AsyncMock(side_effect=RuntimeError("stamp failed"))):
                    try:
                        await MigrationRunner._apply(migration)
                    except RuntimeError:
                        pass
                    else:
                        return False
                after = {table: await conn.execute_query_dict(f'PRAGMA table_info("{table}");') for table in before}
                if before != after or await SchemaMigration.filter(package="core", revision=revision).exists():
                    return False
            return True


async def _find_revision(package: str, revision: str) -> MigrationModule:
    discovered = await MigrationRunner.discover()
    for module in discovered[package]:
        if module.revision == revision:
            return module
    raise AssertionError(f"Revision {package}/{revision} not found.")


async def _test_wiki_url_rules_revision_and_invalid_rule():
    migration = await _find_revision("akari-bot-module-wiki", "0003_url_rules_to_global")
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        _patch_rule_paths(root / "valid")
        GlobalURLAllowlist.clear_cache()
        GlobalURLBlocklist.clear_cache()
        async with _isolated_db(root / "wiki_rules.db"):
            conn = Tortoise.get_connection("default")
            ctx = MigrationContext(conn)
            await ctx.execute('CREATE TABLE "module_wiki_allow_list" ("api_link" VARCHAR(512) PRIMARY KEY);')
            await ctx.execute('CREATE TABLE "module_wiki_block_list" ("api_link" VARCHAR(512) PRIMARY KEY);')
            await ctx.execute(
                "INSERT INTO \"module_wiki_allow_list\" VALUES ('https://allowed.example/api.php'), "
                "('regex:https://[a-z]{2}\\.allowed\\.example/w/api\\.php');"
            )
            await ctx.execute(
                "INSERT INTO \"module_wiki_block_list\" VALUES ('https://blocked.example/api.php'), "
                "('regex:https://[a-z]{2}\\.blocked\\.example/w/api\\.php');"
            )
            await migration.upgrade(ctx)
            await migration.upgrade(ctx)
            valid_ok = (
                not await ctx.has_table("module_wiki_allow_list")
                and not await ctx.has_table("module_wiki_block_list")
                and GlobalURLAllowlist.is_allowed("https://allowed.example/api.php")
                and GlobalURLAllowlist.is_allowed("https://zh.allowed.example/w/api.php")
                and GlobalURLBlocklist.is_blocked("https://blocked.example/api.php")
                and GlobalURLBlocklist.is_blocked("https://en.blocked.example/w/api.php")
            )

            _patch_rule_paths(root / "invalid")
            GlobalURLAllowlist.clear_cache()
            await ctx.execute('CREATE TABLE "module_wiki_allow_list" ("api_link" VARCHAR(512) PRIMARY KEY);')
            await ctx.execute("INSERT INTO \"module_wiki_allow_list\" VALUES ('regex:.*');")
            try:
                await migration.upgrade(ctx)
            except URLRuleError as exc:
                invalid_ok = exc.reason == "broad_regex" and await ctx.has_table("module_wiki_allow_list")
            else:
                invalid_ok = False
        GlobalURLAllowlist.clear_cache()
        GlobalURLBlocklist.clear_cache()
        return valid_ok and invalid_ok


async def _test_jobqueue_rebuild_revision():
    migration = await _find_revision("core", "0005_rebuild_job_queues")
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "jobqueue.db"):
            conn = Tortoise.get_connection("default")
            await conn.execute_query("""
                CREATE TABLE "job_queues" (
                    "task_id" CHAR(36) PRIMARY KEY,
                    "target_client" VARCHAR(512) NOT NULL,
                    "action" VARCHAR(512) NOT NULL,
                    "args" JSON NOT NULL DEFAULT '{}',
                    "status" VARCHAR(32) NOT NULL DEFAULT 'pending',
                    "result" JSON NOT NULL DEFAULT '{}',
                    "timestamp" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            await conn.execute_query(
                'INSERT INTO "job_queues" ("task_id", "target_client", "action") '
                "VALUES ('00000000-0000-0000-0000-000000000001', 'client:test', 'legacy.action');"
            )
            await migration.upgrade(MigrationContext(conn))
            columns = await _columns(conn, "job_queues")
            indexes = await _indexes(conn, "job_queues")
            rows = await conn.execute_query_dict('SELECT * FROM "job_queues";')
            return (
                not rows
                and "target_client" not in columns
                and {
                    "task_id",
                    "correlation_id",
                    "source_peer_id",
                    "target_peer",
                    "message_kind",
                    "expects_response",
                    "action",
                    "args",
                    "status",
                    "claimed_by",
                    "result",
                    "timestamp",
                }
                <= columns
                and {("target_peer", "status"), ("status", "timestamp")} <= indexes
            )


async def _test_maimai_oauth_columns_revision():
    migration = await _find_revision(MAIMAI_PACKAGE, "0003_oauth_columns")
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "maimai_oauth.db"):
            conn = Tortoise.get_connection("default")
            ctx = MigrationContext(conn)
            await ctx.execute(
                f'CREATE TABLE "{DIVING_TABLE}" ("union_id" VARCHAR(512) PRIMARY KEY, "username" VARCHAR(512) NOT NULL);'
            )
            await ctx.execute(f"INSERT INTO \"{DIVING_TABLE}\" VALUES ('sender|1', 'legacy');")
            await ctx.execute(
                f'CREATE TABLE "{LXNS_TABLE}" ("union_id" VARCHAR(512) PRIMARY KEY, "friend_code" VARCHAR(512) NOT NULL);'
            )
            await ctx.execute(f"INSERT INTO \"{LXNS_TABLE}\" VALUES ('sender|2', '1234567890');")
            await migration.upgrade(ctx)
            await migration.upgrade(ctx)
            diving_cols = await _columns(conn, DIVING_TABLE)
            lxns_cols = await _columns(conn, LXNS_TABLE)
            diving_rows = await conn.execute_query_dict(f'SELECT * FROM "{DIVING_TABLE}";')
            lxns_rows = await conn.execute_query_dict(f'SELECT * FROM "{LXNS_TABLE}";')
            return (
                {"union_id", "username", "refresh_token", "subject"} <= diving_cols
                and {"union_id", "refresh_token"} <= lxns_cols
                and "friend_code" not in lxns_cols
                and len(diving_rows) == 1
                and diving_rows[0]["refresh_token"] is None
                and len(lxns_rows) == 1
                and lxns_rows[0]["refresh_token"] is None
            )


async def _test_push_priority_and_reminder_stage_revisions():
    push_migration = await _find_revision("core", "0006_push_priority")
    captcha_migration = await _find_revision("akari-bot-module-captcha", "0001_reminder_stage")
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "columns.db"):
            conn = Tortoise.get_connection("default")
            ctx = MigrationContext(conn)
            # 验证码表不存在时迁移静默跳过。
            await captcha_migration.upgrade(ctx)
            await ctx.execute(
                'CREATE TABLE "target_union_bind" ('
                '"target_id" VARCHAR(512) PRIMARY KEY, '
                '"union_id" VARCHAR(512) NOT NULL, '
                '"bound_at" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, '
                '"channel_id" INT NOT NULL DEFAULT 1);'
            )
            await ctx.execute(
                'INSERT INTO "target_union_bind" ("target_id", "union_id") VALUES (\'T|1\', \'target|1\');'
            )
            await ctx.execute(
                'CREATE TABLE "module_captcha_challenge" ('
                '"challenge_id" VARCHAR(64) NOT NULL PRIMARY KEY, '
                "\"status\" VARCHAR(32) NOT NULL DEFAULT 'preparing');"
            )
            await ctx.execute('INSERT INTO "module_captcha_challenge" ("challenge_id") VALUES (\'c1\');')

            executed_sql: list[str] = []
            original_execute = ctx.execute

            async def record_execute(sql: str, params=None) -> None:
                executed_sql.append(sql)
                await original_execute(sql, params)

            with patch.object(ctx, "execute", side_effect=record_execute):
                await captcha_migration.upgrade(ctx)
            await captcha_migration.upgrade(ctx)
            await push_migration.upgrade(ctx)
            await push_migration.upgrade(ctx)

            bind_rows = await conn.execute_query_dict('SELECT * FROM "target_union_bind";')
            captcha_rows = await conn.execute_query_dict('SELECT * FROM "module_captcha_challenge";')
            return (
                len(executed_sql) == 1
                and "NULL" in executed_sql[0]
                and "NOT NULL DEFAULT 0 NULL" not in executed_sql[0]
                and "push_priority" in await _columns(conn, "target_union_bind")
                and "reminder_stage" in await _columns(conn, "module_captcha_challenge")
                and len(bind_rows) == 1
                and bind_rows[0]["push_priority"] == 0
                and len(captcha_rows) == 1
                and captcha_rows[0]["reminder_stage"] == 0
            )


async def _test_module_union_id_backfills_orphan_bind():
    migration = await _find_revision("akari-bot-module-cytoid", "0002_union_id")
    with TemporaryDirectory() as temp_dir:
        async with _isolated_db(Path(temp_dir) / "orphan_bind.db"):
            conn = Tortoise.get_connection("default")
            await Tortoise.generate_schemas(safe=True)
            await conn.execute_query('DROP TABLE IF EXISTS "module_cytoid_bind_info";')
            await conn.execute_query(
                'CREATE TABLE "module_cytoid_bind_info" ('
                '"sender_id" VARCHAR(512) NOT NULL PRIMARY KEY, '
                '"username" VARCHAR(512) NOT NULL);'
            )
            await conn.execute_query("INSERT INTO \"module_cytoid_bind_info\" VALUES ('orphan|1', 'u1');")
            await migration.upgrade(MigrationContext(conn))
            binds = await conn.execute_query_dict(
                'SELECT "sender_id", "union_id" FROM "sender_union_bind" WHERE "sender_id" = \'orphan|1\';'
            )
            return binds == [{"sender_id": "orphan|1", "union_id": "orphan|1"}]


async def _test_sqlite_missing_column_index_is_dropped_before_upgrade():
    with TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / "broken_index.db"
        shutil.copyfile(FIXTURES / "legacy_v1.db", path)
        async with _isolated_db(path):
            conn = Tortoise.get_connection("default")
            await Tortoise.generate_schemas(safe=True)
            # 在尚未重命名的旧表上创建指向缺失列的索引，模拟 SQLite 解析整个数据库 DDL 失败的场景。
            await conn.execute_query('CREATE INDEX "idx_broken_missing_col" ON "target_info" ("missing_col");')
            await convert_legacy_version()
            applied = await MigrationRunner.upgrade()
            indexes = await conn.execute_query_dict(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_broken_missing_col';"
            )
            return bool(applied) and not indexes and await MigrationRunner.pending() == {}


async def _test_staged_upgrade_from_v2_fixture():
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        _patch_rule_paths(root / "rules")
        GlobalURLAllowlist.clear_cache()
        GlobalURLBlocklist.clear_cache()
        path = root / "staged_v2.db"
        shutil.copyfile(FIXTURES / "legacy_v2.db", path)
        async with _isolated_db(path):
            conn = Tortoise.get_connection("default")
            await Tortoise.generate_schemas(safe=True)
            with patch.object(PackageRegistry, "migration_dirs", new=classmethod(lambda cls: [])):
                await convert_legacy_version()
                core_applied = await MigrationRunner.upgrade()
                core_only_pending = await MigrationRunner.pending()
            module_applied = await MigrationRunner.upgrade()
            state_ok = await _verify_latest_fixture_state(conn, 2)
            result = (
                bool(core_applied)
                and all(package == "core" for package, _ in core_applied)
                and core_only_pending == {}
                and bool(module_applied)
                and all(package != "core" for package, _ in module_applied)
                and await MigrationRunner.pending() == {}
                and state_ok
            )
        GlobalURLAllowlist.clear_cache()
        GlobalURLBlocklist.clear_cache()
        return result


@func_case
async def test_database_migration(tester: Tester):
    await tester.test(_test_discovery_covers_legacy_map, "迁移发现结果与旧版本号对照表一致")
    await tester.test(_test_revision_order_follows_dependencies, "迁移按依赖排序且拒绝重名、缺少依赖与成环")
    await tester.test(_test_migration_context_ddl_helpers, "迁移上下文的探测与 DDL 在 SQLite 上自洽")
    await tester.test(_test_new_database_applies_all_revisions, "新数据库执行全部迁移记录并写入完整版本记录")
    await tester.test(_test_core_revisions_upgrade_v1_shaped_tables, "core revision 在 v2 之前的结构上实际生效")
    await tester.test(
        _test_legacy_fixtures_reach_latest_schema, "6 个旧版本样本数据库均升级至最新结构且重新运行具备幂等性"
    )
    await tester.test(_test_missing_module_package_is_skipped, "模块包未安装时跳过其迁移记录且保持数据表不变")
    await tester.test(_test_checksum_mismatch_only_warns, "已应用迁移的 checksum 变化仅告警不阻断")
    await tester.test(_test_stamp_is_idempotent, "stamp 可重复执行且允许记录未发现的 revision")
    await tester.test(_test_downgrade_requires_entry_and_known_target, "回退要求 revision 声明入口且目标存在")
    await tester.test(_test_sqlite_upgrade_and_stamp_roll_back_together, "SQLite 升级与版本记录失败同时回滚")
    await tester.test(_test_sqlite_downgrade_and_stamp_roll_back_together, "SQLite 回退与版本删除失败同时回滚")
    await tester.test(_test_sqlite_rebuild_revisions_remain_atomic, "SQLite 实际表重建 revision 记录失败时完整回滚")
    await tester.test(_test_wiki_url_rules_revision_and_invalid_rule, "Wiki URL 名单迁移具备幂等性且失败保留原表")
    await tester.test(_test_jobqueue_rebuild_revision, "JobQueue 重建迁移丢弃旧任务并建立当前结构与索引")
    await tester.test(_test_maimai_oauth_columns_revision, "maimai OAuth 迁移补列、删旧好友码列并保留历史行")
    await tester.test(
        _test_push_priority_and_reminder_stage_revisions,
        "推送优先级与验证提醒阶段迁移跳过缺失表并保留历史行",
    )
    await tester.test(_test_module_union_id_backfills_orphan_bind, "模块 Union 迁移为孤立记录补齐映射行")
    await tester.test(
        _test_sqlite_missing_column_index_is_dropped_before_upgrade,
        "SQLite 迁移前自动清理指向缺失列的索引",
    )
    await tester.test(_test_staged_upgrade_from_v2_fixture, "v2 旧数据库支持先升级 core 再分阶段升级模块")
    return tester
