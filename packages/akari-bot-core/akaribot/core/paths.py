"""实例目录抽象。

确定进程运行所在实例的唯一来源。所有产物路径均相对实例目录生成，进程可在任意工作目录（cwd）下启动。

各目录路径在导入阶段确定一次，之后保持只读，所有目录均在调用 :meth:`Paths.ensure` 时按需创建。
"""

import os
from pathlib import Path

# 实例目录，未设置时使用进程当前工作目录（cwd）。
INSTANCE_DIR_ENV = "AKARI_INSTANCE_DIR"

# 配置目录，优先级高于实例目录下的 `config`。
CONFIG_PATH_ENV = "AKARI_CONFIG_PATH"

# 测试用例目录位于源码仓库中，独立于实例目录单独指定。
TESTS_PATH_ENV = "AKARI_TESTS_PATH"


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    if not value:
        return None
    return Path(value).expanduser().resolve()


def _repository_root() -> Path:
    # 向上查找同时包含 `packages/` 与 `pyproject.toml` 的最近祖先目录，避免因目录层级差异错误定位。
    # 打包安装后若未找到该目录，则回退至当前包目录，由调用方检查测试目录是否存在。
    current = Path(__file__).resolve()
    for candidate in current.parents:
        if (candidate / "packages").is_dir() and (candidate / "pyproject.toml").is_file():
            return candidate
    return current.parent


class Paths:
    """实例目录及其子目录。"""

    # `as_dict()` 仅返回目录路径，锁为文件因此单独排除。
    _FILES = ("lock",)

    instance: Path = _env_path(INSTANCE_DIR_ENV) or Path(".").resolve()
    """实例根目录。"""

    config: Path = _env_path(CONFIG_PATH_ENV) or instance / "config"
    """配置目录。"""

    assets: Path = instance / "assets"
    """随仓库或包提供的只读资源。"""

    data: Path = instance / "data"
    """运行时与部署者产生的可写数据。"""

    cache: Path = instance / "cache"
    """可随时删除的缓存。"""

    database: Path = instance / "database"
    """数据库文件所在目录（SQLite）。"""

    logs: Path = instance / "logs"
    """日志目录。"""

    lock: Path = instance / ".bot.lock"
    """实例级锁文件，供入口进程互斥与 CLI 检测运行状态。"""

    tests: Path = _env_path(TESTS_PATH_ENV) or _repository_root() / "tests"
    """源码仓库中的测试用例目录。"""

    @classmethod
    def ensure(cls, *names: str) -> None:
        """按需创建指定子目录。

        :param names: :class:`Paths` 上的属性名，例如 ``"cache"``、``"logs"``。
        :raises KeyError: 传入的名称不是实例子目录。
        """
        for name in names:
            value = getattr(cls, name)
            if not isinstance(value, Path):
                raise KeyError(f"{name!r} is not an instance directory")
            value.mkdir(parents=True, exist_ok=True)

    @classmethod
    def as_dict(cls) -> dict[str, str]:
        """列出全部实例目录，供日志与诊断输出。

        :return: 属性名到路径字符串的映射。
        """
        return {
            name: str(value)
            for name, value in vars(cls).items()
            if not name.startswith("_") and name not in cls._FILES and isinstance(value, Path)
        }
