from __future__ import annotations

import asyncio
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from akaribot.cli import config_files, i18n
from akaribot.cli.instances import InstanceRegistry, probe_running
from akaribot.cli.tui import _compat as compat
from akaribot.cli.tui import context, layout_tree
from akaribot.cli.tui.client import (
    CliClient,
    CliClientError,
    OperationResult,
    fetch_registry_snapshot,
    invalidate_registry_cache,
    local_doctor_payload,
    run_local_core_json,
    tail_text,
    use_local_cli,
)

STATE_RUNNING = "running"
STATE_STOPPED = "stopped"
STATE_UNKNOWN = "unknown"

INSTANCE_META_FILENAME = "akaribot.toml"
INSTANCE_DIR_ENV = "AKARI_INSTANCE_DIR"
LOCK_FILENAME = ".bot.lock"
CONFIG_DIRNAME = "config"
CONFIG_GLOB = "*.toml"

# 标签必须按当前语言解析，因此常量仅保存文案键。
_STATE_KEYS = {
    STATE_RUNNING: "cli.tui.dashboard.state_running",
    STATE_STOPPED: "cli.tui.dashboard.state_stopped",
    STATE_UNKNOWN: "cli.tui.dashboard.state_unknown",
}
_STATE_MARKS = {STATE_RUNNING: "●", STATE_STOPPED: "○", STATE_UNKNOWN: "?"}

CORE_DIST_CANDIDATES = ("akari-bot-core", "akaribot-core", "akaribot", "core")
"""``module list --json`` 中 core 的候选分发名与模块名称，比较时不区分大小写。"""

UPDATE_SOURCE_PENDING_KEY = "cli.tui.dashboard.update_source_pending"
"""更新提示的占位来源说明文案键，未注入更新检查回调函数时该行为空并显示该说明。"""


def _pending_update_source() -> str:
    return i18n.t(UPDATE_SOURCE_PENDING_KEY)


# 切换实例会重新挂载页面，操作记录保存在应用实例上供新页面读取。
_USE_REQUEST_ATTR = "_dashboard_use_requested"


# 实例创建包含依赖解析与安装过程，超时上限必须覆盖网络下载耗时。
INIT_TIMEOUT_SECONDS = 1800.0
SERVICE_CLI_TIMEOUT_SECONDS = 60.0
CLI_WRITE_TIMEOUT_SECONDS = 60.0
SETUP_TIMEOUT_SECONDS = 60.0

SETUP_BUTTONS: tuple[tuple[str, str], ...] = (
    ("adapters", "goto-adapters"),
    ("config", "goto-config"),
    ("run", "goto-run"),
    ("doctor", "goto-doctor"),
)
"""首次使用引导区的按钮定义，包含页面键与控件 ID，文案键为 ``setup_button_<页面键>``。"""

_WORKSPACE_ID = "page-dashboard"
_DEFAULT_LAYOUT: layout_tree.DockNode = layout_tree.DockSplit(
    "dashboard-top",
    "y",
    0.28,
    layout_tree.DockLeaf("instances"),
    layout_tree.DockSplit(
        "dashboard-lower",
        "y",
        0.28,
        layout_tree.DockLeaf("setup"),
        layout_tree.DockLeaf("fields"),
        fixed_first=6,
    ),
    fixed_first=9,
)
_NARROW_LAYOUT: layout_tree.DockNode = layout_tree.DockSplit(
    "dashboard-top",
    "y",
    0.40,
    layout_tree.DockLeaf("instances"),
    layout_tree.DockSplit(
        "dashboard-lower",
        "y",
        0.40,
        layout_tree.DockLeaf("setup"),
        layout_tree.DockLeaf("fields"),
        fixed_first=4,
    ),
    fixed_first=8,
)


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _result_summary(result: OperationResult) -> str:
    line = _first_line(result.detail)
    if not line:
        return result.message
    return f"{result.message}{i18n.t('cli.tui.common.error_separator')}{line}"


def _count_of(value: Any) -> int | None:
    # bool 属于 int 的子类，统计字段必须明确排除布尔值。
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _missing_text(reason: str) -> str:
    if reason:
        return i18n.t("cli.tui.dashboard.setup_value_missing_reason", reason=reason)
    return i18n.t("cli.tui.dashboard.setup_value_missing")


def _count_placeholders(paths: Sequence[Path]) -> int:
    return config_files.count_placeholders(paths)


@dataclass(frozen=True)
class DashboardSnapshot:
    """实例概览快照。

    :param instance_root: 实例根目录的绝对路径。
    :param instance_name: ``[instance] name``。
    :param instance_mode: ``installed`` 或 ``workspace``。
    :param locale: 实例默认语言。
    :param core_version: core 版本号。无法获取时为空字符串。
    :param core_origin: core 版本的来源说明（``akaribot.toml`` 或 ``module list --json``）。
    :param running: 运行状态。``None`` 表示锁文件检查不可用。
    :param running_detail: 运行状态的判断依据说明，包含锁文件路径与回退原因。
    :param update_hint: 更新提示。空字符串表示无更新提示。
    :param update_source: 更新提示的来源说明。
    :param error: 读取过程中的非致命错误，供界面在末行展示。
    """

    instance_root: str = ""
    instance_name: str = ""
    instance_mode: str = ""
    locale: str = ""
    core_version: str = ""
    core_origin: str = ""
    running: bool | None = None
    running_detail: str = ""
    update_hint: str = ""
    update_source: str = field(default_factory=_pending_update_source)
    error: str = ""

    @property
    def state(self) -> str:
        """将运行状态转换为 :data:`STATE_RUNNING` 等取值。"""
        if self.running is None:
            return STATE_UNKNOWN
        return STATE_RUNNING if self.running else STATE_STOPPED

    @property
    def state_label(self) -> str:
        """返回运行状态的本地化标签，带状态标记。"""
        key = _STATE_KEYS.get(self.state)
        return f"{_STATE_MARKS[self.state]} {i18n.t(key) if key else self.state}"


@dataclass(frozen=True)
class InstanceRow:
    """实例清单记录。

    :param name: 注册名称。未注册的当前实例为空字符串。
    :param root: 实例根目录。
    :param locale: 实例默认语言。
    :param running: 是否正在运行。检查失败时为 ``None``。
    :param autostart: 是否在服务启动时自动启动。
    :param restart_on_crash: 崩溃后是否自动重启。
    :param registered: 是否已在注册表中。
    """

    name: str
    root: Path
    locale: str = ""
    running: bool | None = False
    autostart: bool = False
    restart_on_crash: bool = False
    registered: bool = True

    @property
    def state_label(self) -> str:
        """返回运行状态的本地化标签。"""
        state = STATE_UNKNOWN if self.running is None else (STATE_RUNNING if self.running else STATE_STOPPED)
        key = _STATE_KEYS.get(state)
        mark = _STATE_MARKS[state]
        return f"{mark} {i18n.t(key) if key else state}".strip()

    def marks(self) -> str:
        """返回自动启动与崩溃重启策略标记。"""
        marks: list[str] = []
        if self.autostart:
            marks.append(i18n.t("cli.tui.dashboard.mark_autostart"))
        if self.restart_on_crash:
            marks.append(i18n.t("cli.tui.dashboard.mark_crash_restart"))
        return " ".join(marks)


@dataclass(frozen=True)
class ServiceRow:
    """服务状态的单行摘要。

    :param backend: ``launchd`` / ``systemd`` / ``unsupported``。
    :param installed: 单元文件是否存在。
    :param enabled: 系统是否已注册。无法检查时为 ``None``。
    :param path: 单元文件路径。
    :param detail: 面向用户的简要说明。
    """

    backend: str = ""
    installed: bool = False
    enabled: bool | None = None
    path: Path | None = None
    detail: str = ""


@runtime_checkable
class ServiceControl(Protocol):
    """读取服务状态并预览计划。安装与卸载通过 :class:`CliRunner` 执行。"""

    def service_status(self) -> ServiceRow:
        """返回服务单元状态。"""

    def preview_service(self, action: str) -> OperationResult:
        """执行 ``akaribot service <操作> --dry-run``，返回预览输出。

        :param action: ``install`` 或 ``uninstall``。
        """


class SystemServiceControl:
    """通过 ``akaribot service`` 子进程读取服务状态并生成预览。

    :param timeout: 子进程超时秒数。
    :param runner: 子进程执行函数，签名与 :func:`subprocess.run` 相同，可供测试注入。
    """

    def __init__(
        self,
        *,
        timeout: float = SERVICE_CLI_TIMEOUT_SECONDS,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.timeout = timeout
        self._client = CliClient(timeout=timeout, runner=runner)

    @staticmethod
    def _row(payload: Mapping[str, Any]) -> ServiceRow:
        raw_path = str(payload.get("path") or "").strip()
        raw_enabled = payload.get("enabled")
        enabled = raw_enabled if isinstance(raw_enabled, bool) else None
        return ServiceRow(
            backend=str(payload.get("backend") or "unsupported"),
            installed=bool(payload.get("installed")),
            enabled=enabled,
            path=Path(raw_path) if raw_path else None,
            detail=str(payload.get("detail") or ""),
        )

    def service_status(self) -> ServiceRow:
        """读取当前服务单元状态。默认在进程内查询，测试注入或指定外部 CLI 时通过子进程查询。"""
        if self._client.is_local:
            try:
                from akaribot.cli.service import ServiceBackend, detect_backend

                report = ServiceBackend(kind=detect_backend(), home=Path.home()).status()
            except Exception as error:  # noqa: BLE001 - 服务状态检查失败时仅展示原因，保持界面运行。
                return ServiceRow(backend="unsupported", installed=False, detail=f"{type(error).__name__}: {error}")
            return self._row(report.as_dict())
        try:
            payload = self._client.run_json(("service", "status", "--json"), timeout=self.timeout, expect_mapping=True)
        except CliClientError as error:
            if error.kind == "timeout":
                return ServiceRow(
                    backend="unsupported",
                    installed=False,
                    detail=i18n.t("cli.tui.dashboard.setup_cli_timeout", seconds=f"{self.timeout:g}"),
                )
            if error.kind in ("missing", "oserror") and error.cause is not None:
                detail = f"{type(error.cause).__name__}: {error.cause}"
            else:
                detail = tail_text(error.stderr) or tail_text(error.stdout) or f"exit {error.returncode}"
            return ServiceRow(backend="unsupported", installed=False, detail=detail)
        return self._row(payload)

    def preview_service(self, action: str) -> OperationResult:
        """通过 ``akaribot service <操作> --dry-run`` 生成预览文本。"""
        label = i18n.t(f"cli.tui.dashboard.service_preview_label_{action}")
        return self._client.run_operation(
            ("service", action, "--dry-run"),
            label=label,
            timeout=self.timeout,
            timeout_message=i18n.t("cli.tui.dashboard.cli_timeout", label=label, seconds=f"{self.timeout:g}"),
        )


class StaticServiceControl:
    """固定服务状态的模拟对象，供自动化检查使用。

    :param status: ``service_status`` 的返回值。
    :param preview_result: ``preview_service`` 的返回值。默认为成功。
    """

    def __init__(
        self,
        status: ServiceRow | None = None,
        *,
        preview_result: OperationResult | None = None,
    ) -> None:
        self._status = status or ServiceRow(backend="launchd", installed=False)
        self._preview = preview_result or OperationResult(
            True, i18n.t("cli.tui.dashboard.service_preview_stub_ok"), "stub"
        )
        self.calls = {"status": 0, "preview": 0}
        self.previewed: list[str] = []

    def service_status(self) -> ServiceRow:
        self.calls["status"] += 1
        return self._status

    def set_status(self, status: ServiceRow) -> None:
        """替换模拟对象记录的服务状态，模拟单元文件在界面之外出现或消失。"""
        self._status = status

    def preview_service(self, action: str) -> OperationResult:
        self.calls["preview"] += 1
        self.previewed.append(action)
        return self._preview


@runtime_checkable
class CliRunner(Protocol):
    """写入操作的执行接口，对应一次 ``akaribot <子命令>`` 调用。"""

    def run(self, args: Sequence[str], *, label: str) -> OperationResult:
        """执行子命令并返回操作结果。

        :param args: 仅包含子命令及其参数。
        :param label: 操作结果使用的名称。
        """


class SubprocessCliRunner:
    """通过 CLI 子进程调用写入子命令。

    :param timeout: 子进程超时秒数。
    :param runner: 子进程执行函数，签名与 :func:`subprocess.run` 相同，可供测试注入。
    """

    def __init__(
        self,
        *,
        timeout: float = CLI_WRITE_TIMEOUT_SECONDS,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.timeout = timeout
        self._client = CliClient(timeout=timeout, runner=runner)

    def run(self, args: Sequence[str], *, label: str) -> OperationResult:
        return self._client.run_operation(
            args,
            label=label,
            timeout=self.timeout,
            timeout_message=i18n.t("cli.tui.dashboard.cli_timeout", label=label, seconds=f"{self.timeout:g}"),
        )


@runtime_checkable
class InitRunner(Protocol):
    """新建实例的执行接口。测试注入模拟对象，生产环境通过 ``akaribot init`` 子进程执行。"""

    def create(self, root: Path, *, managed_venv: bool, locale: str) -> OperationResult:
        """创建实例并返回操作结果。

        :param root: 新实例根目录。
        :param managed_venv: 是否创建托管 venv。设为 ``False`` 时使用当前环境。
        :param locale: 实例默认语言。
        """


class SubprocessInitRunner:
    """默认实现，通过 ``akaribot init`` 子进程创建实例。

    :param timeout: 子进程超时秒数。包含 core 与适配器的安装时间。
    :param runner: 子进程执行函数，签名与 :func:`subprocess.run` 相同，可供测试注入。
    """

    def __init__(
        self,
        *,
        timeout: float = INIT_TIMEOUT_SECONDS,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.timeout = timeout
        self._client = CliClient(timeout=timeout, runner=runner)

    def create(self, root: Path, *, managed_venv: bool, locale: str) -> OperationResult:
        args = ["init", str(root), "--non-interactive", "--locale", locale]
        if not managed_venv:
            args.append("--no-venv")
        label = i18n.t("cli.tui.dashboard.new_label", root=root)
        return self._client.run_operation(
            args,
            label=label,
            # 目标目录由 init 命令创建，子进程必须以父目录作为工作目录。
            cwd=root.parent,
            root=root,
            timeout=self.timeout,
            timeout_message=i18n.t("cli.tui.dashboard.cli_timeout", label=label, seconds=f"{self.timeout:g}"),
        )


class StaticInitRunner:
    """固定结果的模拟执行器，供自动化检查使用。

    :param result: ``create`` 的返回值。默认为成功。
    """

    def __init__(self, result: OperationResult | None = None) -> None:
        self._result = result or OperationResult(True, i18n.t("cli.tui.dashboard.new_stub_ok"), "stub")
        self.created: list[tuple[str, bool, str]] = []

    def create(self, root: Path, *, managed_venv: bool, locale: str) -> OperationResult:
        self.created.append((str(root), managed_venv, locale))
        return self._result


@runtime_checkable
class InstanceListSource(Protocol):
    """本机实例清单的数据源接口。写入操作交由 :class:`CliRunner` 通过命令层执行。"""

    def list_instances(self) -> tuple[InstanceRow, ...]:
        """返回注册表中的实例，附带实时运行状态。"""


class RegistryInstanceListSource:
    """读取本机注册表，逐条检查锁文件。

    :param registry: 注册表，默认使用默认位置。
    :param probe: 检查运行状态的函数 ``(root) -> bool | None``，可供测试注入。
    """

    def __init__(
        self,
        registry: Any | None = None,
        *,
        probe: Callable[[Path], bool | None] | None = None,
    ) -> None:
        self.registry = registry if registry is not None else InstanceRegistry()
        self.calls = {"list": 0}
        self._probe = probe or probe_running

    def list_instances(self) -> tuple[InstanceRow, ...]:
        self.calls["list"] += 1
        rows: list[InstanceRow] = []
        for entry in self.registry.load():
            rows.append(
                InstanceRow(
                    name=entry.name,
                    root=entry.root,
                    locale=entry.locale,
                    running=self._probe(entry.root),
                    autostart=entry.autostart,
                    restart_on_crash=entry.restart_on_crash,
                )
            )
        active = context.active_root()
        if active is not None and self.registry.find_by_root(active) is None:
            # 当前实例可能尚未完成注册，实例清单必须包含该实例。
            rows.append(InstanceRow(name="", root=active, running=self._probe(active), registered=False))
        return tuple(rows)


class StaticInstanceListSource:
    """固定清单的模拟数据源，供自动化检查使用。

    :param rows: 清单内容。
    """

    def __init__(self, rows: Sequence[InstanceRow] = ()) -> None:
        self._rows = list(rows)
        self.calls = {"list": 0}

    def list_instances(self) -> tuple[InstanceRow, ...]:
        self.calls["list"] += 1
        return tuple(self._rows)


@dataclass(frozen=True)
class SetupSummary:
    """首次使用摘要。

    :param unconfigured_adapters: 已安装但未配置的适配器数量。``None`` 表示未获取。
    :param pending_placeholders: 待填写的占位符数量。``None`` 表示未获取。
    :param doctor_errors: 最近一次诊断的错误级别结论数量。``None`` 表示未获取。
    :param doctor_warnings: 最近一次诊断的警告级别结论数量。``None`` 表示未获取。
    :param adapters_reason: 适配器数量未获取的原因。获取成功时为空字符串。
    :param placeholders_reason: 占位符数量的统计方式说明。core 返回完整统计时为空字符串。
    :param doctor_reason: 诊断结论未获取的原因。获取成功时为空字符串。
    :param placeholders_estimated: 占位符数量是否来自配置文本标记的估算。
    """

    unconfigured_adapters: int | None = None
    pending_placeholders: int | None = None
    doctor_errors: int | None = None
    doctor_warnings: int | None = None
    adapters_reason: str = ""
    placeholders_reason: str = ""
    doctor_reason: str = ""
    placeholders_estimated: bool = False


def _placeholders_text(summary: SetupSummary) -> str:
    if summary.pending_placeholders is None:
        return _missing_text(summary.placeholders_reason)
    if summary.placeholders_reason:
        return i18n.t(
            "cli.tui.dashboard.setup_placeholders_value_note",
            count=summary.pending_placeholders,
            reason=summary.placeholders_reason,
        )
    return i18n.t("cli.tui.dashboard.setup_placeholders_value", count=summary.pending_placeholders)


@runtime_checkable
class SetupSummarySource(Protocol):
    """首次使用摘要的数据源接口。测试注入模拟对象，生产环境通过子进程与本机配置文件读取。"""

    def summary(self) -> SetupSummary:
        """返回摘要数据。"""


class StaticSetupSummarySource:
    """固定摘要的模拟数据源，供自动化检查使用。

    :param summary: ``summary`` 的返回值。默认提供完整的模拟摘要。
    :param error: 指定后每次读取均抛出该异常，用于验证读取失败时的处理。
    """

    def __init__(self, summary: SetupSummary | None = None, *, error: Exception | None = None) -> None:
        self._summary = summary if summary is not None else SetupSummary(0, 0, 0, 0)
        self._error = error
        self.calls = {"summary": 0}

    def summary(self) -> SetupSummary:
        self.calls["summary"] += 1
        if self._error is not None:
            raise self._error
        return self._summary

    def set_summary(self, summary: SetupSummary) -> None:
        """替换模拟对象记录的摘要，模拟配置或诊断结论在界面之外变化。"""
        self._summary = summary


class LocalSetupSummarySource:
    """通过 CLI 获取诊断与占位符统计。占位符命令失败时按配置标记估算并注明原因。

    :param root: 实例根目录。默认在读取数据时按界面当前实例解析。
    :param timeout: 子进程超时秒数。
    :param runner: 子进程执行函数，签名与 :func:`subprocess.run` 相同，可供测试注入。
    """

    def __init__(
        self,
        *,
        root: Path | str | None = None,
        timeout: float = SETUP_TIMEOUT_SECONDS,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.root = Path(root) if root is not None else None
        self.timeout = timeout
        self._client = CliClient(root=root, timeout=timeout, runner=runner)
        self.calls = {"summary": 0}
        self.last_argv: tuple[str, ...] = ()

    def summary(self) -> SetupSummary:
        self.calls["summary"] += 1
        root = context.resolve_root_optional(self.root)
        if root is None:
            reason = i18n.t("cli.tui.dashboard.setup_src_no_instance")
            return SetupSummary(adapters_reason=reason, placeholders_reason=reason, doctor_reason=reason)
        adapters, errors, warnings, adapters_reason, doctor_reason = self._doctor(root)
        placeholders, placeholders_reason, placeholders_estimated = self._placeholders(root)
        return SetupSummary(
            unconfigured_adapters=adapters,
            pending_placeholders=placeholders,
            doctor_errors=errors,
            doctor_warnings=warnings,
            adapters_reason=adapters_reason,
            placeholders_reason=placeholders_reason,
            doctor_reason=doctor_reason,
            placeholders_estimated=placeholders_estimated,
        )

    def _doctor(self, root: Path) -> tuple[int | None, int | None, int | None, str, str]:
        argv = self._client.argv("doctor", "--json")
        self.last_argv = tuple(argv)
        if self._client.is_local:
            try:
                payload: Mapping[str, Any] = local_doctor_payload(root, timeout=self.timeout)
            except Exception as error:  # noqa: BLE001 - 诊断失败时仅记录原因，其余摘要字段继续读取。
                reason = i18n.t("cli.tui.dashboard.setup_doctor_unreadable", code=1)
                detail = str(error).strip()
                if detail:
                    reason = f"{reason}{i18n.t('cli.tui.common.error_separator')}{detail}"
                return None, None, None, reason, reason
        else:
            # 诊断发现错误时返回非零退出码，但标准输出中仍包含有效统计数据。
            try:
                payload = self._client.run_json(
                    (), raw_argv=argv, root=root, timeout=self.timeout, allow_nonzero=True, expect_mapping=True
                )
            except CliClientError as error:
                if error.kind == "timeout":
                    reason = i18n.t("cli.tui.dashboard.setup_cli_timeout", seconds=f"{self.timeout:g}")
                    return None, None, None, reason, reason
                if error.kind in ("missing", "oserror") and error.cause is not None:
                    reason = f"{type(error.cause).__name__}: {error.cause}"
                    return None, None, None, reason, reason
                reason = i18n.t("cli.tui.dashboard.setup_doctor_unreadable", code=error.returncode)
                tail = tail_text(error.stderr) or tail_text(error.stdout)
                if tail:
                    reason = f"{reason}{i18n.t('cli.tui.common.error_separator')}{tail}"
                return None, None, None, reason, reason
        unreadable = i18n.t("cli.tui.dashboard.setup_checks_unreadable")
        checks = payload.get("checks")
        checks = checks if isinstance(checks, Mapping) else {}
        summary = payload.get("summary")
        summary = summary if isinstance(summary, Mapping) else {}
        unconfigured = checks.get("unconfigured_adapters")
        adapters: int | None = None
        adapters_reason = ""
        if payload.get("registry_available") is False:
            adapters_reason = str(payload.get("registry_note") or "").strip() or unreadable
        elif isinstance(unconfigured, Sequence) and not isinstance(unconfigured, (str, bytes)):
            adapters = len(unconfigured)
        else:
            adapters_reason = unreadable
        errors = _count_of(summary.get("error"))
        warnings = _count_of(summary.get("warning"))
        doctor_reason = "" if errors is not None and warnings is not None else unreadable
        return adapters, errors, warnings, adapters_reason, doctor_reason

    def _placeholders(self, root: Path) -> tuple[int | None, str, bool]:
        try:
            if self._client.is_local:
                config_dir = root / CONFIG_DIRNAME
                tables = sorted({path.stem for path in config_dir.rglob(CONFIG_GLOB)}) if config_dir.is_dir() else []
                args = (
                    ("placeholders", "--tables", ",".join(tables), "--json") if tables else ("placeholders", "--json")
                )
                payload = run_local_core_json(root, "config", *args, timeout=self.timeout, expect_mapping=True)
            else:
                payload = self._client.run_json(
                    ("config", "placeholders", "--json"), root=root, timeout=self.timeout, expect_mapping=True
                )
        except CliClientError as error:
            if error.kind == "timeout":
                detail = i18n.t("cli.tui.dashboard.setup_placeholders_timeout", seconds=f"{self.timeout:g}")
                return self._estimate_placeholders(root, detail)
            if error.kind in ("missing", "oserror") and error.cause is not None:
                return self._estimate_placeholders(root, f"{type(error.cause).__name__}: {error.cause}")
            if error.kind == "exit":
                failed = i18n.t("cli.tui.dashboard.setup_placeholders_failed", code=error.returncode)
                detail = _first_line(tail_text(error.stderr) or tail_text(error.stdout)) or failed
                return self._estimate_placeholders(root, detail)
            reason = i18n.t("cli.tui.dashboard.setup_placeholders_unreadable", code=error.returncode)
            tail = _first_line(tail_text(error.stderr) or tail_text(error.stdout))
            if tail:
                reason = f"{reason}{i18n.t('cli.tui.common.error_separator')}{tail}"
            return self._estimate_placeholders(root, reason)
        count = _count_of(payload.get("count"))
        if count is None:
            reason = i18n.t("cli.tui.dashboard.setup_placeholders_unreadable", code=0)
            return self._estimate_placeholders(root, reason)
        failed_tables = payload.get("failed")
        if isinstance(failed_tables, Mapping) and failed_tables:
            names = i18n.t("cli.common.list_separator").join(str(name) for name in failed_tables)
            reason = i18n.t(
                "cli.tui.dashboard.setup_placeholders_partial_reason",
                count=len(failed_tables),
                tables=names,
            )
            return count, reason, False
        return count, "", False

    def _estimate_placeholders(self, root: Path, detail: str) -> tuple[int | None, str, bool]:
        # core 统计数据不可用时按配置标记估算，摘要必须注明估算方式。
        try:
            paths = sorted((root / CONFIG_DIRNAME).rglob(CONFIG_GLOB))
        except OSError as error:
            reason = i18n.t(
                "cli.tui.dashboard.setup_placeholders_estimate_unavailable",
                detail=detail,
                error=f"{type(error).__name__}: {error}",
            )
            return None, reason, True
        reason = i18n.t("cli.tui.dashboard.setup_placeholders_estimated_reason", detail=detail)
        return _count_placeholders(paths), reason, True


def meta_core_version(doc: Any) -> str:
    """从 ``akaribot.toml`` 的候选位置获取 core 版本，缺失时返回空字符串。"""
    for section, key in (("core", "version"), ("instance", "core_version"), ("runtime", "core_version")):
        table = doc.get(section) if isinstance(doc, Mapping) else None
        if isinstance(table, Mapping):
            value = table.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


@runtime_checkable
class DashboardSource(Protocol):
    """概览页数据源接口。测试注入模拟对象，运行时通过文件系统与子进程读取。"""

    def snapshot(self) -> DashboardSnapshot:
        """返回完整快照，包括版本查询结果。"""

    def probe_running(self) -> bool | None:
        """仅检查运行状态，开销与读取单个锁文件相当。"""


class StaticDashboardSource:
    """纯内存固定快照的模拟数据源。

    :param snapshot: 初始快照。默认构造模拟实例。
    :param running: 初始运行状态。为 ``None`` 时沿用快照自身的取值，构造后可通过
        :meth:`set_running` 修改为 ``True`` / ``False`` / ``None`` 以检查界面随之变化。
    """

    def __init__(
        self,
        snapshot: DashboardSnapshot | None = None,
        *,
        running: bool | None = None,
    ) -> None:
        base = snapshot or DashboardSnapshot(
            instance_root="/tmp/fake-instance",
            instance_name="fake",
            instance_mode="installed",
            locale="zh_cn",
            core_version="9.9.9",
            core_origin="stub",
            running=False,
            update_hint="",
        )
        self._snapshot = replace(base, running=base.running if running is None else running)
        self.calls = {"snapshot": 0, "probe": 0}

    def snapshot(self) -> DashboardSnapshot:
        self.calls["snapshot"] += 1
        return self._snapshot

    def probe_running(self) -> bool | None:
        self.calls["probe"] += 1
        return self._snapshot.running

    def set_running(self, value: bool | None) -> None:
        """改写模拟对象的运行状态，模拟实例启动与停止。"""
        self._snapshot = replace(self._snapshot, running=value)

    def set_snapshot(self, snapshot: DashboardSnapshot) -> None:
        """整份替换模拟对象快照，模拟实例重建或版本变化。"""
        self._snapshot = snapshot


class LocalDashboardSource:
    """通过文件系统与子进程读取实例信息。

    :param root: 实例根目录。默认按 ``AKARI_INSTANCE_DIR`` 与向上查找定位。
    :param start: 向上查找的起点，默认为当前工作目录。
    :param timeout: 子进程超时秒数，仅在需要补充获取版本时使用。
    :param runner: 子进程执行函数，签名与 :func:`subprocess.run` 相同，可供测试注入。
    :param instance_factory: 构造 ``Instance`` 的回调函数，可供测试注入。
    :param module_source: 用于获取版本的模块数据源。默认复用模块页的子进程实现。
    :param update_probe: 返回更新提示的回调函数。未注入时更新提示为空。
    """

    def __init__(
        self,
        *,
        root: Path | str | None = None,
        start: Path | str | None = None,
        timeout: float = 60.0,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        instance_factory: Callable[[Path], Any] | None = None,
        module_source: Any | None = None,
        update_probe: Callable[[], str] | None = None,
    ) -> None:
        self.root = Path(root) if root is not None else None
        self.start = Path(start) if start is not None else None
        self.timeout = timeout
        self.calls = {"snapshot": 0, "probe": 0}
        self.last_error = ""
        self.last_probe_error = ""
        self._runner = runner
        self._instance_factory = instance_factory
        self._module_source = module_source
        self._update_probe = update_probe

    def snapshot(self) -> DashboardSnapshot:
        self.calls["snapshot"] += 1
        root = self._root()
        if root is None:
            self.last_error = i18n.t(
                "cli.tui.dashboard.src_no_instance",
                path=self._origin_text(),
                meta=INSTANCE_META_FILENAME,
            )
            return DashboardSnapshot(instance_root=self._origin_text(), error=self.last_error)
        fields, meta_error = self._read_meta(root)
        version = fields.pop("core_version", "")
        origin = INSTANCE_META_FILENAME if version else ""
        if not version:
            version, origin = self._version_from_cli(root)
        hint, hint_source = self._update_hint()
        self.last_error = meta_error
        return DashboardSnapshot(
            instance_root=str(root),
            instance_name=fields.get("name", ""),
            instance_mode=fields.get("mode", ""),
            locale=fields.get("locale", ""),
            core_version=version,
            core_origin=origin,
            running=self.probe_running(),
            running_detail=self._running_detail(root),
            update_hint=hint,
            update_source=hint_source,
            error=meta_error,
        )

    def probe_running(self) -> bool | None:
        self.calls["probe"] += 1
        self.last_probe_error = ""
        root = self._root()
        if root is None:
            self.last_probe_error = i18n.t("cli.tui.dashboard.src_root_unknown")
            return None
        instance = self._instance(root)
        if instance is not None:
            try:
                return bool(instance.is_running())
            except Exception as error:  # noqa: BLE001 - 异常时回退至本机锁文件检查，保持界面运行。
                self.last_probe_error = i18n.t(
                    "cli.tui.dashboard.src_probe_failed", kind=type(error).__name__, error=error
                )
        return probe_running(root)

    def _root(self) -> Path | None:
        return context.resolve_root_optional(self.root, start=self.start)

    def _origin_text(self) -> str:
        return str(self.root or self.start or Path.cwd())

    def _instance(self, root: Path) -> Any | None:
        if self._instance_factory is not None:
            try:
                return self._instance_factory(root)
            except Exception as error:  # noqa: BLE001 - 模拟对象失败同样回退。
                self.last_probe_error = i18n.t(
                    "cli.tui.dashboard.src_stub_failed", kind=type(error).__name__, error=error
                )
                return None
        try:
            from akaribot.cli.instance import Instance
        except ImportError as error:
            self.last_probe_error = i18n.t("cli.tui.dashboard.src_instance_unavailable", error=error)
            return None
        try:
            return Instance(root)
        except Exception as error:  # noqa: BLE001 - 实例构造失败仅作为回退原因记录。
            self.last_probe_error = i18n.t(
                "cli.tui.dashboard.src_instance_failed", kind=type(error).__name__, error=error
            )
            return None

    def _read_meta(self, root: Path) -> tuple[dict[str, str], str]:
        try:
            from akaribot.cli.instance import InstanceMeta
        except ImportError as error:
            return {}, i18n.t("cli.tui.dashboard.src_instance_unavailable", error=error)
        try:
            meta = InstanceMeta.load(root)
        except Exception as error:  # noqa: BLE001 - 元数据读取失败不应导致整页空白。
            return {}, i18n.t(
                "cli.tui.dashboard.src_meta_read_failed",
                file=INSTANCE_META_FILENAME,
                kind=type(error).__name__,
                error=error,
            )
        return {
            "name": meta.name,
            "mode": meta.mode,
            "locale": meta.locale,
            "core_version": meta_core_version(meta.doc),
        }, ""

    def _version_from_cli(self, root: Path) -> tuple[str, str]:
        if self._module_source is None and self._instance_factory is None and use_local_cli(runner=self._runner):
            try:
                snapshot = fetch_registry_snapshot(root, timeout=self.timeout)
                if snapshot.error is not None:
                    raise snapshot.error
            except Exception as error:  # noqa: BLE001 - 失败仅写入来源说明。
                return "", i18n.t("cli.tui.dashboard.src_list_failed", kind=type(error).__name__, error=error)
            candidates = {name.casefold() for name in CORE_DIST_CANDIDATES}
            for info in snapshot.packages.values():
                names = {info.name.casefold(), info.dist.casefold()}
                if names & candidates:
                    return info.version or "", "module list --json"
            return "", i18n.t("cli.tui.dashboard.src_no_core_record")
        source = self._resolve_module_source(root)
        if source is None:
            return "", i18n.t("cli.tui.dashboard.src_modules_unavailable")
        try:
            records = source.list_modules()
        except Exception as error:  # noqa: BLE001 - 失败仅写入来源说明。
            return "", i18n.t("cli.tui.dashboard.src_list_failed", kind=type(error).__name__, error=error)
        candidates = {name.casefold() for name in CORE_DIST_CANDIDATES}
        for record in records:
            names = {record.name.casefold(), record.dist.casefold()}
            if names & candidates:
                return record.version or "", "module list --json"
        return "", i18n.t("cli.tui.dashboard.src_no_core_record")

    def _resolve_module_source(self, root: Path) -> Any | None:
        if self._module_source is not None:
            return self._module_source
        try:
            from akaribot.cli.tui.modules import SubprocessModuleSource
        except ImportError:
            return None
        return SubprocessModuleSource(
            root=root,
            timeout=self.timeout,
            runner=self._runner,
            instance_factory=(lambda: self._instance_factory(root)) if self._instance_factory else None,
        )

    def _update_hint(self) -> tuple[str, str]:
        if self._update_probe is None:
            return "", _pending_update_source()
        try:
            hint = str(self._update_probe() or "").strip()
        except Exception as error:  # noqa: BLE001 - 更新检查失败时记录错误说明，其余字段正常展示。
            return "", i18n.t("cli.tui.dashboard.src_probe_callback_failed", kind=type(error).__name__, error=error)
        if not hint:
            return "", i18n.t(
                "cli.tui.dashboard.update_source_probe_no_hint", source=i18n.t("cli.tui.dashboard.update_source_probe")
            )
        return hint, i18n.t("cli.tui.dashboard.update_source_probe")

    def _running_detail(self, root: Path) -> str:
        text = i18n.t("cli.tui.dashboard.running_detail_lock", path=str(root / LOCK_FILENAME))
        if self.last_probe_error:
            text = f"{text}{i18n.t('cli.tui.common.error_separator')}{self.last_probe_error}"
        return text


class DashboardPage(compat.StatusLogMixin, compat.Vertical):
    """概览页控件。

    :param source: 数据源，默认为 :class:`LocalDashboardSource`。
    :param instances: 实例清单数据源，默认读取本机注册表。
    :param service_control: 服务状态与预览接口，默认为 :class:`SystemServiceControl`。
    :param setup: 首次使用摘要的数据源。默认使用应用注入的 ``dashboard_setup``，未提供时使用
        :class:`LocalSetupSummarySource`。
    :param init_runner: 新建实例的执行接口，默认通过 ``akaribot init`` 子进程执行。
    :param cli_runner: 写入操作的执行接口，默认通过 ``akaribot <子命令>`` 子进程执行。
    :param cache_ttl: 快照缓存有效期（秒）。缓存有效期内刷新仅重绘界面并复用已缓存版本。
    :param refresh_interval: 锁文件检查周期（秒）。自动化检查可调大该值以避免定时刷新干扰。
    """

    DEFAULT_CSS = """
    DashboardPage {
        layout: vertical;
        height: 1fr;
    }
    DashboardPage #dashboard-body {
        height: 1fr;
    }
    DashboardPage #instances-caption {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    DashboardPage #instance-list {
        width: 1fr;
        height: 1fr;
        min-height: 4;
        border: round $panel;
    }
    DashboardPage #instance-list > ListItem {
        padding: 0 1;
    }
    DashboardPage #instance-list Static {
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    DashboardPage #service {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    DashboardPage #setup {
        height: 2;
        padding: 0 1;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    DashboardPage #setup-guide {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    DashboardPage.compact #setup-guide {
        display: none;
    }
    DashboardPage #setup-actions {
        height: auto;
        padding: 0 0 0 1;
    }
    DashboardPage #setup-actions Button, DashboardPage.compact #actions Button {
        height: 1;
        min-height: 1;
        max-width: 100%;
        border: none;
        padding: 0 1;
        background: $panel;
        color: $text;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    DashboardPage #setup-actions Button:hover, DashboardPage.compact #actions Button:hover {
        background: $primary 30%;
        color: $text;
    }
    DashboardPage #setup-actions Button:focus, DashboardPage.compact #actions Button:focus {
        background: $primary;
        color: $background;
        text-style: bold;
    }
    DashboardPage #fields-pane {
        width: 1fr;
        height: 1fr;
        border: round $primary;
        padding: 0 1;
    }
    DashboardPage #fields {
        width: 1fr;
    }
    DashboardPage #actions {
        height: auto;
        padding: 0 0 0 1;
    }
    """ + compat.status_log_css("DashboardPage")

    # 文案在类定义时解析，更改 --lang 后必须重启进程才能生效。
    # 低频键位通过按钮和帮助提供，避免页脚超出 80 列。
    BINDINGS = compat.bindings(
        ("r", "refresh", i18n.t("cli.tui.dashboard.bind_refresh")),
        ("n", "add_menu", i18n.t("cli.tui.dashboard.button_add_menu")),
        ("ctrl+d", "remove_instance", i18n.t("cli.tui.dashboard.bind_remove_instance"), False),
        ("m", "service_menu", i18n.t("cli.tui.dashboard.button_service_menu"), False),
        ("1", "setup_adapters", i18n.t("cli.tui.dashboard.setup_button_adapters"), False),
        ("2", "setup_config", i18n.t("cli.tui.dashboard.setup_button_config"), False),
        ("3", "setup_run", i18n.t("cli.tui.dashboard.setup_button_run"), False),
        ("4", "setup_doctor", i18n.t("cli.tui.dashboard.setup_button_doctor"), False),
        ("l", "toggle_log", i18n.t("cli.tui.common.bind_toggle_log"), False),
    )

    can_focus = True

    def __init__(
        self,
        source: DashboardSource | None = None,
        *,
        instances: InstanceListSource | None = None,
        service_control: ServiceControl | None = None,
        setup: SetupSummarySource | None = None,
        init_runner: InitRunner | None = None,
        cli_runner: CliRunner | None = None,
        cache_ttl: float = 5.0,
        refresh_interval: float = 2.0,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self._activated = False
        self.source: DashboardSource = source if source is not None else LocalDashboardSource()
        self.instances: InstanceListSource = instances if instances is not None else RegistryInstanceListSource()
        self.service_control: ServiceControl = (
            service_control if service_control is not None else SystemServiceControl()
        )
        self.init_runner: InitRunner = init_runner if init_runner is not None else SubprocessInitRunner()
        self.cli_runner: CliRunner = cli_runner if cli_runner is not None else SubprocessCliRunner()
        self._setup_source = setup
        self._setup = SetupSummary()
        self._setup_rows: tuple[tuple[str, str], ...] = ()
        self._setup_rendered: str = ""
        self._service = ServiceRow()
        self._service_text = ""
        self._service_preview = ""
        self._busy = False
        self._pending_service = compat.PendingConfirm()
        self._instance_rows: tuple[InstanceRow, ...] = ()
        self._instances_rendered: tuple[str, ...] | None = None
        self._instances_active_root: Path | None = None
        self._highlighted_key = ""
        self._pending_remove = compat.PendingConfirm()
        self._pending_menu = compat.PendingConfirm()
        self.cache_ttl = cache_ttl
        self.refresh_interval = refresh_interval
        self.last_error: str = ""
        self._snapshot = DashboardSnapshot()
        self._loaded_at: float = 0.0
        self._rows: tuple[tuple[str, str], ...] = ()
        self._fields_rendered: str = ""
        self._status_rendered: str = i18n.t("cli.tui.common.status_ready")
        self._init_status_log()

    def compose(self) -> compat.ComposeResult:
        initial_tree = compat.load_page_layout(self, _WORKSPACE_ID, _DEFAULT_LAYOUT)
        with compat.DockWorkspace(
            _WORKSPACE_ID,
            _DEFAULT_LAYOUT,
            initial_tree=initial_tree,
            compact_min_width=70,
            compact_min_height=22,
            compact_hide_splitters=True,
            narrow_tree=_NARROW_LAYOUT,
            narrow_width=70,
            on_layout_changed=self._on_workspace_layout_changed,
            id="dashboard-body",
        ):
            with compat.DockPane(
                "instances",
                i18n.t("cli.tui.dock.pane_dashboard_instances"),
                min_width=20,
                min_height=6,
                id="pane-dashboard-instances",
            ):
                yield compat.Static(
                    i18n.t("cli.tui.dashboard.instances_keys_caption"), id="instances-caption", markup=False
                )
                yield compat.Static("", id="service", markup=False)
                yield compat.ListView(id="instance-list")
            with compat.DockPane(
                "setup",
                i18n.t("cli.tui.dock.pane_dashboard_setup"),
                min_width=20,
                min_height=4,
                id="pane-dashboard-setup",
            ):
                yield compat.Static("", id="setup", markup=False)
                yield compat.Static(i18n.t("cli.tui.dashboard.setup_guide"), id="setup-guide", markup=False)
                yield compat.ButtonFlow(
                    ("goto-adapters", compat.key_hint(i18n.t("cli.tui.dashboard.setup_button_adapters"), "1")),
                    ("goto-config", compat.key_hint(i18n.t("cli.tui.dashboard.setup_button_config"), "2")),
                    ("goto-run", compat.key_hint(i18n.t("cli.tui.dashboard.setup_button_run"), "3")),
                    ("goto-doctor", compat.key_hint(i18n.t("cli.tui.dashboard.setup_button_doctor"), "4")),
                    id="setup-actions",
                )
            with compat.DockPane(
                "fields",
                i18n.t("cli.tui.dock.pane_dashboard_fields"),
                min_width=20,
                min_height=4,
                id="pane-dashboard-fields",
            ):
                with compat.VerticalScroll(id="fields-pane"):
                    yield compat.Static(i18n.t("cli.tui.dashboard.fields_placeholder"), id="fields", markup=False)
        yield compat.ButtonFlow(
            ("switch", compat.key_hint(i18n.t("cli.tui.dashboard.button_switch"), "enter"), "primary"),
            ("add-menu", compat.key_hint(i18n.t("cli.tui.dashboard.button_add_menu"), "n")),
            ("remove-instance", compat.key_hint(i18n.t("cli.tui.dashboard.button_remove_instance"), "ctrl+d"), "error"),
            ("service-menu", compat.key_hint(i18n.t("cli.tui.dashboard.button_service_menu"), "m")),
            ("refresh", compat.key_hint(i18n.t("cli.tui.dashboard.action_refresh"), "r")),
            id="actions",
        )
        yield from self.compose_status_log(i18n.t("cli.tui.common.status_ready"))

    def _on_workspace_layout_changed(self, tree: layout_tree.DockNode) -> None:
        compat.save_page_layout(self, _WORKSPACE_ID, tree, _DEFAULT_LAYOUT)

    def on_mount(self) -> None:
        compat.set_text_selection(self, False)
        self._mount_status_log()
        # CSS 仅支持正整数 line-pad，必须通过样式对象设为 0，确保单行按钮的标签可见。
        for _, button_id in SETUP_BUTTONS:
            self.query_one(f"#{button_id}", compat.Button).styles.line_pad = 0
        self._adapt_height()

    def activate(self) -> None:
        """首次显示时读取快照与首次使用摘要，并按周期检查锁文件。"""
        if self._activated:
            return
        self._activated = True
        self.refresh_snapshot(force=True)
        self.refresh_instances()
        self.refresh_service()
        self.refresh_setup()
        if self.refresh_interval and self.refresh_interval > 0:
            self.set_interval(self.refresh_interval, self._on_tick)

    def focus_primary(self) -> None:
        """聚焦实例清单。为空时聚焦页面。"""
        compat.focus_first(self, "#instance-list")

    @property
    def instance_rows(self) -> tuple[InstanceRow, ...]:
        """返回最近一次读取到的实例清单。"""
        return self._instance_rows

    def refresh_instances(self, *, polling: bool = False) -> None:
        """重新读取本机实例清单并重绘。

        :param polling: 为 ``True`` 时按周期轮询执行，仅刷新显示并保留待确认状态。
        """
        try:
            rows = tuple(self.instances.list_instances())
        except Exception as error:  # noqa: BLE001 - 注册表不可用时仅展示错误提示。
            self._instance_rows = ()
            self._instances_rendered = None
            self._instances_active_root = None
            if not polling:
                self.reset_pending()
            self._render_instances()
            self._set_status(i18n.t("cli.tui.dashboard.instances_failed", error=f"{type(error).__name__}: {error}"))
            return
        if not polling and rows != self._instance_rows:
            # 清单变化可能使待确认目标失效，必须重新确认。
            self.reset_pending()
        self._instance_rows = rows
        self._render_instances(polling=polling)

    def selected_instance(self) -> InstanceRow | None:
        """返回清单中当前高亮的记录。"""
        if not self._instance_rows:
            return None
        try:
            list_view = self.query_one("#instance-list", compat.ListView)
        except Exception:  # noqa: BLE001 - 未挂载时按无选中处理。
            return None
        index = compat.highlighted_index(list_view)
        if index is None or index >= len(self._instance_rows):
            return None
        return self._instance_rows[index]

    def _format_instance_rows(self, active: Path | None) -> tuple[str, ...]:
        rows: list[str] = []
        for row in self._instance_rows:
            current = "▸" if active is not None and row.root == active else " "
            name = row.name or i18n.t("cli.tui.dashboard.instance_unregistered")
            marks = row.marks()
            text = f"{current} {name}  {row.state_label}  {row.root}"
            if marks:
                text = f"{text}  {marks}"
            if not (row.root / INSTANCE_META_FILENAME).is_file():
                text = f"{text}  {i18n.t('cli.tui.dashboard.instance_missing')}"
            rows.append(text)
        return tuple(rows)

    def _render_instances(self, *, polling: bool = False) -> None:
        list_view = self.query_one("#instance-list", compat.ListView)
        active = context.active_root()
        rows = self._format_instance_rows(active)
        if (
            polling
            and self._instances_rendered == rows
            and self._instances_active_root == active
            and len(list_view.children) == len(rows)
        ):
            return
        index = self._index_of_active()
        if (
            polling
            and self._instances_rendered is not None
            and self._instances_active_root == active
            and len(list_view.children) == len(rows)
        ):
            # 行数与当前实例未变时就地更新条目文本，避免周期轮询清空并重建列表引起列表区域闪烁。
            for child, old_text, new_text in zip(list_view.children, self._instances_rendered, rows):
                if old_text != new_text:
                    child.query_one(compat.Static).update(compat.plain_text(new_text))
            self._instances_rendered = rows
            self._sync_setup_actions()
            self._sync_actions()
            return
        self._instances_rendered = rows
        self._instances_active_root = active
        compat.rebuild_rows(list_view, rows, index)
        # 重建列表并恢复高亮时保持待确认状态有效。
        self._highlighted_key = self._highlight_key(self._instance_rows[index] if index is not None else None)
        self.query_one("#instances-caption", compat.Static).update(
            compat.plain_text(i18n.t("cli.tui.dashboard.instances_keys_caption_with_count", count=len(rows)))
        )
        self._sync_setup_actions()
        self._sync_actions()

    @staticmethod
    def _highlight_key(row: InstanceRow | None) -> str:
        return row.name if row is not None else ""

    def _index_of_active(self) -> int | None:
        active = context.active_root()
        if active is None or not self._instance_rows:
            return 0 if self._instance_rows else None
        for index, row in enumerate(self._instance_rows):
            if row.root == active:
                return index
        return 0

    @staticmethod
    def _is_active_instance(row: InstanceRow) -> bool:
        # 统一解析物理真实路径，避免将同一目录的符号链接判定为不同实例。
        active = context.active_root()
        if active is None:
            return False
        return Path(row.root).expanduser().resolve() == active

    def switch_to_selected(self) -> None:
        """切换至高亮实例，并通过 CLI 设置默认实例。"""
        row = self.selected_instance()
        if row is None:
            self._set_status(i18n.t("cli.tui.dashboard.switch_no_selection"))
            return
        if not (row.root / INSTANCE_META_FILENAME).is_file():
            self._set_status(i18n.t("cli.tui.dashboard.switch_missing", root=row.root))
            return
        switch = getattr(self.app, "switch_instance", None)
        if not callable(switch):
            self._set_status(i18n.t("cli.tui.dashboard.switch_unsupported"))
            return
        if self._reject_when_busy():
            return
        target = Path(row.root).expanduser().resolve()
        if context.active_root() != target:
            switch(row.root)
            if context.active_root() != target:
                # 切换确认前不得修改默认实例，以免丢失未保存的更改。
                self._set_status(i18n.t("cli.tui.dashboard.switch_deferred"))
                return
        name = row.name or str(row.root)
        separator = i18n.t("cli.tui.common.error_separator")
        self._set_status(
            f"{i18n.t('cli.tui.dashboard.switch_done', name=name)}{separator}{self._request_default_instance(row)}"
        )

    def _request_default_instance(self, row: InstanceRow) -> str:
        # CLI 读取注册表中的默认实例，切换结果必须同步写入注册表。
        if not row.registered or not row.name:
            return i18n.t("cli.tui.dashboard.switch_default_skipped")
        app = self.app
        name = row.name
        note = i18n.t("cli.tui.dashboard.use_calling", name=name)
        if getattr(app, _USE_REQUEST_ATTR, "") == name:
            # 同一目标仅启动 1 次注册表写入进程。
            return note
        setattr(app, _USE_REQUEST_ATTR, name)
        label = i18n.t("cli.tui.dashboard.use_label", name=name)
        # 后台任务由应用实例持有，避免页面重新挂载时取消注册表写入。
        app.run_worker(
            self._run_action(
                lambda: self.cli_runner.run(("instance", "use", name), label=label),
                label=label,
                on_done=lambda result: self._finish_default_instance(app, name, label, result),
                track_busy=False,
            ),
            group="dashboard-use",
        )
        return note

    def _finish_default_instance(self, app: Any, name: str, label: str, result: OperationResult) -> None:
        # 页面重新挂载会清空状态栏，因此结果通过应用通知展示。
        if result.ok:
            compat.notify(app, i18n.t("cli.tui.dashboard.switch_default_done"), title=label)
            return
        if getattr(app, _USE_REQUEST_ATTR, "") == name:
            # 写入失败后清除请求记录，允许后续重试同一实例。
            setattr(app, _USE_REQUEST_ATTR, "")
        compat.notify(
            app,
            i18n.t("cli.tui.dashboard.switch_default_failed", error=_result_summary(result)),
            severity="error",
            title=label,
        )

    def toggle_policy(self, field_name: str) -> None:
        """切换当前实例的自动启动或崩溃重启策略。

        :param field_name: ``autostart`` 或 ``restart_on_crash``。
        """
        row = self.selected_instance()
        if row is None:
            self._set_status(i18n.t("cli.tui.dashboard.switch_no_selection"))
            return
        if not row.registered:
            self._set_status(i18n.t("cli.tui.dashboard.policy_unregistered", root=row.root))
            return
        if self._reject_when_busy():
            return
        wanted = not (row.autostart if field_name == "autostart" else row.restart_on_crash)
        option = field_name.replace("_", "-")
        args = ("instance", "policy", row.name, f"--{option}" if wanted else f"--no-{option}")
        label = i18n.t("cli.tui.dashboard.policy_label", name=row.name)
        self._set_status(i18n.t("cli.tui.dashboard.policy_calling", name=row.name))
        self._start_action(
            lambda: self.cli_runner.run(args, label=label),
            label=label,
            group="dashboard-instance",
            on_done=lambda result: self._finish_policy(row, field_name, wanted, result),
        )

    def _finish_policy(self, row: InstanceRow, field_name: str, wanted: bool, result: OperationResult) -> None:
        if not result.ok:
            self._set_status(i18n.t("cli.tui.dashboard.policy_failed", error=_result_summary(result)))
            return
        self.refresh_instances()
        key = "policy_autostart_on" if wanted else "policy_autostart_off"
        if field_name != "autostart":
            key = "policy_crash_on" if wanted else "policy_crash_off"
        self._set_status(i18n.t(f"cli.tui.dashboard.{key}", name=row.name))

    @property
    def service_row(self) -> ServiceRow:
        """返回最近一次读取到的服务状态。"""
        return self._service

    @property
    def service_preview(self) -> str:
        """返回最近一次服务预览的完整输出。"""
        return self._service_preview

    def refresh_service(self) -> None:
        """读取并显示服务单元状态。"""
        self._pending_service.reset()
        try:
            self._service = self.service_control.service_status()
        except Exception as error:  # noqa: BLE001 - 服务状态读取失败仅显示错误说明。
            self._service = ServiceRow(detail=f"{type(error).__name__}: {error}")
        self._render_service()

    def _render_service(self) -> None:
        row = self._service
        if row.backend == "unsupported":
            text = i18n.t("cli.tui.dashboard.service_unsupported", detail=row.detail)
        elif row.installed:
            state = (
                i18n.t("cli.tui.dashboard.service_enabled")
                if row.enabled
                else i18n.t("cli.tui.dashboard.service_registered_unknown")
                if row.enabled is None
                else i18n.t("cli.tui.dashboard.service_disabled")
            )
            text = i18n.t(
                "cli.tui.dashboard.service_installed",
                backend=row.backend,
                state=state,
                path=row.path or "-",
            )
        else:
            text = i18n.t("cli.tui.dashboard.service_missing", backend=row.backend)
        # 首次激活时布局可能未完成。保留原文，渲染时按当前宽度截断。
        self._service_text = text
        self.query_one("#service", compat.Static).update(
            compat.plain_text(compat.truncate_cells(text, self._inner_width()))
        )
        self._sync_actions()

    def _sync_actions(self) -> None:
        row = self.selected_instance()
        registered = row is not None and row.registered
        switch_button = self.query_one("#switch", compat.Button)
        switch_disabled = self._busy or row is None or self._is_active_instance(row)
        switch_button.disabled = switch_disabled
        switch_button.variant = "default" if switch_disabled else "primary"
        for button_id in ("add-menu", "refresh"):
            self.query_one(f"#{button_id}", compat.Button).disabled = self._busy
        self.query_one("#remove-instance", compat.Button).disabled = self._busy or not registered
        # 策略与服务都依赖已注册的实例。
        self.query_one("#service-menu", compat.Button).disabled = self._busy or not registered

    def request_add_menu(self) -> None:
        """弹出添加实例菜单，供新建实例或注册已有目录。"""
        if not self._pending_menu.accept("add"):
            return
        compat.ask_choice(
            self.app,
            title=i18n.t("cli.tui.dashboard.add_menu_title"),
            hint=i18n.t("cli.tui.dashboard.add_menu_hint"),
            options=(
                ("new", i18n.t("cli.tui.dashboard.button_new_instance")),
                ("register", i18n.t("cli.tui.dashboard.button_add_instance")),
            ),
            cancel_label=i18n.t("cli.tui.dashboard.add_cancel"),
            callback=self._on_add_menu,
        )

    def _on_add_menu(self, choice: str | None) -> None:
        self._pending_menu.reset()
        if choice == "new":
            self.request_new_instance()
        elif choice == "register":
            self.request_add_instance()

    def request_service_menu(self) -> None:
        """弹出服务与策略菜单，仅列出所选实例可用的操作。"""
        row = self.selected_instance()
        if self._busy or row is None or not row.registered:
            compat.notify(
                self.app,
                i18n.t("cli.tui.dashboard.service_menu_unavailable"),
                severity="warning",
                title=i18n.t("cli.tui.dashboard.button_service_menu"),
            )
            return
        options = [
            ("autostart", i18n.t(f"cli.tui.dashboard.menu_autostart_{'off' if row.autostart else 'on'}")),
            ("crash", i18n.t(f"cli.tui.dashboard.menu_crash_{'off' if row.restart_on_crash else 'on'}")),
        ]
        if self._service.backend != "unsupported":
            options.append(
                (
                    "service",
                    i18n.t(
                        "cli.tui.dashboard.button_service_uninstall"
                        if self._service.installed
                        else "cli.tui.dashboard.button_service_install"
                    ),
                )
            )
        if not self._pending_menu.accept(f"service:{row.name}"):
            return
        compat.ask_choice(
            self.app,
            title=i18n.t("cli.tui.dashboard.service_menu_title", name=row.name),
            hint=i18n.t(
                "cli.tui.dashboard.service_menu_hint",
                autostart=i18n.t(f"cli.tui.dashboard.button_autostart_{'on' if row.autostart else 'off'}"),
                crash=i18n.t(f"cli.tui.dashboard.button_crash_{'on' if row.restart_on_crash else 'off'}"),
                service=self._service_text,
            ),
            options=options,
            cancel_label=i18n.t("cli.tui.dashboard.add_cancel"),
            callback=self._on_service_menu,
        )

    def _on_service_menu(self, choice: str | None) -> None:
        self._pending_menu.reset()
        if choice == "autostart":
            self.toggle_policy("autostart")
        elif choice == "crash":
            self.toggle_policy("restart_on_crash")
        elif choice == "service":
            self.request_toggle_service()

    def request_toggle_service(self) -> None:
        """请求安装或卸载服务，提供执行与预览选项。"""
        action = "uninstall" if self._service.installed else "install"
        if not self._pending_service.accept(f"service:{action}"):
            return
        if action == "uninstall":
            self._ask_service("uninstall", force=False)
            return
        # 缓存可能已过期，在后台线程重新检查单元文件后再打开确认框。
        self.run_worker(self._confirm_install_service(), group="dashboard-service-probe", exclusive=True)

    async def _confirm_install_service(self) -> None:
        force = False
        try:
            fresh = await asyncio.to_thread(self.service_control.service_status)
        except Exception:  # noqa: BLE001 - 刷新失败按缓存状态处理，执行时未指定 force。
            fresh = None
        if not compat.mounted(self):
            return
        if fresh is not None:
            self._service = fresh
            self._render_service()
            force = fresh.installed
        self._ask_service("install", force=force)

    def _ask_service(self, action: str, *, force: bool) -> None:
        hint = i18n.t("cli.tui.dashboard.service_choice_hint")
        if force:
            hint = i18n.t("cli.tui.dashboard.service_choice_hint_force", path=self._service.path or "-")
        compat.ask_choice(
            self.app,
            title=i18n.t(
                "cli.tui.dashboard.service_choice_title",
                action=i18n.t(f"cli.tui.dashboard.service_action_{action}"),
            ),
            hint=hint,
            options=(
                (action, i18n.t(f"cli.tui.dashboard.service_choice_{action}")),
                ("dry-run", i18n.t("cli.tui.dashboard.service_choice_dry_run")),
            ),
            cancel_label=i18n.t("cli.tui.dashboard.add_cancel"),
            callback=lambda choice: self.on_service_choice(action, force, choice),
        )

    def on_service_choice(self, action: str, force: bool, choice: str | None) -> None:
        if choice == "dry-run":
            self.preview_service(action)
            return
        if choice != action:
            self._set_status(i18n.t("cli.tui.dashboard.service_cancelled"))
            return
        self._start_service(action, force=force)

    def preview_service(self, action: str) -> None:
        """执行 ``akaribot service <操作> --dry-run``，在状态栏与操作日志中显示输出。"""
        if self._reject_when_busy():
            return
        self._set_status(
            i18n.t(
                "cli.tui.dashboard.service_calling_preview",
                action=i18n.t(f"cli.tui.dashboard.service_action_{action}"),
            )
        )
        self._service_preview = ""
        self._start_action(
            lambda: self.service_control.preview_service(action),
            label=i18n.t(f"cli.tui.dashboard.service_preview_label_{action}"),
            group="dashboard-service",
            on_done=self._finish_preview,
        )

    def _finish_preview(self, result: OperationResult) -> None:
        self._service_preview = result.detail
        output = _first_line(result.detail) or i18n.t("cli.tui.common.no_output")
        if not result.ok:
            self._set_status(i18n.t("cli.tui.dashboard.service_preview_failed", error=_result_summary(result)))
            return
        self._set_status(i18n.t("cli.tui.dashboard.service_preview_done", output=output))

    def _start_service(self, action: str, *, force: bool = False) -> None:
        if self._reject_when_busy():
            return
        args = ["service", action]
        if action == "install" and force:
            args.append("--force")
        label = i18n.t(f"cli.tui.dashboard.service_label_{action}")
        self._set_status(i18n.t(f"cli.tui.dashboard.service_calling_{action}"))
        self._start_action(
            lambda: self.cli_runner.run(tuple(args), label=label),
            label=label,
            group="dashboard-service",
            on_done=lambda result: self._finish_service(action, result),
        )

    def _finish_service(self, action: str, result: OperationResult) -> None:
        if not result.ok:
            self._set_status(i18n.t("cli.tui.dashboard.service_failed", error=_result_summary(result)))
            return
        self.refresh_service()
        key = "service_removed" if action == "uninstall" else "service_added"
        self._set_status(i18n.t(f"cli.tui.dashboard.{key}", path=self._service.path or "-"))

    def _reject_when_busy(self) -> bool:
        # 写入操作必须串行运行，避免多个子进程同时修改注册表。
        if not self._busy:
            return False
        self._set_status(i18n.t("cli.tui.dashboard.busy_running"))
        return True

    def _start_action(
        self,
        call: Callable[[], OperationResult],
        *,
        label: str,
        group: str,
        on_done: Callable[[OperationResult], None],
    ) -> None:
        self._busy = True
        self._sync_actions()
        self.run_worker(self._run_action(call, label=label, on_done=on_done), group=group, exclusive=True)

    async def _run_action(
        self,
        call: Callable[[], OperationResult],
        *,
        label: str,
        on_done: Callable[[OperationResult], None],
        track_busy: bool = True,
    ) -> None:
        try:
            result = await asyncio.to_thread(call)
        except Exception as error:  # noqa: BLE001 - 执行器异常仅显示错误说明。
            result = OperationResult(
                False,
                i18n.t("cli.tui.common.failed_label", label=label),
                f"{type(error).__name__}: {error}",
            )
        if result.detail:
            self._append_log_block(result.detail, dedupe_last=True)
        if track_busy:
            # 仅由设置忙状态的操作负责清除该状态。
            self._busy = False
            self._sync_actions()
        on_done(result)

    def request_add_instance(self) -> None:
        """请求输入实例目录并注册。"""
        compat.ask_text(
            self.app,
            title=i18n.t("cli.tui.dashboard.add_title"),
            hint=i18n.t("cli.tui.dashboard.add_hint"),
            placeholder=i18n.t("cli.tui.dashboard.add_placeholder"),
            initial=str(context.resolve_root()),
            confirm_label=i18n.t("cli.tui.dashboard.add_confirm"),
            cancel_label=i18n.t("cli.tui.dashboard.add_cancel"),
            callback=self.on_instance_path_entered,
        )

    def on_instance_path_entered(self, path: str | None) -> None:
        if not path:
            self._set_status(i18n.t("cli.tui.dashboard.add_cancelled"))
            return
        if self._reject_when_busy():
            return
        root = Path(path).expanduser()
        label = i18n.t("cli.tui.dashboard.add_label", root=root)
        self._set_status(i18n.t("cli.tui.dashboard.add_calling", root=root))
        self._start_action(
            lambda: self.cli_runner.run(("instance", "add", str(root)), label=label),
            label=label,
            group="dashboard-instance",
            on_done=lambda result: self._finish_add(root, result),
        )

    def _finish_add(self, root: Path, result: OperationResult) -> None:
        if not result.ok:
            self._set_status(i18n.t("cli.tui.dashboard.add_failed", error=_result_summary(result)))
            return
        self.refresh_instances()
        self._set_status(i18n.t("cli.tui.dashboard.add_done", name=self._registered_name(root), root=root))

    def _registered_name(self, root: Path) -> str:
        # 注册名称由 CLI 生成。刷新后无法获取时使用目录名。
        wanted = root.expanduser().resolve()
        for row in self._instance_rows:
            if row.root.expanduser().resolve() == wanted:
                return row.name or wanted.name
        return root.name

    def request_new_instance(self) -> None:
        """请求输入新实例目录并选择环境方式。"""
        compat.ask_text(
            self.app,
            title=i18n.t("cli.tui.dashboard.new_title"),
            hint=i18n.t("cli.tui.dashboard.new_hint"),
            placeholder=i18n.t("cli.tui.dashboard.new_placeholder"),
            initial=self._new_instance_default(),
            confirm_label=i18n.t("cli.tui.dashboard.new_confirm"),
            cancel_label=i18n.t("cli.tui.dashboard.add_cancel"),
            callback=self.on_new_instance_path_entered,
        )

    def _new_instance_default(self) -> str:
        root = context.resolve_root_optional()
        if root is not None:
            return str(root.parent)
        return str(Path.cwd())

    def on_new_instance_path_entered(self, path: str | None) -> None:
        if not path:
            self._set_status(i18n.t("cli.tui.dashboard.new_cancelled"))
            return
        root = Path(path).expanduser()
        compat.ask_choice(
            self.app,
            title=i18n.t("cli.tui.dashboard.new_venv_title", root=root),
            hint=i18n.t("cli.tui.dashboard.new_venv_hint"),
            options=(
                ("managed", i18n.t("cli.tui.dashboard.new_venv_managed")),
                ("current", i18n.t("cli.tui.dashboard.new_venv_current")),
            ),
            cancel_label=i18n.t("cli.tui.dashboard.add_cancel"),
            callback=lambda choice: self.on_new_instance_venv_chosen(root, choice),
        )

    def on_new_instance_venv_chosen(self, root: Path, choice: str | None) -> None:
        if choice not in ("managed", "current"):
            self._set_status(i18n.t("cli.tui.dashboard.new_cancelled"))
            return
        if self._reject_when_busy():
            return
        locale = i18n.current_locale()
        managed_venv = choice == "managed"
        self._set_status(i18n.t("cli.tui.dashboard.new_calling", root=root))
        self._start_action(
            lambda: self.init_runner.create(root, managed_venv=managed_venv, locale=locale),
            label=i18n.t("cli.tui.dashboard.new_label", root=root),
            group="dashboard-new",
            on_done=lambda result: self._finish_new_instance(root, result),
        )

    def _finish_new_instance(self, root: Path, result: OperationResult) -> None:
        if not result.ok:
            self._set_status(i18n.t("cli.tui.dashboard.new_failed", error=_result_summary(result)))
            return
        # init 负责实例注册，创建成功后刷新清单。
        self.refresh_instances()
        self._set_status(i18n.t("cli.tui.dashboard.new_done", name=self._registered_name(root), root=root))

    def request_remove_instance(self) -> None:
        """请求确认取消高亮实例的注册，保留实例目录。"""
        row = self.selected_instance()
        if row is None:
            self._set_status(i18n.t("cli.tui.dashboard.switch_no_selection"))
            return
        if not row.registered:
            self._set_status(i18n.t("cli.tui.dashboard.policy_unregistered", root=row.root))
            return
        if not self._pending_remove.accept(row.name or str(row.root)):
            return
        compat.ask_choice(
            self.app,
            title=i18n.t("cli.tui.dashboard.remove_choice_title", name=row.name),
            hint=i18n.t("cli.tui.dashboard.remove_choice_hint"),
            options=(("remove", i18n.t("cli.tui.dashboard.remove_choice_confirm")),),
            cancel_label=i18n.t("cli.tui.dashboard.add_cancel"),
            callback=lambda choice: self.on_remove_choice(row, choice),
        )

    def on_remove_choice(self, row: InstanceRow, choice: str | None) -> None:
        self._pending_remove.reset()
        if choice != "remove":
            self._set_status(i18n.t("cli.tui.dashboard.remove_cancelled"))
            return
        if self._reject_when_busy():
            return
        label = i18n.t("cli.tui.dashboard.remove_label", name=row.name)
        self._set_status(i18n.t("cli.tui.dashboard.remove_calling", name=row.name))
        self._start_action(
            lambda: self.cli_runner.run(("instance", "remove", row.name, "--yes"), label=label),
            label=label,
            group="dashboard-instance",
            on_done=lambda result: self._finish_remove(row, result),
        )

    def _finish_remove(self, row: InstanceRow, result: OperationResult) -> None:
        if not result.ok:
            self._set_status(i18n.t("cli.tui.dashboard.remove_failed", error=_result_summary(result)))
            return
        self.refresh_instances()
        self._set_status(i18n.t("cli.tui.dashboard.remove_done", name=row.name))

    def action_add_menu(self) -> None:
        self.request_add_menu()

    def action_service_menu(self) -> None:
        self.request_service_menu()

    def action_remove_instance(self) -> None:
        self.request_remove_instance()

    @property
    def snapshot(self) -> DashboardSnapshot:
        """仅返回缓存中的快照。"""
        return self._snapshot

    @property
    def rows(self) -> tuple[tuple[str, str], ...]:
        """返回最近一次渲染使用的标签与值，供自动化检查逐字段核对。"""
        return self._rows

    @property
    def fields_text(self) -> str:
        """返回信息面板当前渲染结果中的纯文本。"""
        return self._fields_rendered

    @property
    def setup_summary(self) -> SetupSummary:
        """仅返回缓存中的首次使用摘要。"""
        return self._setup

    @property
    def setup_rows(self) -> tuple[tuple[str, str], ...]:
        """返回首次使用摘要最近一次渲染的标签与值，供自动化检查逐项核对。"""
        return self._setup_rows

    @property
    def setup_text(self) -> str:
        """返回首次使用引导区当前渲染结果中的纯文本。"""
        return self._setup_rendered

    @property
    def status_text(self) -> str:
        """返回状态栏当前文本。"""
        return self._status_rendered

    def cache_age(self) -> float:
        """返回快照自上次读取以来的秒数。从未读取时为无穷大。"""
        if not self._loaded_at:
            return float("inf")
        return time.monotonic() - self._loaded_at

    def refresh_snapshot(self, *, force: bool = False) -> None:
        """读取快照。

        :param force: 为 ``True`` 时忽略缓存，否则在缓存有效期内仅重绘缓存内容。
        """
        # 手动刷新会导致待确认目标失效，必须重新确认。
        self.reset_pending()
        if not force and self._loaded_at and self.cache_age() < self.cache_ttl:
            self._render_fields()
            self._set_status(i18n.t("cli.tui.dashboard.status_cached", age=f"{self.cache_age():.1f}"))
            return
        self._set_status(i18n.t("cli.tui.dashboard.status_loading"))
        self.run_worker(self._load_snapshot(), group="dashboard-load", exclusive=True)

    async def _load_snapshot(self) -> bool:
        try:
            snapshot = await asyncio.to_thread(self.source.snapshot)
        except Exception as error:  # noqa: BLE001 - 数据源异常均不应中断界面。
            self._loaded_at = time.monotonic()
            self.last_error = f"{type(error).__name__}: {error}"
            self._snapshot = DashboardSnapshot(error=self.last_error)
            self._render_fields()
            self._set_status(i18n.t("cli.tui.dashboard.status_load_failed", error=self.last_error))
            return False
        self._snapshot = snapshot
        self._loaded_at = time.monotonic()
        self.last_error = snapshot.error
        self._render_fields()
        if snapshot.error:
            self._set_status(i18n.t("cli.tui.dashboard.status_partial_failed", error=snapshot.error))
        else:
            self._set_status(i18n.t("cli.tui.dashboard.status_updated", time=time.strftime("%H:%M:%S")))
        return True

    def refresh_running(self) -> bool | None:
        """仅检查运行状态并就地更新该行，返回检查结果。

        判断依据与 :meth:`DashboardSource.probe_running` 一致，在进程内读取锁文件或查询实例对象，
        并沿用已缓存版本。检查结果与缓存相同时跳过重绘。
        """
        try:
            value = self.source.probe_running()
        except Exception as error:  # noqa: BLE001 - 检查失败时按未知状态展示。
            self.last_error = f"{type(error).__name__}: {error}"
            self._set_status(i18n.t("cli.tui.dashboard.status_probe_failed", error=self.last_error))
            return None
        if value != self._snapshot.running:
            self._snapshot = replace(self._snapshot, running=value)
            self._render_fields()
        detail = self._snapshot.running_detail or i18n.t("cli.tui.dashboard.running_detail_fallback")
        self._set_status(i18n.t("cli.tui.dashboard.status_running", state=self._snapshot.state_label, detail=detail))
        return value

    def _on_tick(self) -> None:
        if not self.display:
            return
        self.refresh_running()
        self.refresh_instances(polling=True)

    def refresh_setup(self) -> None:
        """读取首次使用摘要。失败时显示原因。"""
        source = self._resolve_setup_source()
        self.run_worker(self._load_setup(source), group="dashboard-setup", exclusive=True)

    def _resolve_setup_source(self) -> SetupSummarySource:
        if self._setup_source is None:
            self._setup_source = LocalSetupSummarySource()
        return self._setup_source

    async def _load_setup(self, source: SetupSummarySource) -> None:
        try:
            summary = await asyncio.to_thread(source.summary)
        except Exception as error:  # noqa: BLE001 - 读取数据失败仅回退为逐项说明。
            reason = f"{type(error).__name__}: {error}"
            summary = SetupSummary(adapters_reason=reason, placeholders_reason=reason, doctor_reason=reason)
        self._setup = summary
        self._render_setup()

    def _render_setup(self) -> None:
        rows = self._setup_rows_for_render()
        self._setup_rows = rows
        # 摘要高度限制为 2 行，为列表与详情保留空间。原文保留完整取值，由控件按宽度截断。
        cells = [f"{label} {value}" for label, value in rows]
        text = "\n".join("  ".join(cells[index : index + 2]) for index in range(0, len(cells), 2))
        self._setup_rendered = text
        self.query_one("#setup", compat.Static).update(compat.plain_text(text))
        self._sync_setup_actions()

    def _setup_rows_for_render(self) -> tuple[tuple[str, str], ...]:
        state = self._snapshot.state_label if self._loaded_at else _missing_text("")
        return (
            (
                i18n.t("cli.tui.dashboard.setup_adapters_label"),
                _missing_text(self._setup.adapters_reason)
                if self._setup.unconfigured_adapters is None
                else i18n.t("cli.tui.dashboard.setup_adapters_value", count=self._setup.unconfigured_adapters),
            ),
            (
                i18n.t("cli.tui.dashboard.setup_placeholders_label_estimated")
                if self._setup.placeholders_estimated
                else i18n.t("cli.tui.dashboard.setup_placeholders_label"),
                _placeholders_text(self._setup),
            ),
            (i18n.t("cli.tui.dashboard.setup_instance_label"), state),
            (
                i18n.t("cli.tui.dashboard.setup_doctor_label"),
                _missing_text(self._setup.doctor_reason)
                if self._setup.doctor_errors is None or self._setup.doctor_warnings is None
                else i18n.t(
                    "cli.tui.dashboard.setup_doctor_value",
                    errors=self._setup.doctor_errors,
                    warnings=self._setup.doctor_warnings,
                ),
            ),
        )

    def _render_fields(self) -> None:
        snapshot = self._snapshot
        rows = [
            (
                i18n.t("cli.tui.dashboard.field_instance_root"),
                snapshot.instance_root or i18n.t("cli.tui.common.unknown"),
            ),
            (
                i18n.t("cli.tui.dashboard.field_instance_name"),
                snapshot.instance_name or i18n.t("cli.tui.common.unknown"),
            ),
            (i18n.t("cli.tui.dashboard.field_mode"), _mode_text(snapshot)),
            (
                i18n.t("cli.tui.dashboard.field_core_version"),
                snapshot.core_version or i18n.t("cli.tui.dashboard.value_version_missing"),
            ),
            (i18n.t("cli.tui.dashboard.field_core_origin"), snapshot.core_origin or i18n.t("cli.tui.common.unknown")),
            (i18n.t("cli.tui.dashboard.field_state"), snapshot.state_label),
            (
                i18n.t("cli.tui.dashboard.field_running_detail"),
                snapshot.running_detail or i18n.t("cli.tui.common.unknown"),
            ),
            (
                i18n.t("cli.tui.dashboard.field_update_hint"),
                snapshot.update_hint or i18n.t("cli.tui.dashboard.value_no_hint"),
            ),
        ]
        self._rows = tuple(rows)
        lines = compat.align_rows(rows, gap=2)
        lines.append("")
        lines.append(i18n.t("cli.tui.dashboard.update_source_line", source=snapshot.update_source))
        if snapshot.error:
            lines.append(i18n.t("cli.tui.dashboard.warning_line", error=snapshot.error))
        width = self._inner_width()
        if width > 0:
            lines = [compat.truncate_cells(line, width) for line in lines]
        text = "\n".join(lines)
        self._fields_rendered = text
        self.query_one("#fields", compat.Static).update(compat.plain_text(text))
        # 运行状态与可用宽度均可能发生变化，必须同时刷新摘要与按钮。
        self._render_setup()
        self._sync_actions()

    def _inner_width(self) -> int:
        try:
            outer = compat.widget_cells(self)[0]
        except Exception:  # noqa: BLE001 - 未挂载时按保守宽度排版。
            return 72
        if outer < 8:
            # 首次激活时宽度可能为 0，使用默认宽度并在 resize 时重新布局。
            return 72
        return max(outer - 6, 16)

    def _set_status(self, text: str) -> None:
        if text == self._status_rendered:
            return
        self._status_rendered = text
        self.query_one("#status", compat.Static).update(compat.plain_text(text))
        self._append_log_line(text, dedupe_last=True)

    def on_resize(self, event: compat.events.Resize) -> None:
        self._adapt_height()
        self._render_fields()
        self._render_service()

    def _adapt_height(self) -> None:
        compact = self.size.height < 28
        self.set_class(compact, "compact")
        self.set_class(self.size.height < 22, "short")
        for button in self.query("#actions Button"):
            button.styles.line_pad = 0 if compact else 1

    def reset_pending(self) -> None:
        """重置该页面的待确认状态。切换页面、刷新或更换选中项后必须重新确认。"""
        self._pending_service.reset()
        self._pending_remove.reset()
        self._pending_menu.reset()

    @compat.on(compat.ListView.Selected, "#instance-list")
    def _on_instance_selected(self, event: compat.ListView.Selected) -> None:
        self.switch_to_selected()

    @compat.on(compat.ListView.Highlighted, "#instance-list")
    def _on_instance_highlighted(self, event: compat.ListView.Highlighted) -> None:
        if compat.highlighted_index(event.list_view) is None:
            # 重建列表时 clear() 会清空高亮，属于内部重绘事件，直接跳过。
            return
        # 重建列表也会触发高亮事件，必须比较目标以排除显示刷新。
        key = self._highlight_key(self.selected_instance())
        if key == self._highlighted_key:
            # 重建后按钮状态可能仍是按空列表计算的，必须按当前高亮刷新。
            self._sync_actions()
            return
        self._highlighted_key = key
        self.reset_pending()
        self._sync_actions()

    @compat.on(compat.Button.Pressed)
    def _on_button_pressed(self, event: compat.Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "switch":
            self.switch_to_selected()
        elif button_id == "add-menu":
            self.request_add_menu()
        elif button_id == "remove-instance":
            self.request_remove_instance()
        elif button_id == "service-menu":
            self.request_service_menu()
        elif button_id == "refresh":
            self.refresh_snapshot(force=True)
            self.refresh_setup()
        else:
            page_key = next((key for key, widget_id in SETUP_BUTTONS if widget_id == button_id), "")
            if page_key:
                self.open_setup_page(page_key)

    def action_setup_adapters(self) -> None:
        """跳转至适配器页的键位动作。"""
        self.open_setup_page("adapters")

    def action_setup_config(self) -> None:
        """跳转至配置页的键位动作。"""
        self.open_setup_page("config")

    def action_setup_run(self) -> None:
        """跳转至运行页的键位动作。"""
        self.open_setup_page("run")

    def action_setup_doctor(self) -> None:
        """跳转至诊断页的键位动作。"""
        self.open_setup_page("doctor")

    def _sync_setup_actions(self) -> None:
        changed = False
        for index, (page_key, button_id) in enumerate(SETUP_BUTTONS, start=1):
            label_key, reason = self._setup_button_state(page_key)
            button = self.query_one(f"#{button_id}", compat.Button)
            next_disabled = bool(reason)
            next_label = compat.key_hint(i18n.t(label_key), str(index))
            if button.disabled != next_disabled:
                button.disabled = next_disabled
                changed = True
            if str(button.label) != next_label:
                button.label = next_label
                changed = True
        if changed:
            # 禁用状态或文案变化可能改变标签宽度，必须重新计算按钮流式布局。
            self.query_one("#setup-actions", compat.ButtonFlow).relayout()

    def _setup_button_state(self, page_key: str) -> tuple[str, str]:
        if not self._setup_has_instance():
            return f"cli.tui.dashboard.setup_button_{page_key}_blocked", i18n.t(
                "cli.tui.dashboard.setup_block_no_instance"
            )
        if page_key == "run" and self._snapshot.running is True:
            return "cli.tui.dashboard.setup_button_run_running", i18n.t("cli.tui.dashboard.setup_block_running")
        return f"cli.tui.dashboard.setup_button_{page_key}", ""

    def _setup_has_instance(self) -> bool:
        return bool(self._instance_rows) or context.active_root() is not None

    def open_setup_page(self, page_key: str) -> None:
        """切换到首次使用引导区指向的页面。前提不满足时仅在状态栏说明原因。

        :param page_key: 页面键，来自 :data:`SETUP_BUTTONS`。
        """
        _, reason = self._setup_button_state(page_key)
        if reason:
            self._set_status(
                i18n.t(
                    "cli.tui.dashboard.setup_blocked_status",
                    action=i18n.t(f"cli.tui.dashboard.setup_button_{page_key}"),
                    reason=reason,
                )
            )
            return
        self.app.show_page(page_key)

    def action_refresh(self) -> None:
        invalidate_registry_cache()
        self.refresh_snapshot(force=True)
        self.refresh_setup()

    async def wait_for_idle(self) -> None:
        """等待该页面发起的后台任务结束，供自动化检查与脚本使用。"""
        await self.app.workers.wait_for_complete()


def _mode_text(snapshot: DashboardSnapshot) -> str:
    mode = snapshot.instance_mode or i18n.t("cli.tui.common.unknown")
    if not snapshot.locale:
        return mode
    return i18n.t("cli.tui.dashboard.mode_with_locale", mode=mode, locale=snapshot.locale)
