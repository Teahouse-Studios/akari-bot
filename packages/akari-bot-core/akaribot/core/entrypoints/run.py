"""机器人守护进程入口。

``python -m akaribot.core.entrypoints.run`` 与 ``python bot.py`` 等价，用于配置 BotDaemon 日志与获取实例级锁，
并在初始化前阶段（``pre-init``）子进程中完成配置与数据库准备，再按配置启动各适配器进程与 Server 进程。
仓库根目录的 ``bot.py`` 是仅转发至该模块的兼容实现。

实例根目录取决于 ``AKARI_INSTANCE_DIR``，未设置时使用进程当前工作目录（参见 :class:`akaribot.core.paths.Paths`）。
锁文件、i18n 缓存与 ``.env`` 因此均跟随实例目录，进程可从任意目录启动。
CLI 通过子进程调用该模块，参见 ``akaribot.cli.instance.Instance.run_core``。
"""

from akaribot.core.environment import check_python_version  # skipcq

check_python_version()  # noqa

from akaribot.core.constants import config_path, config_filename, tests_path  # skipcq

import _thread
import asyncio
import importlib
import json
import multiprocessing
import os
import shutil
import signal
import sys
import threading
import time
import traceback
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from multiprocessing.process import BaseProcess
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from loguru import logger

from akaribot.core.constants import CONFIG_READONLY_ENV, ascii_art, logs_path  # skipcq
from akaribot.core.paths import Paths  # skipcq
from akaribot.core.registry import PackageRegistry  # skipcq


# 仓库根目录环境变量。取值必须与 `akaribot.testing.runner.REPO_ROOT_ENV` 一致，仓库根目录下的 `tester.py` 会设置该变量。
REPO_ROOT_ENV = "AKARI_REPO_ROOT"

# 实例级锁文件名。必须与 `akaribot.cli.instance.LOCK_FILENAME` 一致，CLI 的 `is_running()` 据此检查。
LOCK_FILENAME = Paths.lock.name

AKARI_BOT_I18N_CACHE_DIR = str(Paths.data / "i18n_cache")

# 守护进程等待独立适配器与 Hub 自行退出的最长时间（单位为秒）。
ADAPTER_GRACEFUL_TIMEOUT = 10.0
HUB_GRACEFUL_TIMEOUT = 10.0
# 守护进程等待 Server 自行退出的最长时间（单位为秒），需要大于 WebRender 关闭超时（10 秒）与数据库连接清理的总耗时。
SERVER_GRACEFUL_TIMEOUT = 25.0


def _repository_root() -> Path | None:
    # 该模块位于包内，按自身位置反推仅会解析至 `site-packages`，因此复用 `akaribot.testing.runner` 的规则。
    # 优先读取 `AKARI_REPO_ROOT`，否则读取 `Paths.tests` 的父目录并校验 `packages/` 是否存在。
    explicit = os.environ.get(REPO_ROOT_ENV)
    if explicit:
        return Path(explicit).expanduser().resolve()
    candidate = Path(tests_path).parent
    return candidate if (candidate / "packages").is_dir() else None


def _source_import_roots() -> list[Path]:
    # 仅依据目录存在性收集源码导入路径，并保留仓库根目录以供子进程导入根目录脚本。
    # 无法确定仓库根目录时返回空列表，由已安装包提供 `akaribot`。
    root = _repository_root()
    if root is None:
        return []
    candidates = [root, *sorted(root.glob("packages/*")), *sorted(root.glob("packages/*/*"))]
    return [path for path in candidates if path.is_dir()]


# 明确传入实例根目录下的 `.env`，避免 `python-dotenv` 从包内目录向上查找错误位置。
# 未设置 `AKARI_INSTANCE_DIR` 时，实例根目录即为当前工作目录。
load_dotenv(Paths.instance / ".env")
os.environ.setdefault("PYTHONIOENCODING", "UTF-8")
# 仅在列表非空时设置，避免空字符串引入指向当前目录的搜索路径。
if source_import_roots := _source_import_roots():
    os.environ.setdefault("PYTHONPATH", os.pathsep.join(str(path) for path in source_import_roots))
os.environ.setdefault("AKARI_BOT_I18N_CACHE_DIR", AKARI_BOT_I18N_CACHE_DIR)


def _choose_first_run_locale() -> str:
    # 完整的交互式初始化由 CLI 负责，此处仅保留语言选择。
    # 无交互式终端（例如容器或 CI 环境）时直接采用默认语言，避免阻塞在 `input()` 调用上。
    from akaribot.core.constants import default_locale, lang_list

    if not sys.stdin.isatty():
        return default_locale
    print("Hi, it seems you are first time to run AkariBot, what language do you want to use by default?")
    for index, language in enumerate(lang_list, 1):
        print(f"{index}. {lang_list[language]}")
    while True:
        answer = input("Please input the number of the language you want to use: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(lang_list):
            return list(lang_list)[int(answer) - 1]
        print("Invalid input, please try again.")


def _init_first_run_config() -> None:
    # 仅写入 `default_locale` 与 `config_version`。这 2 个顶层键没有配置模板，必须由首次初始化直接写入。
    # 注释先以 i18n 标记写入磁盘，待 `pre_init()` 恢复 i18n 快照上下文后由扫描程序按所选语言翻译。
    from akaribot.core.constants import config_version

    locale = _choose_first_run_locale()
    config_path.mkdir(parents=True, exist_ok=True)
    (config_path / config_filename).write_text(
        "# {I18N:config.header.line.1}\n"
        "# {I18N:config.header.line.2}\n"
        "# {I18N:config.header.line.3}\n"
        "\n"
        f'default_locale = "{locale}" # {{I18N:config.comments.default_locale}}\n'
        f"config_version = {config_version} # {{I18N:config.comments.config_version}}\n",
        encoding="utf-8",
    )
    from akaribot.core.i18n import t_core

    print(t_core("entrypoint.run.config_skeleton_generated", locale=locale, path=config_path))


if not (config_path / config_filename).exists():
    _init_first_run_config()


Logger = logger.bind(name="BotDaemon")

logger_format = (
    "<cyan>[BotDaemon]</cyan>"
    "<yellow>[{name}:{function}:{line}]</yellow>"
    "<green>[{time:YYYY-MM-DD HH:mm:ss}]</green>"
    "<level>[{level}]:{message}</level>"
)
_daemon_logger_initialized = False


def _is_daemon_log(record):
    return record["extra"].get("name") in {None, "BotDaemon"}


def init_daemon_logger():
    """仅为守护进程与短生命周期初始化前阶段（``pre-init``）进程安装日志处理器。"""
    global _daemon_logger_initialized
    if _daemon_logger_initialized:
        return
    try:
        logger.remove(0)
    except ValueError:
        pass
    Logger.add(
        sys.stdout,
        format=logger_format,
        colorize=True,
        filter=_is_daemon_log,
    )
    Logger.add(
        sink=logs_path / "BotDaemon_debug_{time:YYYY-MM-DD}.log",
        format=logger_format,
        rotation="00:00",
        retention="1 day",
        level="DEBUG",
        filter=lambda record: record["level"].name == "DEBUG" and _is_daemon_log(record),
        encoding="utf8",
    )
    Logger.add(
        sink=logs_path / "BotDaemon_{time:YYYY-MM-DD}.log",
        format=logger_format,
        rotation="00:00",
        retention="10 days",
        level="INFO",
        encoding="utf8",
        filter=_is_daemon_log,
    )
    _daemon_logger_initialized = True


class RestartBot(Exception):
    pass


def _cfg_manager():
    from akaribot.core.builtins.config import CFGManager

    return CFGManager


def _bootstrap_config():
    from akaribot.core.builtins.config.bootstrap import bootstrap_config

    return bootstrap_config


def _core_config():
    from akaribot.core.config.core import CoreConfig

    return CoreConfig


def _info_cls():
    from akaribot.core.constants import Info

    return Info


def _child_logger():
    from akaribot.core.logger import Logger as _ChildLogger

    return _ChildLogger


failed_to_start_attempts = {}
disabled_bots = []
processes: list[BaseProcess] = []
server_stop_event = None
jobqueue_hub_stop_event = None
adapters_host_stop_event = None
# 实例级锁文件对象。锁随文件对象关闭而释放，该引用必须在进程存活期间一直保持。
_lock_file = None

# 共享宿主子进程的固定名称，用于进程监控与有序停止。
SHARED_ADAPTER_HOST_PROCESS_NAME = "adapters-host"
# 始终保持独立进程运行的重型或直接连接数据库的适配器类型。
ALWAYS_ISOLATED_ADAPTERS = frozenset({"web"})


def warn_if_database_jobqueue_uses_sqlite(jobqueue_backend: object, database_type: object) -> bool:
    """数据库队列与 SQLite 组合使用时输出一次非阻断警告。"""
    if not isinstance(jobqueue_backend, str) or jobqueue_backend.strip().lower() != "database":
        return False
    if not isinstance(database_type, str) or database_type.strip().lower() != "sqlite":
        return False
    Logger.warning(
        "JobQueue is using the database backend with SQLite. SQLite permits only one concurrent writer; "
        "JobQueue delivery, claim, heartbeat, response, and cleanup writes will contend with application data "
        'and may cause "database is locked" errors under load. Set [jobqueue].jobqueue_backend = "websocket" '
        "in config/jobqueue.toml to move JobQueue traffic off SQLite."
    )
    return True


@dataclass(frozen=True)
class AdapterInstance:
    """一个待启动的适配器实例。

    :param platform: 适配器名称（entry point 名称），例如 ``telegram``。
    :param instance_id: 实例 ID，空字符串表示默认实例。
    :param client_name: 客户端名称，例如 ``Telegram`` 或 ``Telegram-alt``。
    :param table: 该实例的配置表名，例如 ``bot_telegram-alt``。
    :param replicas: 同一身份的副本数，供“同一身份多副本”使用，默认值为 1。
    """

    platform: str
    instance_id: str
    client_name: str
    table: str
    replicas: int = 1


@dataclass(frozen=True)
class AdapterProcessPlan:
    """守护进程的适配器进程分组计划。

    :param isolated: 各自独立进程启动的适配器实例。
    :param shared: 合并至共享宿主进程共同运行的轻量化适配器实例。
    """

    isolated: tuple[AdapterInstance, ...]
    shared: tuple[AdapterInstance, ...]


def plan_adapter_processes(
    instances: Sequence[AdapterInstance],
    *,
    shared_host: bool,
    isolated_adapters: Iterable[str] = (),
) -> AdapterProcessPlan:
    """按共享宿主开关与隔离清单将已启用适配器划分为独立进程与共享宿主进程。

    当 ``shared_host`` 为 ``False`` 或可共享的轻量化适配器数量不足 2 个时，所有适配器保持独立进程运行。
    ``web`` 适配器与 ``isolated_adapters`` 指定的适配器始终保持独立进程运行。

    :param instances: 已启用的适配器实例序列。
    :param shared_host: 是否启用轻量化多适配器同进程宿主模式。
    :param isolated_adapters: 必须保持独立进程运行的适配器名称集合。
    :return: 包含独立进程与共享宿主分组结果的 :class:`AdapterProcessPlan`。
    """
    ordered = tuple(instances)
    if not shared_host:
        return AdapterProcessPlan(isolated=ordered, shared=())

    isolated_names = ALWAYS_ISOLATED_ADAPTERS | {
        str(name).strip().lower() for name in isolated_adapters if str(name).strip()
    }
    isolated: list[AdapterInstance] = []
    candidates: list[AdapterInstance] = []
    for instance in ordered:
        if instance.platform.strip().lower() in isolated_names:
            isolated.append(instance)
        else:
            candidates.append(instance)

    if len(candidates) < 2:
        return AdapterProcessPlan(isolated=ordered, shared=())
    return AdapterProcessPlan(isolated=tuple(isolated), shared=tuple(candidates))


def adapter_platform_name(platform: str) -> str:
    """读取适配器声明的平台展示名称。

    平台展示名称统一读取自 ``akaribot/adapters/<platform>/info.py`` 的 ``platform_name``（例如 ``onebot`` 声明为 ``QQ``）。
    未声明 ``platform_name`` 的旧版适配器会回退至 ``client_name``，多实例部署需要适配器明确声明 ``platform_name``。

    :param platform: 适配器名称。
    :return: 平台展示名称，无法确定时为空字符串，调用方应跳过该实例。
    """
    try:
        info = importlib.import_module(f"akaribot.adapters.{platform}.info")
    except Exception:
        Logger.exception(f"Failed to import akaribot.adapters.{platform}.info, skip to launch.")
        return ""
    platform_name = getattr(info, "platform_name", "")
    if platform_name:
        return str(platform_name)
    legacy_name = getattr(info, "client_name", "")
    if legacy_name:
        Logger.warning(
            f"Adapter {platform} does not declare platform_name, falling back to client_name {legacy_name!r}. "
            "Multi-instance support requires the adapter to be updated."
        )
        return str(legacy_name)
    return ""


def discover_adapter_instances() -> list[AdapterInstance]:
    """枚举全部已启用的适配器实例。

    以配置中的 ``bot_*`` 表为索引，表名去除前缀后按第一个 ``-`` 拆分为 ``(适配器, 实例 ID)``，与已安装的适配器核对，再读取该表自身的 ``enable``。孤立配置与无效实例 ID 仅告警并跳过，继续完成启动。

    ``enable`` 仅读取自实例自身配置表，避免新建实例配置文件后立即启动机器人。

    :return: 已启用的实例，按 ``(适配器, 实例 ID)`` 排序。
    """
    cfg_manager = _cfg_manager()
    info_cls = _info_cls()

    adapters = PackageRegistry.adapters()
    enabled: list[AdapterInstance] = []
    for table in sorted(cfg_manager.iter_tables()):
        if not table.startswith("bot_") or table.endswith("_secret"):
            continue
        name = table[4:]
        platform, _, instance_id = name.partition("-")
        if not platform:
            Logger.warning(f'Config table "{table}" has an empty adapter name, skip to launch.')
            continue
        if instance_id and not info_cls.INSTANCE_ID_PATTERN.fullmatch(instance_id):
            Logger.warning(
                f'Config table "{table}" has an invalid instance id "{instance_id}": '
                "it must match [a-z0-9_]{1,24}, skip to launch."
            )
            continue
        if platform not in adapters:
            Logger.warning(f"Bot {name} has config but no adapter is installed, skip to launch.")
            continue
        platform_name = adapter_platform_name(platform)
        if not platform_name:
            Logger.warning(f"Adapter {platform} does not declare a platform name, skip to launch.")
            continue
        if not cfg_manager.has("enable", table_name=table):
            Logger.warning(f'Bot {name} cannot found config "enable".')
            disabled_bots.append(name)
            continue
        if not cfg_manager.get("enable", table_name=table, _fallback=False):
            Logger.warning(f"Bot {name} is disabled in config, skip to launch.")
            disabled_bots.append(name)
            continue
        enabled.append(
            AdapterInstance(
                platform=platform,
                instance_id=instance_id,
                client_name=info_cls.resolve_client_name(platform_name, instance_id),
                table=table,
            )
        )
    return enabled


# 监听地址配置字段。统一解析为 `(主机, 端口)` 后执行冲突检查，防止不同适配器占用同一本机 TCP 端口。
INSTANCE_LISTEN_FIELDS = ("web_port", "qq_host")

# `web_host` 未指定时的绑定地址，与 `WebConfig` 声明的默认值一致。
# 守护进程处于只读模式，向 `CFGManager.get` 传递默认值会触发写入操作，因此在此声明常量。
DEFAULT_WEB_HOST = "127.0.0.1"


def _split_host_port(value: object) -> tuple[str, int] | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        host, port = "", value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if "://" in text:
            try:
                parsed = urlsplit(text)
                host, port = parsed.hostname or "", parsed.port
            except ValueError:
                return None
        else:
            host, _, tail = text.rpartition(":")
            if not tail.isdigit():
                return None
            port = int(tail)
    else:
        return None
    if port is None or not 0 < port < 65536:
        return None
    return host.lower(), port


def _hosts_conflict(left: str, right: str) -> bool:
    # 通配地址与任意主机冲突，其余情况要求主机完全相同。
    # `localhost` 与 `127.0.0.1` 按不同主机处理，避免误报阻断可正常运行的部署。
    wildcard = {"", "*", "0.0.0.0", "::", "[::]"}
    return left in wildcard or right in wildcard or left == right


def _listen_resources(instance: AdapterInstance) -> list[tuple[str, int, str]]:
    # Milky 的 `qq_host` 指向远端服务地址，仅需检查本机监听端口时跳过该字段。
    cfg_manager = _cfg_manager()

    resources: list[tuple[str, int, str]] = []
    web = _split_host_port(cfg_manager.get("web_port", table_name=instance.table))
    if web is not None:
        host, port = web
        if not host:
            host = str(cfg_manager.get("web_host", table_name=instance.table) or DEFAULT_WEB_HOST).lower()
        resources.append((host, port, "web_port"))
    qq = (
        _split_host_port(cfg_manager.get("qq_host", table_name=instance.table))
        if instance.platform == "onebot"
        else None
    )
    if qq is not None:
        host, port = qq
        resources.append((host, port, "qq_host"))
    return resources


def _read_credential(instance: AdapterInstance, field: str) -> object:
    # 登录信息多数保存在密钥表，也有保存在常规配置表的（例如 `qq_bot_appid`），2 处均尝试读取一次。
    # 未填写的占位符由 `CFGManager.get` 规范化为 `None`，避免被误判定为重复项。
    cfg_manager = _cfg_manager()

    for secret in (True, False):
        value = cfg_manager.get(field, secret=secret, table_name=instance.table)
        if value:
            return value
    return None


def check_instance_conflicts(instances: list[AdapterInstance]) -> None:
    """在启动子进程之前拦截多实例错误配置。

    端口冲突与同平台登录信息重复均表现为 2 个进程争用同一份资源，前者争用套接字，后者争用账号。
    这类故障从日志中难以诊断，因此一律调用 ``sys.exit(1)`` 中止启动，并指明冲突的 2 个实例。

    :param instances: 已启用的实例。
    """
    listeners: dict[int, list[tuple[str, AdapterInstance, str]]] = {}
    for instance in instances:
        for host, port, field in _listen_resources(instance):
            for other_host, other, other_field in listeners.get(port, []):
                if not _hosts_conflict(host, other_host):
                    continue
                Logger.critical(
                    f"Instances {other.client_name} ({other.table}.{other_field}) and {instance.client_name} "
                    f"({instance.table}.{field}) are configured to use the same port {port}. "
                    "Two processes cannot bind the same port, aborting."
                )
                sys.exit(1)
            listeners.setdefault(port, []).append((host, instance, field))

    by_platform: dict[str, list[AdapterInstance]] = {}
    for instance in instances:
        by_platform.setdefault(instance.platform, []).append(instance)
    adapters = PackageRegistry.adapters()
    for platform in sorted(by_platform):
        group = by_platform[platform]
        entry = adapters.get(platform)
        if len(group) < 2 or entry is None:
            continue
        for field in entry.manifest.credential_fields:
            owners: dict[str, AdapterInstance] = {}
            for instance in group:
                value = _read_credential(instance, field)
                if not value:
                    continue
                key = str(value)
                if key in owners:
                    owner = owners[key]
                    Logger.critical(
                        f"Instances {owner.client_name} ({owner.table}) and {instance.client_name} "
                        f"({instance.table}) are configured with the same {field!r}, which would make both "
                        "processes log in as the same account. Aborting."
                    )
                    sys.exit(1)
                owners[key] = instance

    seen_client_names: dict[str, AdapterInstance] = {}
    for instance in instances:
        other = seen_client_names.setdefault(instance.client_name, instance)
        if other is not instance:
            # onebot 与 milky 的平台名称均为 `"QQ"`，两者的 JobQueue 服务名称与启动失败计数会因此合并，必须记录日志。
            Logger.warning(
                f"Instances {other.table} and {instance.table} share client_name {instance.client_name!r}; "
                "their JobQueue services and start-failure counters cannot be told apart."
            )


def pre_init():
    init_daemon_logger()
    Logger.info(ascii_art)
    Logger.info("Akaribot is launching...")
    from tortoise import run_async

    from akaribot.core.constants import PrivateData, cache_path, dev_mode, lang_list
    from akaribot.core.i18n import build_locale_snapshot, collect_locale_paths, connect_locale_snapshot

    if dev_mode:
        Logger.warning("Developer mode is enabled. Some features may pose a risk to your server.")

    # 集中创建运行目录，使导入 `akaribot.core.constants` 保持无副作用。
    Paths.ensure("data", "cache", "logs", "database")
    PrivateData.ensure()
    if cache_path.exists():
        shutil.rmtree(cache_path)
    cache_path.mkdir(parents=True, exist_ok=True)

    Logger.info("Loading i18n...")
    locale_loaded_err = build_locale_snapshot(list(lang_list.keys()), collect_locale_paths(), "akari-bot")
    connect_locale_snapshot("akari-bot")
    if locale_loaded_err:
        Logger.warning(f"I18N loaded with errors: {locale_loaded_err}")

    Logger.info("Generating config...")

    # `multiprocessing` 以 `spawn` 或 `forkserver` 启动子进程时会以 `__mp_main__` 重新导入主模块。
    # 将配置导入留在函数内执行，避免每个子进程重复触发配置模板生成。
    from akaribot.core.builtins.config.scan import scan_config_templates

    _bootstrap_config()()

    core_config = _core_config()
    from akaribot.core.config.jobqueue import bootstrap_jobqueue_config, JobQueueConfig
    from akaribot.core.database import close_db, init_db
    from akaribot.core.database.link import db_type
    from akaribot.core.database.models import SenderUnionInfo

    # 配置生成集中在此处完成，子进程均为只读模式。任何模板加载失败都必须中止启动，避免运行阶段缺少配置键。
    failed_templates = scan_config_templates()
    if failed_templates:
        Logger.critical(f"Failed to load config templates: {failed_templates}. Aborting.")
        sys.exit(1)

    generated_jobqueue_fields = bootstrap_jobqueue_config()
    if generated_jobqueue_fields:
        Logger.info("Generated and saved missing JobQueue configuration values.")

    warn_if_database_jobqueue_uses_sqlite(JobQueueConfig.jobqueue_backend, db_type)

    if core_config.debug:
        Logger.debug("Debug mode is enabled.")

    async def update_db():
        Logger.info("Checking database...")
        if not await init_db(generate_schemas=True):
            raise RuntimeError("Failed to initialize database schemas during pre-init.")

        await close_db()
        Logger.success("Database check completed successfully!")

        Logger.info("Granting base superuser permission...")
        base_superuser = core_config.base_superuser
        if base_superuser:
            if isinstance(base_superuser, str):
                base_superuser = [base_superuser]
            if not await init_db(load_module_db=False):
                raise RuntimeError("Failed to initialize database while granting base superuser permission.")
            for bu in base_superuser:
                sender_info = await SenderUnionInfo.resolve_union(bu)
                await sender_info.edit_attr("superuser", True)
            await close_db()
            Logger.success("Base superuser permission granted successfully!")
        else:
            Logger.warning("The base superuser is not found, please setup it in the config file.")

    run_async(update_db())
    Logger.success("Pre-init completed successfully!")


def multiprocess_run_until_complete(func):
    mp = multiprocessing.get_context("spawn" if sys.platform in ["win32", "darwin"] else "forkserver")
    # `pre-init` 是唯一允许写入配置的进程，必须清除 `RestartBot` 重启循环中残留的只读标记。
    os.environ.pop(CONFIG_READONLY_ENV, None)
    p = mp.Process(target=func, daemon=True)
    p.start()

    try:
        while p.is_alive():
            time.sleep(1)
        exitcode = p.exitcode
    finally:
        terminate_process(p)
    if exitcode != 0:
        Logger.critical(f"Pre-init failed with exit code {exitcode}, aborting.")
        sys.exit(exitcode)


def bootstrap_readonly_child() -> None:
    """在子进程中以只读模式加载配置。

    ``forkserver`` 进程在 ``pre-init`` 启动后才创建，环境变量中的只读标记可能在新进程创建时已被清除。此处在导入任何配置模板之前明确设置，避免子进程改写配置文件。
    """
    os.environ[CONFIG_READONLY_ENV] = "1"
    _cfg_manager().readonly = True
    _bootstrap_config()()


def _start_stop_event_watcher(stop_event) -> tuple[threading.Event, threading.Thread] | None:
    if stop_event is None:
        return None
    finished = threading.Event()

    def _watch() -> None:
        while not finished.is_set():
            if stop_event.wait(0.2):
                if finished.is_set():
                    return
                if sys.platform != "win32":
                    os.kill(os.getpid(), signal.SIGTERM)
                else:
                    _thread.interrupt_main()
                return

    watcher = threading.Thread(target=_watch, name="adapter-stop-watcher", daemon=True)
    watcher.start()
    return finished, watcher


def go(
    bot_name: str,
    subprocess: bool = False,
    binary_mode: bool = False,
    instance_id: str = "",
    stop_event=None,
):
    bootstrap_readonly_child()
    if sys.platform != "win32":
        # 为未自行处理 SIGTERM 的适配器注册信号处理器，确保收到守护进程的停止信号时能触发清理流程。
        try:
            signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)
        except ValueError:
            pass
    info_cls = _info_cls()
    child_logger = _child_logger()

    # `instance_id` 必须在导入适配器之前设置，因为 `akaribot.adapters.<x>.info` 在导入阶段依据该标识生成 `client_name`。
    info_cls.instance_id = instance_id
    info_cls.subprocess = subprocess
    info_cls.binary_mode = binary_mode

    platform_name = adapter_platform_name(bot_name)
    if not platform_name:
        child_logger.critical(f"[{bot_name}] ???, adapter info not found.")
        sys.exit(1)
    # 平台展示名称供会话构造使用，多实例下 `client_name` 附带实例后缀，平台名称保持原值。
    info_cls.platform_name = platform_name
    client_name = info_cls.resolve_client_name(platform_name)
    child_logger.info(f"[{client_name}] Here we go!")

    watcher_state = _start_stop_event_watcher(stop_event)
    try:
        importlib.import_module(f"akaribot.adapters.{bot_name}.bot")
    except KeyboardInterrupt:
        return
    except ModuleNotFoundError:
        # 退出码 78（EX_CONFIG）表示无需重启，入口缺失属于部署配置问题。
        child_logger.error(f"[{client_name}] ???, entry not found.")
        sys.exit(78)
    finally:
        if watcher_state is not None:
            watcher_state[0].set()


def adapters_host_go(
    instances: Sequence[AdapterInstance],
    stop_event=None,
    subprocess: bool = False,
    binary_mode: bool = False,
) -> None:
    """在单个子进程内并发托管多个轻量化适配器实例。

    :param instances: 合并运行的轻量化适配器实例列表。
    :param stop_event: 守护进程传入的停止事件。
    :param subprocess: 是否为守护进程启动的子进程。
    :param binary_mode: 是否处于 Nuitka 打包运行环境。
    """
    bootstrap_readonly_child()
    from akaribot.core.client.host import HostedAdapterSpec, SharedAdapterHost

    info_cls = _info_cls()
    child_logger = _child_logger()

    info_cls.subprocess = subprocess
    info_cls.binary_mode = binary_mode

    specs: list[HostedAdapterSpec] = []
    for instance in instances:
        platform_name = adapter_platform_name(instance.platform)
        if not platform_name:
            child_logger.critical(f"[{instance.platform}] ???, adapter info not found.")
            continue
        specs.append(
            HostedAdapterSpec(
                platform=instance.platform,
                instance_id=instance.instance_id,
                platform_name=platform_name,
                client_name=instance.client_name,
            )
        )
    if not specs:
        sys.exit(78)

    host = SharedAdapterHost(specs, stop_event=stop_event)
    try:
        states = asyncio.run(host.run())
    except KeyboardInterrupt:
        return
    if host.restart_requested:
        sys.exit(33)
    if states and all(state.status == "failed" for state in states.values()):
        sys.exit(1)


def server_go(
    stop_event,
    subprocess: bool = False,
    binary_mode: bool = False,
    daemon_pid: int | None = None,
    hub_pid: int | None = None,
):
    bootstrap_readonly_child()
    # Server 依赖树（尤其 WebRender）仅在 Server 子进程中加载。
    from akaribot.core.server.run import run_async

    run_async(subprocess, binary_mode, stop_event, daemon_pid, hub_pid)


def jobqueue_hub_go(stop_event, ready_event):
    """在独立子进程中运行内置 WebSocket JobQueue Hub。"""
    bootstrap_readonly_child()
    from akaribot.core.queue.websocket import run_websocket_hub_process

    run_websocket_hub_process(stop_event, ready_event)


# 使用 Nuitka 打包后 `argv[0]` 为可执行文件本身，而通过解释器启动时 `argv[0]` 均以 `.py` 结尾。
binary_mode = not sys.argv[0].endswith(".py")


def _has_adapter_processes(proc_list) -> bool:
    return any(p.name not in ("server", "jobqueue-hub") for p in proc_list)


async def run_bot():
    global server_stop_event, jobqueue_hub_stop_event, adapters_host_stop_event

    # 从此处起通过 `spawn` 启动的子进程一律为只读模式，配置的生成已在 `pre-init` 中完成。
    # 必须在任何 `mp.Process` 之前设置，子进程会继承环境变量，`restart_bot_process()` 后续重启子进程时同样适用。
    os.environ[CONFIG_READONLY_ENV] = "1"
    os.environ["AKARI_BOT_I18N_CACHE_DIR"] = AKARI_BOT_I18N_CACHE_DIR

    _cfg_manager().readonly = True
    _bootstrap_config()()

    # `CONFIG_READONLY_ENV` 必须先于 `akaribot.core.config` 的首次导入设置，后者会在导入阶段执行配置版本迁移。
    core_config = _core_config()
    from akaribot.core.config.jobqueue import JobQueueConfig

    mp = multiprocessing.get_context("spawn" if sys.platform in ["win32", "darwin"] else "forkserver")
    # 守护进程与 Hub 不在节点注册表中，因此通过 `Process` 参数向 Server 传递 PID。
    # `forkserver` 在首个子进程启动时固定环境快照，后续修改环境变量不会传递至新子进程。
    hub_pid = None

    if JobQueueConfig.jobqueue_backend.strip().lower() == "websocket":
        from akaribot.core.queue.websocket import WebSocketSettings

        websocket_settings = WebSocketSettings.from_config()
    else:
        websocket_settings = None

    if websocket_settings is not None and websocket_settings.embedded:
        jobqueue_hub_stop_event = mp.Event()
        hub_ready_event = mp.Event()
        hub_process = mp.Process(
            target=jobqueue_hub_go,
            args=(jobqueue_hub_stop_event, hub_ready_event),
            name="jobqueue-hub",
            daemon=True,
        )
        hub_process.start()
        processes.append(hub_process)
        hub_ready = await asyncio.to_thread(hub_ready_event.wait, 10)
        if not hub_ready or not hub_process.is_alive():
            exitcode = hub_process.exitcode
            Logger.critical(f"WebSocket JobQueue Hub failed to start, exit code: {exitcode}.")
            terminate_process(hub_process, jobqueue_hub_stop_event)
            processes.remove(hub_process)
            jobqueue_hub_stop_event = None
            raise RuntimeError("Failed to start the WebSocket JobQueue Hub")
        Logger.success("WebSocket JobQueue Hub is ready.")
        hub_pid = hub_process.pid

    def restart_bot_process(instance: AdapterInstance):
        client_name = instance.client_name
        attempt_key = (instance.platform, instance.instance_id)
        if (
            attempt_key not in failed_to_start_attempts
            or time.time() - failed_to_start_attempts[attempt_key]["timestamp"] > 60
        ):
            failed_to_start_attempts[attempt_key] = {}
            failed_to_start_attempts[attempt_key]["count"] = 0
            failed_to_start_attempts[attempt_key]["timestamp"] = time.time()
        failed_to_start_attempts[attempt_key]["count"] += 1
        failed_to_start_attempts[attempt_key]["timestamp"] = time.time()
        if failed_to_start_attempts[attempt_key]["count"] >= 3:
            Logger.error(f"Bot {client_name} failed to start 3 times, abort to restart, please check the log.")
            return

        Logger.warning(f"Restarting bot {client_name}...")
        adapter_stop_event = mp.Event()
        p = mp.Process(
            target=go,
            args=(
                instance.platform,
                True,
                binary_mode,
                instance.instance_id,
                adapter_stop_event,
            ),
            name=client_name,
            daemon=True,
        )
        p.akari_instance = instance
        p.akari_stop_event = adapter_stop_event
        p.start()
        processes.append(p)

    def restart_shared_host_process(shared_instances: tuple[AdapterInstance, ...]):
        global adapters_host_stop_event
        key = SHARED_ADAPTER_HOST_PROCESS_NAME
        if key not in failed_to_start_attempts or time.time() - failed_to_start_attempts[key]["timestamp"] > 60:
            failed_to_start_attempts[key] = {"count": 0, "timestamp": time.time()}
        failed_to_start_attempts[key]["count"] += 1
        failed_to_start_attempts[key]["timestamp"] = time.time()
        if failed_to_start_attempts[key]["count"] >= 3:
            Logger.error(f"Shared adapter host {key} failed to start 3 times, abort to restart, please check the log.")
            return

        Logger.warning(f"Restarting shared adapter host ({len(shared_instances)} adapters)...")
        adapters_host_stop_event = mp.Event()
        host_process = mp.Process(
            target=adapters_host_go,
            args=(list(shared_instances), adapters_host_stop_event, True, binary_mode),
            name=SHARED_ADAPTER_HOST_PROCESS_NAME,
            daemon=True,
        )
        host_process.akari_shared_instances = shared_instances
        host_process.start()
        processes.append(host_process)

    disabled_bots.clear()
    instances = discover_adapter_instances()
    # 配置错误的实例必须在启动任何适配器进程之前拦截。
    # 2 个进程争用同一端口或账号时会表现为随机的消息丢失与重复，且难以通过日志回溯原因。
    check_instance_conflicts(instances)
    plan = plan_adapter_processes(
        instances,
        shared_host=bool(core_config.shared_adapter_host),
        isolated_adapters=core_config.isolated_adapters or (),
    )

    for instance in plan.isolated:
        adapter_stop_event = mp.Event()
        p = mp.Process(
            target=go,
            args=(instance.platform, True, binary_mode, instance.instance_id, adapter_stop_event),
            name=instance.client_name,
            daemon=True,
        )
        # 不同适配器可能存在同名 `client_name`，因此将实例记录直接附加到进程对象，供重启时精确定位。
        p.akari_instance = instance
        p.akari_stop_event = adapter_stop_event
        p.start()
        processes.append(p)

    if plan.shared:
        adapters_host_stop_event = mp.Event()
        host_process = mp.Process(
            target=adapters_host_go,
            args=(list(plan.shared), adapters_host_stop_event, True, binary_mode),
            name=SHARED_ADAPTER_HOST_PROCESS_NAME,
            daemon=True,
        )
        host_process.akari_shared_instances = plan.shared
        host_process.start()
        processes.append(host_process)

    server_stop_event = mp.Event()
    server_process = mp.Process(
        target=server_go,
        args=(server_stop_event, True, binary_mode, os.getpid(), hub_pid),
        name="server",
        daemon=True,
    )

    server_process.start()
    processes.append(server_process)

    while _has_adapter_processes(processes):
        for p in processes:
            if p.is_alive():
                continue
            if p.name == "server":
                if p.exitcode == 0:
                    sys.exit(0)
                if p.exitcode == 33:
                    Logger.warning(f"Process {p.pid} (server) exited with code {p.exitcode}, restart all bots.")
                    raise RestartBot
                Logger.critical(f"Process {p.pid} (server) exited with code {p.exitcode}, please check the log.")
                sys.exit(p.exitcode)
            if p.name == "jobqueue-hub":
                Logger.critical(f"Process {p.pid} (jobqueue-hub) exited with code {p.exitcode}, please check the log.")
                sys.exit(p.exitcode or 1)
            if p.exitcode == 0:
                Logger.warning(f"Process {p.pid} ({p.name}) exited with code 0, abort to restart.")
                processes.remove(p)
                terminate_process(p)
                break
            if p.exitcode == 33:
                Logger.warning(f"Process {p.pid} ({p.name}) exited with code {p.exitcode}, restart all bots.")
                raise RestartBot
            if p.exitcode == 78:  # 退出码 78 表示配置或部署错误，直接终止该进程。
                processes.remove(p)
                terminate_process(p)
                break
            Logger.critical(f"Process {p.pid} ({p.name}) exited with code {p.exitcode}, please check the log.")
            processes.remove(p)
            # `terminate_process()` 会关闭进程对象，关闭后读取属性会抛出异常，因此提前获取实例记录。
            instance = getattr(p, "akari_instance", None)
            shared_instances = getattr(p, "akari_shared_instances", None)
            terminate_process(p)
            if shared_instances:
                restart_shared_host_process(shared_instances)
                break
            if instance is None:
                Logger.error(f"Process {p.pid} ({p.name}) has no adapter instance record, skip to restart.")
                break
            restart_bot_process(instance)
            break
        await asyncio.sleep(1)
    Logger.critical("All bots exited unexpectedly, please check the output.")
    sys.exit(1)


def terminate_process(
    process: BaseProcess,
    graceful_event=None,
    graceful_timeout: float = 10,
):
    """优先请求进程自行清理，超时后再逐级终止。"""
    try:
        if process.is_alive() and graceful_event is not None:
            graceful_event.set()
            process.join(graceful_timeout)
        if process.is_alive():
            process.terminate()
            process.join(5)
        if process.is_alive():
            process.kill()
            process.join()
    finally:
        process.close()


def cleanup_processes():
    global server_stop_event, jobqueue_hub_stop_event, adapters_host_stop_event
    # 先停止平台入口，再停止 Server。WebSocket Hub 最后退出，以便其他进程完成关闭信号与响应。
    shutdown_order = {"server": 1, "jobqueue-hub": 2}
    ordered_processes = sorted(processes, key=lambda ps: shutdown_order.get(ps.name, 0))
    for ps in ordered_processes:
        pid = ps.pid
        name = ps.name
        Logger.warning(f"Terminating process {pid} ({name})...")
        try:
            if name == "server":
                graceful_event = server_stop_event
                graceful_timeout = SERVER_GRACEFUL_TIMEOUT
            elif name == "jobqueue-hub":
                graceful_event = jobqueue_hub_stop_event
                graceful_timeout = HUB_GRACEFUL_TIMEOUT
            elif name == SHARED_ADAPTER_HOST_PROCESS_NAME:
                graceful_event = adapters_host_stop_event
                graceful_timeout = ADAPTER_GRACEFUL_TIMEOUT
            else:
                graceful_event = getattr(ps, "akari_stop_event", None)
                graceful_timeout = ADAPTER_GRACEFUL_TIMEOUT
            terminate_process(ps, graceful_event, graceful_timeout)
        except Exception:
            Logger.exception(f"Failed to terminate process {pid} ({name}) cleanly.")
    processes.clear()
    server_stop_event = None
    jobqueue_hub_stop_event = None
    adapters_host_stop_event = None


async def main_async():
    try:
        multiprocess_run_until_complete(pre_init)
        await run_bot()
    except RestartBot as e:
        raise e
    except (KeyboardInterrupt, SystemExit) as e:
        raise e
    except Exception as e:
        Logger.critical("An error occurred, please check the output.")
        traceback.print_exc()
        raise e
    finally:
        cleanup_processes()


def _write_lock_record(handle) -> None:
    # 写入进程号与启动时间供 CLI 定位并停止当前进程。仅持锁进程会执行至此，文件内容始终对应当前持锁进程。
    record = {"pid": os.getpid(), "started_at": datetime.now(UTC).isoformat(), "argv": sys.argv[1:]}
    serialized = json.dumps(record, ensure_ascii=False)
    if sys.platform == "win32":
        # msvcrt 会对第 0 字节施加强制锁，因此通过底层二进制流跳过该字节写入记录。
        handle.flush()
        binary = handle.buffer
        binary.seek(0)
        binary.write(b"\n")
        binary.seek(1)
        binary.write(serialized.encode("utf-8"))
        binary.truncate()
        binary.flush()
        os.fsync(binary.fileno())
        return
    handle.seek(0)
    handle.write(serialized)
    handle.truncate()
    handle.flush()
    os.fsync(handle.fileno())


def _raise_keyboard_interrupt(signum, frame):
    # 信号处理器在主线程的 2 个字节码之间执行，异常通过 `asyncio.run()` 向外传播，与 Ctrl+C 使用同一条路径。
    raise KeyboardInterrupt


def _build_reexec_command() -> tuple[str, list[str]]:
    if binary_mode:
        executable = os.path.abspath(sys.argv[0]) if sys.argv else sys.executable
        return executable, [executable, *sys.argv[1:]]
    executable = sys.executable
    orig_argv = list(getattr(sys, "orig_argv", ()))
    if len(orig_argv) >= 2:
        return executable, [executable, *orig_argv[1:]]
    return executable, [executable, *sys.argv]


def _reexec_self() -> None:
    global _lock_file
    # 清除只读环境标记，使新进程按初始状态运行 `pre-init` 并允许补全配置。
    os.environ.pop(CONFIG_READONLY_ENV, None)
    executable, argv = _build_reexec_command()
    Logger.info(f"Re-executing daemon process: {executable} {' '.join(argv[1:])}")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    if _lock_file is not None:
        try:
            _lock_file.close()
        except OSError:
            pass
        _lock_file = None
    os.execv(executable, argv)


def main():
    """进程入口，配置守护日志、获取实例级锁并进入重启循环。

    锁文件为 ``<实例根目录>/.bot.lock``（``AKARI_INSTANCE_DIR`` 未设置时为进程当前工作目录），
    与 ``akaribot.cli.instance`` 的运行状态检查同源。同实例已有进程持锁时调用 ``sys.exit(1)`` 终止进程。

    锁在进程存活期间持续持有，文件对象存入模块级 ``_lock_file``。文件中同时记录进程号与启动时间，CLI 的 ``run --stop`` 据此终止由任意入口启动的实例。
    """
    global _lock_file

    init_daemon_logger()
    lock_file_path = Paths.lock
    # 打开锁文件时保留既有内容，确保竞争失败的进程不会覆盖持锁进程写入的记录。
    # 互斥锁由 `flock` 或 `msvcrt` 保证，文件内容仅供控制器定位进程。
    _lock_file = os.fdopen(os.open(lock_file_path, os.O_RDWR | os.O_CREAT, 0o644), "r+", encoding="utf-8")  # skipcq
    if sys.platform == "win32":
        import msvcrt

        try:
            msvcrt.locking(_lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            Logger.critical("Another instance is already running. Aborting.")
            sys.exit(1)
    else:
        import fcntl

        try:
            fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            Logger.critical("Another instance is already running. Aborting.")
            sys.exit(1)
    # `SIGTERM` 默认直接终止进程，会导致适配器与 Server 成为孤儿进程，转换为 `KeyboardInterrupt` 以复用统一退出路径。
    if sys.platform != "win32":
        signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)

    from contextlib import nullcontext

    from akaribot.core.utils.process_control import listen_for_windows_stop

    stop_listener = listen_for_windows_stop() if sys.platform == "win32" else nullcontext()
    with stop_listener:
        _write_lock_record(_lock_file)
        while True:
            try:
                asyncio.run(main_async())
            except RestartBot:
                if sys.platform != "win32":
                    _reexec_self()
                # Windows 下 `os.execv` 会改变 PID，且子进程均采用 spawn 模式重新启动，因此守护进程仅清除只读标记并刷新导入缓存。
                os.environ.pop(CONFIG_READONLY_ENV, None)
                importlib.invalidate_caches()
                continue
            except SystemExit as exit_signal:
                # 配置冲突等守护进程错误必须保留退出码，供管理器判断启动结果。
                raise exit_signal
            except KeyboardInterrupt:
                break


if __name__ == "__main__":
    main()
