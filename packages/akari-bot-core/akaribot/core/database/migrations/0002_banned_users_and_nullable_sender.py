"""核心表的 v2 变更。

为 ``target_info`` 增设独立索引列 ``banned_users``，拆分原 ``target_data.ban`` 字段，以区分“未封禁”与
“字段缺失”，判定时无需解析整份场景数据。

``analytics_data.sender_id`` 同步调整为可空，以容纳无发送者的记录。
"""

from __future__ import annotations

from akaribot.core.database.migration import MigrationContext

REVISION = "0002_banned_users_and_nullable_sender"
DEPENDS_ON = "0001_initial"

# 旧数据库当前表名仍为 target_info。若表已重命名为 target_union_info，说明已执行过该步骤。
LEGACY_TARGET_TABLE = "target_info"

SQLITE_TARGET_REBUILD = """
PRAGMA foreign_keys=off;

CREATE TABLE _new_target_info (
    target_id VARCHAR(512) PRIMARY KEY,
    blocked BOOLEAN NOT NULL,
    muted BOOLEAN NOT NULL,
    locale VARCHAR(32) NOT NULL,
    modules JSON NOT NULL DEFAULT '[]',
    custom_admins JSON NOT NULL DEFAULT '[]',
    banned_users JSON NOT NULL DEFAULT '[]',
    target_data JSON NOT NULL DEFAULT '{}'
);

INSERT INTO _new_target_info (target_id, blocked, muted, locale, modules, custom_admins, banned_users, target_data)
SELECT target_id, blocked, muted, locale, modules, custom_admins, '[]', target_data FROM target_info;

DROP TABLE target_info;
ALTER TABLE _new_target_info RENAME TO target_info;

PRAGMA foreign_keys=on;
"""

SQLITE_ANALYTICS_REBUILD = """
PRAGMA foreign_keys=off;

CREATE TABLE _new_analytics_data (
    id INTEGER PRIMARY KEY,
    module_name VARCHAR(512) NOT NULL,
    module_type VARCHAR(512) NOT NULL,
    target_id VARCHAR(512) NOT NULL,
    sender_id VARCHAR(512),
    command TEXT,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO _new_analytics_data (id, module_name, module_type, target_id, sender_id, command, timestamp)
SELECT id, module_name, module_type, target_id, sender_id, command, timestamp FROM analytics_data;

DROP TABLE analytics_data;
ALTER TABLE _new_analytics_data RENAME TO analytics_data;

PRAGMA foreign_keys=on;
"""

MYSQL_TARGET_ADD_COLUMN = "ALTER TABLE target_info ADD COLUMN banned_users JSON DEFAULT NULL AFTER custom_admins;"

MYSQL_TARGET_MIGRATE_BAN = """
UPDATE target_info
SET banned_users =
        IF(
            JSON_CONTAINS_PATH(target_data, 'one', '$.ban'),
            JSON_EXTRACT(target_data, '$.ban'),
            JSON_ARRAY()
        ),
    target_data  = JSON_REMOVE(target_data, '$.ban');
"""


async def upgrade(ctx: MigrationContext) -> None:
    """
    执行 v2 变更。

    :param ctx: 迁移上下文。
    """
    await _add_banned_users(ctx)
    await _make_sender_id_nullable(ctx)


async def _add_banned_users(ctx: MigrationContext) -> None:
    if not await ctx.has_table(LEGACY_TARGET_TABLE):
        return
    if await ctx.has_column(LEGACY_TARGET_TABLE, "banned_users"):
        return
    if ctx.db_type == "sqlite":
        await ctx.execute_script(SQLITE_TARGET_REBUILD)
        return
    await ctx.execute(MYSQL_TARGET_ADD_COLUMN)
    await ctx.execute(MYSQL_TARGET_MIGRATE_BAN)


async def _make_sender_id_nullable(ctx: MigrationContext) -> None:
    if not await ctx.has_table("analytics_data"):
        return
    if not await ctx.has_column("analytics_data", "sender_id"):
        return
    if await ctx.column_is_nullable("analytics_data", "sender_id"):
        return
    if ctx.db_type == "sqlite":
        await ctx.execute_script(SQLITE_ANALYTICS_REBUILD)
        return
    await ctx.execute("ALTER TABLE analytics_data MODIFY sender_id VARCHAR(512) NULL;")
