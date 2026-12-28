"""核心表的 v3 变更，将数据关联主键由平台 ID 调整为 Union。

平台场景可能更换账号，数据若以平台 ID 为主键，更换账号即等同于更换用户。
关联至 Union 后，多个平台身份可以共享同一份数据。

核心 2 张表随之重命名以与模型名称一致，统计与审计表则保留原始 ID 并额外新增 Union 列，
历史记录不受影响。
"""

from __future__ import annotations

import orjson

from akaribot.core.database.migration import MigrationContext

REVISION = "0003_union_core"
DEPENDS_ON = "0002_banned_users_and_nullable_sender"

# 旧表名到新表名的映射。若表已由 generate_schemas 按新模型创建，必须先移除该空表再重命名。
CORE_RENAME_TABLES = {
    "sender_info": "sender_union_info",
    "target_info": "target_union_info",
}

# 主键列重命名为 union_id。历史数据的 Union ID 沿用原平台 ID，因此仅需要重命名。
CORE_RENAME_COLUMNS = {
    "sender_id": ["sender_union_info"],
    "target_id": ["target_union_info"],
}

# 统计与审计表保留原始 ID，额外新增 Union 列用于聚合。
UNION_RECORD_TABLES = ["analytics_data", "unfriendly_actions"]

# 轮询与区间统计所需的索引。job_queues 每 100 ms 轮询一次，analytics_data 需要按区间反复聚合，
# 两者均会随数据量增长转为全表扫描。v5 重建了 job_queues，因此创建索引前必须确认目标列依然存在。
CORE_INDEXES = (
    ("job_queues", ("target_client", "status"), "idx_job_queues_client_status"),
    ("analytics_data", ("timestamp",), "idx_analytics_data_timestamp"),
)


async def upgrade(ctx: MigrationContext) -> None:
    """
    执行 v3 的核心变更。

    模块表的列重命名由各模块包各自的迁移记录（revision）完成，核心迁移仅处理 core 数据表。

    :param ctx: 迁移上下文。
    """
    await _rename_tables(ctx)
    await _rename_columns(ctx)
    await ctx.backfill_union_binds("sender", "sender_union_info")
    await ctx.backfill_union_binds("target", "target_union_info")
    await _ensure_channel_ids(ctx)
    await _drop_legacy_bots_id(ctx)
    await _add_union_record_columns(ctx)
    await _create_indexes(ctx)


async def _rename_tables(ctx: MigrationContext) -> None:
    for old_table, new_table in CORE_RENAME_TABLES.items():
        if not await ctx.has_table(old_table):
            continue
        if await ctx.has_table(new_table):
            rows = await ctx.fetch_all(f"SELECT COUNT(*) AS cnt FROM {ctx.quote(new_table)};")
            if rows and rows[0]["cnt"]:
                continue
            await ctx.execute(f"DROP TABLE {ctx.quote(new_table)};")
        await ctx.rename_table(old_table, new_table)


async def _rename_columns(ctx: MigrationContext) -> None:
    for old_column, tables in CORE_RENAME_COLUMNS.items():
        for table in tables:
            if not await ctx.has_column(table, old_column):
                continue
            await ctx.rename_column(table, old_column, "union_id", "VARCHAR(512) NOT NULL")


async def _ensure_channel_ids(ctx: MigrationContext) -> None:
    # 通道编号必须在组内顺延。若均保留默认值，同一 Union 下的场景会被视为同一消息通道，命令与推送会相互去重。
    if not await ctx.has_table("target_union_bind"):
        return
    if not await ctx.has_column("target_union_bind", "channel_id"):
        await ctx.add_column("target_union_bind", "channel_id", "INT", null=False, default="1")
    rows = await ctx.fetch_all(
        f"SELECT {ctx.quote('target_id')}, {ctx.quote('union_id')} "
        f"FROM {ctx.quote('target_union_bind')} "
        f"ORDER BY {ctx.quote('union_id')}, {ctx.quote('bound_at')}, {ctx.quote('target_id')};"
    )
    current_union = None
    channel_id = 0
    for row in rows:
        if row["union_id"] != current_union:
            current_union = row["union_id"]
            channel_id = 1
        else:
            channel_id += 1
        # 仅更新 channel_id，避免依赖后续 revision 才添加的列。
        await ctx.execute(
            f"UPDATE {ctx.quote('target_union_bind')} "
            f"SET {ctx.quote('channel_id')} = {ctx.placeholder} "
            f"WHERE {ctx.quote('target_id')} = {ctx.placeholder};",
            [channel_id, row["target_id"]],
        )


async def _drop_legacy_bots_id(ctx: MigrationContext) -> None:
    # 旧版 connect 将互认记录保存为扁平列表，无法按场景反向定位删除。
    # 当前版本使用 2 级字典，此处清除旧格式数据，重新执行 bind auto 即可重建。
    if not await ctx.has_table("target_union_info"):
        return
    rows = await ctx.fetch_all(
        f"SELECT {ctx.quote('union_id')}, {ctx.quote('target_data')} FROM {ctx.quote('target_union_info')};"
    )
    for row in rows:
        raw = row["target_data"]
        if isinstance(raw, (str, bytes)):
            data = orjson.loads(raw)
        elif isinstance(raw, dict):
            data = dict(raw)
        else:
            continue
        if isinstance(data, dict) and isinstance(data.get("bots_id"), list):
            data.pop("bots_id")
            await ctx.execute(
                f"UPDATE {ctx.quote('target_union_info')} "
                f"SET {ctx.quote('target_data')} = {ctx.placeholder} "
                f"WHERE {ctx.quote('union_id')} = {ctx.placeholder};",
                [orjson.dumps(data).decode("utf-8"), row["union_id"]],
            )


async def _add_union_record_columns(ctx: MigrationContext) -> None:
    for table in UNION_RECORD_TABLES:
        if not await ctx.has_table(table):
            continue
        for column, source in (("target_union_id", "target_id"), ("sender_union_id", "sender_id")):
            if await ctx.has_column(table, column):
                continue
            await ctx.add_column(table, column, "VARCHAR(512)")
            await ctx.execute(
                f"UPDATE {ctx.quote(table)} SET {ctx.quote(column)} = {ctx.quote(source)} "
                f"WHERE {ctx.quote(column)} IS NULL;"
            )


async def _create_indexes(ctx: MigrationContext) -> None:
    for table, columns, index_name in CORE_INDEXES:
        if not await ctx.has_column(table, columns[0]):
            continue
        if await ctx.has_index(table, columns[0]):
            continue
        await ctx.create_index(table, list(columns), index_name)
