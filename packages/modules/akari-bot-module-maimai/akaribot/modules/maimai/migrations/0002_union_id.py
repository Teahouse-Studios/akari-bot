"""将 maimai 绑定数据表的主键列迁移为 union_id。

水鱼与落雪的绑定数据表使用 Union ID 作为主键，以便跨平台关联同一用户。
由于 Union ID 沿用平台 ID 的取值，迁移时仅需重命名主键列。
"""

from __future__ import annotations

from akaribot.core.api import MigrationContext

REVISION = "0002_union_id"

BIND_TABLES = ("module_maimai_diving_prober_bind_info", "module_maimai_lxns_prober_bind_info")


async def upgrade(ctx: MigrationContext) -> None:
    """
    将 2 张查分器绑定数据表的主键列重命名为 union_id。

    :param ctx: 迁移上下文。
    """
    for table in BIND_TABLES:
        if not await ctx.has_table(table):
            continue
        if await ctx.has_column(table, "sender_id"):
            await ctx.rename_column(table, "sender_id", "union_id", "VARCHAR(512) NOT NULL")
        await ctx.backfill_union_binds("sender", table)
