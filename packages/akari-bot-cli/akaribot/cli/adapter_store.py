"""适配器实例配置扫描、registry 查询、节点状态查询与配置模板渲染。

供 ``akaribot adapter`` 与 ``akaribot doctor`` 共用。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import tomlkit

from akaribot.cli import i18n
from akaribot.cli.instance import INSTANCE_ID_PATTERN

if TYPE_CHECKING:
    RENAME_NOTE: str
    NOT_AN_INSTANCE_HINT: str

INSTANCE_ENV = "AKARI_INSTANCE_DIR"
CONFIG_ENV = "AKARI_CONFIG_PATH"
INSTANCE_META_FILE = "akaribot.toml"
CONFIG_DIR_NAME = "config"
ADAPTERS_DIR_NAME = "adapters"
DEFAULT_VENV_DIR = ".venv"
CORE_ENTRYPOINT_ROOT = "akaribot.core.entrypoints"
CORE_TIMEOUT_SECONDS = 120.0

PLACEHOLDER_PATTERN = re.compile(r"^<Replace me.*>$")
BOT_TABLE_PREFIX = "bot_"
SECRET_TABLE_SUFFIX = "_secret"

EXIT_FAILURE = 1

# 适配器包在 registry --json 中的 kind 取值。缺少 kind 时按 import_path 判定。
ADAPTER_KINDS = frozenset({"adapter", "adapters", "bot", "bot_adapter"})
MODULE_KINDS = frozenset({"module", "modules"})

# 适配器未声明 listen_fields 时，按字段名称识别监听项的候选集合（参见 _guess_listen_fields）。
LISTEN_FIELD_EXACT = ("host", "port", "listen", "listen_host", "listen_port", "bind", "addr", "address")
WILDCARD_HOSTS = frozenset({"", "*", "0.0.0.0", "::", "[::]", "::0"})
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})

_LAZY_TEXT_KEYS: dict[str, str] = {
    "RENAME_NOTE": "cli.adapter.instance.rename_note",
    "NOT_AN_INSTANCE_HINT": "cli.adapter.not_instance_hint",
}


def rename_note() -> str:
    """返回多实例重命名说明文案。"""
    return i18n.t(_LAZY_TEXT_KEYS["RENAME_NOTE"])


def not_an_instance_hint() -> str:
    """返回非实例目录时的操作提示文案。"""
    return i18n.t(_LAZY_TEXT_KEYS["NOT_AN_INSTANCE_HINT"])


def __getattr__(name: str) -> Any:
    key = _LAZY_TEXT_KEYS.get(name)
    if key is not None:
        return i18n.t(key)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class NotAnInstanceError(RuntimeError):
    """当前目录不在任何 AkariBot 实例内。"""


class CoreCallError(RuntimeError):
    """core 入口调用失败，或其输出无法解析。"""


class InstanceLike(Protocol):
    """命令依赖的最小实例协议。

    ``akaribot.cli.instance.Instance`` 满足该协议。该模块仅使用 ``root`` / ``meta`` / ``python`` 3 项。
    ``meta`` 既可以是映射（``akaribot.toml`` 的解析结果），也可以是包含同名属性的对象。
    """

    root: Path
    meta: Any

    @property
    def python(self) -> Path:
        """实例解释器。"""


@dataclass
class LocalInstance:
    """最小 ``Instance`` 实现。

    仅在 ``akaribot.cli.instance`` 尚不可用时作为备用实现，字段与协议一致。

    :param root: 实例根目录。
    :param meta: ``akaribot.toml`` 的解析结果。
    """

    root: Path
    meta: Mapping[str, Any] = field(default_factory=dict)

    @property
    def python(self) -> Path:
        """实例 venv 的解释器。``runtime.venv`` 为空或解释器缺失时，回退至系统 Python。"""
        venv_setting = meta_get(meta_get(self.meta, "runtime"), "venv")
        venv_dir = DEFAULT_VENV_DIR if venv_setting is None else str(venv_setting).strip()
        if not venv_dir:
            return system_python()
        candidate = Path(venv_dir).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        return venv_python(candidate)


def meta_get(container: Any, key: str) -> Any:
    """从映射或对象中读取一项配置。

    :param container: 映射或包含同名属性的对象。
    :param key: 键名或属性名。
    :return: 获取的值，容器为空或不存在该项时返回 ``None``。
    """
    if container is None:
        return None
    if isinstance(container, Mapping):
        return container.get(key)
    return getattr(container, key, None)


def venv_python(venv_dir: Path) -> Path:
    """由 venv 目录推导解释器路径。

    :param venv_dir: venv 目录。
    :return: venv 目录下的解释器路径，未找到时回退至系统 Python。
    """
    candidates = (venv_dir / "bin" / "python", venv_dir / "Scripts" / "python.exe")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return system_python()


def read_instance_meta(root: Path) -> dict[str, Any]:
    """读取实例的 ``akaribot.toml``。

    :param root: 实例根目录。
    :return: 解析结果，文件缺失或损坏时返回空映射。
    """
    path = root / INSTANCE_META_FILE
    if not path.is_file():
        return {}
    try:
        return dict(tomlkit.parse(path.read_text(encoding="utf-8")).unwrap())
    except (OSError, ValueError):
        return {}


def config_root(instance: InstanceLike) -> Path:
    """获取实例的配置根目录，优先采用 ``AKARI_CONFIG_PATH``。

    :param instance: 目标实例。
    :return: 配置根目录。
    """
    override = os.environ.get(CONFIG_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(instance.root) / CONFIG_DIR_NAME


def instance_module() -> Any | None:
    """获取 ``akaribot.cli.instance`` 模块。

    :return: 模块对象，该模块不可用时返回 ``None``。
    """
    try:
        return __import__("akaribot.cli.instance", fromlist=["Instance"])
    except ImportError:
        return None


def system_python() -> Path:
    """解析非托管模式所用的系统 Python。

    Nuitka onefile 打包后 ``sys.executable`` 指向 CLI 可执行文件自身，因此禁止直接使用该路径。优先复用
    ``akaribot.cli.instance.system_python``，该模块不可用时回退至当前模块的等价实现。

    :return: 解释器绝对路径。
    """
    module = instance_module()
    resolver = getattr(module, "system_python", None) if module is not None else None
    if callable(resolver):
        return Path(resolver())
    import shutil as _shutil

    for name in ("python3", "python"):
        found = _shutil.which(name)
        if found:
            return Path(found)
    raise RuntimeError(i18n.t("cli.adapter.system_python_missing"))


def find_instance_root(start: Path | None = None) -> Path | None:
    """定位实例根目录。

    优先调用 ``akaribot.cli.instance.find_instance_root`` 以确保发现规则一致。该模块缺失时启用
    备用实现，若 ``AKARI_INSTANCE_DIR`` 指向包含 ``akaribot.toml`` 的目录则直接采用，否则从 ``start`` 起
    逐级向上查找 ``akaribot.toml``。

    :param start: 起始目录，默认为当前工作目录。
    :return: 实例根目录，未找到时返回 ``None``。
    """
    module = instance_module()
    finder = getattr(module, "find_instance_root", None) if module is not None else None
    if callable(finder):
        try:
            found = finder(start) if start is not None else finder()
        except TypeError:
            found = None
        if found is not None:
            return Path(found).resolve()
    override = os.environ.get(INSTANCE_ENV, "").strip()
    if override:
        candidate = Path(override).expanduser()
        return candidate.resolve() if (candidate / INSTANCE_META_FILE).is_file() else None
    current = (start or Path.cwd()).expanduser()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / INSTANCE_META_FILE).is_file():
            return candidate.resolve()
    return None


def _colleague_instance(root: Path) -> InstanceLike | None:
    module = instance_module()
    if module is None:
        return None
    for factory_name in ("resolve_instance", "load_instance", "discover_instance"):
        factory = getattr(module, factory_name, None)
        if not callable(factory):
            continue
        try:
            candidate = factory(root)
        except TypeError:
            continue
        except Exception:
            # 外部模块实现的入口可能抛出自身异常类型。此处仅负责定位，失败时回退至内置实例对象。
            break
        if candidate is not None:
            return candidate
    instance_cls = getattr(module, "Instance", None)
    if instance_cls is None:
        return None
    try:
        return instance_cls(root)
    except TypeError:
        return None


def load_instance(start: Path | None = None) -> InstanceLike:
    """定位当前实例。

    :param start: 起始目录，默认为当前工作目录。
    :raises NotAnInstanceError: 未找到实例根目录。
    :return: 满足 :class:`InstanceLike` 的实例对象。
    """
    root = find_instance_root(start)
    if root is None:
        raise NotAnInstanceError(i18n.t("cli.adapter.not_instance", start=start or Path.cwd(), meta=INSTANCE_META_FILE))
    colleague = _colleague_instance(root)
    if colleague is not None:
        return colleague
    return LocalInstance(root=root, meta=read_instance_meta(root))


def instance_python(instance: InstanceLike) -> Path:
    """获取实例解释器。

    :param instance: 目标实例。
    :return: 解释器路径，实例未提供可用解释器时回退至系统 Python。
    """
    try:
        candidate = Path(instance.python)
    except (AttributeError, TypeError, ValueError, OSError):
        candidate = system_python()
    return candidate if candidate.exists() else system_python()


@dataclass(frozen=True)
class CoreCall:
    """一次 core 入口子进程调用的结果。

    :param argv: 实际执行的命令行。
    :param returncode: 退出码。
    :param stdout: 标准输出。
    :param stderr: 标准错误。
    """

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def command(self) -> str:
        """命令行的可读形式。"""
        return " ".join(self.argv)

    def failure_reason(self) -> str:
        """调用失败时的简短原因。"""
        detail = (self.stderr or self.stdout).strip().splitlines()
        summary = detail[-1] if detail else i18n.t("cli.common.no_output")
        return i18n.t("cli.adapter.core_exit_reason", code=self.returncode, summary=summary)

    def json(self) -> Any:
        """解析标准输出中的 JSON。

        :raises CoreCallError: 退出码非零或输出不是有效的 JSON。
        :return: 解析结果。
        """
        if self.returncode != 0:
            raise CoreCallError(i18n.t("cli.adapter.core_failed", command=self.command, reason=self.failure_reason()))
        try:
            return json.loads(self.stdout or "null")
        except ValueError as error:
            snippet = (self.stdout or "").strip().replace("\n", " ")[:200]
            raise CoreCallError(
                i18n.t("cli.adapter.core_not_json", command=self.command, snippet=snippet, error=error)
            ) from error


def spawn_core(instance: InstanceLike, *args: str, timeout: float = CORE_TIMEOUT_SECONDS) -> CoreCall:
    """以实例解释器执行 core 入口并捕获输出。

    ``args`` 的第一项是入口模块名称，其余为它的命令行参数，例如
    ``spawn_core(instance, "config", "schema", "--table", "bot_telegram", "--json")`` 对应
    ``<解释器> -m akaribot.core.entrypoints.config schema --table bot_telegram --json``。

    启动逻辑以实例对象为准。``akaribot.cli.instance.Instance`` 提供 ``run_core_capture``，解释器、
    环境变量与编码均由其控制。仅当该方法缺失时自行启动子进程（``run_core`` 仅返回退出码，无法获取
    ``--json`` 输出）。

    :param instance: 目标实例。
    :param args: 入口模块名称与其命令行参数。
    :param timeout: 超时秒数，超时按调用失败处理。
    :raises CoreCallError: 解释器无法启动、调用超时或实例对象返回错误。
    :return: 调用结果。
    """
    entrypoint, *rest = args
    capture = getattr(instance, "run_core_capture", None)
    if callable(capture):
        try:
            completed = capture(entrypoint, *rest, timeout=timeout)
        except TypeError:
            completed = None
        except Exception as error:
            raise CoreCallError(i18n.t("cli.adapter.core_call_failed", entrypoint=entrypoint, error=error)) from error
        if completed is not None:
            return CoreCall(
                tuple(str(item) for item in completed.args),
                completed.returncode,
                completed.stdout or "",
                completed.stderr or "",
            )
    argv = [str(instance_python(instance)), "-m", f"{CORE_ENTRYPOINT_ROOT}.{entrypoint}", *rest]
    env = dict(os.environ)
    env[INSTANCE_ENV] = str(instance.root)
    try:
        completed = subprocess.run(
            argv,
            cwd=str(instance.root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise CoreCallError(
            i18n.t("cli.adapter.core_timeout", entrypoint=entrypoint, seconds=f"{timeout:.0f}")
        ) from error
    except OSError as error:
        raise CoreCallError(i18n.t("cli.adapter.python_start_failed", python=argv[0], error=error)) from error
    return CoreCall(tuple(argv), completed.returncode, completed.stdout or "", completed.stderr or "")


@dataclass(frozen=True)
class InstalledAdapter:
    """一个已安装的适配器包。

    :param name: entry point 名称，即命令中的平台名称，例如 ``telegram``。
    :param dist: 包名。
    :param version: 已安装版本。
    :param import_path: 导入路径。
    :param config_table: 基础配置表名，例如 ``bot_telegram``，registry 未提供时为空。
    :param platform_name: 平台展示名称，例如 ``Telegram``，registry 未提供时为空。
    :param credential_fields: manifest 声明的登录信息字段，供重复登录信息检查使用。
    :param listen_fields: manifest 声明的监听字段，供端口冲突检查使用。
    """

    name: str
    dist: str = ""
    version: str = ""
    import_path: str = ""
    config_table: str = ""
    platform_name: str = ""
    credential_fields: tuple[str, ...] = ()
    listen_fields: tuple[str, ...] = ()

    @property
    def base_table(self) -> str:
        """基础配置表名。registry 未提供 ``config_table`` 时按 ``bot_<平台>`` 约定推导。"""
        return self.config_table or f"{BOT_TABLE_PREFIX}{self.name}"

    @property
    def inferred_platform_name(self) -> bool:
        """平台展示名称是否为推断值。"""
        return not self.platform_name

    @property
    def display_name(self) -> str:
        """平台展示名称。registry 未提供时按平台名称首字母大写推断。"""
        return self.platform_name or self.name.capitalize()


@dataclass(frozen=True)
class AdapterRegistry:
    """已安装适配器清单及其可用性。

    :param adapters: 平台名称到已安装适配器的映射。
    :param available: ``registry --json`` 是否可用。
    :param note: 清单不可用的原因或结构补充说明。
    """

    adapters: Mapping[str, InstalledAdapter] = field(default_factory=dict)
    available: bool = False
    note: str = ""


def _unwrap_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        try:
            return dict(value.unwrap())
        except AttributeError:
            return {str(key): item for key, item in value.items()}
    return {}


def _iter_package_entries(payload: Any) -> list[tuple[Mapping[str, Any], str]]:
    # 兼容条目列表、`{"packages"|"adapters"|...: [...]}`、`{名称: 条目}` 3 种包装格式。
    if isinstance(payload, Mapping):
        for key in ("packages", "adapters", "installed", "entries", "items", "registry"):
            value = payload.get(key)
            if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                hint = key[:-1] if key.endswith("s") else key
                return [(item, hint) for item in value if isinstance(item, Mapping)]
        loose = [(value, "") for value in payload.values() if isinstance(value, Mapping)]
        if loose and all("name" in entry or "dist" in entry or "dist_name" in entry for entry, _ in loose):
            return loose
        return []
    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes)):
        return [(item, "") for item in payload if isinstance(item, Mapping)]
    return []


def _string_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Sequence):
        return tuple(str(item) for item in value)
    return ()


def _parse_installed_adapter(entry: Mapping[str, Any], hint: str = "") -> InstalledAdapter | None:
    # 条目可采用扁平结构，也可以将 manifest 字段嵌套于 `manifest` 下，2 种结构均受支持。
    manifest = entry.get("manifest")
    manifest = manifest if isinstance(manifest, Mapping) else {}
    name = str(entry.get("name") or entry.get("stem") or "").strip()
    if not name:
        return None
    kind = str(entry.get("kind") or hint or "").strip().lower()
    import_path = str(entry.get("import_path") or "").strip()
    if kind in MODULE_KINDS:
        return None
    if kind not in ADAPTER_KINDS and ".adapters." not in import_path:
        return None
    return InstalledAdapter(
        name=name,
        dist=str(entry.get("dist") or entry.get("dist_name") or ""),
        version=str(entry.get("version") or ""),
        import_path=import_path,
        config_table=str(entry.get("config_table") or manifest.get("config_table") or ""),
        platform_name=str(entry.get("platform_name") or manifest.get("platform_name") or ""),
        credential_fields=_string_tuple(entry.get("credential_fields") or manifest.get("credential_fields")),
        listen_fields=_string_tuple(entry.get("listen_fields") or manifest.get("listen_fields")),
    )


def fetch_adapters(instance: InstanceLike) -> AdapterRegistry:
    """向 core 查询当前实例已安装的适配器。

    :param instance: 目标实例。
    :return: 已安装适配器清单，入口不可用时 ``available`` 为 ``False`` 并附带失败原因。
    """
    try:
        call = spawn_core(instance, "registry", "--json")
    except CoreCallError as error:
        return AdapterRegistry(note=str(error))
    if call.returncode != 0:
        return AdapterRegistry(note=f"{call.command} {call.failure_reason()}")
    try:
        payload = call.json()
    except CoreCallError as error:
        return AdapterRegistry(note=str(error))
    adapters: dict[str, InstalledAdapter] = {}
    undetermined = 0
    for entry, hint in _iter_package_entries(payload):
        adapter = _parse_installed_adapter(entry, hint)
        if adapter is None:
            kind = str(entry.get("kind") or hint or "").strip().lower()
            if kind not in MODULE_KINDS:
                undetermined += 1
            continue
        adapters[adapter.name] = adapter
    note = ""
    if undetermined:
        note = i18n.t("cli.adapter.registry_undetermined", count=undetermined)
    return AdapterRegistry(adapters=adapters, available=True, note=note)


@dataclass(frozen=True)
class AdapterInstanceConfig:
    """一个适配器实例的配置。

    :param path: 配置文件路径。
    :param table: 非密钥表名，例如 ``bot_telegram-alt``。
    :param platform: 平台名称（entry point 名称），例如 ``telegram``。
    :param instance_id: 实例 ID，默认实例为空字符串。
    :param values: 非密钥表的键值。
    :param secrets: 密钥表的键值。
    :param legacy_layout: 配置是否来自尚未迁移的扁平布局。
    """

    path: Path
    table: str
    platform: str
    instance_id: str
    values: Mapping[str, Any]
    secrets: Mapping[str, Any]
    legacy_layout: bool = False

    @property
    def secret_table(self) -> str:
        """密钥表表名。"""
        return f"{self.table}{SECRET_TABLE_SUFFIX}"

    @property
    def enable(self) -> bool | None:
        """实例的 ``enable``。键缺失时直接返回 ``None`` 并视为未启用，跳过默认值回退。"""
        value = self.values.get("enable")
        return None if value is None else bool(value)

    @property
    def enabled(self) -> bool:
        """实例是否已启用。"""
        return bool(self.values.get("enable"))

    @property
    def instance_id_valid(self) -> bool:
        """实例 ID 是否符合 ``[a-z0-9_]{1,24}``。"""
        return not self.instance_id or bool(INSTANCE_ID_PATTERN.fullmatch(self.instance_id))


@dataclass(frozen=True)
class AdapterScan:
    """一次适配器配置扫描的结果。

    :param instances: 识别到的实例配置。
    :param errors: 无法解析的文件及原因。
    :param legacy_layout: 是否使用了扁平布局回退。
    """

    instances: tuple[AdapterInstanceConfig, ...] = ()
    errors: tuple[str, ...] = ()
    legacy_layout: bool = False


def parse_bot_table(table: str) -> tuple[str, str] | None:
    """由表名解析平台名称与实例 ID。

    平台名称不包含 ``-``（由 CI 检查），因此首个 ``-`` 之后即实例 ID。

    :param table: 表名，例如 ``bot_telegram`` / ``bot_telegram-alt``。
    :return: 包含平台名称与实例 ID 的二元组，非 ``bot_`` 表时返回 ``None``。
    """
    if not table.startswith(BOT_TABLE_PREFIX):
        return None
    rest = table[len(BOT_TABLE_PREFIX) :]
    platform, separator, instance_id = rest.partition("-")
    if not platform:
        return None
    return platform, instance_id if separator else ""


def _adapter_config_files(root: Path) -> list[tuple[Path, bool]]:
    found: list[tuple[Path, bool]] = []
    layered = root / ADAPTERS_DIR_NAME
    if layered.is_dir():
        found.extend((path, False) for path in sorted(layered.glob("*.toml")) if path.is_file())
    if root.is_dir():
        found.extend((path, True) for path in sorted(root.glob(f"{BOT_TABLE_PREFIX}*.toml")) if path.is_file())
    return found


def _read_adapter_config(path: Path, *, legacy_layout: bool) -> tuple[list[AdapterInstanceConfig], str | None]:
    try:
        document = tomlkit.parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [], i18n.t("cli.adapter.config_parse_failed", path=path, error=error)
    plain: dict[str, Mapping[str, Any]] = {}
    secrets: dict[str, Mapping[str, Any]] = {}
    for key, value in document.items():
        name = str(key)
        if not isinstance(value, Mapping) or not name.startswith(BOT_TABLE_PREFIX):
            continue
        if name.endswith(SECRET_TABLE_SUFFIX):
            secrets[name[: -len(SECRET_TABLE_SUFFIX)]] = _unwrap_mapping(value)
        else:
            plain[name] = _unwrap_mapping(value)
    instances: list[AdapterInstanceConfig] = []
    # 密钥表可能单独成表，因此先按非密钥表创建实例，再补充仅有密钥表的条目。
    for table in list(plain) + [table for table in secrets if table not in plain]:
        parsed = parse_bot_table(table)
        if parsed is None:
            continue
        platform, instance_id = parsed
        instances.append(
            AdapterInstanceConfig(
                path=path,
                table=table,
                platform=platform,
                instance_id=instance_id,
                values=plain.get(table, {}),
                secrets=secrets.get(table, {}),
                legacy_layout=legacy_layout,
            )
        )
    return instances, None


def scan_adapter_instances(instance: InstanceLike) -> AdapterScan:
    """扫描实例目录下的全部适配器实例配置。

    :param instance: 目标实例。
    :return: 扫描结果。
    """
    root = config_root(instance)
    instances: list[AdapterInstanceConfig] = []
    errors: list[str] = []
    legacy = False
    seen: set[str] = set()
    for path, is_legacy in _adapter_config_files(root):
        found, error = _read_adapter_config(path, legacy_layout=is_legacy)
        if error:
            errors.append(error)
        for item in found:
            if item.table in seen:
                continue
            seen.add(item.table)
            instances.append(item)
        if found and is_legacy:
            legacy = True
    instances.sort(key=lambda item: (item.platform, item.instance_id))
    return AdapterScan(instances=tuple(instances), errors=tuple(errors), legacy_layout=legacy)


def resolve_client_name(platform_display: str, instance_id: str) -> str:
    """按平台名称与实例 ID 拼接 ``client_name``。

    :param platform_display: 平台展示名称，例如 ``Telegram``。
    :param instance_id: 实例 ID，默认实例为空字符串。
    :return: ``client_name``，例如 ``Telegram-alt``。
    """
    return platform_display if not instance_id else f"{platform_display}-{instance_id}"


def client_name_for(config: AdapterInstanceConfig, registry: AdapterRegistry) -> tuple[str, bool]:
    """获取实例的 ``client_name``。

    :param config: 实例配置。
    :param registry: 已安装适配器清单。
    :return: 包含 ``client_name`` 及展示名称是否为推断值的二元组。
    """
    adapter = registry.adapters.get(config.platform)
    if adapter is not None:
        return resolve_client_name(adapter.display_name, config.instance_id), adapter.inferred_platform_name
    return resolve_client_name(config.platform.capitalize(), config.instance_id), True


@dataclass(frozen=True)
class ListenEndpoint:
    """实例声明的一处监听地址。

    :param host: 主机部分。
    :param port: 端口，未指定时为 ``None``。
    :param raw: 配置中的原始值。
    :param local: 是否为本机监听。包含协议前缀的地址属于外连目标（例如 milky 的 ``qq_host``），冲突比对时自动忽略。
    """

    host: str
    port: int | None
    raw: str
    local: bool = True

    def display(self) -> str:
        """可读的地址形式。"""
        if not self.local or self.port is None:
            return self.raw or self.host
        return f"{self.host or '*'}:{self.port}"


def _coerce_port(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    return int(text) if text.isdigit() else None


def _split_host_port(raw: str) -> tuple[str, int | None]:
    text = raw.strip()
    if not text:
        return "", None
    if text.startswith("["):
        host, _, tail = text.partition("]")
        port = _coerce_port(tail.lstrip(":"))
        return host.lstrip("["), port
    head, separator, tail = text.rpartition(":")
    if separator and tail.isdigit():
        return head, int(tail)
    return text, None


def _endpoint_from_value(value: Any) -> ListenEndpoint:
    raw = "" if value is None else str(value).strip()
    if "://" in raw:
        authority = raw.split("://", 1)[1].split("/", 1)[0]
        host, port = _split_host_port(authority)
        return ListenEndpoint(host=host, port=port, raw=raw, local=False)
    host, port = _split_host_port(raw)
    return ListenEndpoint(host=host, port=port, raw=raw, local=True)


def _guess_listen_fields(values: Mapping[str, Any]) -> tuple[str, ...]:
    # 当前内置适配器的 manifest 均未声明 `listen_fields`，端口检查按字段名称匹配。
    # 匹配规则覆盖 `web_host`、`web_port` 与 `qq_host` 等监听字段。
    names: list[str] = []
    for key in values:
        lowered = str(key).lower()
        if lowered in LISTEN_FIELD_EXACT or lowered.endswith(("_host", "_port")):
            names.append(str(key))
    return tuple(names)


def listen_endpoints(values: Mapping[str, Any], declared: Iterable[str] = ()) -> list[ListenEndpoint]:
    """解析实例声明的监听地址。

    ``<前缀>_host`` 与 ``<前缀>_port`` 成对合并为 ``host:port``。仅有 ``_host`` 时按 ``host:port``
    字面量解析（onebot 的 ``qq_host`` 即此形式）。

    :param values: 非密钥表的键值。
    :param declared: 适配器 manifest 声明的监听字段，为空时按字段名称推断。
    :return: 端点列表。
    """
    declared_names = [str(name) for name in declared]
    fields = declared_names or list(_guess_listen_fields(values))
    pairs: dict[str, dict[str, Any]] = defaultdict(dict)
    singles: list[Any] = []
    for name in fields:
        if name not in values:
            continue
        if name.endswith("_port"):
            pairs[name[: -len("_port")]]["port"] = values[name]
        elif name.endswith("_host"):
            pairs[name[: -len("_host")]]["host"] = values[name]
        else:
            singles.append(values[name])
    endpoints: list[ListenEndpoint] = []
    for prefix in sorted(pairs):
        pair = pairs[prefix]
        host = pair.get("host")
        port = pair.get("port")
        if port is None:
            endpoints.append(_endpoint_from_value(host))
            continue
        endpoints.append(
            ListenEndpoint(
                host=str(host).strip() if host is not None else "*",
                port=_coerce_port(port),
                raw=f"{host}:{port}",
                local=True,
            )
        )
    endpoints.extend(_endpoint_from_value(value) for value in singles)
    return endpoints


def hosts_overlap(first: str, second: str) -> bool:
    """判断 2 个监听主机是否可能争用同一端口。

    :param first: 第一个主机。
    :param second: 第二个主机。
    :return: 通配地址、回环地址或同名地址视为重叠。
    """
    left = first.strip().lower()
    right = second.strip().lower()
    if left in WILDCARD_HOSTS or right in WILDCARD_HOSTS:
        return True
    if left in LOOPBACK_HOSTS and right in LOOPBACK_HOSTS:
        return True
    return left == right


def is_placeholder(value: Any) -> bool:
    """判断取值是否为 ``<Replace me ...>`` 占位符。

    :param value: 配置值。
    :return: 是占位符时为 ``True``。
    """
    return isinstance(value, str) and bool(PLACEHOLDER_PATTERN.match(value.strip()))


@dataclass(frozen=True)
class SchemaField:
    """``config schema --json`` 返回的一个配置项。

    :param key: 键名。
    :param type_name: 类型名称，例如 ``str`` / ``(str, int)`` / ``list``。
    :param default: 模板默认值，无默认值时为 ``None``。
    :param secret: 是否属于密钥表。
    :param comment: i18n 注释。
    :param placeholder: 该键在模板中是否为待填写占位符。
    :param placeholder_text: 模板中的占位符原文（例如 ``<Replace me with str value>``）。
    """

    key: str
    type_name: str = ""
    default: Any = None
    secret: bool = False
    comment: str = ""
    placeholder: bool = False
    placeholder_text: str = ""

    def initial_value(self) -> Any:
        """生成文件时该键应写入的值。

        ``enable`` 一律明确写入 ``false``。实例文件的 ``enable`` 不回退至基础配置表，新实例必须手动确认后
        自行启用，避免新建实例文件后直接上线机器人。

        :return: 写入值。
        """
        if self.key == "enable":
            return False
        if self.placeholder or self.default is None:
            return self.placeholder_text or "<Replace me>"
        return self.default

    def needs_filling(self) -> bool:
        """该键是否需要手动填写。"""
        return self.key != "enable" and (self.placeholder or self.default is None)


def _normalize_type_name(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Sequence):
        return "(" + ", ".join(str(item) for item in value) + ")"
    if isinstance(value, type):
        return value.__name__
    return ""


def _parse_schema_field(entry: Mapping[str, Any]) -> SchemaField | None:
    key = str(entry.get("key") or entry.get("name") or "").strip()
    if not key:
        return None
    value = entry.get("value")
    raw_type = entry.get("type", entry.get("cfg_type"))
    default = entry.get("default")
    type_name = _normalize_type_name(raw_type) or _normalize_type_name(type(default))
    if isinstance(value, str) and PLACEHOLDER_PATTERN.match(value.strip()):
        placeholder, placeholder_text = True, value.strip()
    else:
        placeholder, placeholder_text = bool(entry.get("is_placeholder")), ""
    return SchemaField(
        key=key,
        type_name=type_name,
        default=default,
        secret=bool(entry.get("secret")),
        comment=str(entry.get("comment") or "").strip(),
        placeholder=placeholder,
        placeholder_text=placeholder_text,
    )


def fetch_schema(instance: InstanceLike, table: str) -> list[SchemaField]:
    """获取某个基础配置表的配置模板。

    :param instance: 目标实例。
    :param table: 基础配置表名，例如 ``bot_telegram``。
    :raises CoreCallError: 入口不可用或输出无法解析。
    :return: 配置项列表，顺序即模板声明顺序。
    """
    call = spawn_core(instance, "config", "schema", "--table", table, "--json")
    payload = call.json()
    if isinstance(payload, Mapping):
        raw_entries: Any = None
        for key in ("fields", "schema", "keys", "items"):
            candidate = payload.get(key)
            if isinstance(candidate, Sequence) and not isinstance(candidate, (str, bytes)):
                raw_entries = candidate
                break
        if raw_entries is None:
            raw_entries = [{"key": key, **value} for key, value in payload.items() if isinstance(value, Mapping)]
    else:
        raw_entries = payload
    if not isinstance(raw_entries, Sequence) or isinstance(raw_entries, (str, bytes)):
        raise CoreCallError(
            i18n.t("cli.adapter.core_payload_unrecognized", command=call.command, payload=str(payload)[:200])
        )
    fields = [field for entry in raw_entries if isinstance(entry, Mapping) and (field := _parse_schema_field(entry))]
    return fields


def _placeholder_for(type_name: str) -> str:
    return f"<Replace me with {type_name} value>" if type_name else "<Replace me>"


def render_instance_config(
    fields: Sequence[SchemaField], table: str, secret_table: str, header_lines: Sequence[str] = ()
) -> str:
    """按配置模板生成实例配置文件的内容。

    :param fields: 配置项清单，顺序即文件中的书写顺序。
    :param table: 非密钥表名，例如 ``bot_telegram-alt``。
    :param secret_table: 密钥表名，例如 ``bot_telegram-alt_secret``。
    :param header_lines: 复用自基础配置表文件的文件头注释行。
    :return: TOML 文本。
    """
    plain_fields = [item for item in fields if not item.secret and item.key != "enable"]
    secret_fields = [item for item in fields if item.secret]
    document = tomlkit.document()
    plain = tomlkit.table()
    # enable 放在非密钥表首位，与 core 的模板声明顺序一致，模板缺失该项时明确补充 false。
    plain["enable"] = False
    enable_comment = next((item.comment for item in fields if item.key == "enable"), "")
    if enable_comment:
        plain.item("enable").comment(enable_comment)
    for item in plain_fields:
        plain[item.key] = item.initial_value()
        if item.comment:
            plain.item(item.key).comment(item.comment)
    document[table] = plain
    if secret_fields:
        secret = tomlkit.table()
        for item in secret_fields:
            secret[item.key] = item.initial_value()
            if item.comment:
                secret.item(item.key).comment(item.comment)
        document[secret_table] = secret
    header = "".join(f"{line.rstrip()}\n" for line in header_lines)
    return f"{header}{tomlkit.dumps(document)}"


def _read_header_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            break
        lines.append(line)
    return lines


def base_config_path(instance: InstanceLike, base_table: str) -> Path:
    """基础配置表配置文件的路径。

    core 的 ``CFGManager.load()`` 仅扫描 ``config/*.toml``，写入 ``config/adapters/`` 的配置表对 core
    不可见，因此每个配置表采用独立文件的扁平布局。写入一律保存在 ``config/`` 根目录，读取同时兼容扁平与分层 2 种布局。

    :param instance: 目标实例。
    :param base_table: 基础配置表名，例如 ``bot_telegram``。
    :return: 配置文件路径。
    """
    return config_root(instance) / f"{base_table}.toml"


def base_table_stem(base_table: str) -> str:
    """将基础配置表名转换为文件名主干，例如 ``bot_telegram`` 对应 ``telegram``。

    :param base_table: 基础配置表名。
    :return: 文件名主干。
    """
    return base_table[len(BOT_TABLE_PREFIX) :] if base_table.startswith(BOT_TABLE_PREFIX) else base_table


def base_header_lines(instance: InstanceLike, base_table: str) -> list[str]:
    """获取基础配置表文件的文件头注释，供新实例文件复用。

    优先读取分层布局，文件不存在时回退至扁平的 ``config/bot_<平台>.toml``。

    :param instance: 目标实例。
    :param base_table: 基础配置表名。
    :return: 注释行，2 处均不存在时为空列表。
    """
    root = config_root(instance)
    stem = base_table_stem(base_table)
    lines = _read_header_lines(root / ADAPTERS_DIR_NAME / f"{stem}.toml")
    if lines:
        return lines
    return _read_header_lines(root / f"{BOT_TABLE_PREFIX}{stem}.toml")


def fetch_peers(
    instance: InstanceLike,
    *,
    spawn: Callable[..., CoreCall] = spawn_core,
) -> dict[str, Any]:
    """通过 core 入口查询 JobQueue 节点连接状态快照。

    :param instance: 目标实例对象。
    :param spawn: core 入口调用函数，测试可注入。
    :return: 包含 ``peers``、``available`` 与 ``note`` 的字典。
    """
    try:
        call = spawn(instance, "peers", "--json")
    except CoreCallError as error:
        return {"peers": [], "available": False, "note": str(error)}
    if call.returncode != 0:
        lines = [line.strip() for line in (call.stderr or call.stdout or "").splitlines() if line.strip()]
        detail = lines[-1] if lines else i18n.t("cli.adapter.core_exit_code", code=call.returncode)
        return {"peers": [], "available": False, "note": detail}
    text = (call.stdout or "").strip()
    if not text:
        return {
            "peers": [],
            "available": False,
            "note": i18n.t("cli.adapter.peers.parse_failed", error=i18n.t("cli.common.no_output")),
        }
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        return {
            "peers": [],
            "available": False,
            "note": i18n.t("cli.adapter.peers.parse_failed", error=error),
        }
    if not isinstance(payload, Mapping):
        return {
            "peers": [],
            "available": False,
            "note": i18n.t("cli.adapter.peers.parse_failed", error=i18n.t("cli.common.json_not_object")),
        }
    return dict(payload)


def remove_instance_config(config: AdapterInstanceConfig) -> bool:
    """移除一个实例的配置。

    文件中若还包含其他配置表，仅移除该实例的配置表，否则删除整个文件。

    :param config: 目标实例配置。
    :raises OSError: 文件读写失败。
    :raises ValueError: 文件内容不是有效的 TOML。
    :return: 是否删除了整个文件。
    """
    document = tomlkit.parse(config.path.read_text(encoding="utf-8"))
    keys = (config.table, config.secret_table)
    remaining = [str(key) for key in document.keys() if str(key) not in keys]
    if not remaining:
        config.path.unlink()
        return True
    for key in keys:
        if key in document:
            del document[key]
    config.path.write_text(tomlkit.dumps(document), encoding="utf-8")
    return False
