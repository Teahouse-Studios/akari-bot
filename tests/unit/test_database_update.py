"""数据库版本升级测试。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import core.database.update as database_update
from core.tester import Tester, func_case
from core.utils.url_audit import GlobalURLAllowlist, GlobalURLBlocklist, URLRuleError


def _patch_rule_paths(root: Path):
    allowlist_directory = root / "allowlist"
    blocklist_directory = root / "blocklist"
    return (
        patch.object(GlobalURLAllowlist, "directory", allowlist_directory),
        patch.object(GlobalURLAllowlist, "builtin_path", allowlist_directory / "global.txt"),
        patch.object(GlobalURLAllowlist, "user_path", allowlist_directory / "user.txt"),
        patch.object(GlobalURLBlocklist, "directory", blocklist_directory),
        patch.object(GlobalURLBlocklist, "builtin_path", blocklist_directory / "global.txt"),
        patch.object(GlobalURLBlocklist, "user_path", blocklist_directory / "user.txt"),
    )


async def _test_wiki_url_rules_are_migrated_idempotently():
    rows = {
        "module_wiki_allow_list": [
            {"api_link": "https://allowed.example/api.php"},
            {"api_link": r"regex:https://[a-z]{2}\.allowed\.example/w/api\.php"},
        ],
        "module_wiki_block_list": [
            {"api_link": "https://blocked.example/api.php"},
            {"api_link": r"regex:https://[a-z]{2}\.blocked\.example/w/api\.php"},
        ],
    }
    conn = AsyncMock()

    async def execute_query_dict(query, *args):
        for table, records in rows.items():
            if table in query:
                return records
        return []

    conn.execute_query_dict.side_effect = execute_query_dict

    with TemporaryDirectory() as temp_dir:
        path_patches = _patch_rule_paths(Path(temp_dir))
        with path_patches[0], path_patches[1], path_patches[2], path_patches[3], path_patches[4], path_patches[5]:
            GlobalURLAllowlist.clear_cache()
            GlobalURLBlocklist.clear_cache()
            with patch.object(database_update, "has_table", new=AsyncMock(return_value=True)):
                await database_update.update_database_to_v4(conn)
                await database_update.update_database_to_v4(conn)

            allowlist_lines = GlobalURLAllowlist.user_path.read_text(encoding="utf-8").splitlines()
            blocklist_lines = GlobalURLBlocklist.user_path.read_text(encoding="utf-8").splitlines()
            result = (
                allowlist_lines == [record["api_link"] for record in rows["module_wiki_allow_list"]]
                and blocklist_lines == [record["api_link"] for record in rows["module_wiki_block_list"]]
                and GlobalURLAllowlist.is_allowed("https://allowed.example/api.php")
                and GlobalURLAllowlist.is_allowed("https://zh.allowed.example/w/api.php")
                and GlobalURLBlocklist.is_blocked("https://blocked.example/api.php")
                and GlobalURLBlocklist.is_blocked("https://en.blocked.example/w/api.php")
                and conn.execute_query.await_count == 4
            )
            GlobalURLAllowlist.clear_cache()
            GlobalURLBlocklist.clear_cache()
            return result


async def _test_invalid_rule_preserves_source_table():
    conn = AsyncMock()
    conn.execute_query_dict.return_value = [{"api_link": "regex:.*"}]

    with TemporaryDirectory() as temp_dir:
        path_patches = _patch_rule_paths(Path(temp_dir))
        with path_patches[0], path_patches[1], path_patches[2], path_patches[3], path_patches[4], path_patches[5]:
            GlobalURLAllowlist.clear_cache()
            with patch.object(database_update, "has_table", new=AsyncMock(return_value=True)):
                try:
                    await database_update.update_database_to_v4(conn)
                except URLRuleError as exc:
                    result = exc.reason == "broad_regex" and conn.execute_query.await_count == 0
                else:
                    result = False
            GlobalURLAllowlist.clear_cache()
            return result


async def _test_jobqueue_v5_migration_drops_and_recreates_table():
    for db_type, drop_statement in (
        ("sqlite", 'DROP TABLE IF EXISTS "job_queues";'),
        ("mysql", "DROP TABLE IF EXISTS `job_queues`;"),
    ):
        conn = AsyncMock()
        generate_schemas = AsyncMock()

        with (
            patch.object(database_update, "db_type", db_type),
            patch.object(database_update.Tortoise, "generate_schemas", new=generate_schemas),
        ):
            await database_update.update_database_to_v5(conn)

        if not (
            conn.execute_query.await_count == 1
            and conn.execute_query.await_args.args == (drop_statement,)
            and generate_schemas.await_count == 1
            and generate_schemas.await_args.kwargs.get("safe") is True
        ):
            return False
    return True


async def _test_jobqueue_v5_migration_recreates_current_sqlite_schema():
    conn = database_update.Tortoise.get_connection("default")
    await conn.execute_query('DROP TABLE IF EXISTS "job_queues";')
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
    await conn.execute_query("""
        INSERT INTO "job_queues" ("task_id", "target_client", "action")
        VALUES ('00000000-0000-0000-0000-000000000001', 'client:test', 'legacy.action');
    """)

    try:
        with patch.object(database_update, "db_type", "sqlite"):
            await database_update.update_database_to_v5(conn)

        columns = {row["name"] for row in await conn.execute_query_dict('PRAGMA table_info("job_queues");')}
        indexes = set()
        for index in await conn.execute_query_dict('PRAGMA index_list("job_queues");'):
            index_columns = await conn.execute_query_dict(f'PRAGMA index_info("{index["name"]}");')
            indexes.add(tuple(column["name"] for column in index_columns))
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
    finally:
        await conn.execute_query('DROP TABLE IF EXISTS "job_queues";')
        await database_update.Tortoise.generate_schemas(safe=True)


async def _test_diving_fish_v6_migration_adds_oauth_columns():
    conn = database_update.Tortoise.get_connection("default")
    table = "module_maimai_diving_prober_bind_info"
    # 先还原成升级前的表结构：只有旧列，且带一行旧数据。
    await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
    await conn.execute_query(f"""
        CREATE TABLE "{table}" (
            "union_id" VARCHAR(512) PRIMARY KEY,
            "username" VARCHAR(512) NOT NULL
        );
    """)
    await conn.execute_query(f'INSERT INTO "{table}" ("union_id", "username") VALUES (\'sender|1\', \'legacy\');')

    try:
        with patch.object(database_update, "db_type", "sqlite"):
            await database_update.update_database_to_v6(conn)
            await database_update.update_database_to_v6(conn)

        columns = {row["name"] for row in await conn.execute_query_dict(f'PRAGMA table_info("{table}");')}
        rows = await conn.execute_query_dict(f'SELECT * FROM "{table}";')
        return (
            {"union_id", "username", "refresh_token", "subject"} <= columns
            and len(rows) == 1
            # 旧行没有 refresh token，需由用户重新完成一次绑定。
            and rows[0]["refresh_token"] is None
        )
    finally:
        await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
        await database_update.Tortoise.generate_schemas(safe=True)


async def _test_lxns_v6_migration_replaces_friend_code_with_oauth_columns():
    conn = database_update.Tortoise.get_connection("default")
    table = "module_maimai_lxns_prober_bind_info"
    # 先还原成升级前的表结构：只有旧好友码列，且带一行旧数据。
    await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
    await conn.execute_query(f"""
        CREATE TABLE "{table}" (
            "union_id" VARCHAR(512) PRIMARY KEY,
            "friend_code" VARCHAR(512) NOT NULL
        );
    """)
    await conn.execute_query(
        f'INSERT INTO "{table}" ("union_id", "friend_code") VALUES (\'sender|2\', \'1234567890\');'
    )

    try:
        with patch.object(database_update, "db_type", "sqlite"):
            await database_update.update_database_to_v6(conn)
            await database_update.update_database_to_v6(conn)

        columns = {row["name"] for row in await conn.execute_query_dict(f'PRAGMA table_info("{table}");')}
        rows = await conn.execute_query_dict(f'SELECT * FROM "{table}";')
        return (
            {"union_id", "refresh_token"} <= columns
            and len(rows) == 1
            # 旧行保留下来但没有 refresh token，需由用户重新完成一次绑定。
            and rows[0]["refresh_token"] is None
        )
    finally:
        await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
        await database_update.Tortoise.generate_schemas(safe=True)


async def _test_push_priority_v7_migration_adds_column():
    conn = database_update.Tortoise.get_connection("default")
    table = "target_union_bind"
    # 先还原成升级前的表结构：没有推送优先级列，且带一行旧数据。
    await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
    await conn.execute_query(f"""
        CREATE TABLE "{table}" (
            "target_id" VARCHAR(512) PRIMARY KEY,
            "union_id" VARCHAR(512) NOT NULL,
            "bound_at" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            "channel_id" INT NOT NULL DEFAULT 1
        );
    """)
    await conn.execute_query(
        f'INSERT INTO "{table}" ("target_id", "union_id") VALUES (\'V7TEST|Group|1\', \'target|v7\');'
    )

    try:
        with patch.object(database_update, "db_type", "sqlite"):
            await database_update.update_database_to_v7(conn)
            await database_update.update_database_to_v7(conn)

        columns = {row["name"] for row in await conn.execute_query_dict(f'PRAGMA table_info("{table}");')}
        rows = await conn.execute_query_dict(f'SELECT * FROM "{table}";')
        return "push_priority" in columns and len(rows) == 1 and rows[0]["push_priority"] == 0
    finally:
        await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
        await database_update.Tortoise.generate_schemas(safe=True)


async def _test_captcha_reminder_stage_v8_migration_adds_column():
    conn = database_update.Tortoise.get_connection("default")
    table = "module_captcha_challenge"
    # 先还原成升级前的表结构：验证码挑战表没有提醒阶段列，且带一行旧数据。
    await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
    try:
        with patch.object(database_update, "db_type", "sqlite"):
            # 模块从未启用时这张表不存在，迁移应静默跳过。
            await database_update.update_database_to_v8(conn)

        await conn.execute_query(f"""
            CREATE TABLE "{table}" (
                "challenge_id" VARCHAR(64) NOT NULL PRIMARY KEY,
                "status" VARCHAR(32) NOT NULL DEFAULT 'preparing'
            );
        """)
        await conn.execute_query(f"""INSERT INTO "{table}" ("challenge_id") VALUES ('v8test');""")

        with patch.object(database_update, "db_type", "sqlite"):
            await database_update.update_database_to_v8(conn)
            await database_update.update_database_to_v8(conn)

        columns = {row["name"] for row in await conn.execute_query_dict(f'PRAGMA table_info("{table}");')}
        rows = await conn.execute_query_dict(f'SELECT * FROM "{table}";')
        return "reminder_stage" in columns and len(rows) == 1 and rows[0]["reminder_stage"] == 0
    finally:
        await conn.execute_query(f'DROP TABLE IF EXISTS "{table}";')
        await database_update.Tortoise.generate_schemas(safe=True)


@func_case
async def test_database_update(tester: Tester):
    await tester.test(_test_wiki_url_rules_are_migrated_idempotently, "Wiki URL 规则幂等迁入全局名单")
    await tester.test(_test_invalid_rule_preserves_source_table, "URL 规则迁移失败时保留旧表")
    await tester.test(
        _test_jobqueue_v5_migration_drops_and_recreates_table,
        "JobQueue v5 删除旧任务表并触发安全建表",
    )
    await tester.test(
        _test_jobqueue_v5_migration_recreates_current_sqlite_schema,
        "JobQueue v5 丢弃旧任务并重建当前 SQLite 表结构",
    )
    await tester.test(
        _test_diving_fish_v6_migration_adds_oauth_columns,
        "水鱼绑定 v6 补充 OAuth 列并保留旧数据",
    )
    await tester.test(
        _test_lxns_v6_migration_replaces_friend_code_with_oauth_columns,
        "落雪绑定 v6 补充 OAuth 列并删除旧好友码列",
    )
    await tester.test(
        _test_push_priority_v7_migration_adds_column,
        "场景绑定 v7 补充推送优先级列并保留旧数据",
    )
    await tester.test(
        _test_captcha_reminder_stage_v8_migration_adds_column,
        "验证码挑战 v8 补充提醒阶段列并保留旧数据",
    )
    return tester
