"""旧版数据库版本号到 ``schema_migrations`` 的一次性转换。

该模块仅读取既有 ``database_version`` 表中的整数版本号，将不超过该版本号的迁移记录（revision）
标记为已应用，后续结构与数据升级统一由 :mod:`akaribot.core.database.migration` 执行。
"""

from akaribot.core.database.models import DBVersion, SchemaMigration
from akaribot.core.logger import Logger

# 旧版数字版本号的最高值，转换完成后由 schema_migrations 记录迁移状态。
LATEST_LEGACY_VERSION = 6

# 旧版本号与 (包名, revision) 的对照表，包名与 PackageRegistry.migration_dirs() 的键保持一致。
# 转换时将不超过既有版本号的迁移记录标记为已应用，避免重复执行对应步骤。
LEGACY_MAP: dict[int, list[tuple[str, str]]] = {
    1: [("core", "0001_initial")],
    2: [("core", "0002_banned_users_and_nullable_sender")],
    3: [
        ("core", "0003_union_core"),
        ("akari-bot-module-cytoid", "0002_union_id"),
        ("akari-bot-module-maimai", "0002_union_id"),
        ("akari-bot-module-phigros", "0002_union_id"),
        ("akari-bot-module-wiki", "0002_union_id"),
    ],
    4: [("akari-bot-module-wiki", "0003_url_rules_to_global")],
    5: [("core", "0005_rebuild_job_queues")],
    6: [("akari-bot-module-maimai", "0003_oauth_columns")],
}


async def convert_legacy_version() -> int | None:
    """将旧版本号转换为 ``schema_migrations`` 记录。

    仅在 ``schema_migrations`` 为空且 ``database_version`` 存在记录时执行一次。
    不超过该版本号的 revision 均写入为已应用，剩余 revision 交由迁移执行器处理。

    :return: 转换前的旧版本号，无需转换时返回 ``None``。
    """
    if await SchemaMigration.all().exists():
        return None
    row = await DBVersion.first()
    if row is None:
        return None

    version = row.version
    from akaribot.core.database.migration import MigrationRunner

    revisions: dict[str, list[str]] = {}
    for legacy_version in sorted(LEGACY_MAP):
        if legacy_version > version:
            break
        for package, revision in LEGACY_MAP[legacy_version]:
            revisions.setdefault(package, []).append(revision)
    for package, package_revisions in revisions.items():
        await MigrationRunner.stamp(package, package_revisions)

    Logger.info(f"Converted legacy database version {version} to schema_migrations.")
    return version
