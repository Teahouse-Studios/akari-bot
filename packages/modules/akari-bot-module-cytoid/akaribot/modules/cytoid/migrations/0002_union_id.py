"""将 Cytoid 绑定数据表的主键列迁移为 ``union_id``。

该迁移将平台 ID 主键列重命名为 ``union_id``，使跨平台绑定记录沿用既有 ID 取值。
"""

from __future__ import annotations

from akaribot.core.api import MigrationContext

REVISION = "0002_union_id"

BIND_TABLES = ("module_cytoid_bind_info",)


async def upgrade(ctx: MigrationContext) -> None:
    """
    将绑定数据表主键列重命名为 ``union_id``。

    :param ctx: 迁移上下文。
    """
    for table in BIND_TABLES:
        if not await ctx.has_table(table):
            continue
        if await ctx.has_column(table, "sender_id"):
            await ctx.rename_column(table, "sender_id", "union_id", "VARCHAR(512) NOT NULL")
        await ctx.backfill_union_binds("sender", table)
