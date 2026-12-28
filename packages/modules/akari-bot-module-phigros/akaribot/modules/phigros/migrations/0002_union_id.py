"""将 Phigros 绑定信息数据表主键迁移至 union_id。

旧版数据表以平台 ID 为主键，账号变更时会导致绑定丢失。union_id 沿用原有平台 ID，因此仅修改列名。同时新增国际服标记字段，已有记录默认按国服处理。
"""

from __future__ import annotations

from akaribot.core.api import MigrationContext

REVISION = "0002_union_id"

BIND_TABLE = "module_phigros_bind_info"


async def upgrade(ctx: MigrationContext) -> None:
    """
    修改主键列名并补充国际服标记。

    :param ctx: 迁移上下文。
    """
    if not await ctx.has_table(BIND_TABLE):
        return
    if await ctx.has_column(BIND_TABLE, "sender_id"):
        await ctx.rename_column(BIND_TABLE, "sender_id", "union_id", "VARCHAR(512) NOT NULL")
    if not await ctx.has_column(BIND_TABLE, "is_international"):
        await ctx.add_column(BIND_TABLE, "is_international", "INT", null=False, default="0")
    await ctx.backfill_union_binds("sender", BIND_TABLE)
