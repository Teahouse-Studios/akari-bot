from __future__ import annotations

import asyncio
import subprocess
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from akaribot.cli import i18n
from akaribot.cli.instance import INSTANCE_ID_PATTERN
from akaribot.cli.tui import _compat as compat
from akaribot.cli.tui import layout_tree
from akaribot.cli.tui.client import (
    CliClient,
    CliClientError,
    OperationResult,
    as_flag,
    as_string_tuple,
    as_text,
    fetch_registry_snapshot,
    invalidate_registry_cache,
    local_available_payload,
    open_local_instance,
    pick,
    run_local_core,
    tail_text,
)
from akaribot.cli.tui.config import ConfigField, ConfigFormScreen, SetResult, SubprocessConfigSource
from akaribot.cli.tui.modules import (
    ACTION_TIMEOUT_SECONDS,
    QUERY_TIMEOUT_SECONDS,
    ModuleRecord,
    SubprocessModuleSource,
)


PEER_READY_STATE = "ready"

# 文案与列宽随当前语言计算，常量仅保存文案键。
_ALIVE_KEYS = {True: "cli.tui.adapters.online", False: "cli.tui.adapters.offline"}
_ENABLE_KEYS = {True: "cli.tui.adapters.enable_on", False: "cli.tui.adapters.enable_off"}
_ENABLE_MISSING_KEY = "cli.tui.adapters.enable_missing"

# 此值用于解析 CLI 输出。展示文本使用 default_id 文案键。
DEFAULT_ID_LABEL = "（默认）"
EMPTY_CELL = "—"

MIN_FLEX_COLUMN_WIDTH = 8
ID_MAX_WIDTH = 14
CLIENT_MAX_WIDTH = 18
LISTEN_MAX_WIDTH = 24
COLUMN_GAP = 2
ROW_INDENT = 2

_ADAPTERS_WORKSPACE_ID = "page-adapters"
_ADAPTERS_DEFAULT_TREE: layout_tree.DockNode = layout_tree.DockSplit(
    "adapters-root",
    "y",
    0.84,
    layout_tree.DockLeaf("list"),
    layout_tree.DockLeaf("detail"),
    fixed_second=3,
)
_ADAPTERS_NARROW_TREE: layout_tree.DockNode = layout_tree.DockSplit(
    "adapters-root",
    "y",
    0.86,
    layout_tree.DockLeaf("list"),
    layout_tree.DockLeaf("detail"),
    fixed_second=2,
)


def _column_titles() -> tuple[str, ...]:
    return (
        i18n.t("cli.tui.adapters.column_instance"),
        "client_name",
        "enable",
        i18n.t("cli.tui.adapters.column_status"),
        i18n.t("cli.tui.adapters.column_listen"),
        i18n.t("cli.tui.adapters.column_error"),
    )


def _enable_column_width() -> int:
    labels = (i18n.t(_ENABLE_MISSING_KEY), *(i18n.t(key) for key in _ENABLE_KEYS.values()))
    return compat.column_width((_column_titles()[2], *labels))


def _status_column_width() -> int:
    labels = (i18n.t("cli.tui.common.unknown"), *(i18n.t(key) for key in _ALIVE_KEYS.values()))
    return compat.column_width((_column_titles()[3], *labels))


@dataclass(frozen=True)
class AdapterRecord:
    """一个适配器实例。

    :param platform: 平台名称（entry point 名称），例如 ``telegram``。
    :param instance_id: 实例 ID。默认实例为空字符串。
    :param client_name: 路由用的 ``client_name``，例如 ``Telegram-alt``。
    :param table: 配置表名，例如 ``bot_telegram-alt``。
    :param config_file: 配置文件路径文本。
    :param enable: ``enable`` 原始值。配置缺少该键时为 ``None``。
    :param enabled: 是否已启用。
    :param listen: 监听地址的展示文本。
    :param installed: 对应平台的适配器包是否已安装。
    :param legacy_layout: 配置是否采用扁平布局。
    :param client_name_inferred: ``client_name`` 是否为按平台名称推断的结果。
    :param issues: ``adapter list`` 返回的备注。
    :param developers: 适配器作者，来自包的 ``pyproject.toml``，仅由可安装清单提供。
    """

    platform: str
    instance_id: str = ""
    client_name: str = ""
    table: str = ""
    config_file: str = ""
    enable: bool | None = None
    enabled: bool = False
    listen: tuple[str, ...] = ()
    installed: bool = False
    legacy_layout: bool = False
    client_name_inferred: bool = False
    issues: tuple[str, ...] = ()
    developers: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        """选中项的固定标识，配置表名优先，其次为 ``client_name``。"""
        return self.table or self.client_name or f"{self.platform}/{self.instance_id}"

    @property
    def display_id(self) -> str:
        """返回实例列文本。未配置实例的平台对应内容为空。"""
        if self.installable and not self.configured:
            return EMPTY_CELL
        return self.instance_id or i18n.t("cli.tui.adapters.default_id")

    @property
    def installable(self) -> bool:
        """返回适配器包是否需要安装。"""
        return not self.installed

    @property
    def listed(self) -> bool:
        """是否显示在实例列表中。未安装且未启用的平台仅在安装对话框中列出。"""
        return self.installed or self.enabled

    @property
    def enable_label(self) -> str:
        """返回启用状态文本。未安装的适配器显示安装状态。"""
        if self.installable:
            return i18n.t("cli.tui.adapters.state_not_installed")
        if self.enable is None:
            return i18n.t(_ENABLE_MISSING_KEY)
        return i18n.t(_ENABLE_KEYS[self.enabled])

    @property
    def configured(self) -> bool:
        """判断是否已有配置表，由可安装清单合成的记录无配置表。"""
        return bool(self.table)

    @property
    def listen_text(self) -> str:
        """监听地址列的展示文本。"""
        return i18n.t("cli.tui.common.list_separator").join(self.listen) or EMPTY_CELL

    @property
    def issue_text(self) -> str:
        """备注列的展示文本。"""
        return i18n.t("cli.tui.common.error_separator").join(self.issues) or EMPTY_CELL


@dataclass(frozen=True)
class PeerStatus:
    """一个 ``client_name`` 的连接状态，取自节点记录。

    :param client_name: 该记录声明的 ``client_name``。
    :param state: 节点的原始状态，例如 ``ready``，无记录时为空字符串。
    :param alive: 是否在线，无法确定时为 ``None``。
    :param error: 节点元数据中的最近错误。
    :param detail: 无法确定状态或状态异常时的说明。
    """

    client_name: str
    state: str = ""
    alive: bool | None = None
    error: str = ""
    detail: str = ""

    @property
    def label(self) -> str:
        """连接列的展示文本。"""
        if self.alive is None:
            return i18n.t("cli.tui.common.unknown")
        return i18n.t(_ALIVE_KEYS[self.alive])


@dataclass(frozen=True)
class AdapterSnapshot:
    """适配器实例清单快照。

    :param instances: 实例记录，按平台名称与实例 ID 排序。
    :param instance_root: 实例根目录文本。
    :param registry_available: 已安装适配器清单是否可用。
    :param registry_note: 清单不可用或结构异常时的说明。
    :param legacy_layout: 是否包含扁平布局配置。
    :param errors: 配置文件的解析错误。
    :param installed_platforms: core 清单中已安装的平台，包含尚无实例配置的平台。
    """

    instances: tuple[AdapterRecord, ...] = ()
    instance_root: str = ""
    registry_available: bool = True
    registry_note: str = ""
    legacy_layout: bool = False
    errors: tuple[str, ...] = ()
    installed_platforms: tuple[str, ...] = ()

    def grouped(self) -> tuple[tuple[str, tuple[AdapterRecord, ...]], ...]:
        """按平台名称分组，组内保持实例顺序，组间按平台名称升序。"""
        groups: dict[str, list[AdapterRecord]] = {}
        for record in self.instances:
            groups.setdefault(record.platform, []).append(record)
        return tuple((platform, tuple(groups[platform])) for platform in sorted(groups))

    def with_available(self, records: Sequence[AdapterRecord]) -> AdapterSnapshot:
        """补充尚无实例记录的可安装平台。"""
        known = {record.platform for record in self.instances}
        extra = [record for record in records if record.platform not in known]
        if not extra:
            return self
        merged = tuple(sorted((*self.instances, *extra), key=lambda item: (item.platform, item.instance_id)))
        return replace(self, instances=merged)


@dataclass(frozen=True)
class PeerSnapshot:
    """节点连接状态快照。

    :param statuses: 别名（``client_name`` / ``service`` / 路由前缀）到连接状态的映射。
    :param available: 快照是否可用。
    :param note: 节点状态不可用的原因。
    """

    statuses: Mapping[str, PeerStatus] = field(default_factory=dict)
    available: bool = False
    note: str = ""

    def status_for(self, client_name: str) -> PeerStatus:
        """返回指定 ``client_name`` 的连接状态。无记录时返回未知状态与原因。"""
        found = self.statuses.get(client_name)
        if found is not None:
            return found
        if self.available:
            return PeerStatus(client_name=client_name, alive=None, detail=i18n.t("cli.tui.adapters.peer_missing"))
        return PeerStatus(
            client_name=client_name, alive=None, detail=self.note or i18n.t("cli.tui.adapters.peer_unavailable")
        )


class AdapterSourceError(RuntimeError):
    """数据源不可用（子进程缺失、退出码非零或输出不是 JSON）。"""


class StaticAdapterSource:
    """用于测试的进程内静态数据源。

    :param snapshot: ``list_instances`` 的返回值。
    :param available: ``list_available`` 的返回值。
    :param peers: ``peer_status`` 的返回值。默认表示快照不可用。
    :param toggle_result: ``set_enable`` 的返回值。默认为成功。
    :param instance_result: ``add_instance`` / ``remove_instance`` 的返回值。默认为成功。
    :param config_fields: 表名到配置项的映射，``config_fields`` 的返回值。缺失的表返回空序列。
    :param config_result: 按键名指定 ``set_config`` 的返回值。缺失的键写入成功。
    """

    def __init__(
        self,
        snapshot: AdapterSnapshot | None = None,
        *,
        available: Sequence[AdapterRecord] = (),
        peers: PeerSnapshot | None = None,
        toggle_result: OperationResult | None = None,
        install_result: OperationResult | None = None,
        install_lines: Sequence[str] = (),
        instance_result: OperationResult | None = None,
        config_fields: Mapping[str, Sequence[ConfigField]] | None = None,
        config_result: Mapping[str, SetResult] | None = None,
    ) -> None:
        self._config_fields = dict(config_fields or {})
        self._config_result = dict(config_result or {})
        self.config_written: list[tuple[str, str, str]] = []
        self._snapshot = snapshot or AdapterSnapshot()
        self._available = tuple(available)
        self._install_result = install_result or OperationResult(
            True, i18n.t("cli.tui.adapters.stub_install_ok"), "stub"
        )
        self._install_lines = tuple(install_lines)
        self.installed: list[str] = []
        self._peers = peers or PeerSnapshot(note=i18n.t("cli.tui.adapters.stub_no_peers"))
        self._toggle_result = toggle_result or OperationResult(True, i18n.t("cli.tui.adapters.stub_toggle_ok"), "stub")
        self._instance_result = instance_result or OperationResult(
            True, i18n.t("cli.tui.adapters.stub_instance_ok"), "stub"
        )
        self.calls = {
            "list": 0,
            "available": 0,
            "install": 0,
            "peers": 0,
            "set_enable": 0,
            "add_instance": 0,
            "remove_instance": 0,
        }
        self.toggles: list[tuple[str, bool]] = []
        self.added: list[tuple[str, str]] = []
        self.removed: list[tuple[str, str, bool]] = []

    def list_instances(self) -> AdapterSnapshot:
        """参见 :meth:`AdapterSource.list_instances`。"""
        self.calls["list"] += 1
        return self._snapshot

    def list_available(self) -> tuple[AdapterRecord, ...]:
        """参见 :meth:`AdapterSource.list_available`。"""
        self.calls["available"] += 1
        return self._available

    async def stream_install(self, record: AdapterRecord, on_line: Callable[[str], None]) -> OperationResult:
        """参见 :meth:`AdapterSource.stream_install`。模拟数据源直接回放预设固定输出。"""
        self.calls["install"] += 1
        self.installed.append(record.platform)
        for line in self._install_lines:
            on_line(line)
        return self._install_result

    def peer_status(self) -> PeerSnapshot:
        """参见 :meth:`AdapterSource.peer_status`。"""
        self.calls["peers"] += 1
        return self._peers

    def add_instance(self, platform: str, instance_id: str) -> OperationResult:
        """参见 :meth:`AdapterSource.add_instance`。"""
        self.calls["add_instance"] += 1
        self.added.append((platform, instance_id))
        return self._instance_result

    def remove_instance(self, record: AdapterRecord) -> OperationResult:
        """参见 :meth:`AdapterSource.remove_instance`。"""
        self.calls["remove_instance"] += 1
        self.removed.append((record.platform, record.instance_id))
        return self._instance_result

    def config_fields(self, table: str) -> Sequence[ConfigField]:
        """参见 :meth:`AdapterSource.config_fields`。"""
        return self._config_fields.get(table, ())

    def set_config(self, section: str, key: str, value: str) -> SetResult:
        """参见 :meth:`AdapterSource.set_config`。"""
        result = self._config_result.get(key, SetResult(True, "stub"))
        if result.ok:
            self.config_written.append((section, key, value))
        return result

    def set_enable(self, record: AdapterRecord, enabled: bool) -> OperationResult:
        """参见 :meth:`AdapterSource.set_enable`。成功后替换缓存中的对应记录。"""
        self.calls["set_enable"] += 1
        self.toggles.append((record.table or record.client_name, enabled))
        records = [
            replace(item, enable=enabled, enabled=enabled) if item.key == record.key else item
            for item in self._snapshot.instances
        ]
        self._snapshot = replace(self._snapshot, instances=tuple(records))
        return self._toggle_result


@runtime_checkable
class AdapterSource(Protocol):
    """适配器状态与操作的数据源接口。"""

    def list_instances(self) -> AdapterSnapshot:
        """返回实例清单。"""

    def list_available(self) -> tuple[AdapterRecord, ...]:
        """返回可安装的适配器包，包含尚未安装的平台。"""

    async def stream_install(self, record: AdapterRecord, on_line: Callable[[str], None]) -> OperationResult:
        """安装适配器包，并将输出行逐条传递至 ``on_line`` 回调。"""

    def peer_status(self) -> PeerSnapshot:
        """返回节点连接状态快照。节点状态不可用时通过 ``available=False`` 返回原因。"""

    def set_enable(self, record: AdapterRecord, enabled: bool) -> OperationResult:
        """通过 CLI 设置实例的 ``enable``。"""

    def add_instance(self, platform: str, instance_id: str) -> OperationResult:
        """通过 CLI 为已安装的平台新建实例配置。"""

    def remove_instance(self, record: AdapterRecord) -> OperationResult:
        """通过 CLI 移除实例配置，保留实例数据。"""

    def config_fields(self, table: str) -> Sequence[ConfigField]:
        """返回实例配置表的全部配置项。"""

    def set_config(self, section: str, key: str, value: str) -> SetResult:
        """通过 CLI 写入一项配置。``section`` 为 ``config set --table`` 的表引用。"""


def available_adapter_records(payload: Any) -> tuple[AdapterRecord, ...]:
    """将可安装清单输出转换为适配器记录。

    :param payload: ``json.loads`` 的结果。
    :return: 适配器记录，包含已安装的平台，由调用方去重。
    """
    records: list[AdapterRecord] = []
    for item in _rows(payload, "packages", "items", "data") or (payload if isinstance(payload, list) else []):
        if not isinstance(item, Mapping):
            continue
        name = as_text(pick(item, "name", "platform", "module", "id"))
        if not name:
            continue
        records.append(
            AdapterRecord(
                platform=name,
                installed=bool(pick(item, "installed", "is_installed", default=False)),
                developers=tuple(str(value) for value in pick(item, "developers", "authors", default=()) or ()),
            )
        )
    return tuple(records)


def _rows(payload: Any, *keys: str) -> list[Any]:
    if isinstance(payload, Mapping):
        for key in keys:
            nested = payload.get(key)
            if isinstance(nested, Sequence) and not isinstance(nested, (str, bytes)):
                return list(nested)
        return []
    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes)):
        return list(payload)
    return []


def normalize_snapshot(payload: Any) -> AdapterSnapshot:
    """将适配器清单输出转换为 :class:`AdapterSnapshot`。

    :param payload: ``json.loads`` 的结果。支持对象与数组。
    :return: 按平台名称与实例 ID 排序的实例快照。
    """
    records: list[AdapterRecord] = []
    for entry in _rows(payload, "instances", "items", "adapters", "data"):
        if not isinstance(entry, Mapping):
            continue
        enable_raw = pick(entry, "enable")
        enable = None if enable_raw is None else as_flag(enable_raw)
        platform = as_text(pick(entry, "platform", "platform_name", "adapter"))
        instance_id = as_text(pick(entry, "instance_id", "instance", "id"))
        table = as_text(pick(entry, "table", "config_table"))
        client_name = as_text(pick(entry, "client_name", "client", "service"))
        records.append(
            AdapterRecord(
                platform=platform,
                instance_id="" if instance_id == DEFAULT_ID_LABEL else instance_id,
                client_name=client_name,
                table=table,
                config_file=as_text(pick(entry, "config_file", "path", "file")),
                enable=enable,
                enabled=as_flag(pick(entry, "enabled", default=enable)) if enable is not None else False,
                listen=as_string_tuple(pick(entry, "listen", "listen_addresses", "endpoints", default=())),
                installed=as_flag(pick(entry, "installed", default=False)),
                legacy_layout=as_flag(pick(entry, "legacy_layout", default=False)),
                client_name_inferred=as_flag(pick(entry, "client_name_inferred", default=False)),
                issues=as_string_tuple(pick(entry, "issues", "warnings", "notes", default=())),
            )
        )
    records.sort(key=lambda item: (item.platform, item.instance_id))
    if not isinstance(payload, Mapping):
        return AdapterSnapshot(instances=tuple(records))
    return AdapterSnapshot(
        instances=tuple(records),
        instance_root=as_text(payload.get("instance_root")),
        registry_available=as_flag(payload.get("registry_available", True)),
        registry_note=as_text(payload.get("registry_note")),
        legacy_layout=as_flag(payload.get("legacy_layout", False)),
        errors=as_string_tuple(payload.get("errors")),
        installed_platforms=as_string_tuple(payload.get("installed_platforms")),
    )


def _lease_expired(value: Any, now: float) -> bool | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) <= now
    text = as_text(value)
    if not text:
        return None
    try:
        return float(text) <= now
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.timestamp() <= now


def _peer_aliases(entry: Mapping[str, Any], peer_id: str) -> tuple[str, set[str]]:
    # 平台显示名称可能与默认实例的 client_name 重名，此处仅收集实例自身标识作为状态别名。
    primary = as_text(pick(entry, "client_name")) or as_text(pick(entry, "service")) or peer_id
    aliases = {primary, as_text(pick(entry, "service")), as_text(pick(entry, "client_name"))}
    metadata = pick(entry, "metadata", default={})
    if isinstance(metadata, Mapping):
        aliases.add(as_text(metadata.get("client_name")))
        for key in ("target_prefix_list", "sender_prefix_list"):
            for prefix in as_string_tuple(metadata.get(key)):
                aliases.add(prefix.split("|", 1)[0].strip())
    return primary, {alias for alias in aliases if alias}


def normalize_peer_snapshot(payload: Any, now: float | None = None) -> PeerSnapshot:
    """将 core 的节点快照转换为 :class:`PeerSnapshot`。

    :param payload: ``json.loads`` 的结果。
    :param now: 判定租约用的当前时刻，默认使用 :func:`time.time`。
    :return: 连接状态快照。状态为 ready 且租约有效时判定为在线。
    """
    if not isinstance(payload, Mapping):
        return PeerSnapshot(available=False, note=i18n.t("cli.tui.adapters.peer_not_object"))
    available = payload.get("available")
    if not isinstance(available, bool):
        return PeerSnapshot(available=False, note=i18n.t("cli.tui.adapters.peer_missing_field", field="available"))
    rows = payload.get("peers")
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return PeerSnapshot(available=False, note=i18n.t("cli.tui.adapters.peer_missing_field", field="peers"))
    note = as_text(payload.get("note"))
    if not available:
        return PeerSnapshot(available=False, note=note or i18n.t("cli.tui.adapters.peer_unavailable"))
    moment = time.time() if now is None else now
    statuses: dict[str, PeerStatus] = {}
    seen: set[str] = set()
    for entry in rows:
        if not isinstance(entry, Mapping):
            continue
        peer_id = as_text(pick(entry, "peer_id", "id"))
        if peer_id in seen:
            continue
        seen.add(peer_id)
        state = as_text(pick(entry, "state", "status"))
        metadata = pick(entry, "metadata", default={})
        error = ""
        if isinstance(metadata, Mapping):
            error = as_text(pick(metadata, "last_error", "error", "last_exception"))
        expired = _lease_expired(pick(entry, "lease_until", "lease"), moment)
        if not state:
            alive: bool | None = None
            detail = i18n.t("cli.tui.adapters.peer_no_state")
        elif state != PEER_READY_STATE:
            alive = False
            detail = i18n.t("cli.tui.adapters.peer_state", state=state)
        elif expired is None:
            alive = None
            detail = i18n.t("cli.tui.adapters.peer_no_lease")
        elif expired:
            alive = False
            detail = i18n.t("cli.tui.adapters.peer_lease_expired")
        else:
            alive = True
            detail = ""
        primary, aliases = _peer_aliases(entry, peer_id)
        status = PeerStatus(client_name=primary, state=state, alive=alive, error=error, detail=detail)
        for alias in aliases or {peer_id}:
            statuses.setdefault(alias, status)
    return PeerSnapshot(statuses=statuses, available=True, note=note)


def group_display(records: Sequence[AdapterRecord], registry_available: bool) -> str:
    """返回平台分组标题的状态后缀。

    :param records: 该平台下的实例。
    :param registry_available: 已安装适配器清单是否可用。
    :return: 平台显示名称或清单状态。
    """
    for record in records:
        if not record.installed:
            continue
        suffix = f"-{record.instance_id}" if record.instance_id else ""
        if suffix and record.client_name.endswith(suffix):
            return record.client_name[: -len(suffix)]
        if not suffix and record.client_name:
            return record.client_name
    return (
        i18n.t("cli.tui.adapters.group_not_installed")
        if registry_available
        else i18n.t("cli.tui.adapters.group_registry_unavailable")
    )


class SubprocessAdapterSource:
    """通过子进程读取适配器状态并执行操作。

    :param root: 实例根目录。默认使用当前实例。
    :param timeout: 查询类子进程的超时秒数。
    :param action_timeout: 安装等耗时操作的超时秒数，默认采用 30 分钟。
    :param runner: 子进程执行函数，签名与 :func:`subprocess.run` 相同，测试可注入。
    """

    def __init__(
        self,
        *,
        root: Path | str | None = None,
        timeout: float = QUERY_TIMEOUT_SECONDS,
        action_timeout: float | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.timeout = timeout
        self.action_timeout = ACTION_TIMEOUT_SECONDS if action_timeout is None else action_timeout
        self.calls = {
            "list": 0,
            "available": 0,
            "install": 0,
            "peers": 0,
            "set_enable": 0,
            "add_instance": 0,
            "remove_instance": 0,
        }
        self._client = CliClient(root=root, timeout=timeout, runner=runner)
        # 配置读写复用配置页实现，CLI 调用规则仅维护 1 份。
        self._config = SubprocessConfigSource(root=root, timeout=timeout, runner=runner)

    def config_fields(self, table: str) -> Sequence[ConfigField]:
        """参见 :meth:`AdapterSource.config_fields`。"""
        return self._config.schema(table)

    def set_config(self, section: str, key: str, value: str) -> SetResult:
        """参见 :meth:`AdapterSource.set_config`。"""
        return self._config.set_value(section, key, value)

    @property
    def root(self) -> Path:
        """返回实例根目录，依次采用指定路径、当前实例或自动定位结果。"""
        return self._client.root

    def list_instances(self) -> AdapterSnapshot:
        """参见 :meth:`AdapterSource.list_instances`。"""
        self.calls["list"] += 1
        if self._client.is_local:
            return normalize_snapshot(self._local_instances_payload())
        return normalize_snapshot(self._run_json(("adapter", "list", "--json"), "adapter list --json"))

    def _local_instances_payload(self) -> dict[str, Any]:
        from akaribot.cli.adapter_store import (
            client_name_for,
            config_root,
            listen_endpoints,
            scan_adapter_instances,
        )

        try:
            target = open_local_instance(self.root)
            scan = scan_adapter_instances(target)
            registry = fetch_registry_snapshot(target.root, timeout=self.timeout).adapters
        except Exception as error:  # noqa: BLE001 - 本机适配器清单读取失败时统一转换为数据源异常。
            raise AdapterSourceError(str(error)) from error
        rows: list[dict[str, Any]] = []
        for config in scan.instances:
            adapter = registry.adapters.get(config.platform)
            client_name, inferred = client_name_for(config, registry)
            endpoints = listen_endpoints(config.values, adapter.listen_fields if adapter is not None else ())
            rows.append(
                {
                    "platform": config.platform,
                    "instance_id": config.instance_id,
                    "table": config.table,
                    "secret_table": config.secret_table,
                    "client_name": client_name,
                    "client_name_inferred": inferred,
                    "enable": config.enable,
                    "enabled": config.enabled,
                    "installed": adapter is not None if registry.available else None,
                    "platform_name": adapter.platform_name if adapter is not None else "",
                    "dist": adapter.dist if adapter is not None else "",
                    "listen": [endpoint.display() for endpoint in endpoints],
                    "path": str(config.path),
                    "legacy": config.legacy_layout,
                    "orphan": registry.available and adapter is None,
                }
            )
        return {
            "instance_root": str(target.root),
            "config_root": str(config_root(target)),
            "registry_available": registry.available,
            "registry_note": registry.note,
            "installed_platforms": sorted(registry.adapters),
            "platform_name_missing": any(row["installed"] and row["client_name_inferred"] for row in rows),
            "legacy_layout": scan.legacy_layout,
            "instances": rows,
            "errors": list(scan.errors),
        }

    def list_available(self) -> tuple[AdapterRecord, ...]:
        """参见 :meth:`AdapterSource.list_available`。复用 ``module available`` 返回的可安装集合。"""
        self.calls["available"] += 1
        if self._client.is_local:
            try:
                payload = local_available_payload(self.root, kind="adapter", timeout=self.timeout)
            except Exception as error:  # noqa: BLE001 - 本机可安装清单读取失败时统一转换为数据源异常。
                raise AdapterSourceError(str(error)) from error
            return available_adapter_records(payload)
        payload = self._run_json(("module", "available", "--json", "--kind", "adapter"), "module available --json")
        return available_adapter_records(payload)

    async def stream_install(self, record: AdapterRecord, on_line: Callable[[str], None]) -> OperationResult:
        """通过模块数据源安装适配器，并将输出行逐条传递至 ``on_line`` 回调。"""
        self.calls["install"] += 1
        installer = SubprocessModuleSource(root=self.root, timeout=self.timeout, action_timeout=self.action_timeout)
        result = await installer.stream_operation("install", ModuleRecord(name=record.platform), on_line)
        if result.ok:
            invalidate_registry_cache(self.root)
        return result

    def peer_status(self) -> PeerSnapshot:
        """通过 ``akaribot adapter peers --json`` 读取节点连接状态，节点不可用时返回原因。"""
        self.calls["peers"] += 1
        if self._client.is_local:
            from akaribot.cli.adapter_store import fetch_peers, spawn_core

            try:
                target = open_local_instance(self.root)
                payload = fetch_peers(target, spawn=spawn_core)
            except Exception as error:  # noqa: BLE001 - 节点探测失败仅记录不可用原因。
                return PeerSnapshot(available=False, note=str(error))
            return normalize_peer_snapshot(payload)
        argv = self.cli_argv("adapter", "peers", "--json")
        try:
            payload = self._client.run_json((), raw_argv=argv)
        except CliClientError as error:
            if error.kind == "exit":
                tail = tail_text(error.stderr) or i18n.t("cli.tui.common.no_output")
                return PeerSnapshot(
                    available=False,
                    note=i18n.t(
                        "cli.tui.adapters.peer_entrypoint_unavailable",
                        code=error.returncode,
                        tail=tail,
                    ),
                )
            return PeerSnapshot(available=False, note=str(self._translate_error(error, "adapter peers --json")))
        return normalize_peer_snapshot(payload)

    def set_enable(self, record: AdapterRecord, enabled: bool) -> OperationResult:
        """参见 :meth:`AdapterSource.set_enable`。通过 ``akaribot config set`` 写入配置。"""
        self.calls["set_enable"] += 1
        table = record.table or f"bot_{record.platform}" + (f"-{record.instance_id}" if record.instance_id else "")
        label = i18n.t(
            "cli.tui.adapters.label_enable" if enabled else "cli.tui.adapters.label_disable",
            name=record.client_name or table,
        )
        if self._client.is_local:
            try:
                _, completed = run_local_core(
                    self.root,
                    "config",
                    "set",
                    "enable",
                    "true" if enabled else "false",
                    "--table",
                    table,
                    timeout=self.timeout,
                )
            except CliClientError as error:
                raise self._translate_error(error, label) from error
            if completed.returncode == 0:
                detail = tail_text(completed.stdout) or tail_text(completed.stderr)
                return OperationResult(True, i18n.t("cli.tui.common.op_ok", label=label), detail)
            detail = tail_text(completed.stderr) or tail_text(completed.stdout)
            return OperationResult(
                False,
                i18n.t("cli.tui.common.op_failed", label=label, code=completed.returncode),
                detail,
            )
        return self._run_write(("config", "set", "enable", "true" if enabled else "false", "--table", table), label)

    def add_instance(self, platform: str, instance_id: str) -> OperationResult:
        """参见 :meth:`AdapterSource.add_instance`。通过 ``akaribot adapter instance add`` 创建新实例。"""
        self.calls["add_instance"] += 1
        label = i18n.t("cli.tui.adapters.label_instance_add", name=self._instance_display(platform, instance_id))
        args = ["adapter", "instance", "add", platform]
        if instance_id:
            args.append(instance_id)
        result = self._run_write(args, label)
        if result.ok:
            invalidate_registry_cache(self.root)
        return result

    def remove_instance(self, record: AdapterRecord) -> OperationResult:
        """通过 CLI 移除适配器配置，保留已有实例数据。"""
        self.calls["remove_instance"] += 1
        label = i18n.t(
            "cli.tui.adapters.label_instance_remove",
            name=self._instance_display(record.platform, record.instance_id),
        )
        args = ["adapter", "instance", "remove", record.platform]
        if record.instance_id:
            args.append(record.instance_id)
        result = self._run_write(args, label)
        if result.ok:
            invalidate_registry_cache(self.root)
        return result

    @staticmethod
    def _instance_display(platform: str, instance_id: str) -> str:
        return f"{platform}/{instance_id}" if instance_id else i18n.t("cli.tui.adapters.default_id")

    def cli_argv(self, *args: str) -> list[str]:
        """构造调用当前 CLI 的命令参数列表，规则参见 :mod:`akaribot.cli.invocation`。"""
        return self._client.argv(*args)

    def _translate_error(self, error: CliClientError, label: str) -> AdapterSourceError:
        if error.kind == "missing":
            return AdapterSourceError(i18n.t("cli.tui.adapters.src_exe_missing", path=error.argv[0], error=error.cause))
        if error.kind == "timeout":
            return AdapterSourceError(
                i18n.t("cli.tui.adapters.src_timeout", cmd=error.command, seconds=f"{self.timeout:.0f}")
            )
        if error.kind == "exit":
            return AdapterSourceError(
                i18n.t(
                    "cli.tui.adapters.src_exit_code",
                    cmd=error.command,
                    code=error.returncode,
                    tail=tail_text(error.stderr),
                )
            )
        if error.kind == "empty":
            return AdapterSourceError(i18n.t("cli.tui.adapters.src_empty_output", label=label))
        if error.kind == "bad_json":
            return AdapterSourceError(i18n.t("cli.tui.adapters.src_bad_json", label=label, error=error.cause))
        return AdapterSourceError(i18n.t("cli.tui.adapters.src_oserror", cmd=error.command, error=error.cause or error))

    def _run_json(self, args: Sequence[str], label: str) -> Any:
        argv = self.cli_argv(*args)
        try:
            return self._client.run_json((), raw_argv=argv)
        except CliClientError as error:
            raise self._translate_error(error, label) from error

    def _run_write(self, args: Sequence[str], label: str) -> OperationResult:
        argv = self.cli_argv(*args)
        try:
            completed = self._client.run((), raw_argv=argv)
        except CliClientError as error:
            raise self._translate_error(error, label) from error
        if completed.returncode == 0:
            detail = tail_text(completed.stdout) or tail_text(completed.stderr)
            return OperationResult(True, i18n.t("cli.tui.common.op_ok", label=label), detail)
        detail = tail_text(completed.stderr) or tail_text(completed.stdout)
        return OperationResult(
            False,
            i18n.t("cli.tui.common.op_failed", label=label, code=completed.returncode),
            detail,
        )


@dataclass(frozen=True)
class ColumnLayout:
    """列表列宽，单位为终端列。宽度为 0 的列跳过渲染。

    :param id_width: 实例列。
    :param client_width: ``client_name`` 列。
    :param enable_width: enable 列。
    :param status_width: 连接列。
    :param listen_width: 监听地址列。
    :param error_width: 最近错误列。
    """

    id_width: int
    client_width: int
    enable_width: int
    status_width: int
    listen_width: int
    error_width: int

    def widths(self) -> tuple[int, ...]:
        """按列序返回宽度。"""
        return (
            self.id_width,
            self.client_width,
            self.enable_width,
            self.status_width,
            self.listen_width,
            self.error_width,
        )


class AdaptersPage(compat.StatusLogMixin, compat.Vertical):
    """适配器页面。

    :param source: 数据源，默认为 :class:`SubprocessAdapterSource`。
    :param cache_ttl: 缓存有效期秒数。enable 切换成功后立即清除缓存。
    """

    can_focus = True

    BINDINGS = compat.bindings(
        ("r", "refresh", i18n.t("cli.tui.adapters.action_refresh")),
        ("e", "toggle_enable", i18n.t("cli.tui.adapters.bind_toggle_enable"), False),
        ("i", "install", i18n.t("cli.tui.adapters.action_install")),
        ("n", "add_instance", i18n.t("cli.tui.adapters.bind_add_instance"), False),
        ("ctrl+d", "remove_instance", i18n.t("cli.tui.adapters.bind_remove_instance"), False),
        ("l", "toggle_log", i18n.t("cli.tui.common.bind_toggle_log"), False),
    )

    DEFAULT_CSS = """
    AdaptersPage {
        layout: vertical;
        height: 1fr;
    }
    AdaptersPage #adapters-body {
        height: 1fr;
    }
    AdaptersPage #summary {
        height: 2;
        padding: 0 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    AdaptersPage #columns {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    AdaptersPage #adapter-list {
        height: 1fr;
        border: round $primary;
    }
    AdaptersPage #adapter-list > ListItem {
        padding: 0;
    }
    AdaptersPage #adapter-list Static {
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    AdaptersPage #adapter-list > ListItem.group-header {
        color: $accent;
    }
    AdaptersPage #actions {
        height: auto;
        padding: 0 0 0 1;
    }
    AdaptersPage #detail {
        width: 1fr;
        height: 1fr;
        padding: 0 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    """ + compat.status_log_css("AdaptersPage")

    def __init__(
        self,
        source: AdapterSource | None = None,
        *,
        cache_ttl: float = 30.0,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self._activated = False
        self.source: AdapterSource = source if source is not None else SubprocessAdapterSource()
        self.cache_ttl = cache_ttl
        self.last_error: str = ""
        self.last_result: str = ""
        self._snapshot = AdapterSnapshot()
        self._peers = PeerSnapshot()
        self._loaded_at: float = 0.0
        self._selected_key: str | None = None
        self._busy: bool = False
        self._gate = compat.PendingConfirm()
        self._available_error: str = ""
        self._stream_lines: list[str] = []
        self._layout = ColumnLayout(6, 8, _enable_column_width(), _status_column_width(), MIN_FLEX_COLUMN_WIDTH, 0)
        self._row_texts: tuple[str, ...] = ()
        self._row_kinds: tuple[str, ...] = ()
        self._instance_rows: tuple[tuple[str, ...], ...] = ()
        self._group_titles: tuple[str, ...] = ()
        self._header_text: str = ""
        self._status_rendered: str = i18n.t("cli.tui.common.status_ready")
        self._summary_rendered: str = ""
        self._detail_rendered: str = ""
        self._init_status_log()

    def compose(self) -> compat.ComposeResult:
        initial_tree = compat.load_page_layout(self, _ADAPTERS_WORKSPACE_ID, _ADAPTERS_DEFAULT_TREE)
        with compat.DockWorkspace(
            _ADAPTERS_WORKSPACE_ID,
            _ADAPTERS_DEFAULT_TREE,
            initial_tree=initial_tree,
            compact_min_width=70,
            compact_min_height=16,
            compact_hide_splitters=True,
            narrow_tree=_ADAPTERS_NARROW_TREE,
            narrow_width=70,
            on_layout_changed=self._on_layout_changed,
            id="adapters-body",
        ):
            with compat.DockPane(
                "list",
                i18n.t("cli.tui.dock.pane_adapters_list"),
                min_width=24,
                min_height=6,
                id="pane-adapters-list",
            ):
                yield compat.Static(i18n.t("cli.tui.adapters.summary_pending"), id="summary", markup=False)
                yield compat.Static("", id="columns", markup=False)
                yield compat.ListView(id="adapter-list")
            with compat.DockPane(
                "detail",
                i18n.t("cli.tui.dock.pane_adapters_detail"),
                min_width=24,
                min_height=2,
                id="pane-adapters-detail",
            ):
                yield compat.Static(i18n.t("cli.tui.adapters.detail_placeholder"), id="detail", markup=False)
        yield compat.ButtonFlow(
            ("toggle", compat.key_hint(i18n.t("cli.tui.adapters.action_toggle"), "e"), "primary"),
            ("add-instance", compat.key_hint(i18n.t("cli.tui.adapters.action_add_instance"), "n")),
            ("install", compat.key_hint(i18n.t("cli.tui.adapters.action_install_adapter"), "i")),
            ("remove-instance", compat.key_hint(i18n.t("cli.tui.adapters.action_remove_instance"), "ctrl+d"), "error"),
            ("refresh", compat.key_hint(i18n.t("cli.tui.adapters.action_refresh"), "r")),
            id="actions",
        )
        yield from self.compose_status_log(i18n.t("cli.tui.common.status_ready"))

    def _on_layout_changed(self, tree: layout_tree.DockNode) -> None:
        compat.save_page_layout(self, _ADAPTERS_WORKSPACE_ID, tree, _ADAPTERS_DEFAULT_TREE)
        if self._snapshot.instances and compat.mounted(self):
            self.call_after_refresh(self._render_all)

    def on_mount(self) -> None:
        compat.set_text_selection(self, False)
        self._mount_status_log()

    def activate(self) -> None:
        """首次显示时读取适配器实例。"""
        if self._activated:
            return
        self._activated = True
        self.refresh_instances()

    @property
    def records(self) -> tuple[AdapterRecord, ...]:
        """仅返回缓存中的全部实例记录。"""
        return self._snapshot.instances

    @property
    def snapshot(self) -> AdapterSnapshot:
        """返回最近一次实例清单快照。"""
        return self._snapshot

    @property
    def peers(self) -> PeerSnapshot:
        """返回最近一次节点快照。"""
        return self._peers

    @property
    def peer_note(self) -> str:
        """返回节点快照不可用的原因，可用时为空字符串。"""
        return "" if self._peers.available else self._peers.note

    @property
    def selected_record(self) -> AdapterRecord | None:
        """返回列表当前高亮项对应的记录。停在分组标题上时为 ``None``。"""
        records = self._records_in_row_order()
        if not records:
            return None
        try:
            list_view = self.query_one("#adapter-list", compat.ListView)
        except Exception:  # noqa: BLE001 - 未挂载时按无选中处理。
            return None
        index = compat.highlighted_index(list_view)
        if index is None:
            return None
        row = self._row_kinds[index] if 0 <= index < len(self._row_kinds) else ""
        if row != "instance":
            return None
        position = sum(1 for kind in self._row_kinds[:index] if kind == "instance")
        return records[position] if position < len(records) else None

    @property
    def header_text(self) -> str:
        """返回列标题行当前文本。"""
        return self._header_text

    @property
    def status_text(self) -> str:
        """返回状态栏当前文本。"""
        return self._status_rendered

    @property
    def summary_text(self) -> str:
        """返回顶部摘要当前文本。"""
        return self._summary_rendered

    @property
    def detail_text(self) -> str:
        """返回详情栏当前文本。"""
        return self._detail_rendered

    def row_texts(self) -> tuple[str, ...]:
        """返回最近一次渲染结果中的全部行文本，包含分组标题行。"""
        return self._row_texts

    def group_titles(self) -> tuple[str, ...]:
        """返回最近一次渲染结果中的分组标题行文本。"""
        return self._group_titles

    def instance_cells(self) -> tuple[tuple[str, ...], ...]:
        """返回最近一次渲染结果中的实例行各列取值，顺序与列表一致。"""
        return self._instance_rows

    def cache_age(self) -> float:
        """返回缓存自上次读取以来的秒数。未曾读取时为无穷大。"""
        if not self._loaded_at:
            return float("inf")
        return time.monotonic() - self._loaded_at

    def refresh_instances(self, *, force: bool = False) -> None:
        """读取实例清单与节点快照。

        :param force: 为 ``True`` 时忽略缓存，否则在缓存有效期内仅重绘。
        """
        self.reset_pending()
        if not force and self._snapshot.instances and self.cache_age() < self.cache_ttl:
            self._render_all()
            self._set_status(
                i18n.t(
                    "cli.tui.adapters.status_cached",
                    age=f"{self.cache_age():.1f}",
                    count=len(self._snapshot.instances),
                )
            )
            return
        self._set_status(i18n.t("cli.tui.adapters.status_loading"))
        self.run_worker(self._load(), group="adapters-load", exclusive=True)

    async def _load(self) -> bool:
        try:
            snapshot = await asyncio.to_thread(self.source.list_instances)
        except AdapterSourceError as error:
            self._snapshot = AdapterSnapshot()
            self._peers = PeerSnapshot()
            self._loaded_at = time.monotonic()
            self.last_error = str(error)
            self._render_all()
            self._set_status(i18n.t("cli.tui.adapters.status_load_failed", error=error))
            return False
        except Exception as error:  # noqa: BLE001 - 数据源异常不应中断界面。
            self._snapshot = AdapterSnapshot()
            self._peers = PeerSnapshot()
            self._loaded_at = time.monotonic()
            self.last_error = f"{type(error).__name__}: {error}"
            self._render_all()
            self._set_status(i18n.t("cli.tui.adapters.status_load_failed", error=self.last_error))
            return False
        self._peers = await self._load_peers()
        self._snapshot = await self._with_available(snapshot)
        self._loaded_at = time.monotonic()
        self.last_error = ""
        self.last_result = i18n.t("cli.tui.adapters.status_loaded", count=len(snapshot.instances))
        self._render_all()
        self._set_status(self.last_result)
        return True

    async def _with_available(self, snapshot: AdapterSnapshot) -> AdapterSnapshot:
        # 可安装清单读取失败时，仍保留实例配置与启用状态。
        self._available_error = ""
        try:
            records = await asyncio.to_thread(self.source.list_available)
        except AdapterSourceError as error:
            self._available_error = i18n.t("cli.tui.adapters.available_failed", error=error)
            return snapshot
        except Exception as error:  # noqa: BLE001 - 数据源异常不应中断界面。
            self._available_error = i18n.t(
                "cli.tui.adapters.available_failed", error=f"{type(error).__name__}: {error}"
            )
            return snapshot
        return snapshot.with_available(records)

    async def _load_peers(self) -> PeerSnapshot:
        try:
            return await asyncio.to_thread(self.source.peer_status)
        except Exception as error:  # noqa: BLE001 - 连接状态读取失败不应中断页面。
            return PeerSnapshot(available=False, note=f"{type(error).__name__}: {error}")

    def invalidate_cache(self) -> None:
        """清除缓存有效期，使下一次请求重新读取数据。"""
        self._loaded_at = 0.0
        self._snapshot = AdapterSnapshot()

    def _listed_groups(self) -> tuple[tuple[str, tuple[AdapterRecord, ...]], ...]:
        listed = tuple(record for record in self._snapshot.instances if record.listed)
        return replace(self._snapshot, instances=listed).grouped()

    def _records_in_row_order(self) -> tuple[AdapterRecord, ...]:
        return tuple(record for _, group in self._listed_groups() for record in group)

    def _render_all(self) -> None:
        list_view = self.query_one("#adapter-list", compat.ListView)
        inner_width = self._list_inner_width(list_view)
        self._layout = self._build_layout(inner_width)
        self._header_text = self._header_row(self._layout)
        self.query_one("#columns", compat.Static).update(compat.plain_text(self._header_text))
        lines: list[str] = []
        kinds: list[str] = []
        cells: list[tuple[str, ...]] = []
        titles: list[str] = []
        for platform, group in self._listed_groups():
            title = self._group_row(platform, group, inner_width)
            lines.append(title)
            kinds.append("header")
            titles.append(title)
            for record in group:
                row_cells = self._record_cells(record)
                lines.append(self._compose_row(row_cells, self._layout))
                kinds.append("instance")
                cells.append(row_cells)
        self._row_texts = tuple(lines)
        self._row_kinds = tuple(kinds)
        self._instance_rows = tuple(cells)
        self._group_titles = tuple(titles)
        items = [
            compat.ListItem(
                compat.Static(line, markup=False),
                disabled=kind == "header",
                classes="group-header" if kind == "header" else "",
            )
            for line, kind in zip(lines, kinds)
        ]
        list_view.run_worker(self._rebuild_rows(items, self._index_for_key()), group="rebuild-rows", exclusive=True)
        self._sync_summary()
        self._sync_detail()
        self._sync_actions()

    async def _rebuild_rows(self, items: Sequence[compat.ListItem], index: int) -> None:
        # 分组标题行包含禁用状态与样式，条目必须自行创建。clear() 移除为异步操作，等待完成后再恢复高亮。
        if not compat.mounted(self):
            return
        list_view = self.query_one("#adapter-list", compat.ListView)
        await list_view.clear()
        await list_view.extend(items)
        compat.highlight_row(list_view, index)

    def _list_inner_width(self, list_view: compat.ListView) -> int:
        try:
            outer = compat.widget_cells(list_view)[0]
        except Exception:  # noqa: BLE001 - 未挂载时按保守宽度排版。
            return 76
        return max(outer - 4, 8)

    def _build_layout(self, inner_width: int) -> ColumnLayout:
        records = self._records_in_row_order()
        titles = _column_titles()
        id_width = min(
            max(compat.column_width(record.display_id for record in records), compat.display_width(titles[0]), 6),
            ID_MAX_WIDTH,
        )
        client_width = min(
            max(compat.column_width(record.client_name or "-" for record in records), 8), CLIENT_MAX_WIDTH
        )
        enable_width = _enable_column_width()
        status_width = _status_column_width()
        fixed = ROW_INDENT + id_width + client_width + enable_width + status_width + COLUMN_GAP * 3
        remaining = inner_width - fixed - COLUMN_GAP * 2
        if remaining < 0:
            budget = max(inner_width - ROW_INDENT - enable_width - status_width - COLUMN_GAP * 3, 8)
            id_width = max(budget // 2, 4)
            client_width = max(budget - id_width, 4)
            remaining = 0
        listen_need = min(
            max(compat.column_width(record.listen_text for record in records) + 1, MIN_FLEX_COLUMN_WIDTH),
            LISTEN_MAX_WIDTH,
        )
        if remaining >= MIN_FLEX_COLUMN_WIDTH * 2 + COLUMN_GAP:
            listen_width = min(listen_need, remaining - COLUMN_GAP - MIN_FLEX_COLUMN_WIDTH)
            error_width = remaining - COLUMN_GAP - listen_width
        elif remaining >= MIN_FLEX_COLUMN_WIDTH:
            listen_width, error_width = remaining, 0
        else:
            listen_width, error_width = 0, 0
        return ColumnLayout(
            id_width=id_width,
            client_width=client_width,
            enable_width=enable_width,
            status_width=status_width,
            listen_width=listen_width,
            error_width=error_width,
        )

    def _header_row(self, layout: ColumnLayout) -> str:
        return self._compose_row(_column_titles(), layout)

    def _record_cells(self, record: AdapterRecord) -> tuple[str, ...]:
        status = self._peers.status_for(record.client_name)
        error = record.issue_text
        if error == EMPTY_CELL and status.error:
            error = status.error
        return (
            record.display_id,
            record.client_name or EMPTY_CELL,
            record.enable_label,
            status.label,
            record.listen_text,
            error,
        )

    def _compose_row(self, cells: Sequence[str], layout: ColumnLayout) -> str:
        parts = [compat.fit_cells(value, width) for value, width in zip(cells, layout.widths()) if width > 0]
        return (" " * ROW_INDENT + (" " * COLUMN_GAP).join(parts)).rstrip()

    def _group_row(self, platform: str, group: Sequence[AdapterRecord], inner_width: int) -> str:
        suffix = group_display(group, self._snapshot.registry_available)
        return compat.truncate_cells(
            i18n.t("cli.tui.adapters.group_row", platform=platform, suffix=suffix), inner_width
        )

    def _index_for_key(self) -> int:
        records = self._records_in_row_order()
        target = self._selected_key
        if target is not None:
            for position, record in enumerate(records):
                if record.key != target:
                    continue
                seen = 0
                for index, kind in enumerate(self._row_kinds):
                    if kind != "instance":
                        continue
                    if seen == position:
                        return index
                    seen += 1
        return next((index for index, kind in enumerate(self._row_kinds) if kind == "instance"), 0)

    def _sync_summary(self) -> None:
        snapshot = self._snapshot
        # 可安装平台记录未对应已配置实例，统计实例总数时跳过。
        instances = tuple(record for record in snapshot.instances if not record.installable)
        enabled = sum(1 for record in instances if record.enabled)
        parts = [
            i18n.t(
                "cli.tui.adapters.summary_root",
                root=snapshot.instance_root or i18n.t("cli.tui.common.unknown"),
            ),
            i18n.t(
                "cli.tui.adapters.summary_counts",
                total=len(instances),
                enabled=enabled,
                platforms=len({record.platform for record in instances}),
            ),
        ]
        if not snapshot.registry_available:
            parts.append(
                i18n.t(
                    "cli.tui.adapters.summary_registry_unavailable",
                    note=snapshot.registry_note or i18n.t("cli.tui.adapters.reason_unknown"),
                )
            )
        elif snapshot.registry_note:
            parts.append(snapshot.registry_note)
        if snapshot.legacy_layout:
            parts.append(i18n.t("cli.tui.adapters.summary_legacy_layout"))
        if any(record.installed and record.client_name_inferred for record in snapshot.instances):
            parts.append(i18n.t("cli.tui.adapters.summary_inferred_client_name"))
        if self._peers.available:
            parts.append(i18n.t("cli.tui.adapters.peer_count", count=len(self._peers.statuses)))
        else:
            parts.append(
                i18n.t(
                    "cli.tui.adapters.peer_status_unknown",
                    note=self._peers.note or i18n.t("cli.tui.adapters.peer_unavailable"),
                )
            )

            parts.append(i18n.t("cli.tui.adapters.peer_status_unknown_hint"))
        installable = sum(1 for record in snapshot.instances if record.installable)
        if installable:
            parts.append(i18n.t("cli.tui.adapters.summary_installable", count=installable))
        if self._available_error:
            parts.append(self._available_error)
        for error in snapshot.errors:
            parts.append(error)
        text = i18n.t("cli.tui.common.error_separator").join(parts)
        self._summary_rendered = text
        self.query_one("#summary", compat.Static).update(compat.plain_text(self._fit_page_width(text)))

    def _fit_page_width(self, text: str) -> str:
        try:
            width = compat.widget_cells(self)[0] - 2
        except Exception:  # noqa: BLE001 - 未挂载时按保守宽度排版。
            width = 78
        return compat.truncate_cells(text, max(width, 8))

    def _sync_detail(self) -> None:
        record = self.selected_record
        if record is None:
            text = (
                i18n.t("cli.tui.adapters.detail_hint")
                if self._records_in_row_order()
                else i18n.t("cli.tui.adapters.detail_empty")
            )
            self._detail_rendered = text
            self.query_one("#detail", compat.Static).update(compat.plain_text(text))
            return
        self._selected_key = record.key
        if record.installable:
            parts = [i18n.t("cli.tui.adapters.detail_not_installed", platform=record.platform)]
            if record.developers:
                parts.append(
                    i18n.t(
                        "cli.tui.adapters.detail_developers",
                        names=i18n.t("cli.tui.common.list_separator").join(record.developers),
                    )
                )
            parts.append(i18n.t("cli.tui.adapters.detail_install_hint"))
            text = i18n.t("cli.tui.common.error_separator").join(parts)
            self._detail_rendered = text
            self.query_one("#detail", compat.Static).update(compat.plain_text(self._fit_page_width(text)))
            return
        status = self._peers.status_for(record.client_name)
        notes = [item for item in (status.detail, status.error) if item]
        if record.enable is None:
            notes.append(i18n.t("cli.tui.adapters.note_enable_missing"))
        first = i18n.t(
            "cli.tui.adapters.detail_config",
            table=record.table or i18n.t("cli.tui.common.unknown"),
            file=record.config_file or i18n.t("cli.tui.adapters.path_unknown"),
        )
        parts = [
            i18n.t(
                "cli.tui.adapters.detail_status",
                label=status.label,
                state=status.state or i18n.t("cli.tui.adapters.peer_no_record"),
            ),
            *notes,
        ]
        if record.legacy_layout:
            parts.append(i18n.t("cli.tui.adapters.detail_legacy_layout"))
        if record.client_name_inferred:
            parts.append(i18n.t("cli.tui.adapters.detail_client_name_inferred"))
        second = i18n.t("cli.tui.common.error_separator").join(parts)
        self._detail_rendered = f"{first}\n{second}"
        fitted = f"{self._fit_page_width(first)}\n{self._fit_page_width(second)}"
        self.query_one("#detail", compat.Static).update(compat.plain_text(fitted))

    def _sync_actions(self) -> None:
        toggle = self.query_one("#toggle", compat.Button)
        toggle.disabled = self._busy or self.selected_record is None
        record = self.selected_record
        self.query_one("#add-instance", compat.Button).disabled = self._busy or not self._installed_platforms()
        self.query_one("#install", compat.Button).disabled = self._busy or not self._installable_records()
        self.query_one("#remove-instance", compat.Button).disabled = (
            self._busy or record is None or not record.configured
        )
        if record is None:
            label = i18n.t("cli.tui.adapters.action_toggle")
        elif record.installable:
            label = i18n.t("cli.tui.adapters.action_install")
        else:
            label = i18n.t("cli.tui.adapters.action_disable" if record.enabled else "cli.tui.adapters.action_enable")
        toggle.label = compat.key_hint(label, "e")
        self.query_one("#actions", compat.ButtonFlow).relayout()

    def _set_status(self, text: str) -> None:
        self.last_result = text
        self._status_rendered = text
        self.query_one("#status", compat.Static).update(compat.plain_text(text))
        self._append_log_line(text, dedupe_last=True)

    def on_resize(self, event: compat.events.Resize) -> None:
        if self._snapshot.instances:
            self._render_all()

    @compat.on(compat.ListView.Highlighted)
    def _on_highlighted(self, event: compat.ListView.Highlighted) -> None:
        self.reset_pending()
        self._sync_detail()
        self._sync_actions()

    @compat.on(compat.ListView.Selected)
    def _on_selected(self, event: compat.ListView.Selected) -> None:
        self.reset_pending()
        self._sync_detail()
        self._sync_actions()

    @compat.on(compat.Button.Pressed)
    def _on_button_pressed(self, event: compat.Button.Pressed) -> None:
        if event.button.id == "toggle":
            self.request_toggle()
        elif event.button.id == "add-instance":
            self.request_add_instance()
        elif event.button.id == "remove-instance":
            self.request_remove_instance()
        elif event.button.id == "install":
            self.request_install()
        elif event.button.id == "refresh":
            self.refresh_instances(force=True)

    def request_add_instance(self) -> None:
        """弹出新增实例对话框，用于选择已安装的平台并填写实例 ID。"""
        platforms = self._installed_platforms()
        if not platforms:
            compat.notify(
                self.app,
                i18n.t("cli.tui.adapters.add_no_installed"),
                severity="warning",
                title=i18n.t("cli.tui.adapters.action_add_instance"),
            )
            return
        if not self._gate.accept("add"):
            return
        record = self.selected_record
        compat.ask_pick_text(
            self.app,
            title=i18n.t("cli.tui.adapters.add_title"),
            hint=i18n.t("cli.tui.adapters.add_hint"),
            options=[(platform, self._platform_option(platform)) for platform in platforms],
            selected=record.platform if record is not None else "",
            placeholder=i18n.t("cli.tui.adapters.instance_placeholder"),
            confirm_label=i18n.t("cli.tui.adapters.add_confirm"),
            cancel_label=i18n.t("cli.tui.adapters.cancel"),
            validate=self._validate_new_instance,
            callback=self.on_add_chosen,
        )

    def on_add_chosen(self, choice: tuple[str, str] | None) -> None:
        self.reset_pending()
        if choice is None:
            self._set_status(i18n.t("cli.tui.adapters.add_cancelled"))
            return
        platform, instance_id = choice
        self._start_instance_op(
            i18n.t("cli.tui.adapters.label_instance_add", name=f"{platform}/{instance_id}"),
            lambda: self.source.add_instance(platform, instance_id),
            after=lambda: self._open_config_form(platform, instance_id),
        )

    def _instance_table(self, platform: str, instance_id: str) -> str:
        for record in self._snapshot.instances:
            if record.platform == platform and record.instance_id == instance_id and record.table:
                return record.table
        return f"bot_{platform}-{instance_id}"

    async def _open_config_form(self, platform: str, instance_id: str) -> None:
        # 实例此时已创建，无法读取配置项时仅影响填写入口，仍按新增成功处理。
        name = f"{platform}/{instance_id}"
        table = self._instance_table(platform, instance_id)
        self._set_status(i18n.t("cli.tui.adapters.config_form_loading", name=name))
        try:
            fields = tuple(await asyncio.to_thread(self.source.config_fields, table))
        except Exception as error:  # noqa: BLE001 - 数据源异常仅影响表单，转换为状态说明。
            self.last_error = str(error)
            self._set_status(i18n.t("cli.tui.adapters.config_form_unavailable", name=name, error=error))
            return
        if not compat.mounted(self):
            return
        if not fields:
            self._set_status(i18n.t("cli.tui.adapters.config_form_empty", name=name))
            return
        compat.push_screen(
            self.app,
            ConfigFormScreen(
                title=i18n.t("cli.tui.adapters.config_form_title", name=name),
                hint=i18n.t("cli.tui.adapters.config_form_hint"),
                fields=fields,
                apply=self.source.set_config,
            ),
            lambda count: self.on_config_form_closed(name, table, count),
        )

    def on_config_form_closed(self, name: str, table: str, count: int) -> None:
        # 表单打开前的重绘会使用旧高亮覆盖选中键，必须在关闭时再指向新实例。
        self._selected_key = table
        if count:
            message = i18n.t("cli.tui.adapters.config_form_saved", name=name, count=count)
            self.run_worker(self._reload_with_status(message), group="adapters-load", exclusive=True)
            return
        self._render_all()
        self._set_status(i18n.t("cli.tui.adapters.config_form_skipped", name=name))

    async def _reload_with_status(self, message: str) -> None:
        # 表单可能已修改 enable 配置项，列表必须重新读取。
        self.invalidate_cache()
        await self._load()
        self.last_result = message
        self._set_status(message)

    def _installed_platforms(self) -> tuple[str, ...]:
        # 可安装清单依赖软件源，读取失败时仍按 core 清单列出已安装平台。
        installed = {record.platform for record in self._snapshot.instances if record.installed}
        return tuple(sorted(installed | set(self._snapshot.installed_platforms)))

    def _existing_ids(self, platform: str) -> tuple[str, ...]:
        return tuple(
            record.instance_id
            for record in self._snapshot.instances
            if record.platform == platform and record.configured
        )

    def _platform_option(self, platform: str) -> str:
        names = [instance_id or i18n.t("cli.tui.adapters.default_id") for instance_id in self._existing_ids(platform)]
        if not names:
            return i18n.t("cli.tui.adapters.add_option_empty", platform=platform)
        return i18n.t(
            "cli.tui.adapters.add_option",
            platform=platform,
            instances=i18n.t("cli.tui.common.list_separator").join(names),
        )

    def _validate_new_instance(self, platform: str, instance_id: str) -> str:
        # 实例 ID 参与构成 target_id 前缀，必须在创建时明确指定，创建后不可修改。
        if not instance_id:
            return i18n.t("cli.tui.adapters.instance_id_required")
        if not INSTANCE_ID_PATTERN.fullmatch(instance_id):
            return i18n.t("cli.tui.adapters.instance_id_invalid", instance_id=instance_id)
        if instance_id in self._existing_ids(platform):
            return i18n.t("cli.tui.adapters.instance_id_exists", platform=platform, instance_id=instance_id)
        return ""

    def request_remove_instance(self) -> None:
        """请求确认移除实例配置，忽略防抖间隔内的重复请求。"""
        record = self._removal_target()
        if record is None:
            return
        if not self._gate.accept(f"remove:{record.key}"):
            return
        name = self._instance_display(record)
        compat.ask_choice(
            self.app,
            title=i18n.t("cli.tui.adapters.remove_choice_title", name=name),
            hint=i18n.t("cli.tui.adapters.remove_only_hint", name=name),
            options=(("remove", i18n.t("cli.tui.adapters.remove_choice_plain")),),
            cancel_label=i18n.t("cli.tui.adapters.cancel"),
            callback=lambda choice: self.on_remove_chosen(record, choice),
        )

    def on_remove_chosen(self, record: AdapterRecord, choice: str | None) -> None:
        self.reset_pending()
        if choice != "remove":
            self._set_status(i18n.t("cli.tui.adapters.remove_cancelled"))
            return
        self._start_remove(record)

    def reset_pending(self) -> None:
        """重置该页面的待确认状态。切换页面、刷新或更换选中项时调用。"""
        self._gate.reset()

    def _removal_target(self) -> AdapterRecord | None:
        record = self.selected_record
        if record is not None and record.configured:
            return record
        compat.notify(
            self.app,
            i18n.t("cli.tui.adapters.pick_instance"),
            severity="warning",
            title=i18n.t("cli.tui.adapters.action_remove_instance"),
        )
        return None

    def _start_remove(self, record: AdapterRecord) -> None:
        name = self._instance_display(record)
        label = i18n.t("cli.tui.adapters.label_instance_remove", name=name)
        kept = i18n.t("cli.tui.adapters.remove_kept", name=name)

        def remove() -> OperationResult:
            result = self.source.remove_instance(record)
            return replace(result, message=kept) if result.ok else result

        self._start_instance_op(label, remove)

    def _instance_display(self, record: AdapterRecord) -> str:
        return (
            f"{record.platform}/{record.instance_id}" if record.instance_id else i18n.t("cli.tui.adapters.default_id")
        )

    def _start_instance_op(
        self,
        label: str,
        func: Callable[[], OperationResult],
        *,
        after: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        if self._busy:
            compat.notify(
                self.app,
                i18n.t("cli.tui.adapters.busy"),
                severity="warning",
                title=i18n.t("cli.tui.common.busy_title"),
            )
            return
        self._busy = True
        self._sync_actions()
        self._set_status(i18n.t("cli.tui.adapters.calling", label=label))
        self.run_worker(self._instance_op(label, func, after), group="adapters-instance", exclusive=True)

    async def _instance_op(
        self,
        label: str,
        func: Callable[[], OperationResult],
        after: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        try:
            result = await asyncio.to_thread(func)
        except Exception as error:  # noqa: BLE001 - 数据源异常转换为操作结果。
            result = OperationResult(
                False,
                i18n.t("cli.tui.common.failed_label", label=label),
                f"{type(error).__name__}: {error}",
            )
        if result.detail:
            self._append_log_block(result.detail, dedupe_last=True)
        if result.ok:
            self._set_status(i18n.t("cli.tui.adapters.refreshing", message=result.message))
            self.invalidate_cache()
            await self._load()
            self.last_result = result.message
            self._set_status(self.last_result)
            compat.notify(self.app, result.message, severity="information", title=label)
            if after is not None:
                await after()
        else:
            self.last_error = result.detail or result.message
            tail = result.detail.splitlines()[-1] if result.detail else i18n.t("cli.tui.common.no_output")
            self._set_status(i18n.t("cli.tui.adapters.failed_detail", message=result.message, detail=tail))
            compat.notify(self.app, result.message, severity="error", title=label)
        self._busy = False
        self._sync_actions()

    def request_toggle(self) -> None:
        """切换所选实例的启用状态。无选中项时展示提示信息。"""
        record = self.selected_record
        if record is None:
            compat.notify(
                self.app,
                i18n.t("cli.tui.adapters.pick_toggle"),
                severity="warning",
                title=i18n.t("cli.tui.adapters.action_toggle"),
            )
            return
        if record.installable:
            # 未安装的适配器必须先安装，才能设置启用状态。
            self.request_install()
            return
        self._start_toggle(record, not record.enabled)

    def request_install(self) -> None:
        """弹出安装对话框，列出尚未安装的适配器。当前行未安装时预先选中对应平台。"""
        candidates = self._installable_records()
        if not candidates:
            compat.notify(
                self.app,
                self._available_error or i18n.t("cli.tui.adapters.install_none"),
                severity="warning",
                title=i18n.t("cli.tui.adapters.action_install"),
            )
            return
        if not self._gate.accept("install"):
            return
        record = self.selected_record
        compat.ask_pick(
            self.app,
            title=i18n.t("cli.tui.adapters.install_title"),
            hint=i18n.t("cli.tui.adapters.install_hint"),
            options=[(item.platform, self._install_option(item)) for item in candidates],
            selected=record.platform if record is not None else "",
            confirm_label=i18n.t("cli.tui.adapters.action_install"),
            cancel_label=i18n.t("cli.tui.adapters.cancel"),
            callback=self.on_install_chosen,
        )

    def on_install_chosen(self, platform: str | None) -> None:
        self.reset_pending()
        record = next((item for item in self._installable_records() if item.platform == platform), None)
        if record is None:
            self._set_status(i18n.t("cli.tui.adapters.install_cancelled"))
            return
        self._start_install(record)

    def _installable_records(self) -> tuple[AdapterRecord, ...]:
        # 每个平台保留 1 条记录，优先采用包含作者信息的可安装清单记录。
        picked: dict[str, AdapterRecord] = {}
        for record in self._snapshot.instances:
            if record.installable and (record.platform not in picked or record.developers):
                picked[record.platform] = record
        return tuple(picked[platform] for platform in sorted(picked))

    @staticmethod
    def _install_option(record: AdapterRecord) -> str:
        if not record.developers:
            return record.platform
        return i18n.t(
            "cli.tui.adapters.install_option",
            platform=record.platform,
            names=i18n.t("cli.tui.common.list_separator").join(record.developers),
        )

    def _start_install(self, record: AdapterRecord) -> None:
        if self._busy:
            compat.notify(
                self.app,
                i18n.t("cli.tui.adapters.busy"),
                severity="warning",
                title=i18n.t("cli.tui.common.busy_title"),
            )
            return
        self._busy = True
        self._selected_key = record.key
        self._stream_lines = []
        self._sync_actions()
        label = i18n.t("cli.tui.adapters.label_install", name=record.platform)
        self._set_status(i18n.t("cli.tui.adapters.calling", label=label))
        self.run_worker(self._install(record, label), group="adapters-install", exclusive=True)

    async def _install(self, record: AdapterRecord, label: str) -> None:
        try:
            result = await self.source.stream_install(record, self._on_install_line)
        except Exception as error:  # noqa: BLE001 - 数据源异常转换为操作结果。
            result = OperationResult(
                False,
                i18n.t("cli.tui.common.failed_label", label=label),
                f"{type(error).__name__}: {error}",
            )
        if not self._stream_lines and result.detail:
            self._append_log_block(result.detail, dedupe_last=True)
        if result.ok:
            self._set_status(i18n.t("cli.tui.adapters.refreshing", message=result.message))
            self.invalidate_cache()
            await self._load()
            self.last_result = result.message
            self._set_status(self.last_result)
            compat.notify(self.app, result.message, severity="information", title=label)
        else:
            self.last_error = result.detail or result.message
            tail = result.detail.splitlines()[-1] if result.detail else i18n.t("cli.tui.common.no_output")
            self._set_status(i18n.t("cli.tui.adapters.failed_detail", message=result.message, detail=tail))
            compat.notify(self.app, result.message, severity="error", title=label)
        self._busy = False
        self._sync_actions()

    def _on_install_line(self, line: str) -> None:
        # 适配器安装耗时较长，通过实时输出提供进度反馈。
        self._stream_lines.append(line)
        self._set_status(line)

    def _start_toggle(self, record: AdapterRecord, enabled: bool) -> None:
        if self._busy:
            compat.notify(
                self.app,
                i18n.t("cli.tui.adapters.busy"),
                severity="warning",
                title=i18n.t("cli.tui.common.busy_title"),
            )
            return
        self._busy = True
        self._selected_key = record.key
        self._sync_actions()
        label = i18n.t(
            "cli.tui.adapters.label_enable" if enabled else "cli.tui.adapters.label_disable",
            name=record.client_name or record.table,
        )
        self._set_status(i18n.t("cli.tui.adapters.calling", label=label))
        self.run_worker(self._toggle(record, enabled, label), group="adapters-toggle", exclusive=True)

    async def _toggle(self, record: AdapterRecord, enabled: bool, label: str) -> None:
        try:
            result = await asyncio.to_thread(self.source.set_enable, record, enabled)
        except Exception as error:  # noqa: BLE001 - 数据源异常转换为操作结果。
            result = OperationResult(
                False,
                i18n.t("cli.tui.common.failed_label", label=label),
                f"{type(error).__name__}: {error}",
            )
        if result.detail:
            self._append_log_block(result.detail, dedupe_last=True)
        if result.ok:
            self._set_status(i18n.t("cli.tui.adapters.refreshing", message=result.message))
            self.invalidate_cache()
            await self._load()
            detail = (
                i18n.t("cli.tui.adapters.detail_wrap", detail=result.detail.splitlines()[-1]) if result.detail else ""
            )
            self.last_result = f"{result.message}{detail}"
            self._set_status(self.last_result)
            compat.notify(self.app, result.message, severity="information", title=label)
        else:
            self.last_error = result.detail or result.message
            tail = result.detail.splitlines()[-1] if result.detail else i18n.t("cli.tui.common.no_output")
            self._set_status(i18n.t("cli.tui.adapters.failed_detail", message=result.message, detail=tail))
            compat.notify(self.app, result.message, severity="error", title=label)
        self._busy = False
        self._sync_actions()

    def focus_primary(self) -> None:
        """聚焦适配器列表。列表为空时聚焦页面容器。"""
        compat.focus_first(self, "#adapter-list")

    def action_refresh(self) -> None:
        invalidate_registry_cache()
        self.refresh_instances(force=True)

    def action_install(self) -> None:
        self.request_install()

    def action_add_instance(self) -> None:
        self.request_add_instance()

    def action_remove_instance(self) -> None:
        self.request_remove_instance()

    def action_toggle_enable(self) -> None:
        self.request_toggle()

    async def wait_for_idle(self) -> None:
        """等待该页发起的后台任务结束，供自动化检查与脚本使用。"""
        await self.app.workers.wait_for_complete()
