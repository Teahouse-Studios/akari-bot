"""按包注册的数据库迁移。

每个包在 ``migrations/`` 下声明迁移记录（revision）。执行顺序固定如下：

- 先执行 core 的全部待应用 revision。
- 再按包名依次执行各模块包。

core 的表重命名与数据回填必须先完成，模块包的列重命名随后执行。
这类跨包顺序无法用 ``DEPENDS_ON`` 表达，因此固定在执行顺序中。

每条迁移都必须满足幂等性：

- MySQL 的 DDL 会自动提交，无法将 DDL 与写入 ``schema_migrations`` 纳入同一事务。
  中途失败后重新运行时，非幂等迁移会重复施加变更，因此每一步均需要先检查再执行。
- SQLite 支持事务性 DDL，迁移执行器会将单条 revision 连同版本记录包裹在同一事务中。
"""

from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Awaitable, Callable

from tortoise import Tortoise
from tortoise.transactions import in_transaction

from akaribot.core.database.link import db_type as configured_db_type
from akaribot.core.database.models import SchemaMigration
from akaribot.core.logger import Logger

CORE_PACKAGE = "core"

# 包内迁移目录的约定名称。包若在 manifest 中声明了 migrations，则以声明为准。
MIGRATIONS_DIRNAME = "migrations"

# 支持事务性 DDL 的数据库方言，其余方言通过先检查再执行保证幂等性。
TRANSACTIONAL_DIALECTS = ("sqlite",)

_LOADED: dict[tuple[str, str], "MigrationModule"] = {}


class MigrationError(RuntimeError):
    """迁移定义或执行不符合接口约定。"""


def _dialect(conn) -> str:
    # 以连接自身能力中的方言名称为准，因为测试与转换脚本会在同一进程内使用与模块级配置不同的连接，
    # 按配置判断会生成错误的 DDL。
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", None)
    return dialect if isinstance(dialect, str) else configured_db_type


class MigrationContext:
    """单条 revision 的执行上下文。

    检查与 DDL 均按当前方言生成，revision 仅描述预期目标，无需按方言编写分支逻辑。

    :param conn: 数据库连接。
    :param db_type: 方言名称，省略时由连接推断。
    """

    def __init__(self, conn, db_type: str | None = None) -> None:
        self.conn = conn
        self.db_type = db_type or _dialect(conn)

    def quote(self, ident: str) -> str:
        """
        按方言为标识符添加引号。

        :param ident: 表名或列名。
        :return: 加引号后的标识符。
        """
        return f'"{ident}"' if self.db_type == "sqlite" else f"`{ident}`"

    @property
    def placeholder(self) -> str:
        """返回当前方言的位置参数占位符。"""
        return "?" if self.db_type == "sqlite" else "%s"

    async def execute(self, sql: str, params: list | None = None) -> None:
        """
        执行一条语句。

        :param sql: SQL 语句。
        :param params: 位置参数。
        """
        if params is None:
            await self.conn.execute_query(sql)
        else:
            await self.conn.execute_query(sql, params)

    async def execute_script(self, script: str) -> None:
        """执行多条 SQL，保留 SQLite 当前事务。

        :param script: SQL 脚本。
        """
        if self.db_type != "sqlite":
            await self.conn.execute_script(script)
            return
        # 逐条执行完整语句，避免 SQLite executescript 产生隐式提交而破坏 revision 的事务边界。
        statement = ""
        for fragment in script.split(";"):
            statement += fragment + ";"
            if sqlite3.complete_statement(statement):
                await self.execute(statement)
                statement = ""
        if statement.strip("; \t\r\n"):
            raise MigrationError("Incomplete SQLite migration statement.")

    async def fetch_all(self, sql: str, params: list | None = None) -> list[dict]:
        """
        执行查询并获取全部行。

        :param sql: SQL 查询。
        :param params: 位置参数。
        :return: 行字典列表。
        """
        if params is None:
            return list(await self.conn.execute_query_dict(sql))
        return list(await self.conn.execute_query_dict(sql, params))

    async def has_table(self, table: str) -> bool:
        """
        判断表是否存在。

        :param table: 表名。
        :return: 是否存在。
        """
        if self.db_type == "sqlite":
            rows = await self.conn.execute_query_dict(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?;", [table]
            )
        else:
            rows = await self.conn.execute_query_dict(
                "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s;",
                [table],
            )
        return bool(rows)

    async def has_column(self, table: str, column: str) -> bool:
        """
        判断列是否存在，表不存在时同样返回 False。

        :param table: 表名。
        :param column: 列名。
        :return: 是否存在。
        """
        if self.db_type == "sqlite":
            rows = await self.conn.execute_query_dict(f"PRAGMA table_info({self.quote(table)});")
            return any(row["name"] == column for row in rows)
        rows = await self.conn.execute_query_dict(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s;",
            [table, column],
        )
        return bool(rows)

    async def column_is_nullable(self, table: str, column: str) -> bool:
        """
        判断列是否可为空。

        用于“收紧或放宽约束”等无法通过列名判断是否已完成的步骤。

        :param table: 表名。
        :param column: 列名。
        :return: 列可空或不存在时为 True。
        """
        if self.db_type == "sqlite":
            rows = await self.conn.execute_query_dict(f"PRAGMA table_info({self.quote(table)});")
            for row in rows:
                if row["name"] == column:
                    return not row["notnull"]
            return True
        rows = await self.conn.execute_query_dict(
            "SELECT IS_NULLABLE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s;",
            [table, column],
        )
        return not rows or rows[0]["IS_NULLABLE"] == "YES"

    async def has_index(self, table: str, column: str) -> bool:
        """判断指定列上是否已有索引，该列为任一索引的首列即视为存在。

        按列判断索引是否存在。新建数据库由 ``generate_schemas`` 按模型声明创建索引，ORM 生成的
        索引名称与迁移中明确指定的名称不同，按名称判断会导致重复创建索引。

        :param table: 表名。
        :param column: 列名。
        :return: 是否存在。
        """
        if self.db_type == "sqlite":
            indexes = await self.conn.execute_query_dict(f"PRAGMA index_list({self.quote(table)});")
            for index in indexes:
                columns = await self.conn.execute_query_dict(f"PRAGMA index_info({self.quote(index['name'])});")
                if columns and columns[0]["name"] == column:
                    return True
            return False
        rows = await self.conn.execute_query_dict(
            "SELECT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s AND SEQ_IN_INDEX = 1;",
            [table, column],
        )
        return bool(rows)

    async def add_column(
        self, table: str, column: str, ddl_type: str, *, null: bool = True, default: str | None = None
    ) -> None:
        """
        新增列。

        :param table: 表名。
        :param column: 列名。
        :param ddl_type: 列类型，例如 ``VARCHAR(1024)``。
        :param null: 是否允许为空。
        :param default: 默认值表达式，省略时不生成 ``DEFAULT``。
        """
        statement = f"ALTER TABLE {self.quote(table)} ADD COLUMN {self.quote(column)} {ddl_type}"
        statement += " NULL" if null else " NOT NULL"
        if default is not None:
            statement += f" DEFAULT {default}"
        await self.execute(statement + ";")

    async def drop_column(self, table: str, column: str) -> None:
        """
        删除列。

        :param table: 表名。
        :param column: 列名。
        """
        await self.execute(f"ALTER TABLE {self.quote(table)} DROP COLUMN {self.quote(column)};")

    async def rename_column(self, table: str, old: str, new: str, ddl_type: str) -> None:
        """修改列名。

        MySQL 的 ``CHANGE COLUMN`` 必须重复列类型，且向下兼容至 MySQL 8.0 以下版本，因此统一使用该语法。

        :param table: 表名。
        :param old: 旧列名。
        :param new: 新列名。
        :param ddl_type: 新列在 MySQL 上的完整类型，例如 ``VARCHAR(512) NOT NULL``。
        """
        if self.db_type == "sqlite":
            await self.execute(f"ALTER TABLE {self.quote(table)} RENAME COLUMN {self.quote(old)} TO {self.quote(new)};")
            return
        await self.execute(
            f"ALTER TABLE {self.quote(table)} CHANGE COLUMN {self.quote(old)} {self.quote(new)} {ddl_type};"
        )

    async def rename_table(self, old: str, new: str) -> None:
        """
        修改表名。

        :param old: 原表名。
        :param new: 目标表名。
        """
        await self.execute(f"ALTER TABLE {self.quote(old)} RENAME TO {self.quote(new)};")

    async def create_index(self, table: str, columns: list[str], name: str) -> None:
        """创建索引。

        调用方必须先通过 :meth:`has_index` 检查，因为 MySQL 不支持 ``CREATE INDEX IF NOT EXISTS``。

        :param table: 表名。
        :param columns: 参与索引的列。
        :param name: 索引名称。
        """
        column_sql = ", ".join(self.quote(column) for column in columns)
        await self.execute(f"CREATE INDEX {self.quote(name)} ON {self.quote(table)} ({column_sql});")

    async def generate_schemas(self) -> None:
        """生成迁移用的表结构。"""
        if self.db_type != "sqlite":
            await Tortoise.generate_schemas(safe=True)
            return
        from tortoise.utils import get_schema_sql

        await self.execute_script(get_schema_sql(self.conn, safe=True))

    async def backfill_union_binds(self, scope: str, table: str) -> None:
        """为指定表中的 ``union_id`` 补充缺少的 Union 映射记录。

        使用原生 SQL 按映射表的实际列写入，避免依赖当前 ORM 模型结构。

        :param scope: Union 作用域，仅接受 ``"sender"`` 或 ``"target"``。
        :param table: 包含 ``union_id`` 列的来源数据表名。
        :raises MigrationError: ``scope`` 不是受支持的作用域。
        """
        if scope == "sender":
            bind_table, id_col = "sender_union_bind", "sender_id"
        elif scope == "target":
            bind_table, id_col = "target_union_bind", "target_id"
        else:
            raise MigrationError(f"Unsupported union scope {scope!r}.")
        if not await self.has_table(table) or not await self.has_column(table, "union_id"):
            return
        if not await self.has_table(bind_table):
            return

        union_id_q = self.quote("union_id")
        id_col_q = self.quote(id_col)
        bind_table_q = self.quote(bind_table)
        source_table_q = self.quote(table)
        columns = [id_col, "union_id", "bound_at"]
        values = [f"s.{union_id_q}", f"s.{union_id_q}", "CURRENT_TIMESTAMP"]
        if scope == "target":
            if await self.has_column(bind_table, "channel_id"):
                columns.append("channel_id")
                values.append("1")
            if await self.has_column(bind_table, "push_priority"):
                columns.append("push_priority")
                values.append("0")
        cols_sql = ", ".join(self.quote(col) for col in columns)
        select_sql = ", ".join(values)
        await self.execute(
            f"INSERT INTO {bind_table_q} ({cols_sql}) "
            f"SELECT DISTINCT {select_sql} "
            f"FROM {source_table_q} AS s "
            f"WHERE s.{union_id_q} IS NOT NULL "
            f"AND NOT EXISTS ("
            f"SELECT 1 FROM {bind_table_q} AS b WHERE b.{id_col_q} = s.{union_id_q}"
            f");"
        )


@dataclass(frozen=True, slots=True)
class MigrationModule:
    """
    一条已加载的迁移。

    :param package: 所属包名。
    :param revision: revision 标识符。
    :param path: 迁移文件路径。
    :param checksum: 文件源码的 SHA-256 哈希值。
    :param depends_on: 同包内必须先执行的 revision。
    :param upgrade: 升级函数。
    :param downgrade: 回退函数，未声明时为 ``None``。
    """

    package: str
    revision: str
    path: Path
    checksum: str
    depends_on: str | None
    upgrade: Callable[[MigrationContext], Awaitable[None]]
    downgrade: Callable[[MigrationContext], Awaitable[None]] | None = None


def core_migrations_dir() -> Path:
    return Path(__file__).resolve().parent / MIGRATIONS_DIRNAME


def load_migration(package: str, path: Path) -> MigrationModule:
    """加载一个迁移文件。

    按文件路径直接加载，确保加载过程不依赖具体目录布局。

    :param package: 所属包名。
    :param path: 迁移文件路径。
    :return: 迁移对象。
    :raises MigrationError: 文件缺少可调用入口或元数据无效。
    """
    key = (package, str(path))
    cached = _LOADED.get(key)
    if cached is not None:
        return cached

    spec_name = f"akari_migration_{package}_{path.stem}".replace("-", "_").replace(".", "_")
    spec = importlib.util.spec_from_file_location(spec_name, path)
    if spec is None or spec.loader is None:
        raise MigrationError(f"Cannot load migration file {path}.")
    source: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source)

    revision = getattr(source, "REVISION", None)
    if not isinstance(revision, str) or not revision:
        raise MigrationError(f"Migration {path} must declare a non-empty REVISION.")
    depends_on = getattr(source, "DEPENDS_ON", None)
    if depends_on is not None and not isinstance(depends_on, str):
        raise MigrationError(f"Migration {path} declares a non-string DEPENDS_ON.")
    upgrade = getattr(source, "upgrade", None)
    if not callable(upgrade):
        raise MigrationError(f"Migration {path} must define an async upgrade().")
    downgrade = getattr(source, "downgrade", None)

    loaded = MigrationModule(
        package=package,
        revision=revision,
        path=path,
        checksum=hashlib.sha256(path.read_bytes()).hexdigest(),
        depends_on=depends_on,
        upgrade=upgrade,
        downgrade=downgrade if callable(downgrade) else None,
    )
    _LOADED[key] = loaded
    return loaded


def order_migrations(package: str, modules: list[MigrationModule]) -> list[MigrationModule]:
    """
    按 ``DEPENDS_ON`` 拓扑排序，未声明依赖时按 revision 字典序。

    :param package: 包名。
    :param modules: 该包的迁移。
    :return: 可依次执行的顺序。
    :raises MigrationError: revision 重名、依赖缺失或成环。
    """
    by_revision: dict[str, MigrationModule] = {}
    for module in modules:
        if module.revision in by_revision:
            raise MigrationError(f"Duplicate revision {module.revision!r} in package {package!r}.")
        by_revision[module.revision] = module

    ordered: list[MigrationModule] = []
    done: set[str] = set()

    def visit(revision: str, chain: tuple[str, ...]) -> None:
        if revision in done:
            return
        if revision in chain:
            raise MigrationError(f"Circular dependency on revision {revision!r} in package {package!r}.")
        module = by_revision.get(revision)
        if module is None:
            # 跨包依赖无法明确声明，执行器固定优先执行 core 的迁移。
            raise MigrationError(
                f"Revision {revision!r} in package {package!r} depends on an unknown revision; "
                "cross-package dependencies are not supported."
            )
        if module.depends_on is not None:
            visit(module.depends_on, chain + (revision,))
        done.add(revision)
        ordered.append(module)

    for revision in sorted(by_revision):
        visit(revision, ())
    return ordered


class MigrationRunner:
    """迁移的发现、注册与执行。"""

    @classmethod
    async def discover(cls) -> dict[str, list[MigrationModule]]:
        """
        发现 core 与各模块包的迁移。

        未安装的模块包无对应迁移目录，发现过程会跳过其 revision 与数据表。

        :return: 包名到有序迁移列表的映射。
        """
        from akaribot.core.registry import PackageRegistry

        directories: list[tuple[str, Path]] = [(CORE_PACKAGE, core_migrations_dir())]
        directories.extend(PackageRegistry.migration_dirs())
        discovered: dict[str, list[MigrationModule]] = {}
        for package, directory in directories:
            if not directory.is_dir():
                continue
            modules = [
                load_migration(package, path)
                for path in sorted(directory.glob("*.py"))
                if not path.name.startswith("_")
            ]
            discovered[package] = order_migrations(package, modules)
        return discovered

    @classmethod
    async def _applied(cls) -> dict[tuple[str, str], str | None]:
        rows = await SchemaMigration.all()
        return {(row.package, row.revision): row.checksum for row in rows}

    @classmethod
    async def pending(cls) -> dict[str, list[str]]:
        """
        获取尚未应用的 revision。

        :return: 包名到待应用 revision 的映射，无待应用项时为空字典。
        """
        discovered = await cls.discover()
        applied = await cls._applied()
        pending: dict[str, list[str]] = {}
        for package, modules in discovered.items():
            revisions = [module.revision for module in modules if (package, module.revision) not in applied]
            if revisions:
                pending[package] = revisions
        return pending

    @classmethod
    def _warn_checksum_drift(cls, discovered: dict[str, list[MigrationModule]], applied: dict) -> None:
        # 开发阶段修改迁移文件属于常态，此处仅输出告警并继续执行，
        # 生产环境发生静默修改时同样会保留该告警记录。
        for package, modules in discovered.items():
            for module in modules:
                recorded = applied.get((package, module.revision))
                if recorded is not None and recorded != module.checksum:
                    Logger.warning(
                        f"Migration {package}/{module.revision} has changed since it was applied; "
                        "the database keeps the old result."
                    )

    @classmethod
    def _order(cls, discovered: dict[str, list[MigrationModule]], package: str | None) -> list[str]:
        # core 的全部 revision 优先执行完毕，再按包名依次执行各模块包。模块包的绑定回填以 core 的
        # 重命名与数据回填完成为前置条件，且各成员包的 revision 无法相互声明依赖。
        if package is not None:
            if package not in discovered:
                Logger.warning(f"No migrations discovered for package {package!r}.")
                return []
            return [package]
        return [CORE_PACKAGE] + sorted(name for name in discovered if name != CORE_PACKAGE)

    @classmethod
    async def _drop_indexes_on_missing_columns(cls) -> int:
        # SQLite 修改任意表结构时会重新解析整个数据库 DDL，缺失列上的索引会阻断后续 ALTER TABLE。
        conn = Tortoise.get_connection("default")
        ctx = MigrationContext(conn)
        if ctx.db_type != "sqlite":
            return 0
        indexes = await ctx.fetch_all("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL;")
        dropped = 0
        for index in indexes:
            columns = await ctx.fetch_all(f"PRAGMA index_info({ctx.quote(index['name'])});")
            if any(column["name"] is None for column in columns):
                Logger.warning(f"Dropping index {index['name']} which references missing columns.")
                await ctx.execute(f"DROP INDEX IF EXISTS {ctx.quote(index['name'])};")
                dropped += 1
        return dropped

    @classmethod
    async def upgrade(cls, package: str | None = None) -> list[tuple[str, str]]:
        """
        执行待应用的 revision。

        :param package: 仅执行该包，省略时执行全部包。
        :return: 已应用的 ``(包名, revision)`` 列表。
        """
        discovered = await cls.discover()
        applied = await cls._applied()
        cls._warn_checksum_drift(discovered, applied)
        pending_modules = [
            migration
            for name in cls._order(discovered, package)
            for migration in discovered[name]
            if (name, migration.revision) not in applied
        ]
        if not pending_modules:
            return []
        dropped = await cls._drop_indexes_on_missing_columns()
        results: list[tuple[str, str]] = []
        for migration in pending_modules:
            await cls._apply(migration)
            applied[(migration.package, migration.revision)] = migration.checksum
            results.append((migration.package, migration.revision))
        if dropped > 0:
            await MigrationContext(Tortoise.get_connection("default")).generate_schemas()
        return results

    @classmethod
    async def downgrade(cls, package: str, to: str | None = None) -> list[tuple[str, str]]:
        """
        回退该包已应用的 revision。

        :param package: 包名。
        :param to: 回滚至该 revision 为止（保留该条记录），省略时全部回滚。
        :return: 已回退的 ``(包名, revision)`` 列表。
        :raises MigrationError: revision 未声明 ``downgrade``，或 ``to`` 不存在。
        """
        discovered = await cls.discover()
        modules = discovered.get(package)
        if not modules:
            Logger.warning(f"No migrations discovered for package {package!r}.")
            return []
        if to is not None and to not in {module.revision for module in modules}:
            raise MigrationError(f"Unknown target revision {to!r} in package {package!r}.")
        applied = await cls._applied()
        results: list[tuple[str, str]] = []
        for migration in reversed(modules):
            if (package, migration.revision) not in applied:
                continue
            if to is not None and migration.revision == to:
                break
            if migration.downgrade is None:
                raise MigrationError(f"Migration {package}/{migration.revision} has no downgrade().")
            Logger.info(f"Reverting migration {package}/{migration.revision}.")
            await cls._run(migration, migration.downgrade, reverting=True)
            results.append((package, migration.revision))
        return results

    @classmethod
    async def stamp(cls, package: str, revisions: list[str]) -> None:
        """仅将 revision 标记为已应用并跳过执行。

        供旧数据库版本号转换与手动跳过使用。即使目标包尚未安装而无法发现其 revision，此处仍正常写入记录，
        避免后续安装该包时重复执行历史步骤。

        :param package: 包名。
        :param revisions: revision 列表。
        """
        discovered = await cls.discover()
        known = {module.revision: module for module in discovered.get(package, [])}
        applied = await cls._applied()
        for revision in revisions:
            if (package, revision) in applied:
                continue
            module = known.get(revision)
            if module is None and package in discovered:
                Logger.warning(f"Stamping unknown revision {package}/{revision}.")
            await SchemaMigration.create(
                package=package,
                revision=revision,
                checksum=module.checksum if module else None,
            )
            applied[(package, revision)] = module.checksum if module else None

    @classmethod
    async def _apply(cls, migration: MigrationModule) -> None:
        Logger.info(f"Applying migration {migration.package}/{migration.revision}.")
        await cls._run(migration, migration.upgrade)

    @classmethod
    async def _run(cls, migration: MigrationModule, entry: Callable, *, reverting: bool = False) -> None:
        conn = Tortoise.get_connection("default")
        if _dialect(conn) not in TRANSACTIONAL_DIALECTS:
            await entry(MigrationContext(conn))
            await cls._record(migration, reverting=reverting)
            return
        # 事务内获取的连接由事务上下文持有，模型查询与原始 SQL 均使用同一连接。
        async with in_transaction("default") as transaction:
            await entry(MigrationContext(transaction))
            await cls._record(migration, reverting=reverting)

    @classmethod
    async def _record(cls, migration: MigrationModule, *, reverting: bool) -> None:
        if reverting:
            await SchemaMigration.filter(package=migration.package, revision=migration.revision).delete()
        else:
            await SchemaMigration.create(
                package=migration.package,
                revision=migration.revision,
                checksum=migration.checksum,
            )


async def run_startup_migrations() -> None:
    """启动阶段迁移入口，先转换旧版本号，再执行各成员包的待应用 revision。"""
    from akaribot.core.database.legacy import convert_legacy_version

    await convert_legacy_version()
    applied = await MigrationRunner.upgrade()
    if applied:
        Logger.info(f"Applied {len(applied)} database migration(s).")
