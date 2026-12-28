"""实例模型，负责定位实例根目录、读写 ``akaribot.toml``，并通过子进程与 core 交互。

实例操作一律通过实例 venv 的解释器执行 ``python -m akaribot.core.entrypoints.<x>``，
该模块负责组装命令、注入环境变量并解析 JSON 返回数据。
"""

from __future__ import annotations

import json
import re
import os
import subprocess
import shutil
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import tomlkit
from packaging.requirements import InvalidRequirement, Requirement

from akaribot.cli import i18n
from akaribot.cli.registry_config import RegistryConfig, default_registry_source, load_registry_config
from akaribot.cli.process import (
    DEFAULT_REAP_GRACE,
    DEFAULT_STOP_TIMEOUT,
    ProcessControl,
    StopOutcome,
    detach_kwargs,
    read_lock_record,
    stop_process,
)

INSTANCE_META_FILENAME = "akaribot.toml"
# 覆盖非托管模式解释器路径的环境变量。用 Nuitka 单文件打包后无可用的 sys.executable。
PYTHON_ENV = "AKARIBOT_PYTHON"
INSTANCE_DIR_ENV = "AKARI_INSTANCE_DIR"
CORE_ENTRYPOINT_PREFIX = "akaribot.core.entrypoints"
LOCK_FILENAME = ".bot.lock"
# 实例 ID 是 `target_id` 前缀的一部分，由小写字母、数字与下划线组成，创建后不可重命名。
INSTANCE_ID_PATTERN = re.compile(r"^[a-z0-9_]{1,24}$")
DEFAULT_VENV = ".venv"
DEFAULT_LOCALE = "zh_cn"
DEFAULT_REGISTRY_SOURCE = default_registry_source()
# config 下的子目录由 config sync 按需补充。
INSTANCE_DIRS = (
    "config",
    "config/global",
    "config/core",
    "config/adapters",
    "config/modules",
    "data",
    "database",
    "cache",
    "logs",
    "assets/private",
)


def no_instance_hint() -> str:
    """当前目录不属于任何实例时的操作提示，在运行时读取本地化文案。"""
    return i18n.t("cli.error.not_instance_hint")


class CliError(Exception):
    """面向用户的错误异常。命令层捕获后输出提示并以非零退出码退出。"""


class InstanceNotFound(CliError):
    """实例根目录不存在或其中未包含 ``akaribot.toml``。"""


class CoreInvocationError(CliError):
    """通过子进程调用 core 失败。

    :param message: 面向用户的原因说明。
    :param returncode: 子进程退出码，未执行时为 ``None``。
    :param stderr: 子进程标准错误，供 ``--verbose`` 展示。
    """

    def __init__(self, message: str, *, returncode: int | None = None, stderr: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


def now_iso() -> str:
    """当前时刻的 ISO 8601 UTC 表示，形如 ``2026-09-18T00:00:00Z``。"""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def split_names(values: Sequence[str] | None) -> list[str]:
    """将可多次指定的选项与逗号分隔写法拆分为名称列表，去重并保持顺序。"""
    result: list[str] = []
    for value in values or ():
        for item in str(value).replace("，", ",").split(","):
            name = item.strip()
            if name and name not in result:
                result.append(name)
    return result


def is_windows() -> bool:
    """当前平台是否为 Windows。"""
    return os.name == "nt"


def system_python() -> Path:
    """解析非托管模式使用的系统 Python。

    :return: 解释器绝对路径。
    :raises CliError: 未找到可用解释器。
    """
    override = os.environ.get(PYTHON_ENV)
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate
        raise CliError(i18n.t("cli.instance.python_env_missing", env=PYTHON_ENV, path=candidate))
    # 未使用 Nuitka 打包时，当前解释器即可使用且版本与项目一致。
    # 用 Nuitka 打包后 sys.executable 指向 CLI 可执行文件自身，需要回退至系统搜索并优先选用包含版本号的名称。
    if not (getattr(sys, "frozen", False) or "__compiled__" in globals()):
        return Path(sys.executable)
    for name in ("python3.13", "python3.12", "python3", "python"):
        found = shutil.which(name)
        if found:
            return Path(found)
    raise CliError(i18n.t("cli.instance.no_system_python", env=PYTHON_ENV))


def venv_python_path(venv_dir: Path) -> Path:
    """虚拟环境中的解释器路径，兼容 posix 与 Windows 2 种布局。"""
    if is_windows():
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def venv_scripts_dir(venv_dir: Path) -> Path:
    """虚拟环境中的可执行文件目录。"""
    return venv_dir / ("Scripts" if is_windows() else "bin")


@dataclass(frozen=True)
class RunState:
    """实例运行状态。

    :param running: 锁是否被持有。
    :param pid: 持锁进程号，锁文件中未记录时为空。
    :param started_at: 启动时间，ISO 8601 字符串。
    :param argv: 启动参数。
    :param detail: 面向用户的补充说明。
    """

    running: bool
    pid: int | None = None
    started_at: str = ""
    argv: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class DetachedRun:
    """一次后台启动的结果。

    :param pid: 进程号。
    :param log_path: 控制台输出的写入路径。
    :param argv: 实际执行的参数。
    """

    pid: int
    log_path: Path
    argv: tuple[str, ...] = ()


@dataclass(frozen=True)
class DependencyInfo:
    """一个包在 metadata 中声明的依赖项。

    :param dist: 依赖的分发名，已规范化。
    :param specifier: 版本描述符，例如 ``>=1.0,<2.0``，未限定时为空字符串。
    :param satisfied: 已安装版本是否满足该描述符。
    :param installed_version: 已安装版本，未安装时为 ``None``。
    """

    dist: str
    specifier: str = ""
    satisfied: bool = True
    installed_version: str | None = None


@dataclass(frozen=True)
class PackageInfo:
    """单个已安装 akaribot 包的展示信息，来自 ``registry --json`` 的返回数据。

    ``registry --json`` 的确切字段由 core 控制，该类型按已知字段名称解析并兼容同义写法，
    因此 core 调整字段时仅需保证 :meth:`from_mapping` 仍能获取值。

    :param dist: 分发名，例如 ``akari-bot-module-wiki``。
    :param version: 已安装版本。
    :param kind: ``module`` / ``adapter`` / ``core`` / ``testing`` / ``unknown``。
    :param name: 简称，例如 ``wiki``。
    :param import_path: 导入路径，例如 ``akaribot.modules.wiki``。
    :param editable: 是否为可编辑安装。
    :param requires_core_api: 声明的 core API 区间。
    :param provides_modules: 该包注册的模块名称。
    :param owned_tables: 该包拥有的数据表，供 ``--purge-data`` 使用。
    :param config_table: 该包在 ``config/`` 下的配置表名（例如 ``module_wiki``），无配置时为空字符串。
        ``--purge-data`` 仅依据该字段定位扁平配置文件。
    :param dependencies: 该包声明的依赖项。
    :param dependents: 依赖该包的分发名，core 可不提供。
    :param summary: 简短介绍，来自包元数据，无法获取时为空字符串。
    :param developers: 模块作者，来自包的 ``pyproject.toml``，无法获取时为空。
    """

    dist: str
    version: str = ""
    kind: str = "unknown"
    name: str = ""
    import_path: str = ""
    editable: bool = False
    requires_core_api: str = ""
    summary: str = ""
    developers: tuple[str, ...] = ()
    provides_modules: tuple[str, ...] = ()
    owned_tables: tuple[str, ...] = ()
    config_table: str = ""
    dependencies: tuple[DependencyInfo, ...] = ()
    dependents: tuple[str, ...] = ()

    @property
    def display_name(self) -> str:
        """列表展示用的简称，无法获取简称时回退至包名。"""
        return self.name or self.dist

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> PackageInfo:
        """由 ``registry --json`` 的一项构造。

        :param data: 一项包的 JSON 对象。
        :return: 解析后的包信息。
        """
        manifest = data.get("manifest") if isinstance(data.get("manifest"), Mapping) else {}
        dist = _first_str(data, ("dist", "dist_name", "distribution", "package")) or _first_str(manifest, ("dist",))
        name = _first_str(data, ("name", "module", "short_name")) or ""
        import_path = _first_str(data, ("import_path", "import", "module_path")) or ""
        if not dist:
            dist = name or Path(import_path).name
        if not name:
            provides = _as_tuple(data.get("provides_modules"))
            name = provides[0] if provides else _short_name(dist)
        kind = _normalize_kind(_first_str(data, ("kind", "type", "category")) or "")
        return cls(
            dist=dist,
            version=_first_str(data, ("version", "installed_version")) or "",
            kind=kind,
            name=name,
            import_path=import_path,
            editable=bool(data.get("editable", False)),
            requires_core_api=_first_str(data, ("requires_core_api",))
            or _first_str(manifest, ("requires_core_api",))
            or "",
            summary=_first_str(data, ("summary", "description")) or _first_str(manifest, ("summary",)) or "",
            developers=_as_tuple(data.get("developers")) or _as_tuple(manifest.get("developers")),
            # registry --json 使用 `modules` 作为键名，manifest 与 module list 使用 `provides_modules`。
            provides_modules=_as_tuple(data.get("provides_modules"))
            or _as_tuple(data.get("modules"))
            or _as_tuple(manifest.get("provides_modules")),
            owned_tables=_as_tuple(data.get("owned_tables")) or _as_tuple(manifest.get("owned_tables")),
            config_table=_first_str(data, ("config_table",)) or _first_str(manifest, ("config_table",)) or "",
            dependencies=_parse_dependencies(data.get("dependencies", data.get("requires", data.get("requires_dist")))),
            dependents=_parse_names(data.get("dependents", data.get("required_by"))),
        )


def _first_str(data: Mapping[str, Any], keys: Sequence[str]) -> str | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _as_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, Sequence):
        return tuple(str(item) for item in value if isinstance(item, (str, int)))
    return ()


# 按包名去重依赖声明，保留首次出现的写法。无法识别包名的声明按完整字符串比对。
def _dedupe_specs(values: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        try:
            key = _canonical(Requirement(text).name)
        except InvalidRequirement:
            key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _short_name(dist: str) -> str:
    stem = dist.lower().replace("_", "-")
    for prefix in ("akari-bot-module-", "akari-bot-adapter-", "akari-bot-"):
        if stem.startswith(prefix):
            return stem[len(prefix) :]
    return stem


_KIND_ALIASES = {
    "module": "module",
    "modules": "module",
    "adapter": "adapter",
    "adapters": "adapter",
    "core": "core",
    "testing": "testing",
    "test": "testing",
}


def _normalize_kind(value: str) -> str:
    return _KIND_ALIASES.get(value.strip().lower(), "unknown")


def _parse_names(value: Any) -> tuple[str, ...]:
    if isinstance(value, Mapping):
        return tuple(str(key) for key in value)
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, Sequence):
        return ()
    names: list[str] = []
    for item in value:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, Mapping):
            name = _first_str(item, ("dist", "dist_name", "name", "package"))
            if name:
                names.append(name)
    return tuple(names)


def _parse_dependencies(value: Any) -> tuple[DependencyInfo, ...]:
    if isinstance(value, Mapping):
        raw_items: list[Any] = [{"dist": key, "specifier": item} for key, item in value.items()]
    elif isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, Sequence):
        raw_items = list(value)
    else:
        return ()
    result: list[DependencyInfo] = []
    for item in raw_items:
        if isinstance(item, str):
            result.append(_requirement_to_dependency(item))
        elif isinstance(item, Mapping):
            dist = _first_str(item, ("dist", "dist_name", "name", "package")) or ""
            if not dist:
                continue
            installed = item.get("installed_version")
            result.append(
                DependencyInfo(
                    dist=dist,
                    specifier=_first_str(item, ("specifier", "version", "constraint", "spec")) or "",
                    satisfied=bool(item.get("satisfied", True)),
                    installed_version=str(installed) if installed else None,
                )
            )
    return tuple(result)


def _requirement_to_dependency(text: str) -> DependencyInfo:
    try:
        requirement = Requirement(text)
    except InvalidRequirement:
        return DependencyInfo(dist=text.strip())
    return DependencyInfo(dist=requirement.name, specifier=str(requirement.specifier))


def extract_json(text: str) -> Any:
    """从子进程输出中截取 JSON 主体，容忍 core 日志混入 stdout。

    从每个 ``{`` 或 ``[`` 起尝试解析，第一个能完整解码的位置即为正文起点。
    """
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char not in "{[":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        return value
    raise CoreInvocationError(
        i18n.t("cli.instance.core_json_unparsable", text=text.strip()[:200] or i18n.t("cli.instance.empty_output"))
    )


@dataclass
class InstanceMeta:
    """``akaribot.toml`` 的内存视图。写回时保持注释与书写格式（tomlkit）。"""

    root: Path
    doc: Any

    @property
    def path(self) -> Path:
        """元数据文件路径。"""
        return self.root / INSTANCE_META_FILENAME

    @classmethod
    def load(cls, root: Path) -> InstanceMeta:
        """读取实例元数据。

        :param root: 实例根目录。
        :return: 元数据视图。
        :raises InstanceNotFound: 目录或文件缺失。
        """
        path = root / INSTANCE_META_FILENAME
        if not path.is_file():
            raise InstanceNotFound(i18n.t("cli.instance.meta_missing", path=path, hint=no_instance_hint()))
        try:
            doc = tomlkit.parse(path.read_text(encoding="utf-8"))
        except (OSError, tomlkit.exceptions.ParseError) as exc:
            raise CliError(i18n.t("cli.instance.meta_parse_failed", path=path, error=exc)) from exc
        return cls(root=root, doc=doc)

    @classmethod
    def create(
        cls,
        root: Path,
        *,
        name: str = "default",
        locale: str = DEFAULT_LOCALE,
        mode: str = "installed",
        venv: str = DEFAULT_VENV,
        workspace_root: str = "",
        registry_sources: Sequence[str] | None = None,
        created_at: str | None = None,
    ) -> InstanceMeta:
        """构造包含注释的默认元数据。

        :param root: 实例根目录。
        :return: 尚未写入磁盘的元数据视图。
        """
        registry_block = ""
        if registry_sources is not None:
            sources = ", ".join(json.dumps(source) for source in registry_sources)
            registry_block = f"\n[registry]\nsources = [{sources}]\n"
        text = (
            "schema = 1\n"
            "\n"
            "[instance]\n"
            f"name = {json.dumps(name)}\n"
            f"created_at = {json.dumps(created_at or now_iso())}\n"
            f"locale = {json.dumps(locale)}\n"
            f"mode = {json.dumps(mode)}  # {i18n.t('cli.instance.meta_comment_mode')}\n"
            "\n"
            "[runtime]\n"
            f"venv = {json.dumps(venv)}  # {i18n.t('cli.instance.meta_comment_venv')}\n"
            f"requirements = []  # {i18n.t('cli.instance.meta_comment_requirements')}\n"
            "\n"
            "[dev]\n"
            f"workspace_root = {json.dumps(workspace_root)}  # {i18n.t('cli.instance.meta_comment_workspace_root')}\n"
            f"{registry_block}"
        )
        return cls(root=root, doc=tomlkit.parse(text))

    @property
    def schema(self) -> int:
        """元数据结构版本。"""
        return int(self.doc.get("schema", 1))

    @property
    def name(self) -> str:
        """实例名称。"""
        return str(self._section("instance").get("name", "default"))

    @property
    def created_at(self) -> str:
        """创建时刻。"""
        return str(self._section("instance").get("created_at", ""))

    @property
    def locale(self) -> str:
        """实例默认语言。"""
        return str(self._section("instance").get("locale", DEFAULT_LOCALE))

    @property
    def mode(self) -> str:
        """``installed`` 或 ``workspace``，描述源代码来源。"""
        return str(self._section("instance").get("mode", "installed"))

    @property
    def venv(self) -> str:
        """实例 venv 的相对路径。空字符串表示不托管、使用当前环境。"""
        return str(self._section("runtime").get("venv", ""))

    @property
    def requirements(self) -> tuple[str, ...]:
        """实例清单中记录的运行库依赖声明，按记录顺序排列。"""
        return _as_tuple(self._section("runtime").get("requirements", []))

    @property
    def workspace_root(self) -> str:
        """本机工作区根目录。非空时从本机路径安装。"""
        return str(self._section("dev").get("workspace_root", ""))

    @property
    def registry_config(self) -> RegistryConfig:
        """合并包内默认层、全局默认层、兼容来源与用户覆盖层后的软件源配置。"""
        section = self.doc.get("registry")
        raw_sources = section.get("sources", ()) if isinstance(section, Mapping) else ()
        return load_registry_config(self.root, fallback_sources=_as_tuple(raw_sources))

    @property
    def registry_sources(self) -> tuple[str, ...]:
        """registry.json 的来源列表。"""
        return self.registry_config.sources

    @property
    def registry_cache_ttl(self) -> float:
        """registry.json 本机缓存的有效时长，单位为秒。"""
        return self.registry_config.cache_ttl

    def set_venv(self, value: str) -> None:
        """设置 venv 相对路径。空字符串表示释放托管。"""
        self._section("runtime")["venv"] = value

    def set_requirements(self, values: Sequence[str]) -> None:
        """设置记录的运行库依赖声明，按包名去重后更新至元数据视图（调用 :meth:`save` 后写入磁盘）。"""
        self._section("runtime")["requirements"] = _dedupe_specs(values)

    def set_workspace_root(self, value: str) -> None:
        """设置本机工作区根目录。"""
        self._section("dev")["workspace_root"] = value

    def set_locale(self, value: str) -> None:
        """设置实例语言。"""
        self._section("instance")["locale"] = value

    def set_mode(self, value: str) -> None:
        """设置源代码来源模式。"""
        self._section("instance")["mode"] = value

    def save(self) -> None:
        """以原子操作写入 ``akaribot.toml``，未知键与注释一并保留。"""
        text = tomlkit.dumps(self.doc)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(self.path)

    def _section(self, key: str) -> Any:
        if key not in self.doc:
            self.doc[key] = tomlkit.table()
        return self.doc[key]


@dataclass(frozen=True)
class NotifyResult:
    """热加载或热卸载通知的结果。

    :param attempted: 是否尝试了 RPC。
    :param delivered: 实例是否已确认完成变更。
    :param detail: 面向用户的说明。
    :param status: core 入口返回的状态，取值为 ``delivered``、``rejected``、``not_running``、``timeout`` 或
        ``error``，未尝试投递（实例未运行）时为空字符串。
    """

    attempted: bool
    delivered: bool
    detail: str
    status: str = ""

    @property
    def blocks_uninstall(self) -> bool:
        """是否阻止继续卸载包。

        已尝试投递但未确认热卸载时为 ``True``。运行中的实例可能仍持有原有模块、任务与数据库上下文，
        此时删除包会残留指向已删除代码的运行状态。实例未运行时跳过投递并允许继续卸载。
        """
        return self.attempted and not self.delivered


def _parse_notify_payload(stdout: str | None) -> Mapping[str, Any] | None:
    # 入口仅输出一行 JSON，但 stdout 中可能混入警告或第三方输出，因此从末行向前查找第一段可解析且包含
    # `status` 的对象。未查询到时返回 `None`，由调用方回退至退出码与 stderr 的说明。
    for line in reversed((stdout or "").splitlines()):
        text = line.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except ValueError:
            continue
        if isinstance(payload, Mapping) and "status" in payload:
            return payload
    return None


class Instance:
    """一个 AkariBot 实例。根目录下必须有 ``akaribot.toml``。

    :param root: 实例根目录。
    :param python_override: 覆盖默认解析的解释器路径，供测试使用，默认按托管模式解析。
    :param meta: 元数据视图，默认从磁盘读取。写入磁盘前的规划可通过 :meth:`detached` 传入。
    """

    def __init__(self, root: Path, *, python_override: Path | None = None, meta: InstanceMeta | None = None) -> None:
        self.root = Path(root).expanduser().resolve()
        self.meta = meta or InstanceMeta.load(self.root)
        self._python_override = Path(python_override) if python_override else None
        self._installed: dict[str, PackageInfo] | None = None
        self._registry_payload: Mapping[str, Any] | None = None

    @classmethod
    def detached(
        cls,
        root: Path,
        *,
        locale: str = DEFAULT_LOCALE,
        venv: str = DEFAULT_VENV,
        workspace_root: str = "",
        mode: str = "installed",
    ) -> Instance:
        """构造不读取磁盘的实例对象，供写入磁盘前的解析与 ``--dry-run`` 使用。"""
        resolved = Path(root).expanduser().resolve()
        meta = InstanceMeta.create(resolved, locale=locale, venv=venv, workspace_root=workspace_root, mode=mode)
        return cls(resolved, meta=meta)

    @staticmethod
    def create_dirs(root: Path) -> list[Path]:
        """创建实例目录结构，返回新建的目录。

        :param root: 实例根目录。
        :return: 本次实际创建的目录列表。
        """
        created: list[Path] = []
        for name in INSTANCE_DIRS:
            path = root / name
            if not path.exists():
                path.mkdir(parents=True, exist_ok=True)
                created.append(path)
        return created

    @property
    def managed(self) -> bool:
        """是否由 CLI 托管 venv。"""
        return bool(self.meta.venv)

    @property
    def venv_dir(self) -> Path:
        """实例 venv 目录。未托管时返回默认位置，仅供展示。"""
        return self.root / (self.meta.venv or DEFAULT_VENV)

    @property
    def python(self) -> Path:
        """返回实例解释器路径，托管模式使用 venv 内的解释器，非托管模式使用系统 Python。

        用 Nuitka onefile 打包后 ``sys.executable`` 指向 CLI 可执行文件自身，若继续使用会重复启动 CLI。
        非托管模式调用 :func:`system_python`，依次尝试 ``AKARIBOT_PYTHON``、未打包时的 ``sys.executable``，
        以及系统 ``python3.13`` / ``python3.12`` / ``python3`` / ``python``，解析失败时抛出包含操作指引的异常。
        """
        if self._python_override is not None:
            return self._python_override
        if self.managed:
            return venv_python_path(self.venv_dir)
        return system_python()

    @property
    def python_exists(self) -> bool:
        """实例解释器是否存在。"""
        return self.python.is_file()

    @property
    def workspace_root(self) -> Path | None:
        """本机工作区根目录。未配置时为 ``None``。"""
        value = self.meta.workspace_root
        return Path(value).expanduser().resolve() if value else None

    @property
    def config_dir(self) -> Path:
        """配置目录。"""
        return self.root / "config"

    def core_module(self, entrypoint: str) -> str:
        """将入口名称补全为完整模块路径。已包含点号时原样返回。"""
        if "." in entrypoint:
            return entrypoint
        return f"{CORE_ENTRYPOINT_PREFIX}.{entrypoint}"

    def python_argv(self, *args: str) -> list[str]:
        """以实例解释器执行任意参数。"""
        return [str(self.python), *args]

    def module_argv(self, module: str, *args: str) -> list[str]:
        """以实例解释器执行 ``-m <module>``。"""
        return [str(self.python), "-m", module, *args]

    def core_argv(self, entrypoint: str, *args: str) -> list[str]:
        """以实例解释器执行 ``-m akaribot.core.entrypoints.<entrypoint>``。"""
        return self.module_argv(self.core_module(entrypoint), *args)

    def core_env(self, **env: str) -> dict[str, str]:
        """构造子进程环境变量映射，注入实例根目录并叠加调用方提供的变量。

        :param env: 额外的环境变量，值非字符串时先转换。
        :return: 完整环境变量映射。
        """
        result = dict(os.environ)
        result[INSTANCE_DIR_ENV] = str(self.root)
        result["AKARI_CONFIG_PATH"] = str(self.config_dir)
        result.pop("AKARI_CONFIG_READONLY", None)
        result["PYTHONIOENCODING"] = result.get("PYTHONIOENCODING", "utf-8")
        for key, value in env.items():
            result[key] = str(value)
        return result

    def run_core(self, entrypoint: str, *args: str, **env: str) -> int:
        """执行 core 入口并返回退出码，标准流直接继承。

        :param entrypoint: 入口名称（``run``）或完整模块路径。
        :param args: 传入入口的参数。
        :param env: 额外注入的环境变量。
        :return: 子进程退出码。
        """
        return self._run(self.core_argv(entrypoint, *args), **env)

    def run_core_capture(
        self, entrypoint: str, *args: str, timeout: float | None = 120.0, **env: str
    ) -> subprocess.CompletedProcess[str]:
        """执行 core 入口并捕获输出，供解析返回的 JSON。"""
        return self.run_module_capture(self.core_module(entrypoint), *args, timeout=timeout, **env)

    def run_module(self, module: str, *args: str, **env: str) -> int:
        """执行任意模块并返回退出码，标准流直接继承。"""
        return self._run(self.module_argv(module, *args), **env)

    def run_module_capture(
        self, module: str, *args: str, timeout: float | None = 120.0, **env: str
    ) -> subprocess.CompletedProcess[str]:
        """执行任意模块并捕获输出。

        :param timeout: 超时秒数，``None`` 表示不限制执行时间（供热加载 RPC 使用）。
        """
        return self._capture(self.module_argv(module, *args), timeout=timeout, **env)

    def run_python_capture(
        self, *args: str, timeout: float | None = 120.0, **env: str
    ) -> subprocess.CompletedProcess[str]:
        """以实例解释器执行任意参数并捕获输出，供版本探测等一次性查询使用。"""
        return self._capture(self.python_argv(*args), timeout=timeout, **env)

    def installed(self, *, refresh: bool = False) -> dict[str, PackageInfo]:
        """通过 ``registry --json`` 获取已安装包清单，按规范化分发名索引。

        子进程开销可观，结果缓存在实例对象上。安装或卸载后调用 :meth:`invalidate` 清空缓存。

        :param refresh: 设为 ``True`` 时忽略缓存并重新查询。
        :return: 分发名到包信息的映射。
        """
        if self._installed is not None and not refresh:
            return self._installed
        proc = self.run_core_capture("registry", "--json", timeout=60.0)
        if proc.returncode != 0:
            raise CoreInvocationError(
                self._explain_failure(proc, i18n.t("cli.instance.what_read_packages")),
                returncode=proc.returncode,
                stderr=proc.stderr or "",
            )
        payload = extract_json(proc.stdout or "")
        if isinstance(payload, Mapping):
            self._registry_payload = payload
        packages: dict[str, PackageInfo] = {}
        for item in _iter_package_items(payload):
            info = PackageInfo.from_mapping(item)
            if info.dist:
                packages[_canonical(info.dist)] = info
        self._installed = packages
        return packages

    def invalidate(self) -> None:
        """清空已安装包缓存与 registry 返回缓存。"""
        self._installed = None
        self._registry_payload = None

    def find_package(self, name: str) -> PackageInfo | None:
        """按包名、简称或导入路径查找已安装包。"""
        packages = self.installed()
        wanted = _canonical(name)
        if wanted in packages:
            return packages[wanted]
        for info in packages.values():
            candidates = {_canonical(info.dist), _canonical(info.name), _canonical(info.import_path.rsplit(".", 1)[-1])}
            candidates.update(_canonical(module) for module in info.provides_modules)
            if wanted in candidates:
                return info
        return None

    def dependents_of(self, dist: str) -> list[PackageInfo]:
        """列出直接依赖该包的已安装包，用于卸载前的反向依赖检查。

        优先采用 core 返回的 ``dependents`` 字段，缺失时按各已安装包声明的依赖包名自行推算。
        """
        target = _canonical(dist)
        result: dict[str, PackageInfo] = {}
        for info in self.installed().values():
            if _canonical(info.dist) == target:
                continue
            if any(_canonical(name) == target for name in info.dependents):
                result[_canonical(info.dist)] = info
                continue
            if any(_canonical(dep.dist) == target for dep in info.dependencies):
                result[_canonical(info.dist)] = info
        return list(result.values())

    def api_version(self) -> int | None:
        """已安装 core 的公开 API 版本。无法获取时返回 ``None``。

        优先读取 ``registry --json`` 中的 ``core.api_version``，缺失时通过实例解释器子进程读取
        ``akaribot.core.registry.CORE_API_VERSION``。
        """
        payload = self._registry_payload
        if payload is None:
            try:
                self.installed()
            except (CoreInvocationError, CliError):
                payload = None
            else:
                payload = self._registry_payload
        if isinstance(payload, Mapping):
            core = payload.get("core")
            if isinstance(core, Mapping):
                value = core.get("api_version")
                if isinstance(value, int):
                    return value
        code = "from akaribot.core.registry import CORE_API_VERSION as v; print(v)"
        try:
            proc = self._capture(self.python_argv("-c", code), timeout=30.0)
        except CliError:
            return None
        if proc.returncode != 0:
            return None
        try:
            return int((proc.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None

    def is_running(self) -> bool:
        """机器人是否在运行。

        以 ``<实例根目录>/.bot.lock`` 的排他锁是否被持有为准（``Paths.lock`` 的定义）。
        探测过程优先以 ``rb+`` 打开锁文件，失败时回退至 ``rb``。2 种模式均保留原有字节，确保运行中进程写入的内容完整。
        """
        lock = self.root / LOCK_FILENAME
        if not lock.exists():
            return False
        try:
            handle = lock.open("rb+")
        except OSError:
            try:
                handle = lock.open("rb")
            except OSError:
                return False
        with handle:
            if is_windows():
                import msvcrt

                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    return True
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                return False
            import fcntl

            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False

    def lock_path(self) -> Path:
        """返回实例级锁文件路径。"""
        return self.root / LOCK_FILENAME

    def run_state(self) -> RunState:
        """读取实例运行状态与持锁进程记录。

        运行与否以锁为准，进程号来自锁文件内容。缺少记录时状态仍为“运行中”，但无可用进程号供停止操作。
        """
        running = self.is_running()
        if not running:
            return RunState(running=False, detail=i18n.t("cli.run.state_stopped_detail", path=self.lock_path()))
        record = read_lock_record(self.lock_path())
        if record is None:
            return RunState(running=True, detail=i18n.t("cli.run.state_unmanaged_detail", path=self.lock_path()))
        return RunState(
            running=True,
            pid=record.pid,
            started_at=record.started_at,
            argv=record.argv,
            detail=i18n.t("cli.run.state_running_detail", path=self.lock_path()),
        )

    def stop_running(
        self,
        *,
        timeout: float = DEFAULT_STOP_TIMEOUT,
        reap_grace: float = DEFAULT_REAP_GRACE,
        control: ProcessControl | None = None,
    ) -> StopOutcome:
        """停止正在运行的实例。

        :param timeout: 等待主进程退出的秒数。
        :param reap_grace: 主进程退出后清理子进程的宽限秒数。
        :param control: 进程控制原语，默认使用系统实现。
        :return: 停止结果，实例未运行时视为成功。
        """
        state = self.run_state()
        if not state.running:
            return StopOutcome(True, i18n.t("cli.run.stop_not_running"), str(self.lock_path()))
        if state.pid is None:
            return StopOutcome(
                False,
                i18n.t("cli.run.stop_unmanaged"),
                i18n.t("cli.run.stop_unmanaged_detail", path=self.lock_path()),
            )
        return stop_process(
            pid=state.pid,
            running=self.is_running,
            timeout=timeout,
            reap_grace=reap_grace,
            control=control,
        )

    def spawn_detached(
        self,
        *args: str,
        log_path: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> DetachedRun:
        """脱离当前会话启动实例，进程信息由运行中的实例记录在锁文件中。

        进程自建会话，因此启动它的界面或终端退出后实例继续运行。控制权放在实例级锁与锁文件记录上，
        任何控制器都能重新接管。

        :param args: 传入 core ``run`` 入口的参数。
        :param log_path: 控制台输出的保存路径，默认为 ``<实例根目录>/logs/RunConsole_<日期>.log``。
        :param env: 额外的环境变量。
        :return: 启动结果，包含进程号与日志路径。
        """
        if not self.python_exists:
            raise CliError(i18n.t("cli.instance.python_missing", python=self.python))
        target = log_path or (self.root / "logs" / f"RunConsole_{datetime.now().strftime('%Y-%m-%d')}.log")
        target.parent.mkdir(parents=True, exist_ok=True)
        argv = self.core_argv("run", *args)
        environment = self.core_env(**(dict(env) if env else {}))
        with target.open("ab") as handle:
            try:
                process = subprocess.Popen(  # noqa: S603
                    argv,
                    cwd=str(self.root),
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    **detach_kwargs(),
                )
            except OSError as exc:
                raise CliError(i18n.t("cli.instance.exec_failed", argv0=argv[0], error=exc)) from exc
        return DetachedRun(pid=process.pid, log_path=target, argv=tuple(argv))

    def notify_package_change(self, action: str, dist: str) -> NotifyResult:
        """将安装或卸载事件通知运行中的机器人，触发热加载或热卸载。

        通过固定入口 ``python -m akaribot.core.entrypoints.rpc <remote> <dist>`` 调用 RPC 方法
        ``server.post_package_install`` / ``server.post_package_remove``，并解析返回的 JSON 以区分
        “未运行”“投递失败”“实例拒绝”“超时”。未运行时跳过。入口缺失或投递失败仅记录警告，
        安装结果不回滚，卸载方必须先检查 :attr:`NotifyResult.blocks_uninstall`。

        :param action: ``install`` 或 ``remove``。
        :param dist: 分发名。
        :return: 通知结果。
        """
        remote = {"install": "server.post_package_install", "remove": "server.post_package_remove"}.get(action)
        if remote is None:
            raise CliError(i18n.t("cli.instance.notify_unknown_action", action=action))
        operation = i18n.t(
            "cli.instance.notify_action_install" if action == "install" else "cli.instance.notify_action_remove"
        )
        if not self.is_running():
            return NotifyResult(False, False, i18n.t("cli.instance.notify_not_running"))
        try:
            proc = self.run_core_capture("rpc", remote, dist, timeout=None)
        except CliError as exc:
            return NotifyResult(True, False, i18n.t("cli.instance.notify_not_delivered", error=exc), "error")

        payload = _parse_notify_payload(proc.stdout)
        if payload is not None:
            status = str(payload.get("status") or "")
            detail = str(payload.get("detail") or "").strip()
            if status == "delivered" and proc.returncode == 0:
                return NotifyResult(True, True, i18n.t("cli.instance.notify_delivered", operation=operation), status)
            if status == "not_running":
                return NotifyResult(True, False, i18n.t("cli.instance.notify_server_absent", detail=detail), status)
            if status == "rejected":
                return NotifyResult(
                    True, False, i18n.t("cli.instance.notify_rejected", operation=operation, detail=detail), status
                )
            if status == "timeout":
                return NotifyResult(
                    True, False, i18n.t("cli.instance.notify_timeout", operation=operation, detail=detail), status
                )
            if status == "error":
                return NotifyResult(True, False, i18n.t("cli.instance.notify_not_delivered", error=detail), status)

        # 返回内容不可解析（core 版本过旧、入口缺失、进程被信号终止）时回退至退出码与 stderr 的既有解释。
        detail = self._explain_failure(proc, i18n.t("cli.instance.notify_failed", operation=operation))
        return NotifyResult(True, False, detail, "error")

    def _run(self, argv: list[str], **env: str) -> int:
        if not self.python_exists:
            raise CliError(i18n.t("cli.instance.python_missing", python=self.python))
        try:
            # 子进程按工作目录 cwd 解析默认 SQLite 等相对路径，因此将 cwd 设为实例根目录。
            completed = subprocess.run(  # noqa: S603
                argv,
                env=self.core_env(**env),
                cwd=str(self.root),
                check=False,
            )
        except OSError as exc:
            raise CliError(i18n.t("cli.instance.exec_failed", argv0=argv[0], error=exc)) from exc
        return completed.returncode

    def _capture(self, argv: list[str], *, timeout: float | None, **env: str) -> subprocess.CompletedProcess[str]:
        if not self.python_exists:
            raise CliError(i18n.t("cli.instance.python_missing", python=self.python))
        try:
            return subprocess.run(  # noqa: S603
                argv,
                env=self.core_env(**env),
                cwd=str(self.root),
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            seconds = f"{timeout:g}"
            raise CliError(i18n.t("cli.instance.timeout", seconds=seconds, command=" ".join(argv))) from exc
        except OSError as exc:
            raise CliError(i18n.t("cli.instance.exec_failed", argv0=argv[0], error=exc)) from exc

    @staticmethod
    def _explain_failure(proc: subprocess.CompletedProcess[str], prefix: str) -> str:
        return explain_process_failure(proc, prefix)


def explain_process_failure(proc: subprocess.CompletedProcess[str], prefix: str) -> str:
    """将 core 子进程的失败转换为操作提示，必要时附带 stderr 尾部。

    :param proc: 已完成的子进程。
    :param prefix: 面向用户的前缀，说明刚才执行的操作。
    :return: 完整的错误说明。
    """
    stderr = (proc.stderr or "").strip()
    if "akaribot.core.entrypoints" in stderr and "No module named" in stderr:
        return i18n.t("cli.instance.failure_core_entrypoint", prefix=prefix)
    if "No module named 'akaribot.core" in stderr or 'No module named "akaribot.core' in stderr:
        return i18n.t("cli.instance.failure_core_missing", prefix=prefix)
    if "No module named 'akaribot.testing" in stderr or 'No module named "akaribot.testing' in stderr:
        return i18n.t("cli.instance.failure_testing_missing", prefix=prefix)
    tail = "\n".join(stderr.splitlines()[-3:])
    return i18n.t(
        "cli.instance.failure_exit_code",
        prefix=prefix,
        code=proc.returncode,
        tail=tail or i18n.t("cli.instance.no_error_output"),
    )


def _canonical(name: str) -> str:
    return name.strip().lower().replace("_", "-").replace(".", "-")


def _iter_package_items(payload: Any) -> list[Mapping[str, Any]]:
    # 兼容顶层数组、`packages`/`entries`/`installed` 列表、`modules` 与 `adapters`
    # 分组，以及“包名到对象”的映射 4 种格式，core 仅需满足其中 1 项。
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping)]
    if not isinstance(payload, Mapping):
        return []
    items: list[Mapping[str, Any]] = []
    for key in ("packages", "entries", "installed", "items"):
        value = payload.get(key)
        if isinstance(value, Mapping):
            items.extend(_mapping_items(value))
        elif isinstance(value, list):
            items.extend(item for item in value if isinstance(item, Mapping))
    for key, kind in (("modules", "module"), ("adapters", "adapter")):
        value = payload.get(key)
        if isinstance(value, Mapping):
            for name, item in value.items():
                if isinstance(item, Mapping):
                    items.append({"kind": kind, "name": name, **item})
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping):
                    items.append({"kind": kind, **item})
    if not items and "dist" in payload:
        items.append(payload)
    return items


def _mapping_items(value: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    result: list[Mapping[str, Any]] = []
    for name, item in value.items():
        if isinstance(item, Mapping):
            result.append({"name": name, **item})
    return result


def find_instance_root(start: Path | None = None) -> Path | None:
    """定位实例根目录，优先读取环境变量 ``AKARI_INSTANCE_DIR``，否则从起点目录向上查找 ``akaribot.toml``。

    :param start: 起点目录，默认为当前工作目录。
    :return: 实例根目录，未找到时为 ``None``。
    """
    override = os.environ.get(INSTANCE_DIR_ENV)
    if override:
        candidate = Path(override).expanduser()
        if (candidate / INSTANCE_META_FILENAME).is_file():
            return candidate.resolve()
        return None
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / INSTANCE_META_FILENAME).is_file():
            return candidate
    return None


def registry_default_root() -> Path | None:
    """返回本机注册表中的默认实例根目录。注册表无记录或目录已失效时为 ``None``。

    注册表损坏或无法读取时同样返回 ``None``，避免损坏的注册表阻断实例解析。
    """
    from akaribot.cli.instances import InstanceRegistry

    try:
        registry = InstanceRegistry()
        name = registry.default_name()
        entry = registry.get(name) if name else None
    except Exception:  # noqa: BLE001 - 注册表不可用时按“无默认实例”处理。
        return None
    if entry is None or not entry.exists:
        return None
    return entry.root


def resolve_instance_root(start: Path | None = None) -> Path | None:
    """定位实例根目录并转换为绝对路径。未找到时为 ``None``。

    各页面数据源均通过该函数解析。子进程以实例根目录为 cwd 并将其写入 ``AKARI_INSTANCE_DIR``，
    因此必须转换为绝对路径，避免在子进程中重复拼接相对路径而失效。

    该函数同时识别 ``AKARI_INSTANCE_DIR``，避免在仓库根目录运行界面时误读其他实例的配置与日志。
    位于任何实例目录之外时，改用注册表中的默认实例。

    :param start: 查找起点，默认为当前工作目录。
    :return: 实例根目录绝对路径。未找到时为 ``None``。
    """
    found = find_instance_root(start)
    if found is not None:
        return found.resolve()
    return registry_default_root()


def default_instance_root() -> Path:
    """默认实例根目录。未定位到时回退至当前工作目录，供各页面数据源构造子进程使用。"""
    return resolve_instance_root() or Path.cwd().resolve()


def resolve_instance(
    path: Path | None = None, *, required: bool = True, python_override: Path | None = None
) -> Instance | None:
    """解析实例。

    :param path: 明确指定的实例根目录，省略时按环境变量与向上查找定位。
    :param required: 设为 ``False`` 时未找到返回 ``None``，设为 ``True`` 时抛出包含提示的异常。
    :param python_override: 覆盖默认解析的解释器路径，供测试使用。
    :return: 实例对象。
    :raises InstanceNotFound: 实例不存在且 ``required`` 为 ``True``。
    """
    if path is not None:
        root = Path(path).expanduser().resolve()
        if not (root / INSTANCE_META_FILENAME).is_file():
            if not required:
                return None
            raise InstanceNotFound(
                i18n.t(
                    "cli.instance.not_instance_root", path=root, meta=INSTANCE_META_FILENAME, hint=no_instance_hint()
                )
            )
        return Instance(root, python_override=python_override)
    override = os.environ.get(INSTANCE_DIR_ENV)
    root = find_instance_root()
    if root is None:
        if not required:
            return None
        if override:
            raise InstanceNotFound(
                i18n.t(
                    "cli.instance.not_instance_env", env=INSTANCE_DIR_ENV, path=override, meta=INSTANCE_META_FILENAME
                )
            )
        # 路径与环境变量均缺失时，直接返回完整诊断说明。
        raise InstanceNotFound(i18n.t("cli.error.not_instance"))
    return Instance(root, python_override=python_override)


def relative_venv_display(instance: Instance) -> str:
    """venv 路径的展示形式，托管模式显示相对路径，非托管模式显示当前解释器。"""
    if instance.managed:
        return instance.meta.venv
    return i18n.t("cli.instance.unmanaged_python", python=instance.python)
