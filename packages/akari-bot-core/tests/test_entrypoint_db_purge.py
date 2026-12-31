"""`db purge` 入口的单元测试。

`--purge-data` 为破坏性操作，安全边界由 core 控制。表名仅从包 manifest 读取，删除仅作用于已声明的
数据表，且数据表不存在时按幂等成功处理。

入口内部使用 `asyncio.run`，而用例本身运行在事件循环中，因此涉及 `main()` 的检查一律通过
`asyncio.to_thread` 交由无事件循环的线程执行，与真实子进程调用形式一致。
"""

import asyncio
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import AsyncMock, patch

from akaribot.core.entrypoints import db
from akaribot.core.registry import PackageEntry, PackageManifest, PackageRegistry
from akaribot.testing import Tester, func_case

KNOWN_DIST = "akari-bot-module-purgeable"
UNKNOWN_DIST = "akari-bot-module-absent"


def _entry(dist: str, tables: tuple[str, ...]) -> PackageEntry:
    return PackageEntry(
        kind="module",
        name="purgeable",
        dist_name=dist,
        version="0.1.0",
        import_path="akaribot.modules.purgeable",
        root=Path("."),
        manifest=PackageManifest(owned_tables=tables),
    )


def _with_registry(entry: PackageEntry):
    return patch.multiple(
        PackageRegistry,
        discover=lambda **kwargs: None,
        modules=lambda: {"module:purgeable": entry},
        adapters=lambda: {},
        incompatible=lambda: {},
    )


def _purge_patches(existing: list[bool], executed: list[str]):
    states = iter(existing)

    class _Context:
        def __init__(self, conn, db_type=None) -> None:
            self.conn = conn

        def quote(self, ident: str) -> str:
            return f'"{ident}"'

        async def has_table(self, table: str) -> bool:
            return next(states)

        async def execute(self, sql: str, params=None) -> None:
            executed.append(sql)

    return (
        patch("akaribot.core.database.init_db", AsyncMock()),
        patch("akaribot.core.database.close_db", AsyncMock()),
        patch("akaribot.core.database.migration.MigrationContext", _Context),
        patch("tortoise.Tortoise.get_connection", return_value=object()),
    )


def _test_declared_tables_come_from_manifest():
    with _with_registry(_entry(KNOWN_DIST, ("module_purgeable_a", "module_purgeable_b"))):
        tables = db._owned_tables(KNOWN_DIST)
    return tables == ("module_purgeable_a", "module_purgeable_b")


def _test_unknown_distribution_is_rejected():
    with _with_registry(_entry(KNOWN_DIST, ("module_purgeable_a",))):
        try:
            db._owned_tables(UNKNOWN_DIST)
        except db.PurgeError as error:
            return UNKNOWN_DIST in str(error)
    return False


def _test_package_without_declared_tables_is_rejected():
    with _with_registry(_entry(KNOWN_DIST, ())):
        try:
            db._owned_tables(KNOWN_DIST)
        except db.PurgeError as error:
            return str(error) == db.t_core("entrypoint.db.error.no_owned_tables", dist=KNOWN_DIST)
    return False


async def _test_purge_drops_only_existing_declared_tables():
    executed: list[str] = []
    patches = _purge_patches([True, False], executed)
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patch.object(db, "_owned_tables", return_value=("module_present", "module_absent")),
    ):
        result = await db._purge(KNOWN_DIST)
    return result == {
        "dist": KNOWN_DIST,
        "dropped": ["module_present"],
        "missing": ["module_absent"],
    } and executed == ['DROP TABLE IF EXISTS "module_present";']


async def _test_missing_tables_are_idempotent_success():
    stdout = io.StringIO()
    patches = _purge_patches([False], [])
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patch.object(db, "_owned_tables", return_value=("module_gone",)),
        redirect_stdout(stdout),
    ):
        code = await asyncio.to_thread(db.main, ["purge", "--package", KNOWN_DIST, "--json"])
    payload = json.loads(stdout.getvalue())
    return code == 0 and payload["dropped"] == [] and payload["missing"] == ["module_gone"]


async def _test_failure_still_emits_structured_reason_on_stdout():
    stdout = io.StringIO()
    with _with_registry(_entry(KNOWN_DIST, ("module_purgeable_a",))), redirect_stdout(stdout):
        code = await asyncio.to_thread(db.main, ["purge", "--package", UNKNOWN_DIST, "--json"])
    payload = json.loads(stdout.getvalue())
    return code == 2 and UNKNOWN_DIST in payload["error"] and payload["dropped"] == []


def _test_human_output_reports_missing_tables():
    stdout = io.StringIO()
    with redirect_stdout(stdout):
        db._emit_purge({"dist": KNOWN_DIST, "dropped": ["a"], "missing": ["b"]}, False)
    text = stdout.getvalue()
    return "已删除 1 张数据表" in text and "b" in text


async def _test_status_without_schema_migrations_table():
    from akaribot.core.database.migration import MigrationModule

    dummy_migration = MigrationModule(
        package="core",
        revision="0001_initial",
        path=Path("."),
        checksum="abc",
        depends_on=None,
        upgrade=AsyncMock(),
    )

    class _Context:
        def __init__(self, conn, db_type=None) -> None:
            self.conn = conn

        async def has_table(self, table: str) -> bool:
            return False

    pending_mock = AsyncMock(side_effect=AssertionError("should not query missing table"))
    with (
        patch("akaribot.core.database.init_db", AsyncMock()),
        patch("akaribot.core.database.close_db", AsyncMock()),
        patch("akaribot.core.database.migration.MigrationContext", _Context),
        patch(
            "akaribot.core.database.migration.MigrationRunner.discover",
            AsyncMock(return_value={"core": [dummy_migration]}),
        ),
        patch("akaribot.core.database.migration.MigrationRunner.pending", pending_mock),
        patch("tortoise.Tortoise.get_connection", return_value=object()),
    ):
        result = await db._status()
    return (
        result == {"packages": {"core": {"discovered": 1, "applied": 0, "pending": ["0001_initial"]}}}
        and not pending_mock.called
    )


async def _test_status_json_error_has_no_package_attribute_error():
    stdout = io.StringIO()
    with patch.object(db, "_status", AsyncMock(side_effect=RuntimeError("boom"))), redirect_stdout(stdout):
        code = await asyncio.to_thread(db.main, ["status", "--json"])
    payload = json.loads(stdout.getvalue())
    return code == 1 and payload == {"error": "boom"}


@func_case
async def test_entrypoint_db_purge(tester: Tester):
    """core.entrypoints.db 卸载清理入口测试"""
    await tester.test(_test_declared_tables_come_from_manifest, "表名仅来自 manifest")
    await tester.test(_test_unknown_distribution_is_rejected, "未安装包被拒绝")
    await tester.test(_test_package_without_declared_tables_is_rejected, "未声明表的包被拒绝")
    await tester.test(_test_purge_drops_only_existing_declared_tables, "仅删除存在的声明表")
    await tester.test(_test_missing_tables_are_idempotent_success, "表已不存在时幂等成功")
    await tester.test(_test_failure_still_emits_structured_reason_on_stdout, "失败原因输出至 stdout")
    await tester.test(_test_human_output_reports_missing_tables, "常规文本输出说明缺失表")
    await tester.test(_test_status_without_schema_migrations_table, "缺少 schema_migrations 表时保持只读并返回待应用项")
    await tester.test(_test_status_json_error_has_no_package_attribute_error, "status --json 异常时输出结构化错误 JSON")
    return tester
