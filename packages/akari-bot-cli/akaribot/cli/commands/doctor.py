"""多实例配置检查。

``akaribot doctor`` 提供端口冲突、登录信息重复与孤立配置 3 项检查。该模块实现 CLI 内置检查，
core 的启动前检查另在 ``entrypoints/run.py`` 的 ``check_instance_conflicts`` 中实现。

检查规则：

- 端口冲突与登录信息重复检查覆盖全部已配置实例，相关实例未全部启用时作为警告输出。
- 登录信息仅比较同平台中由 manifest 的 ``credential_fields`` 声明的字段，并跳过空值与 ``<Replace me>`` 占位符。
- 孤立配置仅作为警告输出。已安装包清单不可用时跳过孤立配置检查，此时登录信息检查覆盖全部密钥字段。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape

from akaribot.cli import i18n
from akaribot.cli.adapter_store import (
    AdapterInstanceConfig,
    AdapterRegistry,
    AdapterScan,
    InstalledAdapter,
    InstanceLike,
    ListenEndpoint,
    client_name_for,
    config_root,
    fetch_adapters,
    hosts_overlap,
    is_placeholder,
    listen_endpoints,
    scan_adapter_instances,
)
from akaribot.cli.ui import emit_json, open_adapter_instance as open_instance

# 检查账号配置冲突时排除的常规配置键（例如开关项），多个实例取值相同属于正常情况。
CREDENTIAL_EXCLUDED_KEYS = frozenset({"enable"})


@dataclass(frozen=True)
class Conflict:
    """一项检查结论。

    :param kind: ``port`` / ``credential`` / ``orphan`` / ``config``。
    :param level: ``error`` 会以非零退出码退出，``warning`` 仅输出警告提示。
    :param message: 面向用户的检查结论说明。
    :param platform: 相关平台名称。跨平台或配置解析错误时为空字符串。
    :param instances: 相关配置表名。
    :param detail: 结构化细节，供 ``--json`` 输出。
    :param render_key: 报告展示用的文案键。空字符串表示直接使用 ``message``。
    :param render_params: 渲染 ``render_key`` 的插值参数。
    """

    kind: str
    level: str
    message: str
    platform: str = ""
    instances: tuple[str, ...] = ()
    detail: Mapping[str, Any] = field(default_factory=dict)
    render_key: str = ""
    render_params: Mapping[str, Any] = field(default_factory=dict)

    def render(self) -> str:
        """报告展示的本地化文案，缺少对应键时回退至 ``message``。"""
        return i18n.t(self.render_key, **self.render_params) if self.render_key else self.message

    def as_dict(self) -> dict[str, Any]:
        """转换为可序列化的字典。"""
        return {
            "kind": self.kind,
            "level": self.level,
            "platform": self.platform,
            "instances": list(self.instances),
            "message": self.message,
            "detail": dict(self.detail),
        }


def _label(config: AdapterInstanceConfig, registry: AdapterRegistry) -> str:
    client_name, inferred = client_name_for(config, registry)
    suffix = i18n.t("cli.doctor.conflict.inferred_suffix") if inferred else ""
    return i18n.t("cli.doctor.conflict.instance_label", table=config.table, client_name=client_name, suffix=suffix)


def _check_ports(scan: AdapterScan, registry: AdapterRegistry) -> list[Conflict]:
    observations: list[tuple[ListenEndpoint, AdapterInstanceConfig]] = []
    for config in scan.instances:
        adapter = registry.adapters.get(config.platform)
        declared = adapter.listen_fields if adapter else ()
        for endpoint in listen_endpoints(config.values, declared):
            if not endpoint.local or not endpoint.port:
                continue
            observations.append((endpoint, config))
    conflicts: list[Conflict] = []
    for index, (endpoint, config) in enumerate(observations):
        for other_endpoint, other in observations[index + 1 :]:
            if config.table == other.table or endpoint.port != other_endpoint.port:
                continue
            if not hosts_overlap(endpoint.host, other_endpoint.host):
                continue
            both_enabled = config.enabled and other.enabled
            first, second = _label(config, registry), _label(other, registry)
            render_params = {
                "address": endpoint.display(),
                "other_address": other_endpoint.display(),
                "first": first,
                "second": second,
                "note": "" if both_enabled else i18n.t("cli.doctor.conflict.not_all_enabled"),
            }
            conflicts.append(
                Conflict(
                    kind="port",
                    level="error" if both_enabled else "warning",
                    platform=config.platform if config.platform == other.platform else "",
                    message=i18n.t("cli.doctor.conflict.port", **render_params),
                    instances=(config.table, other.table),
                    detail={
                        "address": endpoint.display(),
                        "other_address": other_endpoint.display(),
                        "port": endpoint.port,
                    },
                    render_key="cli.doctor.conflict.port",
                    render_params=render_params,
                )
            )
    return conflicts


def _credential_items(
    config: AdapterInstanceConfig, adapter: InstalledAdapter | None, registry: AdapterRegistry
) -> list[tuple[str, str]]:
    if not registry.available:
        fields: Sequence[str] = tuple(config.secrets)
    elif adapter is None:
        fields = ()
    else:
        fields = adapter.credential_fields
    items: list[tuple[str, str]] = []
    for name in fields:
        if name in CREDENTIAL_EXCLUDED_KEYS:
            continue
        # 登录信息字段可能位于明文配置表中，例如 qqbot 的 qq_bot_appid 字段。
        value = config.secrets.get(name, config.values.get(name))
        if value is None or is_placeholder(value):
            continue
        if isinstance(value, str):
            if not value.strip():
                continue
        elif isinstance(value, (list, tuple, dict, set)) and not value:
            continue
        items.append((name, json.dumps(value, sort_keys=True, default=str)))
    return items


def _check_credentials(scan: AdapterScan, registry: AdapterRegistry) -> list[Conflict]:
    groups: dict[tuple[str, str, str], list[AdapterInstanceConfig]] = defaultdict(list)
    for config in scan.instances:
        adapter = registry.adapters.get(config.platform)
        for name, normalized in _credential_items(config, adapter, registry):
            groups[(config.platform, name, normalized)].append(config)
    conflicts: list[Conflict] = []
    for (platform, name, normalized), members in sorted(groups.items()):
        if len(members) < 2:
            continue
        all_enabled = all(member.enabled for member in members)
        labels = i18n.t("cli.common.list_separator").join(_label(member, registry) for member in members)
        render_params = {
            "labels": labels,
            "field": name,
            "length": len(normalized),
            "note": "" if all_enabled else i18n.t("cli.doctor.conflict.not_all_enabled"),
        }
        conflicts.append(
            Conflict(
                kind="credential",
                level="error" if all_enabled else "warning",
                platform=platform,
                message=i18n.t("cli.doctor.conflict.credential", **render_params),
                instances=tuple(member.table for member in members),
                detail={"field": name, "length": len(normalized), "tables": [member.table for member in members]},
                render_key="cli.doctor.conflict.credential",
                render_params=render_params,
            )
        )
    return conflicts


def _check_orphans(scan: AdapterScan, registry: AdapterRegistry) -> list[Conflict]:
    if not registry.available:
        return []
    conflicts: list[Conflict] = []
    for config in scan.instances:
        if config.platform in registry.adapters:
            continue
        render_params = {"path": config.path, "table": config.table, "platform": config.platform}
        conflicts.append(
            Conflict(
                kind="orphan",
                level="warning",
                platform=config.platform,
                message=i18n.t("cli.doctor.conflict.orphan", **render_params),
                instances=(config.table,),
                detail={"config_file": str(config.path), "table": config.table},
                render_key="cli.doctor.conflict.orphan",
                render_params=render_params,
            )
        )
    return conflicts


def local_conflicts(scan: AdapterScan, registry: AdapterRegistry) -> list[Conflict]:
    """使用 CLI 内置逻辑执行多实例 3 项检查。

    :param scan: 配置扫描结果。
    :param registry: 已安装适配器清单。
    :return: 结论列表，按种类与表名排序。
    """
    conflicts = [*_check_ports(scan, registry), *_check_credentials(scan, registry), *_check_orphans(scan, registry)]
    return sorted(conflicts, key=lambda item: (item.kind, item.instances))


app = typer.Typer(help=i18n.t("cli.doctor.help"), no_args_is_help=False)


@app.callback(invoke_without_command=True)
def run_checks(
    json_output: bool = typer.Option(False, "--json", help=i18n.t("cli.doctor.option_json")),
    strict: bool = typer.Option(False, "--strict", help=i18n.t("cli.doctor.option_strict")),
) -> None:
    """检查多实例部署的 3 类冲突，包括端口冲突、登录信息重复与孤立配置。

    存在 error 级结论时以非零退出码退出。指定 ``--strict`` 时，warning 级结论同样以非零退出码退出。
    """
    instance = open_instance()
    scan = scan_adapter_instances(instance)
    registry = fetch_adapters(instance)
    implementation = i18n.t("cli.doctor.report.implementation_local")
    conflicts = local_conflicts(scan, registry)
    conflicts.extend(
        Conflict(
            kind="config",
            level="error",
            message=i18n.t("cli.doctor.conflict.config", error=error),
            detail={"error": error},
            render_key="cli.doctor.conflict.config",
            render_params={"error": error},
        )
        for error in scan.errors
    )
    errors = [item for item in conflicts if item.level == "error"]
    warnings = [item for item in conflicts if item.level != "error"]

    if json_output:
        payload = {
            "instance_root": str(instance.root),
            "config_root": str(config_root(instance)),
            "implementation": implementation,
            "registry_available": registry.available,
            "registry_note": registry.note,
            "conflicts": [item.as_dict() for item in conflicts],
            "summary": {"error": len(errors), "warning": len(warnings)},
            "checks": _check_summary(scan, registry),
        }
        emit_json(payload)
    else:
        _print_report(instance, scan, registry, conflicts, errors, warnings)

    if errors or (strict and warnings):
        raise typer.Exit(1)


def _check_summary(scan: AdapterScan, registry: AdapterRegistry) -> dict[str, Any]:
    configured = {config.platform for config in scan.instances}
    unconfigured = sorted(set(registry.adapters) - configured)
    return {
        "instances": len(scan.instances),
        "installed_adapters": sorted(registry.adapters),
        "unconfigured_adapters": unconfigured,
        "orphan_check": "ran" if registry.available else "skipped",
        "credential_scope": (
            i18n.t("cli.doctor.credential_scope_manifest")
            if registry.available
            else i18n.t("cli.doctor.credential_scope_all_secrets")
        ),
    }


def _print_report(
    instance: InstanceLike,
    scan: AdapterScan,
    registry: AdapterRegistry,
    conflicts: Sequence[Conflict],
    errors: Sequence[Conflict],
    warnings: Sequence[Conflict],
) -> None:
    console = Console()
    summary = _check_summary(scan, registry)
    # 路径与消息中可能包含方括号（例如 IPv6 地址或 TOML 表名），因此先通过 escape 转义再交由 rich 解析标记。
    console.print(i18n.t("cli.doctor.report.instance_root", path=escape(str(instance.root))))
    console.print(i18n.t("cli.doctor.report.config_root", path=escape(str(config_root(instance)))))
    installed = i18n.t("cli.common.list_separator").join(summary["installed_adapters"])
    installed = installed or i18n.t("cli.doctor.report.none")
    console.print(i18n.t("cli.doctor.report.instances", count=summary["instances"], adapters=escape(installed)))
    if summary["unconfigured_adapters"]:
        names = i18n.t("cli.common.list_separator").join(summary["unconfigured_adapters"])
        console.print(i18n.t("cli.doctor.report.unconfigured", adapters=escape(names)))
    if not registry.available:
        console.print(i18n.t("cli.doctor.report.registry_unavailable", note=escape(registry.note)))
        console.print(i18n.t("cli.doctor.report.checks_degraded"))
    for item in conflicts:
        style = "red" if item.level == "error" else "yellow"
        console.print(f"[{style}]{escape(item.render())}[/{style}]")
    console.print(i18n.t("cli.doctor.report.summary", total=len(conflicts), errors=len(errors), warnings=len(warnings)))
