from __future__ import annotations

import asyncio
import importlib
import inspect
import sys
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from akaribot.core.builtins.temp import Temp
from akaribot.core.logger import Logger
from akaribot.core.runtime import LoopLocalLock
from .link import get_db_link, prepare_db_link
from .state import is_db_initialized as is_db_initialized, set_db_initialized

if TYPE_CHECKING:
    from tortoise import Tortoise as Tortoise
    from tortoise.context import TortoiseContext as TortoiseContext

    from .local import DB_LINK as DB_LINK
    from .migration import run_startup_migrations as run_startup_migrations
    from .models import DBModel as DBModel, clear_union_cache as clear_union_cache

_reload_lock = LoopLocalLock()
_reload_maintenance_windows: list[Callable[[], AbstractAsyncContextManager[Any]]] = []


def _ensure_tortoise_compat() -> None:
    from .compat import install_tortoise_transaction_compat

    install_tortoise_transaction_compat()


if "tortoise" in sys.modules:
    _ensure_tortoise_compat()


def _get_tortoise():
    if "Tortoise" in globals():
        return globals()["Tortoise"]
    from tortoise import Tortoise as _Tortoise

    globals()["Tortoise"] = _Tortoise
    return _Tortoise


def _get_tortoise_context_cls():
    if "TortoiseContext" in globals():
        return globals()["TortoiseContext"]
    from tortoise.context import TortoiseContext as _TortoiseContext

    globals()["TortoiseContext"] = _TortoiseContext
    return _TortoiseContext


def _get_tortoise_context_module():
    from tortoise import context as _tortoise_context

    return _tortoise_context


def _get_local_db_link() -> str:
    if "DB_LINK" in globals():
        return globals()["DB_LINK"]
    from . import local

    return local.DB_LINK


def _get_db_model_cls():
    if "DBModel" in globals():
        return globals()["DBModel"]
    from .models import DBModel as _DBModel

    globals()["DBModel"] = _DBModel
    return _DBModel


def _get_clear_union_cache():
    if "clear_union_cache" in globals():
        return globals()["clear_union_cache"]
    from .models import clear_union_cache as _clear_union_cache_fn

    globals()["clear_union_cache"] = _clear_union_cache_fn
    return _clear_union_cache_fn


def _get_run_startup_migrations():
    if "run_startup_migrations" in globals():
        return globals()["run_startup_migrations"]
    from .migration import run_startup_migrations as _run_startup_migrations

    globals()["run_startup_migrations"] = _run_startup_migrations
    return _run_startup_migrations


def _clear_union_cache() -> None:
    if "akaribot.core.database.models" not in sys.modules and "akaribot.core.database.union_cache" not in sys.modules:
        return
    _get_clear_union_cache()()


def register_reload_maintenance_window(factory: Callable[[], AbstractAsyncContextManager[Any]]) -> None:
    """注册数据库热重载期间使用的维护窗口工厂。

    :param factory: 返回异步上下文管理器的无参数可调用对象。
    """
    if factory not in _reload_maintenance_windows:
        _reload_maintenance_windows.append(factory)


def unregister_reload_maintenance_window(factory: Callable[[], AbstractAsyncContextManager[Any]]) -> None:
    """注销已注册的数据库热重载维护窗口工厂。

    :param factory: 待注销的维护窗口工厂。
    """
    if factory in _reload_maintenance_windows:
        _reload_maintenance_windows.remove(factory)


@dataclass(slots=True)
class PreparedDatabaseReload:
    """已完成初始化、等待原子切换的数据库上下文。"""

    context: TortoiseContext
    previous_context: TortoiseContext | None
    database_list: list[str]
    activated: bool = False


def fetch_module_db():
    """获取各模块包的数据库模型模块路径列表。"""
    if "tortoise" in sys.modules:
        _ensure_tortoise_compat()
    from akaribot.core.registry import PackageRegistry

    database_list = PackageRegistry.db_model_paths()

    Logger.debug(f"Database list: {database_list}")
    return database_list


def get_model_names(models_path: list[str]) -> list[str]:
    """返回指定模型模块中全部数据表名。"""
    db_model = _get_db_model_cls()

    table_names = []
    for p in models_path:
        m = importlib.import_module(p)
        for _, obj in inspect.getmembers(m, inspect.isclass):
            if issubclass(obj, db_model) and obj is not db_model:
                meta = getattr(obj, "Meta", None)
                if meta and hasattr(meta, "table"):
                    table_names.append(meta.table)

    return table_names


def get_model_fields(models_path: list[str], table_name: str) -> list[dict[str, Any]]:
    """返回模型字段。"""
    db_model = _get_db_model_cls()

    for p in models_path:
        m = importlib.import_module(p)
        for _, obj in inspect.getmembers(m, inspect.isclass):
            if issubclass(obj, db_model) and obj is not db_model:
                meta = getattr(obj, "Meta", None)
                if meta and getattr(meta, "table", None) == table_name:
                    field_info = []
                    for field_name, field_obj in obj._meta.fields_map.items():
                        info = {
                            "name": field_name,
                            "type": type(field_obj).__name__,
                            "max_length": getattr(field_obj, "max_length", -1),
                            "nullable": field_obj.null,
                        }
                        field_info.append(info)
                    return field_info
    return []


async def init_db(
    load_module_db: bool = True,
    db_models: list[str] | None = None,
    generate_schemas: bool = False,
) -> bool:
    _ensure_tortoise_compat()
    tortoise = _get_tortoise()
    tortoise_context_cls = _get_tortoise_context_cls()
    context = None
    try:
        database_list = fetch_module_db() if load_module_db else []
        database_list += db_models if db_models else []
        context = await tortoise.init(
            config={
                "connections": {
                    "default": get_db_link(),
                    "local": prepare_db_link(_get_local_db_link()),
                },
                "apps": {
                    "models": {
                        "models": ["akaribot.core.database.models"] + database_list,
                        "default_connection": "default",
                    },
                    "local_models": {
                        "models": ["akaribot.core.database.local"],
                        "default_connection": "local",
                    },
                },
            },
            _enable_global_fallback=True,
        )

        if generate_schemas:
            await tortoise.generate_schemas(safe=True)
            # 迁移仅在创建数据表的写入进程中执行，读取进程仅读取表结构。
            await _get_run_startup_migrations()()

        _clear_union_cache()
        Temp.data["modules_db_list"] = database_list
        set_db_initialized(True)
        return True
    except asyncio.CancelledError:
        # 初始化流程可能在部分连接建立后被取消。清理完成后继续向上抛出取消异常，
        # 确保上层生命周期控制逻辑能够正常停止。
        set_db_initialized(False)
        try:
            await asyncio.shield(tortoise.close_connections())
        except Exception:
            Logger.exception("Failed to clean up cancelled database initialization.")
        raise
    except Exception:
        Logger.exception()
        # Tortoise.init() 可能在部分连接建立后失败，若残留未完成初始化的全局状态，
        # 后续重试会复用或覆盖不完整的连接注册表。init_db() 返回 False 表示失败，
        # 因此在返回前必须完成自身状态回滚。
        set_db_initialized(False)
        try:
            await tortoise.close_connections()
        except Exception:
            Logger.exception("Failed to clean up partial database initialization.")
        return False
    finally:
        # Tortoise.init() 在无当前上下文时会将初始化上下文写入当前任务。
        # 该上下文会被复制至队列轮询等后续任务，在重载替换全局上下文后，这些任务
        # 仍会持有旧对象。初始化完成后应恢复为仅使用全局回退状态。
        if isinstance(context, tortoise_context_cls):
            context.__exit__(None, None, None)


def _database_config(load_module_db: bool, db_models: list[str] | None) -> tuple[dict, list[str]]:
    database_list = fetch_module_db() if load_module_db else []
    database_list += db_models if db_models else []
    return (
        {
            "connections": {
                "default": get_db_link(),
                "local": prepare_db_link(_get_local_db_link()),
            },
            "apps": {
                "models": {
                    "models": ["akaribot.core.database.models"] + database_list,
                    "default_connection": "default",
                },
                "local_models": {
                    "models": ["akaribot.core.database.local"],
                    "default_connection": "local",
                },
            },
        },
        database_list,
    )


async def prepare_db_reload(db_models: list[str] | None = None) -> PreparedDatabaseReload | None:
    """在旧上下文保持运行期间初始化新的数据库上下文。"""
    _ensure_tortoise_compat()
    tortoise_context = _get_tortoise_context_module()

    tortoise_context_cls = _get_tortoise_context_cls()
    previous_context = tortoise_context.get_current_context()
    config, database_list = _database_config(True, db_models)
    context = tortoise_context_cls()
    token = tortoise_context._current_context.set(context)
    try:
        await context.init(config=config, _enable_global_fallback=False)
    except asyncio.CancelledError:
        try:
            await asyncio.shield(context.close_connections())
        except Exception:
            Logger.exception("Failed to clean up cancelled database reload preparation.")
        raise
    except Exception:
        Logger.exception()
        try:
            await context.close_connections()
        except Exception:
            Logger.exception("Failed to clean up failed database reload preparation.")
        return None
    finally:
        tortoise_context._current_context.reset(token)
    return PreparedDatabaseReload(context, previous_context, database_list)


def activate_db_reload(prepared: PreparedDatabaseReload) -> None:
    """原子切换至已就绪的新上下文，供使用全局回退状态的任务读取。"""
    if prepared.activated:
        return
    tortoise_context = _get_tortoise_context_module()

    # Tortoise 仅提供 set_global_context，缺少替换现有全局上下文的公开 API。
    # 切换前新上下文已完全初始化，此处直接原子替换全局上下文。
    tortoise_context._global_context = prepared.context
    if tortoise_context._current_context.get() is prepared.previous_context:
        # 清理当前任务级上下文，避免后续子任务继续继承并在下次重载后泄漏旧对象。
        tortoise_context._current_context.set(None)
    Temp.data["modules_db_list"] = list(prepared.database_list)
    _clear_union_cache()
    set_db_initialized(True)
    prepared.activated = True


async def close_prepared_db_reload(prepared: PreparedDatabaseReload) -> None:
    """关闭未激活的预备数据库上下文。"""
    if prepared.activated:
        return
    try:
        await prepared.context.close_connections()
    except Exception:
        Logger.exception("Failed to close an unused prepared database context.")


async def close_previous_db_context(prepared: PreparedDatabaseReload) -> None:
    """关闭热重载切换后被替换的旧数据库上下文。"""
    if not prepared.activated or prepared.previous_context is None:
        return
    if prepared.previous_context is prepared.context:
        return
    try:
        await prepared.previous_context.close_connections()
    except Exception:
        Logger.exception("Failed to close the previous database context after reload.")


async def reload_db(db_models: list[str] | None = None):
    async with _reload_lock:
        # 依次进入已注册的维护窗口以等待既有任务结束并暂停新任务，未注册时直接重载。
        async with AsyncExitStack() as stack:
            for factory in tuple(_reload_maintenance_windows):
                await stack.enter_async_context(factory())
            prepared = await prepare_db_reload(db_models)
            if prepared is None:
                return False
            activate_db_reload(prepared)
            close_task = asyncio.create_task(
                close_previous_db_context(prepared),
                name="database-reload-close-previous",
            )
            try:
                await asyncio.shield(close_task)
            except asyncio.CancelledError:
                await close_task
                raise
            return True


async def close_db():
    if "tortoise" not in sys.modules:
        set_db_initialized(False)
        return
    tortoise = _get_tortoise()
    try:
        await tortoise.close_connections()
    except Exception:
        pass
    finally:
        _clear_union_cache()
        set_db_initialized(False)
        # close_connections 仅关闭连接，会保留 Tortoise 的全局回退上下文。
        # 清理任务级与全局上下文，允许后续 init_db() 真正重新初始化。
        tortoise_context = _get_tortoise_context_module()

        tortoise_context._global_context = None
        tortoise_context._current_context.set(None)


def __getattr__(name: str):
    if name == "Tortoise":
        return _get_tortoise()
    if name == "TortoiseContext":
        return _get_tortoise_context_cls()
    if name == "DB_LINK":
        return _get_local_db_link()
    if name == "DBModel":
        return _get_db_model_cls()
    if name == "clear_union_cache":
        return _get_clear_union_cache()
    if name == "run_startup_migrations":
        return _get_run_startup_migrations()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
