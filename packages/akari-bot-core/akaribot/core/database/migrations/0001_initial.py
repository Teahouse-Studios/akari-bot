"""core 初始版本。

v1 版本的数据表由 ``generate_schemas`` 按模型直接创建，无需额外结构变更。该迁移记录（revision）仅用于
为 core 提供可依赖的起点。
"""

from __future__ import annotations

from akaribot.core.database.migration import MigrationContext

REVISION = "0001_initial"
DEPENDS_ON = None


async def upgrade(ctx: MigrationContext) -> None:
    """
    初始迁移，无实际变更。

    :param ctx: 迁移上下文。
    """
