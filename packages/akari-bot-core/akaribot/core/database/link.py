from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from akaribot.core.config.base import CoreSecretConfig
from akaribot.core.constants import database_path
from akaribot.core.paths import Paths

if TYPE_CHECKING:
    db_link: str
    db_type: str
    db_path: str

SQLITE_CONNECTION_DEFAULTS = {
    # Tortoise 按照参数顺序执行 PRAGMA。先延长锁等待时间，再尝试切换至 WAL 模式，
    # 避免多个进程并发启动时 journal_mode 尚未获得 30 秒等待策略的保护。
    "busy_timeout": "30000",
    "journal_mode": "WAL",
}


def _is_absolute_target(target: str) -> bool:
    # 路径可能直接复制自 Windows 配置，Path 在其他平台上无法识别盘符与反斜杠开头的写法。
    # 此处按字面补充判断，以免将绝对路径误判定为相对实例根目录。
    if Path(target).is_absolute() or target.startswith(("/", "\\")):
        return True
    return len(target) > 1 and target[1] == ":"


def _resolve_sqlite_path(link: str) -> Path | None:
    # 默认连接为 sqlite://database/save.db 等相对路径，驱动默认按进程工作目录解析，
    # 导致从实例外部启动时将数据库创建至调用目录。实例内的相对路径统一按 Paths 记录的实例根目录解析，
    # 与 AKARI_INSTANCE_DIR 保持一致。
    parts = link.split("://", 1)
    if len(parts) < 2 or parts[0].split("+")[0] != "sqlite":
        return None
    target = parts[1].partition("?")[0]
    if not target or target == ":memory:":
        return None
    if _is_absolute_target(target):
        return Path(target)
    return Paths.instance / target


def _anchor_sqlite_link(link: str) -> str:
    resolved = _resolve_sqlite_path(link)
    if resolved is None:
        return link
    prefix, remainder = link.split("://", 1)
    _, separator, query = remainder.partition("?")
    return f"{prefix}://{resolved.as_posix()}{separator}{query}"


def get_raw_db_link() -> str:
    """获取当前配置中的原始数据库连接字符串。"""
    if "db_link" in globals():
        return str(globals()["db_link"])
    return CoreSecretConfig.db_path


def get_db_type(link: str | None = None) -> str:
    """解析数据库连接字符串对应的后端类型名称。"""
    raw = get_raw_db_link() if link is None else link
    parts = raw.split("://")
    return parts[0].split("+")[0] if parts else "sqlite"


def get_db_path(link: str | None = None) -> Path:
    """解析数据库连接对应的本机目录路径。"""
    raw = get_raw_db_link() if link is None else link
    sqlite_file = _resolve_sqlite_path(raw)
    if sqlite_file is not None:
        return sqlite_file.parent
    return database_path


def ensure_db_dir(link: str | None = None) -> Path:
    """按需为当前数据库连接创建本机存储目录，内存数据库跳过目录创建。"""
    raw = get_raw_db_link() if link is None else link
    sqlite_file = _resolve_sqlite_path(raw)
    target_dir = sqlite_file.parent if sqlite_file is not None else database_path
    if sqlite_file is not None or get_db_type(raw) != "sqlite":
        target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def prepare_db_link(link: str) -> str:
    parts = link.split("://", 1)
    link_type = parts[0].split("+")[0] if parts else "sqlite"
    normalized_link = f"{link_type}://{parts[1]}" if len(parts) > 1 else link
    if link_type != "sqlite":
        return normalized_link

    normalized_link = _anchor_sqlite_link(normalized_link)
    parsed = urlsplit(normalized_link)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    existing_fields = {key.lower() for key, _ in query}
    query.extend((key, value) for key, value in SQLITE_CONNECTION_DEFAULTS.items() if key not in existing_fields)
    # busy_timeout 必须在可能获取写锁的 PRAGMA（尤其是 journal_mode）生效前执行。
    # 即使调用方明确提供参数并采用其他顺序，也统一优先执行等待策略。
    query.sort(key=lambda item: item[0].lower() != "busy_timeout")
    return urlunsplit(parsed._replace(query=urlencode(query)))


def get_db_link():
    raw = get_raw_db_link()
    ensure_db_dir(raw)
    return prepare_db_link(raw)


def __getattr__(name: str):
    if name == "db_link":
        return CoreSecretConfig.db_path
    if name == "db_type":
        return get_db_type()
    if name == "db_path":
        return get_db_path()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
