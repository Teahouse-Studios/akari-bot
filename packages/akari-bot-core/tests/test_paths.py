"""core.paths 实例目录单元测试。"""

import subprocess
import sys
import tempfile
from pathlib import Path

import akaribot.core
from akaribot.core.constants.path import PrivateData
from akaribot.core.paths import INSTANCE_DIR_ENV, Paths
from akaribot.testing import Tester, func_case


def _repository_root() -> Path:
    # 沿 core 包父目录查找仓库标记文件，避免依赖目录层数或待测的 Paths.tests。
    for candidate in Path(akaribot.core.__file__).resolve().parents:
        if (candidate / "packages").is_dir() and (candidate / "pyproject.toml").is_file():
            return candidate
    raise AssertionError("找不到仓库根")


PROJECT_ROOT = _repository_root()

# 子进程脚本，读取并输出实例目录路径，用于验证环境变量在导入阶段生效。
PROBE = (
    "from akaribot.core.paths import Paths; "
    "print('INSTANCE', Paths.instance); "
    "print('CONFIG', Paths.config); "
    "print('DATA', Paths.data); "
    "print('TESTS', Paths.tests)"
)


def _probe(env_overrides: dict[str, str]) -> dict[str, str]:
    import os

    env = os.environ.copy()
    env.update(env_overrides)
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    parsed = {"_returncode": str(result.returncode), "_stderr": result.stderr[-400:]}
    for line in result.stdout.splitlines():
        if line.startswith(("INSTANCE ", "CONFIG ", "DATA ", "TESTS ")):
            key, _, value = line.partition(" ")
            parsed[key] = value
    return parsed


def _test_defaults_to_process_cwd():
    values = _probe({INSTANCE_DIR_ENV: ""})
    return values.get("INSTANCE") == str(PROJECT_ROOT.resolve()) and values.get("DATA") == str(
        PROJECT_ROOT.resolve() / "data"
    )


def _test_instance_dir_env_selects_instance():
    # config 的检查仅在未设置 AKARI_CONFIG_PATH 时成立。
    # 测试框架会将该变量指向临时配置路径，此处先移除该环境变量，避免用例结果受外层环境影响。
    with tempfile.TemporaryDirectory() as tmp:
        instance = Path(tmp) / "inst"
        values = _probe({INSTANCE_DIR_ENV: str(instance), "AKARI_CONFIG_PATH": ""})
        if (
            values.get("INSTANCE") == str(instance.resolve())
            and values.get("CONFIG") == str(instance.resolve() / "config")
            and values.get("DATA") == str(instance.resolve() / "data")
        ):
            return True
        raise AssertionError(f"probe returned {values}")


def _test_config_path_env_wins_over_instance():
    with tempfile.TemporaryDirectory() as tmp:
        instance = Path(tmp) / "inst"
        config = Path(tmp) / "cfg"
        values = _probe({INSTANCE_DIR_ENV: str(instance), "AKARI_CONFIG_PATH": str(config)})
        return values.get("CONFIG") == str(config.resolve()) and values.get("INSTANCE") == str(instance.resolve())


def _test_tests_dir_is_not_instance_relative():
    with tempfile.TemporaryDirectory() as tmp:
        instance = Path(tmp) / "inst"
        values = _probe({INSTANCE_DIR_ENV: str(instance)})
        return values.get("TESTS") == str(PROJECT_ROOT.resolve() / "tests")


def _test_import_does_not_create_directories():
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); import akaribot.core.constants",
                str(PROJECT_ROOT),
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return list(cwd.iterdir()) == []


def _test_ensure_creates_only_named_directories():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        original = {name: getattr(Paths, name) for name in ("instance", "data", "cache", "logs", "database")}
        try:
            for name in original:
                setattr(Paths, name, root / name)
            Paths.ensure("cache", "logs")
            created = sorted(path.name for path in root.iterdir())
        finally:
            for name, value in original.items():
                setattr(Paths, name, value)
    return created == ["cache", "logs"]


def _test_ensure_rejects_non_directory_names():
    try:
        Paths.ensure("as_dict")
    except KeyError:
        return True
    return False


def _test_as_dict_lists_every_instance_directory():
    listing = Paths.as_dict()
    expected = {"instance", "config", "assets", "data", "cache", "database", "logs", "tests"}
    return set(listing) == expected and all(isinstance(value, str) for value in listing.values())


def _test_private_data_is_lazy():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        original = PrivateData.path
        try:
            PrivateData.path = root / "private" / "default"
            # 判定必须在临时目录销毁之前完成，否则退出 with 后 is_dir() 必然为 False。
            before = PrivateData.path.exists()
            created = PrivateData.ensure()
            after = created.is_dir()
            result = (before, created, after)
        finally:
            PrivateData.path = original
    before, created, is_directory = result
    return not before and created == root / "private" / "default" and is_directory


def _test_private_data_lives_under_data():
    # 末级目录名取决于当前客户端（default 或 client_name 的小写形式）。
    path = PrivateData.path
    if not isinstance(path, Path) or Paths.data / "private" not in path.parents:
        raise AssertionError(f"PrivateData.path={path!r} type={type(path).__name__}")
    return True


@func_case
async def test_paths(tester: Tester):
    """core.paths 实例目录测试"""
    await tester.test(_test_defaults_to_process_cwd, "默认实例目录为进程 cwd")
    await tester.test(_test_instance_dir_env_selects_instance, "AKARI_INSTANCE_DIR 指定实例目录")
    await tester.test(_test_config_path_env_wins_over_instance, "AKARI_CONFIG_PATH 优先于实例目录")
    await tester.test(_test_tests_dir_is_not_instance_relative, "测试目录独立于实例目录")
    await tester.test(_test_import_does_not_create_directories, "导入 akaribot.core.constants 无副作用")
    await tester.test(_test_ensure_creates_only_named_directories, "ensure 仅创建指定子目录")
    await tester.test(_test_ensure_rejects_non_directory_names, "ensure 拒绝非目录属性名")
    await tester.test(_test_as_dict_lists_every_instance_directory, "as_dict 覆盖全部子目录")
    await tester.test(_test_private_data_is_lazy, "私有目录按需创建")
    await tester.test(_test_private_data_lives_under_data, "私有目录位于 data/private 之下")
    return tester
