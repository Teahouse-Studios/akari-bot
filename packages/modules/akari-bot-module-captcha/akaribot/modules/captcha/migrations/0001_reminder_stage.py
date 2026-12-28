"""为入群验证记录数据表补充 reminder_stage 列。"""

from __future__ import annotations

from akaribot.core.api import MigrationContext

REVISION = "0001_reminder_stage"

CHALLENGE_TABLE = "module_captcha_challenge"


async def upgrade(ctx: MigrationContext) -> None:
    """
    为入群验证记录数据表补充提醒阶段列。

    :param ctx: 迁移上下文。
    """
    # 未启用该模块时该数据表可能不存在，此时无需迁移。
    if not await ctx.has_table(CHALLENGE_TABLE):
        return
    if await ctx.has_column(CHALLENGE_TABLE, "reminder_stage"):
        return
    await ctx.add_column(CHALLENGE_TABLE, "reminder_stage", "INT", null=False, default="0")
