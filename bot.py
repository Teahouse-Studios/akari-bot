from core.environment import check_python_version  # skipcq

check_python_version()  # noqa

from core.constants import config_path, config_filename  # skipcq

if not (config_path / config_filename).exists():
    import core.scripts.config_generate  # noqa

import asyncio
import importlib
import multiprocessing
import os
import shutil
import sys
import time
import traceback
from multiprocessing.process import BaseProcess
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

from core.constants import CONFIG_READONLY_ENV, ascii_art, bots_path, logs_path  # skipcq


AKARI_BOT_I18N_CACHE_DIR = str(Path("./data/i18n_cache/").resolve())

load_dotenv()
os.environ.setdefault("PYTHONIOENCODING", "UTF-8")
os.environ.setdefault("PYTHONPATH", str(Path(".").resolve()))
os.environ.setdefault("AKARI_BOT_I18N_CACHE_DIR", AKARI_BOT_I18N_CACHE_DIR)


Logger = logger.bind(name="BotDaemon")

logger_format = (
    "<cyan>[BotDaemon]</cyan>"
    "<yellow>[{name}:{function}:{line}]</yellow>"
    "<green>[{time:YYYY-MM-DD HH:mm:ss}]</green>"
    "<level>[{level}]:{message}</level>"
)
_daemon_logger_initialized = False


def _is_daemon_log(record):
    """守护进程自身及尚未重命名的核心日志均写入 BotDaemon。"""
    return record["extra"].get("name") in {None, "BotDaemon"}


def init_daemon_logger():
    """仅为守护进程与短生命周期 pre-init 进程安装日志处理器。"""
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


failed_to_start_attempts = {}
disabled_bots = []
processes: list[BaseProcess] = []
server_stop_event = None
jobqueue_hub_stop_event = None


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


def pre_init():
    init_daemon_logger()
    Logger.info(ascii_art)
    Logger.info("Akaribot is launching...")
    from tortoise import run_async

    from core.constants import all_locales_path, cache_path, dev_mode, lang_list
    from core.i18n import build_locale_snapshot, connect_locale_snapshot

    if dev_mode:
        Logger.warning("Developer mode is enabled. Some features may pose a risk to your server.")

    if cache_path.exists():
        shutil.rmtree(cache_path)
    cache_path.mkdir(parents=True, exist_ok=True)

    Logger.info("Loading i18n...")
    locale_loaded_err = build_locale_snapshot(list(lang_list.keys()), all_locales_path, "akari-bot")
    connect_locale_snapshot("akari-bot")
    if locale_loaded_err:
        Logger.warning(f"I18N loaded with errors: {locale_loaded_err}")

    Logger.info("Generating config...")

    # 配置模板的导入会补写缺失键，而模板属性读取需要已加载的配置，
    # 故须先加载并执行版本迁移。
    from core.builtins.config.bootstrap import bootstrap_config

    bootstrap_config()

    # CoreConfig 的导入须留在函数内：multiprocessing 以 spawn / forkserver 启动子进程时
    # 会以 __mp_main__ 重新导入主模块，置于顶层将使每个子进程再次触发配置模板的登记。
    from core.config.core import CoreConfig
    from core.config.jobqueue import bootstrap_jobqueue_config, JobQueueConfig
    from core.builtins.config.scan import scan_config_templates
    from core.constants.version import database_version
    from core.database import close_db, init_db
    from core.database.link import db_type
    from core.database.models import SenderUnionInfo, DBVersion

    # 配置的生成集中在此完成：子进程一律只读，此处遗漏的键将在子进程读取时抛出异常，
    # 因此任何模板加载失败均须中止启动，而非延至运行期才暴露。
    failed_templates = scan_config_templates()
    if failed_templates:
        Logger.critical(f"Failed to load config templates: {failed_templates}. Aborting.")
        sys.exit(1)

    generated_jobqueue_fields = bootstrap_jobqueue_config()
    if generated_jobqueue_fields:
        Logger.info("Generated and saved missing JobQueue configuration values.")

    warn_if_database_jobqueue_uses_sqlite(JobQueueConfig.jobqueue_backend, db_type)

    if CoreConfig.debug:
        Logger.debug("Debug mode is enabled.")

    async def update_db():
        Logger.info("Checking database...")
        if not await init_db(generate_schemas=True):
            raise RuntimeError("Failed to initialize database schemas during pre-init.")

        Logger.info("Verifying database version...")

        query_dbver = await DBVersion.all().first()
        if not query_dbver:
            Logger.warning("Database version not found, converting old database...")
            from core.scripts.convert_database import convert_database

            await close_db()
            await convert_database()
            Logger.success("Database converted successfully!")
        elif query_dbver.version < database_version:
            Logger.info(f"Updating database from {query_dbver.version} to {database_version}...")
            from core.database.update import update_database

            await close_db()
            await update_database()
            Logger.success("Database updated successfully!")
        else:
            await close_db()

        Logger.success("Database check completed successfully!")

        Logger.info("Granting base superuser permission...")
        base_superuser = CoreConfig.base_superuser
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
    # pre_init 是唯一被允许写入配置的进程，须清除 RestartBot 重启循环中残留的只读标记
    os.environ.pop(CONFIG_READONLY_ENV, None)
    p = mp.Process(target=func, daemon=True)
    p.start()

    while True:
        if not p.is_alive():
            break
        time.sleep(1)
    # Process.close() 之后再访问 exitcode 会抛 ValueError，故须在 terminate_process 之前取值
    exitcode = p.exitcode
    terminate_process(p)
    if exitcode != 0:
        Logger.critical(f"Pre-init failed with exit code {exitcode}, aborting.")
        sys.exit(exitcode)


def bootstrap_readonly_child():
    """以只读模式加载配置，供 pre_init 之后启动的子进程使用。

    forkserver 进程于 pre_init 启动时创建，此时只读标记已被清除，其后派生的子进程沿用该快照，
    无法经环境变量继承只读状态，故在此显式置位。须在导入任何配置模板（含 core.logger）之前调用。
    """
    os.environ[CONFIG_READONLY_ENV] = "1"
    from core.builtins.config import CFGManager
    from core.builtins.config.bootstrap import bootstrap_config

    CFGManager.readonly = True
    bootstrap_config()


def go(bot_name: str, subprocess: bool = False, binary_mode: bool = False):
    bootstrap_readonly_child()
    from core.constants import Info
    from core.logger import Logger

    Logger.info(f"[{bot_name}] Here we go!")
    Info.subprocess = subprocess
    Info.binary_mode = binary_mode

    try:
        importlib.import_module(f"bots.{bot_name}.bot")
    except ModuleNotFoundError:
        Logger.error(f"[{bot_name}] ???, entry not found.")
        sys.exit(78)


def server_go(
    stop_event,
    subprocess: bool = False,
    binary_mode: bool = False,
    daemon_pid: int | None = None,
    hub_pid: int | None = None,
):
    bootstrap_readonly_child()
    # Server 依赖树（尤其 WebRender）只应由 Server 子进程加载，守护进程不需要保留一份。
    from core.server.run import run_async

    run_async(subprocess, binary_mode, stop_event, daemon_pid, hub_pid)


def jobqueue_hub_go(stop_event, ready_event):
    """在独立子进程中运行内置 WebSocket JobQueue Hub。"""
    bootstrap_readonly_child()
    from core.queue.websocket import run_websocket_hub_process

    run_websocket_hub_process(stop_event, ready_event)


binary_mode = not sys.argv[0].endswith(".py")


async def run_bot():
    global server_stop_event, jobqueue_hub_stop_event

    # 自此起 spawn 出的子进程一律只读：配置的生成已在 pre_init 中完成。
    # 须在任何 mp.Process 之前置位，spawn 会继承环境；restart_bot_process() 后续重启子进程时同样适用。
    os.environ[CONFIG_READONLY_ENV] = "1"
    os.environ["AKARI_BOT_I18N_CACHE_DIR"] = AKARI_BOT_I18N_CACHE_DIR

    # CONFIG_READONLY_ENV 须先于配置加载置位：子进程据此跳过版本迁移。
    from core.builtins.config.bootstrap import bootstrap_config

    bootstrap_config()
    from core.builtins.config import CFGManager
    from core.config.jobqueue import JobQueueConfig

    mp = multiprocessing.get_context("spawn" if sys.platform in ["win32", "darwin"] else "forkserver")
    # 守护进程与 Hub 非 JobQueue Peer，Server 无从 Registry 获知其 PID。此处随 Process
    # 参数传递而非环境变量：forkserver 于首个子进程启动时快照环境，后续改动不再生效。
    hub_pid = None

    if JobQueueConfig.jobqueue_backend.strip().lower() == "websocket":
        from core.queue.websocket import WebSocketSettings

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

    def restart_bot_process(bot_name: str):
        if (
            bot_name not in failed_to_start_attempts
            or time.time() - failed_to_start_attempts[bot_name]["timestamp"] > 60
        ):
            failed_to_start_attempts[bot_name] = {}
            failed_to_start_attempts[bot_name]["count"] = 0
            failed_to_start_attempts[bot_name]["timestamp"] = time.time()
        failed_to_start_attempts[bot_name]["count"] += 1
        failed_to_start_attempts[bot_name]["timestamp"] = time.time()
        if failed_to_start_attempts[bot_name]["count"] >= 3:
            Logger.error(f"Bot {bot_name} failed to start 3 times, abort to restart, please check the log.")
            return

        Logger.warning(f"Restarting bot {bot_name}...")
        p = mp.Process(
            target=go,
            args=(
                bot_name,
                True,
                binary_mode,
            ),
            name=bot_name,
            daemon=True,
        )
        p.start()
        processes.append(p)

    bots_list = [p.name for p in bots_path.iterdir() if p.is_dir() and not p.name.startswith("_")]
    disabled_bots.clear()

    for t in CFGManager.iter_tables():
        if t.startswith("bot_") and not t.endswith("_secret") and t[4:] in bots_list:
            enable = CFGManager.bot_enable(t[4:])
            if enable is None:
                Logger.warning(f'Bot {t[4:]} cannot found config "enable".')
                disabled_bots.append(t[4:])
            elif not enable:
                disabled_bots.append(t[4:])
                Logger.warning(f"Bot {t[4:]} is disabled in config, skip to launch.")

    for bl in bots_list:
        if bl in disabled_bots:
            continue
        p = mp.Process(target=go, args=(bl, True, binary_mode), name=bl, daemon=True)
        p.start()
        processes.append(p)

    # run the server process
    server_stop_event = mp.Event()
    server_process = mp.Process(
        target=server_go,
        args=(server_stop_event, True, binary_mode, os.getpid(), hub_pid),
        name="server",
        daemon=True,
    )

    server_process.start()
    processes.append(server_process)

    while len(processes) > 1:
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
            if p.exitcode == 78:  # 已明确没有必要重启的进程异常退出码
                processes.remove(p)
                terminate_process(p)
                break
            Logger.critical(f"Process {p.pid} ({p.name}) exited with code {p.exitcode}, please check the log.")
            processes.remove(p)
            terminate_process(p)
            restart_bot_process(p.name)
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
    global server_stop_event, jobqueue_hub_stop_event
    # 先停止平台入口，再停止 Server；WebSocket Hub 最后退出，以便其它进程完成关闭信号与回包。
    shutdown_order = {"server": 1, "jobqueue-hub": 2}
    ordered_processes = sorted(processes, key=lambda ps: shutdown_order.get(ps.name, 0))
    for ps in ordered_processes:
        pid = ps.pid
        name = ps.name
        Logger.warning(f"Terminating process {pid} ({name})...")
        try:
            graceful_event = (
                server_stop_event if name == "server" else jobqueue_hub_stop_event if name == "jobqueue-hub" else None
            )
            terminate_process(ps, graceful_event)
        except Exception:
            Logger.exception(f"Failed to terminate process {pid} ({name}) cleanly.")
    processes.clear()
    server_stop_event = None
    jobqueue_hub_stop_event = None


async def main_async():
    try:
        multiprocess_run_until_complete(pre_init)
        await run_bot()  # Process will block here so
    except RestartBot as e:
        cleanup_processes()
        raise e
    except (KeyboardInterrupt, SystemExit) as e:
        cleanup_processes()
        raise e
    except Exception as e:
        Logger.critical("An error occurred, please check the output.")
        traceback.print_exc()
        cleanup_processes()
        raise e


def main():
    # Capture the base import lists to avoid clearing essential modules when restarting
    def clear_import_cache():
        for m in list(sys.modules):
            if m not in base_import_lists:
                del sys.modules[m]

    base_import_lists = list(sys.modules)

    while True:
        try:
            asyncio.run(main_async())
        except RestartBot:
            clear_import_cache()
            continue
        except (KeyboardInterrupt, SystemExit):
            break


if __name__ == "__main__":
    init_daemon_logger()
    # Detect if the program is already running
    lock_file_path = Path("./.bot.lock").resolve()
    if sys.platform == "win32":
        import msvcrt

        lock_file = open(lock_file_path, "w")  # skipcq
        try:
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            Logger.critical("Another instance is already running. Aborting.")
            sys.exit(1)
    else:
        import fcntl

        lock_file = open(lock_file_path, "w")  # skipcq
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            Logger.critical("Another instance is already running. Aborting.")
            sys.exit(1)

    main()
