"""已安装包清单入口。

CLI 通过子进程调用该入口获取已安装包清单。标准输出仅输出结果本身，日志与进度统一输出至标准错误。
``modules`` 字段直接读取自包清单的 ``provides_modules``，跳过模块加载。
"""

from __future__ import annotations

import argparse
import json
import sys

from akaribot.core.i18n import t_core
from akaribot.core.registry import PackageRegistry, declared_authors


def _summary(dist: str) -> str:
    if not dist:
        return ""
    try:
        from importlib.metadata import metadata

        return metadata(dist).get("Summary", "") or ""
    except Exception:  # noqa: BLE001 - 元数据缺失不应导致清单输出失败。
        return ""


def collect() -> dict:
    """收集已发现的模块与适配器包。

    :return: ``{"packages": [...], "incompatible": {...}}``。
    """
    PackageRegistry.discover(force=True)
    packages: list[dict] = []
    for kind, entries in (("module", PackageRegistry.modules()), ("adapter", PackageRegistry.adapters())):
        for name in sorted(entries):
            entry = entries[name]
            packages.append(
                {
                    "name": entry.name,
                    "kind": entry.kind,
                    "dist": entry.dist_name or f"akari-bot-{kind}-{entry.name}",
                    "version": entry.version,
                    "import_path": entry.import_path,
                    "root": str(entry.root),
                    "modules": list(entry.manifest.provides_modules),
                    # 供兼容性诊断使用，缺少该项时调用方仅能显示“未声明”，与 manifest 实际内容不符。
                    "requires_core_api": entry.manifest.requires_core_api,
                    # 供卸载清理使用，`owned_tables` 用于指定待删除的数据表，`config_table` 用于指定扁平配置文件名。
                    # CLI 直接读取这 2 项定位待清理的数据表与扁平配置文件。
                    "owned_tables": list(entry.manifest.owned_tables),
                    "config_table": entry.manifest.config_table or "",
                    "summary": _summary(entry.dist_name),
                    "developers": declared_authors(entry.root, entry.dist_name),
                }
            )
    return {"packages": packages, "incompatible": PackageRegistry.incompatible()}


def main(argv: list[str] | None = None) -> int:
    """入口。

    :param argv: 命令行参数，默认使用 ``sys.argv[1:]``。
    :return: 进程退出码。
    """
    parser = argparse.ArgumentParser(
        prog="python -m akaribot.core.entrypoints.registry",
        description=t_core("entrypoint.registry.help.desc"),
    )
    parser.add_argument("--json", action="store_true", help=t_core("entrypoint.registry.help.json"))
    args = parser.parse_args(argv)

    data = collect()
    if args.json:
        json.dump(data, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0

    for item in data["packages"]:
        print(f"{item['name']}\t{item['kind']}\t{item['dist']}\t{item['version']}\t{item['import_path']}")
    for name, reason in data["incompatible"].items():
        print(f"! {name}\t{reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
