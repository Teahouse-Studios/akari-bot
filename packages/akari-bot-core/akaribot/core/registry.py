"""模块与适配器的统一发现层。

系统内模块与适配器清单的唯一来源，按下列顺序构建：

1. 存在 ``akaribot/core/_frozen_registry.py`` 时直接采用（二进制构建产物，由发布流程生成）。
2. 枚举已安装包的 entry point。
3. 回退扫描命名空间包 ``akaribot.modules`` 与 ``akaribot.adapters``，合成 ``dist_name`` 为空的条目。
4. 按条目名称去重，优先保留 entry point 条目，冲突时记录警告。
"""

from __future__ import annotations

import heapq
import importlib
import importlib.metadata
import importlib.resources
import importlib.util
import sys
import tomllib
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, fields as dataclass_fields
from pathlib import Path
from typing import Any, Literal

ENTRY_POINT_GROUPS: dict[str, str] = {"module": "akaribot.modules", "adapter": "akaribot.adapters"}

# 二进制构建产物。存在时 `discover()` 直接采用其中记录的清单，跳过 entry point 与目录扫描。
FROZEN_REGISTRY_MODULE = "akaribot.core._frozen_registry"

# 包内 manifest 的文件名与版本。
MANIFEST_FILENAME = "manifest.toml"
MANIFEST_SCHEMA = 1

# core 公开 API 版本号，由 `akaribot.core.api` 直接读取作为唯一来源。
# 模块与适配器通过 manifest 的 `requires_core_api` 声明版本区间，不兼容时由 `reject_incompatible()` 拒绝注册。
CORE_API_VERSION = 1

# 参与运行时依赖图的包名前缀。其余 `Requires-Dist` 是常规 PyPI 依赖，由安装器负责解析。
DEPENDENCY_PREFIXES = ("akari-bot-module-", "akari-bot-adapter-")

PackageKind = Literal["module", "adapter"]


class RegistryError(RuntimeError):
    """发现层无法生成可用清单时抛出。"""


class CircularDependencyError(RegistryError):
    """包声明依赖成环时抛出。

    :param cycles: 每个环的完整路径，首尾为同一个包。
    """

    def __init__(self, cycles: tuple[tuple[str, ...], ...]):
        self.cycles = cycles
        detail = "; ".join(" -> ".join(cycle) for cycle in cycles)
        super().__init__(f"Circular dependency detected: {detail}")


def _logger():
    # `akaribot.core.logger` 会引入整个配置系统并在导入阶段检查配置与执行版本迁移。
    # 发现层必须在配置就绪前可用（例如收集 locale 目录），因此推迟至记录日志时再导入。
    from akaribot.core.logger import Logger

    return Logger


def _canonicalize(name: str) -> str:
    # 依赖声明的写法允许大小写与下划线差异，比较前规范化为统一形式，等价名称才能匹配至同一个包。
    from packaging.utils import canonicalize_name

    return canonicalize_name(name)


def _packaging_version():
    from packaging.version import InvalidVersion, Version

    return Version, InvalidVersion


PYPROJECT_FILENAME = "pyproject.toml"
# 从包目录向上查找 `pyproject.toml` 的层数上限。wheel 安装下不存在该文件，以此上限尽早结束查找。
AUTHOR_SEARCH_DEPTH = 6
DOCS_DIRNAME = "docs"
DOCS_INDEX_FILENAME = "index.md"


def has_package_docs(root: Path | None) -> bool:
    """判断包根目录下是否存在文档首页。

    :param root: 包根目录。``None`` 时返回 ``False``。
    :return: 包根目录下的 ``docs/index.md`` 是否存在且为文件。
    """
    if root is None:
        return False
    try:
        return (root / DOCS_DIRNAME / DOCS_INDEX_FILENAME).is_file()
    except OSError:
        return False


def declared_authors(root: Path | None, dist_name: str = "") -> list[str]:
    """读取包声明的作者列表。

    作者声明在包的 ``pyproject.toml`` 的 ``[project] authors`` 中。wheel 不包含该文件，此时回退至分发元数据的 ``Author`` 字段。

    该字段在构建阶段由同一来源生成，构建后端仅保留第一位作者的名称（多作者列表会合并为 ``Author: <首位>``）。源码工作区可读取完整列表，wheel 安装仅读取首位。

    :param root: 包根目录。``None`` 时仅读取元数据。
    :param dist_name: 分发名，用于确认找到的 ``pyproject.toml`` 属于该包。
    :return: 作者名称列表。无法获取时为空列表。
    """
    target = _canonicalize(dist_name) if dist_name else ""
    for directory in _author_search_roots(root):
        project = _project_table(directory / PYPROJECT_FILENAME)
        if project is None:
            continue
        if target and _canonicalize(str(project.get("name") or "")) != target:
            # 向上查找可能遇到无关的 `pyproject.toml`，名称不匹配时跳过并继续查找，避免误用其作者信息。
            continue
        names = _author_names(project)
        if names:
            return names
        if target:
            return []
    if not target:
        return []
    try:
        raw = importlib.metadata.metadata(dist_name).get("Author", "") or ""
    except Exception:  # noqa: BLE001 - 元数据缺失不应导致作者查询失败。
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _author_search_roots(root: Path | None) -> list[Path]:
    if root is None:
        return []
    started = root.resolve()
    roots: list[Path] = []
    for depth, directory in enumerate((started, *started.parents)):
        if depth > AUTHOR_SEARCH_DEPTH:
            break
        roots.append(directory)
    return roots


def _project_table(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    project = data.get("project")
    return project if isinstance(project, dict) else None


def _author_names(project: dict[str, Any]) -> list[str]:
    entries = project.get("authors")
    if not isinstance(entries, list):
        return []
    names: list[str] = []
    for entry in entries:
        if isinstance(entry, dict):
            name = str(entry.get("name") or "").strip()
            if name:
                names.append(name)
    return names


@dataclass(frozen=True, slots=True)
class PackageManifest:
    """包的元数据声明。

    全部字段均提供默认值，未提供 manifest 时等价于默认配置。

    :param schema: manifest 自身的结构版本。
    :param requires_core_api: 所需的 core 公开 API 区间，PEP 440 描述符。
    :param locales: 包内 locale 目录的相对路径。``None`` 表示该包不提供文案。
    :param assets: 包内只读静态资源的相对路径。``None`` 表示不提供。
    :param migrations: 数据库迁移目录的相对路径。``None`` 表示无迁移。
    :param config_migrations: 配置迁移目录的相对路径。``None`` 表示无配置迁移。
    :param config_table: 配置文件中的配置表名，例如 ``module_wiki``。``None`` 表示无配置。
    :param config_schema_version: 该包配置的表结构版本。核心配置的版本单独记录在 ``config.toml`` 中。
    :param provides_modules: 该包注册的模块名称。空元组表示仅在运行时才能确定。
    :param owned_tables: 该包拥有的数据表，供数据清理使用。
    :param credential_fields: 该包配置中属于登录信息的字段名称，供重复登录信息检查使用。
    """

    schema: int = MANIFEST_SCHEMA
    requires_core_api: str = ">=1,<2"
    locales: str | None = "locales"
    assets: str | None = None
    migrations: str | None = None
    config_migrations: str | None = None
    config_table: str | None = None
    config_schema_version: int = 1
    provides_modules: tuple[str, ...] = ()
    owned_tables: tuple[str, ...] = ()
    credential_fields: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, data: dict[str, Any], *, source: str = "") -> "PackageManifest":
        """由 manifest 的内容构造，忽略未声明的键。

        :param data: 解析后的 TOML 内容。
        :param source: 出错时用于定位的来源描述。
        :return: 清单对象。
        """
        known = {field.name for field in dataclass_fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            _logger().warning(f"Manifest {source} has unknown keys: {', '.join(unknown)}")
        payload = {key: value for key, value in data.items() if key in known}
        for key in ("provides_modules", "owned_tables", "credential_fields"):
            if key in payload:
                payload[key] = tuple(payload[key])
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class PackageEntry:
    """一个已发现的模块包或适配器包。

    :param kind: 包的种类。
    :param name: 包名，来自 entry point 名称或目录名，例如 ``wiki`` 或 ``qqbot``。
    :param dist_name: 分发名，例如 ``akari-bot-module-wiki``。目录扫描回退时为空字符串。
    :param version: 已安装包的版本。目录扫描回退时为 ``0+local``。
    :param import_path: 导入路径，例如 ``akaribot.modules.wiki``。
    :param root: 包根目录。
    :param manifest: 包元数据。
    :param editable: 是否为可编辑安装。
    """

    kind: PackageKind
    name: str
    dist_name: str
    version: str
    import_path: str
    root: Path
    manifest: PackageManifest
    editable: bool = False

    @property
    def stem(self) -> str:
        """包名。目录扫描与 entry point 2 条路径下取值一致。"""
        return self.name


@dataclass(frozen=True, slots=True)
class PackageDependency:
    """包在分发元数据中声明的模块包依赖。

    :param dist_name: 依赖的分发名，已规范化为小写连字符形式。
    :param specifier: 版本描述符，例如 ``>=1.0,<2.0``。未限定版本时为空字符串。
    :param satisfied: 已安装版本是否满足描述符。
    :param installed_version: 已安装版本。未安装时为 ``None``。
    """

    dist_name: str
    specifier: str
    satisfied: bool
    installed_version: str | None


_STDLIB_DISTRIBUTION = importlib.metadata.distribution
_STDLIB_VERSION = importlib.metadata.version
_STDLIB_ENTRY_POINTS = importlib.metadata.entry_points


class _DistributionSnapshot:
    def __init__(self, distributions: Iterable[Any]) -> None:
        self._dists: dict[str, Any] = {}
        self._metadata: dict[str, Any] = {}
        self._entry_points: dict[str, list[Any]] = {group: [] for group in ENTRY_POINT_GROUPS.values()}
        groups = frozenset(ENTRY_POINT_GROUPS.values())
        for dist in distributions:
            key = self._key_of(dist)
            if not key or key in self._dists:
                continue
            self._dists[key] = dist
            for entry_point in dist.entry_points:
                if entry_point.group in groups:
                    self._entry_points[entry_point.group].append(entry_point)

    @staticmethod
    def _key_of(dist: Any) -> str:
        normalized = getattr(dist, "_normalized_name", None)
        if isinstance(normalized, str) and normalized:
            return _canonicalize(normalized)
        name = getattr(dist, "name", None)
        if isinstance(name, str) and name:
            return _canonicalize(name)
        raw_name = dist.metadata["Name"]
        return _canonicalize(raw_name) if raw_name else ""

    def entry_points(self, group: str) -> tuple[Any, ...]:
        return tuple(self._entry_points.get(group, ()))

    def distribution(self, dist_name: str) -> Any | None:
        return self._dists.get(_canonicalize(dist_name))

    def has_distribution(self, dist_name: str) -> bool:
        return _canonicalize(dist_name) in self._dists

    def metadata_of(self, dist: Any) -> Any:
        key = self._key_of(dist)
        cached = self._metadata.get(key)
        if cached is not None:
            return cached
        metadata = dist.metadata
        if key:
            self._metadata[key] = metadata
        return metadata

    def version(self, dist_name: str) -> str | None:
        dist = self.distribution(dist_name)
        if dist is None:
            return None
        return self.metadata_of(dist)["Version"]


class PackageRegistry:
    """模块与适配器的发现结果缓存。

    发现结果在进程内缓存一次，``discover(force=True)`` 用于安装或卸载包之后重建。
    """

    _entries: dict[str, PackageEntry] = {}
    _by_import_path: dict[str, PackageEntry] = {}
    _discovered: bool = False
    # 记录 core API 不兼容的包（展示用标签到原因的映射）。
    _incompatible: dict[str, str] = {}
    # 同一批包的规范化包名到原因的映射，供依赖校验将“依赖因 API 校验被拒绝的包”判定为不可用。
    _api_refused: dict[str, str] = {}
    _dependency_rejected: dict[str, str] = {}
    # 仅在单次 `discover()` 期间存活的已安装包元数据快照，避免重复扫描环境。
    _active_snapshot: _DistributionSnapshot | None = None

    @staticmethod
    def _can_use_snapshot() -> bool:
        return (
            importlib.metadata.distribution is _STDLIB_DISTRIBUTION
            and importlib.metadata.version is _STDLIB_VERSION
            and importlib.metadata.entry_points is _STDLIB_ENTRY_POINTS
        )

    @classmethod
    def discover(cls, *, force: bool = False) -> None:
        """建立发现结果。

        先校验 core API 兼容性，再校验声明依赖（涵盖缺失、版本不满足、成环以及依赖已拒绝包的情形），2 项均通过的包才注册。

        必须先执行 API 校验，确保依赖校验能将依赖不兼容包的成员一并剔除，避免其因包已安装而保留至导入阶段才失败。具体原因由 :meth:`incompatible` 与 :meth:`report_lines` 提供。

        :param force: 为 ``True`` 时忽略缓存并重新发现。
        """
        if cls._discovered and not force:
            return

        snapshot = _DistributionSnapshot(importlib.metadata.distributions()) if cls._can_use_snapshot() else None
        cls._active_snapshot = snapshot
        try:
            entries: dict[str, PackageEntry] = {}
            frozen = cls._load_frozen()
            if frozen is not None:
                entries = frozen
            else:
                for kind, group in ENTRY_POINT_GROUPS.items():
                    for entry in cls._from_entry_points(kind, group):
                        cls._insert(entries, entry, source="entry point")
                known = {entry.import_path for entry in entries.values()}
                scanned = cls._from_directory_scan(skip_import_paths=known) if known else cls._from_directory_scan()
                for entry in scanned:
                    # 目录扫描作为备用路径，跳过 entry point 已提供的包。
                    if entry.import_path in known:
                        continue
                    cls._insert(entries, entry, source="directory scan")

            entries, api_rejected, api_refused = cls._reject_core_api_incompatible(entries)
            entries, rejected = cls._reject_unsatisfied_dependencies(entries, refused=api_refused)
            cls._entries = entries
            cls._incompatible = api_rejected
            cls._api_refused = api_refused
            cls._dependency_rejected = rejected
            cls._rebuild_import_index(entries)
            cls._discovered = True
        finally:
            cls._active_snapshot = None

    @staticmethod
    def _is_more_specific(candidate: PackageEntry, current: PackageEntry) -> bool:
        return bool(candidate.dist_name) and not current.dist_name

    @staticmethod
    def _entry_sort_key(entry: PackageEntry) -> tuple[str, str, str]:
        # entry point 的枚举顺序在不同环境中可能不同。
        # 凡是由条目集合推导所得的结果（例如导入路径索引与 locale 搜索路径），均必须先按此键排序。
        return (entry.kind, entry.name, entry.dist_name)

    @classmethod
    def _rebuild_import_index(cls, entries: dict[str, PackageEntry]) -> None:
        # 同名导入路径可能同时来自 entry point 与目录扫描，优先采用携带元数据的条目。
        # 发现阶段与 `reject_incompatible()` 均依赖该索引。
        index: dict[str, PackageEntry] = {}
        for entry in sorted(entries.values(), key=cls._entry_sort_key):
            current = index.get(entry.import_path)
            if current is None or cls._is_more_specific(entry, current):
                index[entry.import_path] = entry
        cls._by_import_path = index

    @classmethod
    def _insert(cls, entries: dict[str, PackageEntry], entry: PackageEntry, *, source: str) -> None:
        key = cls._key(entry)
        existing = entries.get(key)
        if existing is None:
            entries[key] = entry
            return
        if existing.dist_name == entry.dist_name and existing.import_path == entry.import_path:
            return
        _logger().warning(
            f"Duplicate package {key!r} from {source}: keeping {existing.import_path!r}, "
            f"ignoring {entry.import_path!r}."
        )

    @staticmethod
    def _key(entry: PackageEntry) -> str:
        return f"{entry.kind}:{entry.name}"

    @classmethod
    def incompatible(cls) -> dict[str, str]:
        """被拒绝注册的包及其原因。

        收录 core 公开 API 不兼容与声明依赖不满足这 2 类已发现包，供启动提示与 ``~module list`` 展示。

        :return: 包标识到原因的映射。
        """
        cls.discover()
        return {**cls._dependency_rejected, **cls._incompatible}

    @staticmethod
    def _package_label(entry: PackageEntry) -> str:
        return entry.dist_name or entry.name

    @classmethod
    def reject_incompatible(cls) -> dict[str, str]:
        """``requires_core_api`` 与当前 core API 版本不兼容的包及其原因。

        该检查已在 :meth:`discover` 中执行，依赖校验会据此一并剔除依赖这些包的成员。
        该方法保留为公开入口，供测试与工具对直接注入注册表的条目补充校验并返回一致的结果。

        :return: 包标识到原因的映射。
        """
        cls.discover()
        kept, rejected, refused = cls._reject_core_api_incompatible(cls._entries)
        if len(kept) == len(cls._entries):
            # 发现阶段已检查完毕，此时覆盖会丢失已记录的原因（被拒绝的包已不在 `_entries` 中）。
            return dict(cls._incompatible)
        cls._entries = kept
        cls._rebuild_import_index(kept)
        cls._incompatible = rejected
        cls._api_refused = refused
        return dict(rejected)

    @classmethod
    def _reject_core_api_incompatible(
        cls, entries: dict[str, PackageEntry]
    ) -> tuple[dict[str, PackageEntry], dict[str, str], dict[str, str]]:
        # 展示标签映射供 `incompatible()` 与 `report_lines()` 返回。
        # 规范化包名映射供依赖校验将依赖已拒绝包的条目判定为不可用。
        # 该方法仅返回计算结果，由调用方负责更新类状态。
        from packaging.specifiers import InvalidSpecifier, SpecifierSet

        version_cls, invalid_version = _packaging_version()

        rejected: dict[str, str] = {}
        refused: dict[str, str] = {}
        keep: dict[str, PackageEntry] = {}
        for key, entry in entries.items():
            specifier = entry.manifest.requires_core_api
            try:
                satisfied = version_cls(str(CORE_API_VERSION)) in SpecifierSet(specifier)
            except (InvalidSpecifier, invalid_version):
                reason = f"declares an unparsable requires_core_api {specifier!r}"
                satisfied = False
            else:
                reason = f"requires core API {specifier}, current is {CORE_API_VERSION}"
            if satisfied:
                keep[key] = entry
                continue
            rejected[cls._package_label(entry)] = reason
            for dist_name in cls._distribution_names(entry):
                refused[_canonicalize(dist_name)] = reason
            _logger().warning(f"Skipped {cls._package_label(entry)}: {reason}.")
        return keep, rejected, refused

    @classmethod
    def report_lines(cls) -> list[str]:
        """不兼容包的一行式说明，供启动提示与 loader 缓存展示。"""
        return [f"{name}: {reason}" for name, reason in sorted(cls.incompatible().items())]

    @classmethod
    def _load_frozen(cls) -> dict[str, PackageEntry] | None:
        try:
            module = importlib.import_module(FROZEN_REGISTRY_MODULE)
        except ModuleNotFoundError:
            return None
        try:
            return dict(getattr(module, "PACKAGES"))
        except AttributeError as error:
            raise RegistryError(f"{FROZEN_REGISTRY_MODULE} does not define PACKAGES") from error

    @classmethod
    def _from_entry_points(cls, kind: str, group: str) -> list[PackageEntry]:
        if cls._active_snapshot is not None:
            discovered: Iterable[Any] = cls._active_snapshot.entry_points(group)
        else:
            try:
                discovered = importlib.metadata.entry_points(group=group)
            except TypeError:
                discovered = importlib.metadata.entry_points().get(group, ())
        entries: list[PackageEntry] = []
        for entry_point in discovered:
            try:
                entries.append(cls._entry_from_entry_point(kind, entry_point))
            except Exception as error:
                _logger().warning(f"Failed to resolve {kind} entry point {entry_point.name!r}, skipped: {error}")
        return entries

    @classmethod
    def _metadata_of(cls, distribution: Any) -> Any:
        if cls._active_snapshot is not None:
            return cls._active_snapshot.metadata_of(distribution)
        return distribution.metadata

    @classmethod
    def _lookup_distribution(cls, dist_name: str) -> Any | None:
        if cls._active_snapshot is not None:
            return cls._active_snapshot.distribution(dist_name)
        try:
            return importlib.metadata.distribution(dist_name)
        except importlib.metadata.PackageNotFoundError:
            return None

    @classmethod
    def _entry_from_entry_point(cls, kind: str, entry_point: Any) -> PackageEntry:
        # 仅按 spec 定位包目录，无需导入目标包。
        # 导入会触发包内 `config.py`，若在 i18n 快照初始化前写入配置，新实例生成的配置注释会全部为空。
        import_path = entry_point.value
        root = cls._root_of(import_path)
        distribution = entry_point.dist
        if distribution is not None:
            metadata = cls._metadata_of(distribution)
            version = metadata["Version"] or "0+local"
            dist_name = metadata["Name"] or ""
        else:
            version = "0+local"
            dist_name = ""
        manifest = cls._read_manifest(import_path, root)
        return PackageEntry(
            kind=kind,
            name=entry_point.name,
            dist_name=dist_name,
            version=version,
            import_path=import_path,
            root=root,
            manifest=manifest,
            editable=cls._is_editable(distribution),
        )

    @staticmethod
    def _root_of(import_path: str) -> Path:
        spec = importlib.util.find_spec(import_path)
        if spec is None:
            raise RegistryError(f"{import_path} cannot be located")
        locations = list(spec.submodule_search_locations or ())
        if locations:
            return Path(locations[0]).resolve()
        if spec.origin:
            return Path(spec.origin).resolve().parent
        raise RegistryError(f"{import_path} is not a package")

    @staticmethod
    def _is_editable(distribution: Any) -> bool:
        if distribution is None:
            return True
        direct_url = distribution.read_text("direct_url.json")
        if not direct_url:
            return False
        try:
            import json

            payload = json.loads(direct_url)
        except ValueError:
            return False
        return bool(payload.get("dir_info", {}).get("editable"))

    @classmethod
    def _from_directory_scan(cls, *, skip_import_paths: set[str] | frozenset[str] = frozenset()) -> list[PackageEntry]:
        # 未安装包的克隆源码仓库依赖该路径，因此直接扫描存在的包目录。
        entries: list[PackageEntry] = []
        for kind, package_name in (("module", "akaribot.modules"), ("adapter", "akaribot.adapters")):
            package = sys.modules.get(package_name) or cls._import_optional(package_name)
            if package is None:
                _logger().warning(f"Package {package_name!r} not importable, skip {kind} discovery.")
                continue
            for root in getattr(package, "__path__", ()):
                for child in sorted(Path(root).iterdir()):
                    if not child.is_dir() or child.name.startswith((".", "_")):
                        continue
                    if f"{package_name}.{child.name}" in skip_import_paths:
                        continue
                    if not (child / "__init__.py").is_file():
                        continue
                    entries.append(cls._entry_from_directory(kind, package_name, child))
        return entries

    @staticmethod
    def _import_optional(name: str) -> Any | None:
        try:
            return importlib.import_module(name)
        except ImportError:
            return None

    @classmethod
    def _entry_from_directory(cls, kind: str, package_name: str, root: Path) -> PackageEntry:
        # 条目根目录使用导入包目录，entry point 与目录扫描保持一致。
        # `manifest`、`locales`、`assets`、`migrations` 均相对该目录解析。
        import_path = f"{package_name}.{root.name}"
        package_root = root / "src" / Path(*import_path.split("."))
        if not package_root.is_dir():
            package_root = root
        return PackageEntry(
            kind=kind,
            name=root.name,
            dist_name="",
            version="0+local",
            import_path=import_path,
            root=package_root.resolve(),
            manifest=cls._read_manifest(import_path, package_root),
        )

    @classmethod
    def _read_manifest(cls, import_path: str, root: Path) -> PackageManifest:
        path = root / MANIFEST_FILENAME
        if not path.is_file():
            return PackageManifest()
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            _logger().exception(f"Failed to read manifest of {import_path}, using defaults.")
            return PackageManifest()
        schema = data.get("schema", MANIFEST_SCHEMA)
        if schema != MANIFEST_SCHEMA:
            _logger().warning(f"Manifest of {import_path} declares schema {schema}, current is {MANIFEST_SCHEMA}.")
        return PackageManifest.from_mapping(data, source=import_path)

    @classmethod
    def modules(cls) -> dict[str, PackageEntry]:
        """全部模块包，键为包名。"""
        cls.discover()
        return {entry.name: entry for entry in cls._entries.values() if entry.kind == "module"}

    @classmethod
    def adapters(cls) -> dict[str, PackageEntry]:
        """全部适配器包，键为包名。"""
        cls.discover()
        return {entry.name: entry for entry in cls._entries.values() if entry.kind == "adapter"}

    @classmethod
    def all(cls) -> dict[str, PackageEntry]:
        """全部包，键为 ``种类:包名``。"""
        cls.discover()
        return dict(cls._entries)

    @classmethod
    def get(cls, kind: PackageKind, name: str) -> PackageEntry | None:
        """按键获取单个包。

        :param kind: 包种类。
        :param name: 包名。
        :return: 条目。未找到时为 ``None``。
        """
        cls.discover()
        return cls._entries.get(f"{kind}:{name}")

    @classmethod
    def by_import_path(cls, path: str) -> PackageEntry | None:
        """按导入路径查询包，采用最长前缀匹配。

        ``'akaribot.modules.wiki.utils.wikilib'`` 解析为 ``wiki`` 包的条目。

        :param path: 导入路径。
        :return: 条目。无任何包的导入路径是其前缀时为 ``None``。
        """
        cls.discover()
        candidate = path
        while candidate:
            entry = cls._by_import_path.get(candidate)
            if entry is not None:
                return entry
            candidate = candidate.rpartition(".")[0]
        return None

    @classmethod
    def import_roots(cls, kind: PackageKind) -> set[str]:
        """返回指定种类包所属的命名空间前缀。

        包导入路径形如 ``akaribot.modules.wiki``，命名空间为移除包名后的前缀部分。
        该前缀用于确定 loader 截断导入路径的边界，仅提取“命名空间 + 包名”层级。

        :param kind: 包种类。
        :return: 命名空间前缀集合。该类无包时为空集。
        """
        cls.discover()
        # 命名空间与 entry point 组同名（参见 `ENTRY_POINT_GROUPS`），但取值仍由已注册条目推导。
        # 该类无包时返回空集，调用方据此判断是否存在可依赖的包。
        roots = {entry.import_path.rpartition(".")[0] for entry in cls._entries.values() if entry.kind == kind}
        roots.discard("")
        return roots

    @classmethod
    def locales_paths(cls) -> list[str]:
        """返回全部存在的 locale 目录，核心包的目录排列在前。

        核心之后的顺序按 :meth:`_entry_sort_key` 固定，避免重复的 locale 键因 entry point 枚举次序不同而在不同环境下产生不一致的最终文案。
        """
        cls.discover()
        paths: list[str] = []
        core_locales = cls._core_locales_dir()
        if core_locales is not None:
            paths.append(str(core_locales))
        discovered: list[tuple[tuple[str, str, str], str]] = []
        for entry in cls._entries.values():
            relative = entry.manifest.locales
            if not relative:
                continue
            directory = entry.root / relative
            if directory.is_dir():
                discovered.append((cls._entry_sort_key(entry), str(directory)))
        paths.extend(path for _, path in sorted(discovered))
        return paths

    @staticmethod
    def _core_locales_dir() -> Path | None:
        try:
            core = importlib.import_module("akaribot.core")
        except ImportError:
            return None
        paths = list(getattr(core, "__path__", ()))
        if not paths:
            return None
        directory = Path(paths[0]) / "locales"
        return directory if directory.is_dir() else None

    @classmethod
    def config_template_paths(cls) -> list[str]:
        """返回全部配置模板的模块名称，核心配置排列在前。

        按包名排序以固定生成顺序，避免同一批配置项反复改写配置文件。直接检查文件是否存在，既可避开 ``find_spec()`` 触发父包导入，又能让缺少依赖的模板在真正导入时抛出异常。

        :return: 配置模板的模块名称列表。
        """
        cls.discover()
        names = ["akaribot.core.config.base"]
        for kind in ("adapter", "module"):
            candidates = sorted(
                (entry for entry in cls._entries.values() if entry.kind == kind),
                key=lambda entry: entry.name,
            )
            for entry in candidates:
                if not (entry.root / "config.py").is_file():
                    continue
                if not (entry.root / "__init__.py").is_file():
                    # 目录形式的命名空间包仍可导入且配置正常补全，但其他按包枚举的代码无法发现该包。
                    # 此处仅记录告警，提示补充空的 `__init__.py` 以恢复正常发现。
                    _logger().warning(
                        f"[Config] {entry.import_path} provides config.py without __init__.py; "
                        "its configuration is generated, but an empty __init__.py is required for it "
                        "to be visible to package-based enumeration."
                    )
                names.append(f"{entry.import_path}.config")
        return names

    @classmethod
    def db_model_paths(cls) -> list[str]:
        """全部模块的数据库模型模块名称。

        与配置模板相同，仅通过文件是否存在判断，无需导入目标包。``models.py`` 内部缺少依赖时，异常在 ``init_db()`` 真正导入时抛出，避免在此处被静默跳过。

        :return: 模型模块名称列表，按包名排序。
        """
        cls.discover()
        modules = cls.modules()
        return [
            f"{modules[name].import_path}.database.models"
            for name in sorted(modules)
            if (modules[name].root / "database" / "models.py").is_file()
        ]

    @classmethod
    def migration_dirs(cls) -> list[tuple[str, Path]]:
        """全部模块包的数据库迁移目录。

        包名可能变化而分发名固定，键统一采用分发名，避免切换简称后已应用的迁移记录再次进入待执行列表。
        目录以 ``manifest.migrations`` 为准，未声明时回退至包内 ``migrations/``，确保迁移目录可见。

        :return: ``(分发名, 目录)`` 列表，按包名排序。
        """
        cls.discover()
        directories: list[tuple[str, Path]] = []
        modules = cls.modules()
        for name in sorted(modules):
            entry = modules[name]
            relative = entry.manifest.migrations or "migrations"
            directory = entry.root / relative
            if not directory.is_dir():
                continue
            directories.append((entry.dist_name or f"akari-bot-module-{entry.name}", directory))
        return directories

    @classmethod
    def package_data(cls, name_or_entry: str | PackageEntry) -> Path:
        """包在实例内的可写数据目录。

        运行时下载、索引与用户配置均写入此处，保持包目录在只读挂载与 wheel 安装下均只读。目录由调用方通过 :meth:`Paths.ensure` 按需创建。

        :param name_or_entry: 包名或条目。
        :return: 数据目录路径。
        :raises KeyError: 该名称不是已发现的包。
        """
        entry = cls._resolve(name_or_entry)
        return cls._instance_data_root() / entry.kind / entry.name

    @classmethod
    def package_assets(cls, name_or_entry: str | PackageEntry) -> Path:
        """包内只读静态资源目录。

        安装为 wheel 后该目录位于 ``site-packages`` 中，仅支持读取。声明 ``manifest.assets`` 时使用该相对路径，否则使用包根目录。

        :param name_or_entry: 包名或条目。
        :return: 资源目录路径。
        :raises KeyError: 该名称不是已发现的包。
        """
        entry = cls._resolve(name_or_entry)
        relative = entry.manifest.assets
        return entry.root / relative if relative else entry.root

    @staticmethod
    def _instance_data_root() -> Path:
        # 返回实例的可写 `data` 目录。
        # 若写入只读的 `assets` 目录，在只读挂载与 wheel 安装场景中均会失败。
        from akaribot.core.paths import Paths

        return Paths.data

    @classmethod
    def _resolve(cls, name_or_entry: str | PackageEntry) -> PackageEntry:
        if isinstance(name_or_entry, PackageEntry):
            return name_or_entry
        cls.discover()
        for entry in cls._entries.values():
            if entry.name == name_or_entry:
                return entry
        raise KeyError(f"Unknown package {name_or_entry!r}")

    @classmethod
    def dependencies(cls, entry: PackageEntry) -> tuple[PackageDependency, ...]:
        """包在分发元数据中声明的模块包依赖。

        仅收录 ``akari-bot-module-`` 与 ``akari-bot-adapter-`` 前缀的 ``Requires-Dist``，其余常规 PyPI 依赖由安装器负责。目录扫描回退时无分发元数据，返回空元组。

        带可选依赖组（extra）标记的条目按该 extra 是否已安装判断（参见 :meth:`_installed_extras`），仅计入已安装 extra 的依赖。

        :param entry: 待查询的包。
        :return: 依赖元组，按分发名排序。
        """
        if not entry.dist_name:
            return ()
        distribution = cls._lookup_distribution(entry.dist_name)
        if distribution is None:
            return ()
        try:
            metadata = cls._metadata_of(distribution)
            requirements = cls._parsed_requirements(metadata, entry.dist_name)
        except Exception:
            _logger().exception(f"Failed to read dependency metadata of {entry.dist_name!r}.")
            return ()
        extras = cls._installed_extras(metadata, requirements)
        found: dict[str, PackageDependency] = {}
        for requirement in requirements:
            name = _canonicalize(requirement.name)
            if not name.startswith(DEPENDENCY_PREFIXES):
                continue
            if not cls._marker_applies(requirement.marker, extras):
                continue
            installed = cls._installed_version(name)
            found[name] = PackageDependency(
                dist_name=name,
                specifier=str(requirement.specifier),
                satisfied=cls._requirement_satisfied(installed, requirement, name),
                installed_version=installed,
            )
        return tuple(found[key] for key in sorted(found))

    @classmethod
    def dependents(cls, entry: PackageEntry) -> tuple[PackageEntry, ...]:
        """返回声明依赖 ``entry`` 的全部反向依赖包，供卸载保护使用。

        匹配按规范化分发名执行。无分发名元数据条目按 ``akari-bot-<种类>-<包名>`` 合成，与 :meth:`migration_dirs` 保持一致。

        :param entry: 目标包。
        :return: 依赖目标包的条目，按注册表键排序。
        """
        cls.discover()
        names = {_canonicalize(name) for name in cls._distribution_names(entry)}
        own = cls._key(entry)
        found = [
            candidate
            for key, candidate in cls._entries.items()
            if key != own
            and names & {_canonicalize(dependency.dist_name) for dependency in cls.dependencies(candidate)}
        ]
        return tuple(sorted(found, key=cls._key))

    @classmethod
    def resolved_dependencies(cls, entry: PackageEntry) -> tuple[PackageEntry, ...]:
        """返回声明依赖中已在当前进程注册的包。

        结果仅包含已在当前进程注册的依赖，常规 PyPI 包等未注册依赖已过滤。

        :param entry: 待查询的包。
        :return: 依赖条目，按注册表键排序。
        """
        cls.discover()
        index = {
            _canonicalize(name): key
            for key, candidate in cls._entries.items()
            for name in cls._distribution_names(candidate)
        }
        own = cls._key(entry)
        found = set()
        for dependency in cls.dependencies(entry):
            target = index.get(_canonicalize(dependency.dist_name))
            if target is not None and target != own:
                found.add(target)
        return tuple(cls._entries[key] for key in sorted(found))

    @classmethod
    def load_order(cls) -> list[PackageEntry]:
        """全部包的拓扑序，被依赖者在前。

        同层按注册表键排序，使同一批包在多次运行间的顺序一致。返回值与 :meth:`all` 等长，覆盖全部已注册包。

        :return: 条目列表。
        :raises CircularDependencyError: 声明依赖存在环。存在循环依赖的包在 :meth:`discover` 阶段已被拒绝注册，此异常仅在直接调用该方法时出现。
        """
        cls.discover()
        edges = cls._dependency_edges()
        cycles = cls._cycles(edges)
        if cycles:
            paths = tuple(cls._cycle_path(cycle, edges) for cycle in cycles)
            raise CircularDependencyError(cls._cycle_labels(paths, cls._entries))
        dependents: dict[str, set[str]] = {key: set() for key in edges}
        degree = {key: len(dependencies) for key, dependencies in edges.items()}
        for key, dependencies in edges.items():
            for dependency in dependencies:
                dependents[dependency].add(key)
        ready = [key for key, count in degree.items() if not count]
        heapq.heapify(ready)
        ordered: list[str] = []
        while ready:
            key = heapq.heappop(ready)
            ordered.append(key)
            for dependent in sorted(dependents[key]):
                degree[dependent] -= 1
                if not degree[dependent]:
                    heapq.heappush(ready, dependent)
        if len(ordered) != len(edges):
            # 循环依赖检测已在上方拦截。剩余节点仍必须抛出异常，防止静默遗漏包的加载。
            remaining = tuple(sorted(set(edges) - set(ordered)))
            raise CircularDependencyError((cls._cycle_path(remaining, edges),))
        return [cls._entries[key] for key in ordered]

    @classmethod
    def _record_rejection(
        cls, entry: PackageEntry, reason: str, rejected: dict[str, str], refused: dict[str, str]
    ) -> None:
        label = cls._package_label(entry)
        rejected[label] = reason
        for dist_name in cls._distribution_names(entry):
            refused[_canonicalize(dist_name)] = reason
        _logger().warning(f"Skipped {label}: {reason}.")

    @classmethod
    def _reject_unsatisfied_dependencies(
        cls, entries: dict[str, PackageEntry], *, refused: dict[str, str] | None = None
    ) -> tuple[dict[str, PackageEntry], dict[str, str]]:
        refused = dict(refused or {})
        declared_all = {key: cls.dependencies(entry) for key, entry in entries.items()}
        kept: dict[str, PackageEntry] = {}
        rejected: dict[str, str] = {}
        for key, entry in entries.items():
            reason = cls._dependency_reason(entry, refused, dependencies=declared_all[key])
            if reason is None:
                kept[key] = entry
                continue
            cls._record_rejection(entry, reason, rejected, refused)
        edges = cls._edges_of(kept, dependencies_by_key=declared_all)
        for cycle in cls._cycles(edges):
            path = cls._cycle_path(cycle, edges)
            labels = " -> ".join(cls._package_label(kept[key]) for key in path)
            for key in cycle:
                cls._record_rejection(kept[key], f"circular dependency {labels}", rejected, refused)
                del kept[key]
            _logger().warning(f"Skipped {len(cycle)} package(s): circular dependency {labels}.")

        # 依赖已拒绝包的成员在导入阶段同样会失败，仅按元数据判断会使其残留。
        # 此处循环剔除受影响的依赖方，直至集合不再变化。
        declared = {key: declared_all[key] for key in kept}
        while True:
            cascade: list[tuple[str, PackageEntry, str]] = []
            for key, dependencies in declared.items():
                reasons = [
                    f"depends on {dependency.dist_name}, which was refused: "
                    f"{refused[_canonicalize(dependency.dist_name)]}"
                    for dependency in dependencies
                    if _canonicalize(dependency.dist_name) in refused
                ]
                if reasons:
                    cascade.append((key, kept[key], "; ".join(reasons)))
            if not cascade:
                break
            for key, entry, reason in cascade:
                del kept[key]
                declared.pop(key, None)
                cls._record_rejection(entry, reason, rejected, refused)
        return kept, rejected

    @classmethod
    def _dependency_reason(
        cls,
        entry: PackageEntry,
        refused: dict[str, str] | None = None,
        *,
        dependencies: tuple[PackageDependency, ...] | None = None,
    ) -> str | None:
        # 被拒绝的依赖包可能仍安装在环境中，实际未完成注册，需要一并检查。
        refused = refused or {}
        reasons = []
        for dependency in cls.dependencies(entry) if dependencies is None else dependencies:
            refusal = refused.get(_canonicalize(dependency.dist_name))
            if refusal is not None:
                reasons.append(f"depends on {dependency.dist_name}, which was refused: {refusal}")
            elif dependency.installed_version is None:
                reasons.append(f"missing dependency {dependency.dist_name}")
            elif not dependency.satisfied:
                reasons.append(
                    f"{dependency.dist_name} {dependency.installed_version} does not satisfy {dependency.specifier}"
                )
        return "; ".join(reasons) or None

    @staticmethod
    def _distribution_names(entry: PackageEntry) -> tuple[str, ...]:
        # 目录扫描的包无分发名元数据，按 `akari-bot-<种类>-<包名>` 合成，与已安装包保持同名。
        if entry.dist_name:
            return (entry.dist_name,)
        return (f"akari-bot-{entry.kind}-{entry.name}",)

    @classmethod
    def _installed_version(cls, dist_name: str) -> str | None:
        if cls._active_snapshot is not None:
            return cls._active_snapshot.version(dist_name)
        try:
            return importlib.metadata.version(dist_name)
        except importlib.metadata.PackageNotFoundError:
            return None

    @classmethod
    def _is_installed(cls, dist_name: str) -> bool:
        if cls._active_snapshot is not None:
            return cls._active_snapshot.has_distribution(dist_name)
        return cls._installed_version(dist_name) is not None

    @staticmethod
    def _requirement_satisfied(installed: str | None, requirement: Any, dist_name: str) -> bool:
        if installed is None:
            return False
        version_cls, invalid_version = _packaging_version()
        try:
            return version_cls(installed) in requirement.specifier
        except invalid_version:
            _logger().warning(f"Installed {dist_name} has unparsable version {installed!r}.")
            return False

    @staticmethod
    def _parsed_requirements(metadata: Any, dist_name: str) -> tuple[Any, ...]:
        # 跳过无法解析的单行依赖声明，避免单条格式错误导致整个包无法注册。
        from packaging.requirements import InvalidRequirement, Requirement

        parsed = []
        for line in metadata.get_all("Requires-Dist") or []:
            try:
                parsed.append(Requirement(line))
            except InvalidRequirement:
                _logger().warning(f"Ignoring unparsable Requires-Dist {line!r} of {dist_name}.")
        return tuple(parsed)

    @classmethod
    def _installed_extras(cls, metadata: Any, requirements: tuple[Any, ...]) -> frozenset[str]:
        # 包元数据未记录安装时选中的 extra，此处通过启发式规则将所属依赖均已安装的 extra 视为已安装。
        declared = {_canonicalize(name) for name in metadata.get_all("Provides-Extra") or []}
        installed = set()
        for extra in declared:
            guarded = [item for item in requirements if cls._marker_applies(item.marker, (extra,))]
            if guarded and all(cls._is_installed(item.name) for item in guarded):
                installed.add(extra)
        return frozenset(installed)

    @classmethod
    def _marker_applies(cls, marker: Any, extras: frozenset[str] | tuple[str, ...]) -> bool:
        # 未指定 extra 时 `packaging` 会代入空字符串，包含 extra 子句的标记先判定为 `False`，再代入已安装的 extra 重新判断。
        # 标记无法求值时按成立处理，避免静默遗漏依赖边。
        if marker is None:
            return True
        try:
            if marker.evaluate():
                return True
            return any(marker.evaluate({"extra": extra}) for extra in extras)
        except Exception:
            _logger().exception(f"Failed to evaluate marker {marker!s}, treating it as applicable.")
            return True

    @classmethod
    def _edges_of(
        cls,
        entries: dict[str, PackageEntry],
        *,
        dependencies_by_key: dict[str, tuple[PackageDependency, ...]] | None = None,
    ) -> dict[str, tuple[str, ...]]:
        index = {
            _canonicalize(name): key
            for key, candidate in entries.items()
            for name in cls._distribution_names(candidate)
        }
        edges: dict[str, tuple[str, ...]] = {}
        for key, entry in entries.items():
            targets = set()
            declared = (
                dependencies_by_key[key]
                if dependencies_by_key is not None and key in dependencies_by_key
                else cls.dependencies(entry)
            )
            for dependency in declared:
                target = index.get(_canonicalize(dependency.dist_name))
                if target is not None and target != key:
                    targets.add(target)
            edges[key] = tuple(sorted(targets))
        return edges

    @classmethod
    def _dependency_edges(cls) -> dict[str, tuple[str, ...]]:
        cls.discover()
        return cls._edges_of(cls._entries)

    @classmethod
    def _cycle_labels(
        cls, cycles: tuple[tuple[str, ...], ...], entries: dict[str, PackageEntry]
    ) -> tuple[tuple[str, ...], ...]:
        return tuple(tuple(cls._package_label(entries[key]) for key in cycle) for cycle in cycles)

    @staticmethod
    def _cycles(edges: dict[str, tuple[str, ...]]) -> tuple[tuple[str, ...], ...]:
        # 使用 Tarjan 算法求解强连通分量，成员多于 1 个的分量即为循环依赖。
        # 返回各分量的成员元组，由调用方按需构造回路路径并格式化展示。
        index: dict[str, int] = {}
        low: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        counter = 0
        components: list[tuple[str, ...]] = []
        for root in sorted(edges):
            if root in index:
                continue
            index[root] = low[root] = counter
            counter += 1
            stack.append(root)
            on_stack.add(root)
            work: list[tuple[str, Iterator[str]]] = [(root, iter(edges[root]))]
            while work:
                node, successors = work[-1]
                advanced = False
                for successor in successors:
                    if successor not in index:
                        index[successor] = low[successor] = counter
                        counter += 1
                        stack.append(successor)
                        on_stack.add(successor)
                        work.append((successor, iter(edges.get(successor, ()))))
                        advanced = True
                        break
                    if successor in on_stack:
                        low[node] = min(low[node], index[successor])
                if advanced:
                    continue
                work.pop()
                if low[node] == index[node]:
                    component = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        component.append(member)
                        if member == node:
                            break
                    if len(component) > 1:
                        components.append(tuple(sorted(component)))
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
        return tuple(sorted(components))

    @staticmethod
    def _cycle_path(component: tuple[str, ...], edges: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
        members = set(component)
        start = min(component)
        queue: deque[tuple[str, ...]] = deque([(start,)])
        while queue:
            path = queue.popleft()
            for successor in edges.get(path[-1], ()):
                if successor == start:
                    return (*path, start)
                if successor in members and successor not in path:
                    queue.append((*path, successor))
        return (*component, start)


def package_data(name_or_entry: str | PackageEntry) -> Path:
    """获取包在实例内的可写数据目录。

    :param name_or_entry: 包名或条目。
    :return: 数据目录路径。
    :raises KeyError: 该名称不是已发现的包。
    """
    return PackageRegistry.package_data(name_or_entry)


def package_assets(name_or_entry: str | PackageEntry) -> Path:
    """获取包内只读静态资源目录。

    :param name_or_entry: 包名或条目。
    :return: 资源目录路径。
    :raises KeyError: 该名称不是已发现的包。
    """
    return PackageRegistry.package_assets(name_or_entry)
