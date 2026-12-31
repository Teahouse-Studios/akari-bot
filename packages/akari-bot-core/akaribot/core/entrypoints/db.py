"""数据库迁移入口。

供 CLI 在安装、升级或卸载包后以子进程调用，通过读取 ``AKARI_INSTANCE_DIR`` 确定目标实例目录。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from packaging.utils import canonicalize_name

from akaribot.core.i18n import t_core


class PurgeError(RuntimeError):
    """卸载清理不满足前提条件，例如目标包未在发现结果中或无可删除的数据表。"""


def _is_installed(dist: str) -> bool:
    from akaribot.core.registry import PackageRegistry

    PackageRegistry.discover()
    for entries in (PackageRegistry.modules(), PackageRegistry.adapters()):
        for entry in entries.values():
            if entry.dist_name == dist:
                return True
    return False


def _owned_tables(dist: str) -> tuple[str, ...]:
    # `purge` 属于破坏性操作，表名仅从 `manifest` 读取并拒绝外部传入，确保各数据表所属的包仅由包自身声明。
    # 即使直接调用该入口，也无法删除未在 `manifest` 中声明的数据表。
    from akaribot.core.registry import PackageRegistry

    PackageRegistry.discover()
    wanted = canonicalize_name(dist)
    for entries in (PackageRegistry.modules(), PackageRegistry.adapters()):
        for entry in entries.values():
            name = entry.dist_name or f"akari-bot-{entry.kind}-{entry.name}"
            if canonicalize_name(name) != wanted:
                continue
            declared = tuple(str(table) for table in entry.manifest.owned_tables)
            if not declared:
                raise PurgeError(t_core("entrypoint.db.error.no_owned_tables", dist=dist))
            return declared
    reason = PackageRegistry.incompatible().get(wanted)
    detail = t_core("entrypoint.db.error.discovery_rejected_detail", reason=reason) if reason else ""
    raise PurgeError(t_core("entrypoint.db.error.package_not_installed", dist=dist, detail=detail))


async def _status() -> dict:
    from tortoise import Tortoise

    from akaribot.core.database import close_db, init_db
    from akaribot.core.database.migration import MigrationContext, MigrationRunner
    from akaribot.core.database.models import SchemaMigration

    await init_db(generate_schemas=False)
    try:
        discovered = await MigrationRunner.discover()
        has_table = await MigrationContext(Tortoise.get_connection("default")).has_table("schema_migrations")
        if has_table:
            pending = await MigrationRunner.pending()
            rows = await SchemaMigration.all()
        else:
            pending = {
                package: [module.revision for module in modules] for package, modules in discovered.items() if modules
            }
            rows = []
    finally:
        await close_db()

    applied_count: dict[str, int] = {}
    for row in rows:
        applied_count[row.package] = applied_count.get(row.package, 0) + 1

    return {
        "packages": {
            package: {
                "discovered": len(modules),
                "applied": applied_count.get(package, 0),
                "pending": pending.get(package, []),
            }
            for package, modules in sorted(discovered.items())
        }
    }


async def _upgrade(package: str | None) -> dict:
    from akaribot.core.database import close_db, init_db
    from akaribot.core.database.legacy import convert_legacy_version
    from akaribot.core.database.migration import MigrationRunner

    await init_db(generate_schemas=False)
    try:
        # 先调用 `generate_schemas` 创建基础数据表再运行迁移，避免全新实例因缺少 `schema_migrations` 表而失败。
        from tortoise import Tortoise

        await Tortoise.generate_schemas(safe=True)
        if package is not None:
            discovered = await MigrationRunner.discover()
            # 迁移记录按包标识存储，core 记录为 `"core"`，因此将 CLI 传入的 `akari-bot-core` 映射为 `"core"`。
            if package not in discovered and package == "akari-bot-core" and "core" in discovered:
                package = "core"
            if package not in discovered:
                # 缺少迁移目录属于合法状态，部分成员包无需迁移。仅当目标成员包未安装时才判定为输入参数错误。
                if not _is_installed(package):
                    print(
                        t_core("entrypoint.db.error.package_not_installed_plain", package=repr(package)),
                        file=sys.stderr,
                    )
                    raise SystemExit(2)
                print(t_core("entrypoint.db.upgrade.no_migrations", package=package), file=sys.stderr)
                return {"applied": []}
        # 旧版本号转换与按包应用迁移记录一并处理，旧数据库升级至指定版本后其迁移记录视为已应用。
        await convert_legacy_version()
        applied = await MigrationRunner.upgrade(package)
    finally:
        await close_db()
    return {"applied": [[name, revision] for name, revision in applied]}


async def _purge(package: str) -> dict:
    # 数据表不存在时按幂等成功处理，避免卸载流程因目标已达成而中断。
    # 如实返回缺失的表名，便于调用方区分本次删除项与执行前即不存在的项。
    from tortoise import Tortoise

    from akaribot.core.database import close_db, init_db
    from akaribot.core.database.migration import MigrationContext

    tables = _owned_tables(package)

    await init_db(generate_schemas=False)
    try:
        conn = Tortoise.get_connection("default")
        context = MigrationContext(conn)
        dropped: list[str] = []
        missing: list[str] = []
        for table in tables:
            if not await context.has_table(table):
                missing.append(table)
                continue
            await context.execute(f"DROP TABLE IF EXISTS {context.quote(table)};")
            dropped.append(table)
    finally:
        await close_db()
    return {"dist": package, "dropped": dropped, "missing": missing}


def _emit_purge(payload: dict, as_json: bool) -> None:
    if as_json:
        json.dump(payload, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return
    print(
        t_core(
            "entrypoint.db.purge.dropped",
            count=len(payload["dropped"]),
            tables=",".join(payload["dropped"]) or "-",
        )
    )
    if payload["missing"]:
        print(t_core("entrypoint.db.purge.missing", tables=",".join(payload["missing"])))


def main(argv: list[str] | None = None) -> int:
    """入口。

    :param argv: 命令行参数，默认使用 ``sys.argv[1:]``。
    :return: 进程退出码。
    """
    parser = argparse.ArgumentParser(
        prog="python -m akaribot.core.entrypoints.db",
        description=t_core("entrypoint.db.help.desc"),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help=t_core("entrypoint.db.help.status"))
    status.add_argument("--json", action="store_true", help=t_core("entrypoint.db.help.json"))

    upgrade = sub.add_parser("upgrade", help=t_core("entrypoint.db.help.upgrade"))
    upgrade.add_argument("--package", default=None, help=t_core("entrypoint.db.help.upgrade_package"))
    upgrade.add_argument("--json", action="store_true", help=t_core("entrypoint.db.help.json"))

    purge = sub.add_parser("purge", help=t_core("entrypoint.db.help.purge"))
    purge.add_argument("--package", required=True, help=t_core("entrypoint.db.help.purge_package"))
    purge.add_argument("--json", action="store_true", help=t_core("entrypoint.db.help.json"))

    args = parser.parse_args(argv)

    try:
        if args.command == "status":
            data = asyncio.run(_status())
            if args.json:
                json.dump(data, sys.stdout, ensure_ascii=False)
                sys.stdout.write("\n")
            else:
                for package, info in data["packages"].items():
                    pending = ",".join(info["pending"]) or "-"
                    print(
                        t_core(
                            "entrypoint.db.status.row",
                            package=package,
                            applied=info["applied"],
                            discovered=info["discovered"],
                            pending=pending,
                        )
                    )
            return 0

        if args.command == "purge":
            _emit_purge(asyncio.run(_purge(args.package)), args.json)
            return 0

        data = asyncio.run(_upgrade(args.package))
        if args.json:
            json.dump(data, sys.stdout, ensure_ascii=False)
            sys.stdout.write("\n")
        else:
            print(t_core("entrypoint.db.upgrade.applied", count=len(data["applied"])))
            for name, revision in data["applied"]:
                print(f"  {name}\t{revision}")
        return 0
    except SystemExit as exc:
        return int(exc.code or 0)
    except PurgeError as exc:
        # 调用方仅解析标准输出，失败原因必须同步写入标准输出的 JSON，避免仅写入标准错误而丢失结构化原因。
        if getattr(args, "json", False):
            json.dump(
                {"dist": args.package, "error": str(exc), "dropped": [], "missing": []}, sys.stdout, ensure_ascii=False
            )
            sys.stdout.write("\n")
        print(t_core("entrypoint.db.error.purge_failed", error=exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 入口层统一捕获异常，错误信息面向调用方展示。
        if getattr(args, "json", False):
            if hasattr(args, "package"):
                error_payload: dict[str, object] = {
                    "dist": args.package,
                    "error": str(exc),
                    "dropped": [],
                    "missing": [],
                }
            else:
                error_payload = {"error": str(exc)}
            json.dump(error_payload, sys.stdout, ensure_ascii=False)
            sys.stdout.write("\n")
        print(t_core("entrypoint.db.error.migration_failed", error=exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
