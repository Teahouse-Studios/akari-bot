"""uv 安装命令的组装、安装源解析与实例 venv 托管。

该模块通过子进程调用 uv（``uv pip install --python <解释器>``）执行包管理操作。
adopt 与 release 的步骤顺序不可颠倒，参见 :func:`adopt` 与 :func:`release`。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys

from rich.markup import escape
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import tomllib
from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version

from akaribot.cli import config_files, i18n
from akaribot.cli.registry_config import default_registry_cache_ttl, default_registry_sources
from akaribot.cli.instance import (
    CliError,
    Instance,
    explain_process_failure,
    extract_json,
    system_python,
    venv_python_path,
    venv_scripts_dir,
)
from akaribot.cli.ui import console, err_console, ok, step, warn

UV_ENV_VAR = "AKARIBOT_UV"
CACHE_DIR_ENV = "AKARIBOT_CACHE_DIR"
PROBE_NAMES_ENV = "AKARI_PROBE_NAMES"
PROBE_ALL_ENV = "AKARI_PROBE_ALL"
PROBE_PREFIX_ENV = "AKARI_PROBE_PREFIX"
REGISTRY_CACHE_TTL = default_registry_cache_ttl()
# 实时转发时保留的末尾行数，供失败时摘要使用。
STREAM_TAIL_LINES = 40
CLI_DIST = "akari-bot-cli"
CORE_DIST = "akari-bot-core"
AKARIBOT_PREFIX = "akari-bot-"
AKARIBOT_ENTRY_POINT_GROUPS = ("akaribot.modules", "akaribot.adapters")
WORKSPACE_PYPROJECT_PATTERNS = ("packages/*/pyproject.toml", "packages/*/*/pyproject.toml")
MANIFEST_FILENAME = "manifest.toml"
# 判定目录是否为 venv 的标志文件。
VENV_MARKER_FILENAME = "pyvenv.cfg"
# 清单未声明 requires_core_api 时的默认区间。core.registry.PackageManifest 与
# tools/build_registry.py 的默认值为 >=1,<2，此处取值与之不同，修改区间时同步核对 3 处。
DEFAULT_REQUIRES_CORE_API = ">=1"
# CreateProcess 不接受无扩展名的可执行文件，因此 Windows 下的内置 uv 必须带有 .exe 后缀。
UV_BUNDLED_NAME = "uv"
UV_BUNDLED_WINDOWS_NAME = "uv.exe"
UV_WINDOWS_SUFFIXES = (".exe", ".com", ".bat", ".cmd")
# 打包后该文件位于解包目录内的包层级中，资源根目录仅在上方若干级。
# 设置上限，以免将无关祖先目录误判定为资源根目录。
FROZEN_ROOT_MAX_DEPTH = 6


def canonical(name: str) -> str:
    """将包名规范化为小写，并将下划线与点号统一为连字符。"""
    return name.strip().lower().replace("_", "-").replace(".", "-")


def _windows_platform() -> bool:
    return os.name == "nt"


def bundled_uv_names() -> tuple[str, ...]:
    """内置 uv 的候选文件名，按尝试顺序排列。"""
    if _windows_platform():
        return (UV_BUNDLED_WINDOWS_NAME, UV_BUNDLED_NAME)
    return (UV_BUNDLED_NAME,)


def is_executable(path: Path) -> bool:
    """判断路径是否为可执行文件。

    Windows 按扩展名判定。POSIX 按可执行位判定，并在缺失时补充权限位。Nuitka onefile 解包
    可能丢失数据文件的可执行位，仅检查权限位会导致内置 uv 被静默跳过。

    :param path: 待判定的路径。
    :return: 可作为可执行文件启动时为 ``True``。
    """
    if not path.is_file():
        return False
    if _windows_platform():
        return path.suffix.lower() in UV_WINDOWS_SUFFIXES
    if os.access(path, os.X_OK):
        return True
    try:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        return False
    return os.access(path, os.X_OK)


def is_frozen() -> bool:
    """是否运行在 Nuitka 单文件或独立打包产物中。

    Nuitka 会向每个被编译模块的全局命名空间注入 ``__compiled__``，源码与常规安装环境中不存在该名称。
    """
    return "__compiled__" in globals()


def frozen_candidate_dirs() -> tuple[Path, ...]:
    """独立打包产物中可能存放包内资源的目录，按可信度排序。

    各探测点均基于 Nuitka 的既有机制定位，随产物目录自动推导：

    - ``__compiled__.containing_dir`` 是 Nuitka 直接提供的产物目录。
    - ``sys.argv[0]`` 在 standalone 下与资源位于同一目录。
    - 该文件 ``__file__`` 在 onefile 下位于解包目录内，其父目录必然包含资源根目录。

    :return: 去重后的候选目录。
    """
    directories: list[Path] = []
    containing = getattr(globals().get("__compiled__"), "containing_dir", None)
    if containing:
        directories.append(Path(containing))
    if sys.argv and sys.argv[0]:
        directories.append(Path(sys.argv[0]).resolve().parent)
    source = globals().get("__file__")
    if source:
        directories.extend(Path(source).resolve().parents[:FROZEN_ROOT_MAX_DEPTH])
    ordered: list[Path] = []
    for path in directories:
        if path not in ordered:
            ordered.append(path)
    return tuple(ordered)


def frozen_bundled_uv() -> Path | None:
    """定位打包产物内置的 uv。非打包运行或资源未打包时返回 ``None``。

    :return: 内置 uv 的路径。
    """
    if not is_frozen():
        return None
    for directory in frozen_candidate_dirs():
        for name in bundled_uv_names():
            candidate = directory / name
            if is_executable(candidate):
                return candidate
    return None


def frozen_resource_root() -> Path | None:
    """用 Nuitka 打包后产物中存放包内资源的根目录，供其他内置资源复用。

    当前通过内置 uv 判断目录是否存在。随产物打包的数据文件与二进制文件位于同级目录，找到可执行的 uv 即表明该
    目录为资源根目录。

    :return: 资源根目录，未打包或资源未包含时为 ``None``。
    """
    bundled = frozen_bundled_uv()
    return bundled.parent if bundled is not None else None


def _override_uv(value: str) -> Path | None:
    # 该值既可为路径，也可为 PATH 环境变量中的命令名称（与 shell 规则一致）。解析失败时返回 `None`，
    # 由调用方回退至内置资源或 PATH。
    candidate = Path(value).expanduser()
    if is_executable(candidate):
        return candidate
    separators = {os.sep, os.altsep} - {None}
    if not any(separator in value for separator in separators):
        found = shutil.which(value)
        if found and is_executable(Path(found)):
            return Path(found)
    return None


def uv_binary() -> str:
    """定位 uv 可执行文件。

    解析顺序依次为环境变量 ``AKARIBOT_UV``、打包产物内置的 uv 与 ``PATH``。

    环境变量覆盖排在首位，便于及时发现无效配置。打包产物附带构建阶段验证过的版本，
    目标计算机未预装 uv 时也能直接运行，因此内置版本排在 ``PATH`` 之前。

    :return: uv 的路径。
    :raises CliError: 3 个来源均不可用，提示安装方式或环境变量。
    """
    override = os.environ.get(UV_ENV_VAR)
    if override:
        resolved = _override_uv(override)
        if resolved is not None:
            return str(resolved)
        warn(i18n.t("cli.venv_engine.uv_override_unusable", env=UV_ENV_VAR, path=override))
    bundled = frozen_bundled_uv()
    if bundled is not None:
        return str(bundled)
    found = shutil.which("uv")
    if found:
        return found
    raise CliError(i18n.t("cli.venv_engine.uv_not_found", env=UV_ENV_VAR))


def create_venv_argv(
    venv_dir: Path, *, python: str | None = None, clear: bool = False, relocatable: bool = False
) -> list[str]:
    """构造创建虚拟环境的 uv 命令，支持覆盖与独立可移动（``--relocatable``）模式。"""
    argv = [uv_binary(), "venv", str(venv_dir)]
    if clear:
        argv.append("--clear")
    if relocatable:
        argv.append("--relocatable")
    if python:
        argv += ["--python", str(python)]
    return argv


def uv_environment(instance: Instance) -> dict[str, str] | None:
    """为 uv 子进程准备环境变量。

    默认缓存位于用户主目录。受限环境中该目录可能不可写，导致安装前检查失败。实例已有
    ``cache`` 目录，未明确设置 ``UV_CACHE_DIR`` 时改用该目录，避免依赖主目录写入权限。
    """
    root = getattr(instance, "root", None)
    if root is None:
        return None
    env = dict(os.environ)
    if not env.get("UV_CACHE_DIR"):
        cache = root / "cache" / "uv"
        cache.mkdir(parents=True, exist_ok=True)
        env["UV_CACHE_DIR"] = str(cache)
    return env


def install_argv(python: Path, specs: Sequence[str], *, upgrade: bool = False) -> list[str]:
    """``uv pip install --python <解释器>`` 的 argv。"""
    argv = [uv_binary(), "pip", "install", "--python", str(python)]
    if upgrade:
        argv.append("--upgrade")
    argv.extend(specs)
    return argv


GIT_PREFIX = "git+"
SUBDIRECTORY_FRAGMENT = "#subdirectory="


def package_authors(package_root: Path) -> tuple[str, ...]:
    """读取包目录 ``pyproject.toml`` 中的 ``[project] authors``。

    工作区模式下包位于磁盘上，直接读取声明处。registry 模式下无本机源码，作者信息随 registry 条目提供。

    :param package_root: 包根目录（包含 ``pyproject.toml``）。
    :return: 作者名称列表，文件缺失或字段为空时返回空元组。
    """
    path = package_root / "pyproject.toml"
    if not path.is_file():
        return ()
    try:
        project = tomllib.loads(path.read_text(encoding="utf-8")).get("project")
    except (OSError, tomllib.TOMLDecodeError):
        return ()
    if not isinstance(project, Mapping):
        return ()
    entries = project.get("authors")
    if not isinstance(entries, list):
        return ()
    return tuple(
        name for entry in entries if isinstance(entry, Mapping) and (name := str(entry.get("name") or "").strip())
    )


def git_spec(url: str, *, ref: str = "", subdir: str = "", dist: str = "") -> str:
    """将 git 仓库地址组装为 uv 接受的 PEP 508 直接引用。

    形如 ``[name @ ]git+<url>[@<ref>][#subdirectory=<path>]``。包含 ``git+`` 前缀时原样沿用，
    便于直接粘贴 uv 文档中的写法。

    :param url: 仓库地址。
    :param ref: 分支、标签或提交。
    :param subdir: 包在仓库中的子目录。
    :param dist: 分发名，指定时组装为 ``name @`` 形式，否则由 uv 从仓库的 ``pyproject.toml`` 推断。
    :return: 传递给 ``uv pip install`` 的参数项。
    :raises CliError: 地址为空，或地址中已包含 ref 或片段而参数又重复指定。
    """
    address = url.strip()
    if not address:
        raise CliError(i18n.t("cli.module.git.url_required"))
    base = address if address.startswith(GIT_PREFIX) else GIT_PREFIX + address
    head, _, fragment = base.partition("#")
    existing = dict(part.split("=", 1) for part in fragment.split("&") if "=" in part)
    # ref 仅能跟在路径之后，路径末段中的 @ 才是 ref，userinfo 的 @（git@host）出现在更前面。
    if ref:
        if "@" in head.rpartition("/")[2]:
            raise CliError(i18n.t("cli.module.git.ref_conflict"))
        head = f"{head}@{ref}"
    if subdir:
        if "subdirectory" in existing:
            raise CliError(i18n.t("cli.module.git.subdir_conflict"))
        existing["subdirectory"] = subdir
    if existing:
        fragment = "&".join(f"{key}={value}" for key, value in existing.items())
    spec = head + (f"#{fragment}" if fragment else "")
    return f"{dist} @ {spec}" if dist else spec


def uninstall_argv(python: Path, dists: Sequence[str]) -> list[str]:
    """``uv pip uninstall --python <解释器>`` 的 argv。"""
    return [uv_binary(), "pip", "uninstall", "--python", str(python), *dists]


def dry_run_confirm_argv(python: Path, specs: Sequence[str]) -> list[str]:
    """构造 ``--dry-run`` 用的解析检查 argv，仅求解依赖并跳过磁盘写入。"""
    return [uv_binary(), "pip", "install", "--dry-run", "--python", str(python), *specs]


def summarize_uv_error(stderr: str, *, limit: int = 3) -> str:
    """将 uv 解析器的原始错误信息提炼为可读说明。

    uv 的冲突说明以 ``Because ...`` 起句，逐条列出约束来源。提取前若干条即可说明矛盾，
    完整输出留给 ``--verbose``。

    :param stderr: uv 的标准错误。
    :param limit: 最多摘录的约束条数。
    :return: 面向用户的简要说明。
    """
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    reasons = [line for line in lines if line.startswith(("Because", "The conflict is caused by", "hint:"))]
    if not reasons:
        reasons = lines[-limit:]
    picked = reasons[:limit]
    text = i18n.t("cli.common.clause_separator").join(picked) if picked else i18n.t("cli.venv_engine.uv_no_reason")
    return i18n.t("cli.venv_engine.dependency_resolve_failed", detail=text)


@dataclass
class CommandRunner:
    """外部命令的执行器。

    :param dry_run: 为 ``True`` 时仅打印 argv 并跳过实际执行，用于校验与离线检查。
    :param verbose: 为 ``True`` 时将命令本身一并回显。
    """

    dry_run: bool = False
    verbose: bool = False

    def run(self, argv: Sequence[str], *, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        """执行命令并捕获文本输出。"""
        if self.dry_run:
            console.print(f"[dim]$ {escape(' '.join(argv))}[/dim]")
            return subprocess.CompletedProcess(list(argv), 0, stdout="", stderr="")
        try:
            completed = subprocess.run(  # noqa: S603
                list(argv),
                env=dict(env) if env is not None else None,
                check=False,
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise CliError(i18n.t("cli.venv_engine.exec_failed", command=argv[0], error=exc)) from exc
        if self.verbose:
            for stream in (completed.stdout, completed.stderr):
                if stream and stream.strip():
                    console.print(stream.rstrip())
        return completed

    def run_streaming(
        self, argv: Sequence[str], *, env: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """执行命令并实时转发输出。

        安装与卸载可能运行数分钟（解析依赖、下载 wheel、写入 venv）。采用逐行转发，
        可在耗时阶段持续输出 uv 的 ``Resolved … / Installed …`` 进度行，避免界面长时间无输出。

        输出重定向至 stderr，从而保持 ``--json`` 的 stdout 干净，同时保留末尾若干行供失败时生成摘要。
        """
        if self.dry_run:
            console.print(f"[dim]$ {escape(' '.join(argv))}[/dim]")
            return subprocess.CompletedProcess(list(argv), 0, stdout="", stderr="")
        if self.verbose:
            err_console.print(f"[dim]$ {escape(' '.join(argv))}[/dim]")
        try:
            process = subprocess.Popen(  # noqa: S603
                list(argv),
                env=dict(env) if env is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            raise CliError(i18n.t("cli.venv_engine.exec_failed", command=argv[0], error=exc)) from exc
        tail: deque[str] = deque(maxlen=STREAM_TAIL_LINES)
        for line in process.stdout or ():
            stripped = line.rstrip()
            if not stripped:
                continue
            tail.append(stripped)
            err_console.print(f"[dim]{escape(stripped)}[/dim]")
        returncode = process.wait()
        return subprocess.CompletedProcess(list(argv), returncode, stdout="", stderr="\n".join(tail))

    def run_checked(
        self, argv: Sequence[str], *, what: str, env: Mapping[str, str] | None = None, stream: bool = False
    ) -> None:
        """执行命令，失败时抛出包含错误摘要的异常。

        :param what: 操作描述，用于成功与失败消息。
        :param stream: 设为 ``True`` 时实时转发输出，供耗时命令显示进度。
        """
        completed = self.run_streaming(argv, env=env) if stream else self.run(argv, env=env)
        if completed.returncode != 0:
            detail = summarize_uv_error(completed.stderr or completed.stdout or "")
            raise CliError(i18n.t("cli.common.action_failed", what=what, detail=detail))
        ok(i18n.t("cli.common.action_done", what=what))


_PROBE_SCRIPT = r"""
import json, os, sys
from importlib import metadata

GROUPS = ("akaribot.modules", "akaribot.adapters")


def norm(name):
    return name.strip().lower().replace("_", "-").replace(".", "-")


wanted = {norm(item) for item in json.loads(os.environ.get("AKARI_PROBE_NAMES", "[]"))}
# 界面需要管理环境中的全部依赖（包含 httpx 等间接依赖），因此除按需过滤外还支持返回全部包。
wanted_all = os.environ.get("AKARI_PROBE_ALL") == "1"
# 分发名前缀由调用方统一传入，避免在多处重复维护固定前缀。
prefix = os.environ.get("AKARI_PROBE_PREFIX") or "akari-bot-"
distributions = {}
for dist in metadata.distributions():
    raw = (dist.metadata["Name"] if dist.metadata else None) or ""
    if not raw:
        continue
    name = norm(raw)
    entry_points = {}
    try:
        for entry in dist.entry_points:
            entry_points[f"{entry.group}|{entry.name}"] = entry.value
    except Exception:
        entry_points = {}
    is_akari = name.startswith(prefix)
    in_groups = any(key.split("|", 1)[0] in GROUPS for key in entry_points)
    if name in distributions or not (wanted_all or is_akari or in_groups or name in wanted):
        continue
    info = {
        "name": raw,
        "version": dist.version or "",
        "entry_points": entry_points,
        "requires": [],
        "editable": False,
    }
    if wanted_all or is_akari or name in wanted:
        try:
            info["requires"] = [str(item) for item in (dist.requires or [])]
        except Exception:
            info["requires"] = []
    try:
        payload = dist.read_text("direct_url.json")
    except Exception:
        payload = None
    if payload:
        try:
            data = json.loads(payload)
        except Exception:
            data = {}
        url = data.get("url") or ""
        info["editable"] = bool((data.get("dir_info") or {}).get("editable"))
        # 原样返回来源地址，用于识别 git 直接引用安装后的分发名。
        info["url"] = url
        if url.startswith("file://"):
            info["path"] = url[len("file://") :]
    distributions[name] = info
print(json.dumps({"python": sys.executable, "distributions": distributions}, sort_keys=True))
"""


@dataclass(frozen=True)
class InstalledDist:
    """目标环境中的一个已安装包。

    :param dist: 规范化包名。
    :param version: 版本。
    :param path: 可编辑或本机目录安装的源目录。
    :param editable: 是否为可编辑安装。
    :param requires: metadata 中的依赖声明。
    :param entry_points: ``"<group>|<name>" -> value``。
    :param url: 直接引用的来源地址（``direct_url.json`` 的 ``url``），非直接引用安装时为空字符串。
    """

    dist: str
    version: str = ""
    path: Path | None = None
    editable: bool = False
    requires: tuple[str, ...] = ()
    entry_points: Mapping[str, str] = field(default_factory=dict)
    url: str = ""

    def requirement(self) -> str:
        """重新安装至另一环境时使用的 uv 参数项。"""
        if self.path is not None and self.path.exists():
            if self.editable:
                return f"--editable={self.path}"
            return str(self.path)
        if self.version:
            return f"{self.dist}=={self.version}"
        return self.dist


def _probe_env(names: Sequence[str], *, all_distributions: bool = False) -> dict[str, str]:
    result = dict(os.environ)
    result[PROBE_NAMES_ENV] = json.dumps([canonical(name) for name in names])
    result[PROBE_PREFIX_ENV] = AKARIBOT_PREFIX
    if all_distributions:
        result[PROBE_ALL_ENV] = "1"
    else:
        result.pop(PROBE_ALL_ENV, None)
    result["PYTHONIOENCODING"] = "utf-8"
    return result


def is_akari_dist(info: InstalledDist) -> bool:
    """判断已安装包是否属于 AkariBot（名称携带特定前缀，或提供了模块或适配器入口点）。"""
    if canonical(info.dist).startswith(AKARIBOT_PREFIX):
        return True
    return any(key.split("|", 1)[0] in AKARIBOT_ENTRY_POINT_GROUPS for key in info.entry_points)


def probe_environment(
    python: Path,
    *,
    names: Sequence[str] = (),
    all_distributions: bool = False,
    timeout: float = 120.0,
) -> dict[str, InstalledDist]:
    """查询目标解释器中已安装的包，以及指定名称的包详情。

    :param python: 目标解释器。
    :param names: 额外需要读取 metadata 的分发名（用于依赖冲突检查）。
    :param all_distributions: 为 ``True`` 时返回环境中的全部已安装包（包含间接依赖），否则仅返回 AkariBot 相关包。
    :return: 规范化分发名到已安装信息的映射。
    :raises CliError: 解释器不存在或探测失败。
    """
    if not Path(python).is_file():
        raise CliError(i18n.t("cli.venv_engine.interpreter_missing", python=python))
    try:
        completed = subprocess.run(  # noqa: S603
            [str(python), "-c", _PROBE_SCRIPT],
            env=_probe_env(names, all_distributions=all_distributions),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise CliError(i18n.t("cli.venv_engine.probe_timeout", python=python)) from exc
    except OSError as exc:
        raise CliError(i18n.t("cli.venv_engine.exec_failed", command=python, error=exc)) from exc
    if completed.returncode != 0:
        tail = "\n".join((completed.stderr or "").strip().splitlines()[-3:])
        raise CliError(i18n.t("cli.venv_engine.probe_failed", python=python, code=completed.returncode, tail=tail))
    try:
        payload = extract_json(completed.stdout or "")
    except CliError as exc:
        raise CliError(i18n.t("cli.venv_engine.probe_unparsable", error=exc)) from exc
    result: dict[str, InstalledDist] = {}
    for name, item in (payload.get("distributions") or {}).items():
        path = item.get("path")
        result[canonical(name)] = InstalledDist(
            dist=canonical(name),
            version=str(item.get("version") or ""),
            path=Path(path) if path else None,
            editable=bool(item.get("editable")),
            requires=tuple(item.get("requires") or ()),
            entry_points={str(key): str(value) for key, value in (item.get("entry_points") or {}).items()},
            url=str(item.get("url") or ""),
        )
    return result


def entry_point_map(dists: Mapping[str, InstalledDist]) -> dict[str, str]:
    """将多个包的 entry points 转换为 ``"<dist>|group|name" -> value`` 映射。"""
    result: dict[str, str] = {}
    for dist, info in dists.items():
        for key, value in info.entry_points.items():
            result[f"{dist}|{key}"] = value
    return result


def compare_entry_points(source: Mapping[str, InstalledDist], target: Mapping[str, InstalledDist]) -> list[str]:
    """比较 2 个环境的 entry points，返回差异描述。

    :param source: 源环境的已安装包。
    :param target: 目标环境的已安装包。
    :return: 差异列表，为空表示一致。
    """
    source_points = entry_point_map(source)
    target_points = entry_point_map(target)
    problems: list[str] = []
    for key, value in source_points.items():
        actual = target_points.get(key)
        if actual is None:
            problems.append(i18n.t("cli.venv_engine.entry_point_missing", name=key, value=value))
        elif actual != value:
            problems.append(i18n.t("cli.venv_engine.entry_point_mismatch", name=key, source=value, target=actual))
    return problems


def probe_api_version(python: Path) -> int | None:
    """在目标解释器中读取 core 的公开 API 版本。"""
    if not Path(python).is_file():
        return None
    code = "from akaribot.core.registry import CORE_API_VERSION as v; print(v)"
    try:
        completed = subprocess.run(  # noqa: S603
            [str(python), "-c", code], check=False, capture_output=True, text=True, timeout=60.0
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    try:
        return int((completed.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


@dataclass(frozen=True)
class WorkspacePackage:
    """工作区内的一个本机包。

    :param dist: 分发名。
    :param version: ``[project].version``。
    :param path: 包根目录。
    :param dependencies: ``[project].dependencies`` 的原始依赖声明。
    :param module_names: ``akaribot.modules`` entry point 名称。
    :param adapter_names: ``akaribot.adapters`` entry point 名称。
    :param requires_core_api: ``manifest.toml`` 声明的 core API 区间。
    :param provides_modules: ``manifest.toml`` 声明的模块名称。
    :param owned_tables: ``manifest.toml`` 声明的数据表。
    """

    dist: str
    version: str
    path: Path
    dependencies: tuple[str, ...] = ()
    module_names: tuple[str, ...] = ()
    adapter_names: tuple[str, ...] = ()
    requires_core_api: str = ""
    provides_modules: tuple[str, ...] = ()
    owned_tables: tuple[str, ...] = ()


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def package_root_from_entry_point(pyproject: Path, import_path: str) -> Path | None:
    """由 entry point 的导入路径定位导入包目录。

    源码根目录优先查找包根目录，其次查找 ``src`` 目录，与 ``tools/build_registry.py`` 的 ``package_root()`` 保持一致。
    CLI 独立实现该规则以保持与 core 及仓库工具彼此独立，并通过用例验证一致性。

    :param pyproject: 该包的 ``pyproject.toml``。
    :param import_path: entry point 的取值，例如 ``akaribot.modules.wiki``。
    :return: 导入包目录，2 种布局均不存在时为 ``None``。
    """
    for base in (pyproject.parent, pyproject.parent / "src"):
        root = base
        for part in import_path.split("."):
            root = root / part
        if root.is_dir():
            return root
    return None


def entry_point_manifest(pyproject: Path, entry_points: Mapping[str, Any]) -> dict[str, Any]:
    """读取入口点指向的导入包目录下的 ``manifest.toml``。

    仓库约定 manifest 仅从 entry point 指向的导入包目录读取。
    发现层与 registry 生成工具均按导入路径定位包根目录，locales、assets 与 migrations 均相对该目录解析。

    存在多个入口点时使用第一个能定位到包目录的清单。该规则与生成工具“每个成员包恰好包含 1 个模块或适配器入口点”的标准一致。

    :param pyproject: 该包的 ``pyproject.toml``。
    :param entry_points: ``[project.entry-points]`` 表。
    :return: 清单内容，无法定位包目录或文件缺失时为空字典。
    """
    for group in AKARIBOT_ENTRY_POINT_GROUPS:
        targets = entry_points.get(group)
        if not isinstance(targets, dict):
            continue
        for name in sorted(targets):
            root = package_root_from_entry_point(pyproject, str(targets[name]))
            if root is not None:
                return _read_toml(root / MANIFEST_FILENAME)
    return {}


def workspace_index(workspace_root: Path) -> dict[str, WorkspacePackage]:
    """扫描工作区内的全部成员包，按规范化分发名索引。

    :param workspace_root: 工作区根目录。
    :return: 分发名到工作区包信息的映射。
    """
    index: dict[str, WorkspacePackage] = {}
    for pattern in WORKSPACE_PYPROJECT_PATTERNS:
        for pyproject in sorted(workspace_root.glob(pattern)):
            data = _read_toml(pyproject)
            project = data.get("project") or {}
            dist = str(project.get("name") or "")
            if not dist:
                continue
            entry_points = (project.get("entry-points") or {}) if isinstance(project.get("entry-points"), dict) else {}
            manifest = entry_point_manifest(pyproject, entry_points)
            index[canonical(dist)] = WorkspacePackage(
                dist=dist,
                version=str(project.get("version") or ""),
                path=pyproject.parent,
                dependencies=tuple(str(item) for item in (project.get("dependencies") or ())),
                module_names=tuple((entry_points.get("akaribot.modules") or {}).keys()),
                adapter_names=tuple((entry_points.get("akaribot.adapters") or {}).keys()),
                requires_core_api=str(manifest.get("requires_core_api") or DEFAULT_REQUIRES_CORE_API),
                provides_modules=tuple(str(item) for item in (manifest.get("provides_modules") or ())),
                owned_tables=tuple(str(item) for item in (manifest.get("owned_tables") or ())),
            )
    return index


def workspace_lookup(
    index: Mapping[str, WorkspacePackage], name: str, *, kind: str | None = None
) -> WorkspacePackage | None:
    """在工作区索引中按照包名、简称或 entry point 名称查找。"""
    wanted = canonical(name)
    if wanted in index:
        return index[wanted]
    prefixes = [f"akari-bot-{kind}-"] if kind else ["akari-bot-module-", "akari-bot-adapter-"]
    for prefix in prefixes:
        candidate = prefix + wanted
        if candidate in index:
            return index[candidate]
    for package in index.values():
        if wanted in {canonical(item) for item in (*package.module_names, *package.adapter_names)}:
            return package
    return None


def local_dependency_closure(index: Mapping[str, WorkspacePackage], root: WorkspacePackage) -> list[WorkspacePackage]:
    """计算工作区内部的依赖闭包，按先依赖、后目标包的顺序返回。

    闭包内仅包含工作区中的本机成员包。已发布至 PyPI 的依赖仍由 uv 正常解析，
    未发布的本机成员包必须明确指定路径，否则 uv 会前往索引中查找同名包。

    :param index: :func:`workspace_index` 的结果。
    :param root: 起始包。
    :return: 有序的工作区包列表。
    """
    ordered: list[WorkspacePackage] = []
    seen: set[str] = set()

    def visit(package: WorkspacePackage) -> None:
        key = canonical(package.dist)
        if key in seen:
            return
        seen.add(key)
        for text in package.dependencies:
            try:
                requirement = Requirement(text)
            except InvalidRequirement:
                continue
            dependency = index.get(canonical(requirement.name))
            if dependency is not None:
                visit(dependency)
        ordered.append(package)

    visit(root)
    return ordered


def _spec_with_version(dist: str, version: str | None, *, extra: Sequence[str] = ()) -> str:
    base = dist + ("[" + ",".join(extra) + "]" if extra else "")
    if not version:
        return base
    if version[0] in "<>=!~":
        return f"{base}{version}"
    return f"{base}=={version}"


def _specs_for_paths(
    paths: Sequence[WorkspacePackage], *, editable: bool, extra: Sequence[str] = ()
) -> tuple[str, ...]:
    specs: list[str] = []
    for item in paths:
        suffix = ""
        if extra and item is paths[-1]:
            suffix = "[" + ",".join(extra) + "]"
        if editable:
            specs.append(f"--editable={item.path}{suffix}")
        else:
            specs.append(f"{item.path}{suffix}")
    return tuple(specs)


@dataclass(frozen=True)
class InstallTarget:
    """解析完成的安装目标。

    :param dist: 分发名。
    :param version: 目标版本，本机路径模式下来自 ``pyproject.toml``。
    :param specs: 直接传递给 uv 的参数项。
    :param requires_core_api: 声明的 core API 区间。
    :param provides_modules: 该包提供的模块名称。
    :param owned_tables: 该包拥有的数据表。
    :param dependencies: 该包的依赖声明（本机源码可见时非空）。
    :param source: ``workspace`` / ``path`` / ``registry`` / ``dist`` / ``git``。
    :param editable: 是否以可编辑方式安装。
    :param path: 本机包根目录。
    """

    dist: str
    version: str = ""
    specs: tuple[str, ...] = ()
    requires_core_api: str = ""
    provides_modules: tuple[str, ...] = ()
    owned_tables: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    source: str = "registry"
    editable: bool = False
    path: Path | None = None


def path_target(
    path: Path, *, editable: bool = True, extra: Sequence[str] = (), workspace_root: Path | None = None
) -> InstallTarget:
    """由本机目录构造安装目标。目录位于工作区内时补全工作区内的依赖闭包。

    :param path: 包根目录。
    :param editable: 是否以可编辑方式安装。
    :param extra: 该包需要安装的 extra。
    :param workspace_root: 已知的工作区根目录，默认自动向上查找。
    :return: 安装目标。
    :raises CliError: 目录中未包含可识别的 ``pyproject.toml``。
    """
    root = Path(path).expanduser().resolve()
    data = _read_toml(root / "pyproject.toml")
    project = data.get("project") or {}
    dist = str(project.get("name") or "")
    if not dist:
        raise CliError(i18n.t("cli.venv_engine.no_pyproject", path=root))
    workspace = workspace_root or find_workspace_root(root)
    paths: list[WorkspacePackage] = []
    if workspace is not None:
        index = workspace_index(workspace)
        package = index.get(canonical(dist))
        if package is not None:
            paths = local_dependency_closure(index, package)
    if not paths:
        paths = [
            WorkspacePackage(
                dist=dist,
                version=str(project.get("version") or ""),
                path=root,
                dependencies=tuple(str(item) for item in (project.get("dependencies") or ())),
            )
        ]
    return InstallTarget(
        dist=dist,
        version=paths[-1].version,
        specs=_specs_for_paths(paths, editable=editable, extra=extra),
        requires_core_api=paths[-1].requires_core_api,
        provides_modules=paths[-1].provides_modules,
        owned_tables=paths[-1].owned_tables,
        dependencies=paths[-1].dependencies,
        source="workspace" if workspace is not None else "path",
        editable=editable,
        path=root,
    )


def find_workspace_root(path: Path) -> Path | None:
    """从指定目录向上查找工作区根目录（包含 ``packages`` 目录且其中存在 pyproject 的目录）。"""
    for candidate in (path, *path.parents):
        packages = candidate / "packages"
        if packages.is_dir() and any(packages.glob("*/pyproject.toml")):
            return candidate
    return None


def workspace_target(
    workspace_root: Path,
    name: str,
    *,
    kind: str | None = None,
    editable: bool = True,
    extra: Sequence[str] = (),
    index: Mapping[str, WorkspacePackage] | None = None,
) -> InstallTarget | None:
    """在本机工作区中解析包名。

    :param workspace_root: 工作区根目录。
    :param name: 分发名、简称或 entry point 名称。
    :param kind: ``module`` 或 ``adapter``，用于按前缀约束查找。
    :param index: 可选的已扫描工作区索引，传入时复用以避免重复扫描磁盘。
    :return: 安装目标，工作区中未包含该包时为 ``None``。
    """
    resolved_index = workspace_index(workspace_root) if index is None else index
    package = workspace_lookup(resolved_index, name, kind=kind)
    if package is None:
        return None
    paths = local_dependency_closure(resolved_index, package)
    return InstallTarget(
        dist=package.dist,
        version=package.version,
        specs=_specs_for_paths(paths, editable=editable, extra=extra),
        requires_core_api=package.requires_core_api,
        provides_modules=package.provides_modules or tuple((*package.module_names,)),
        owned_tables=package.owned_tables,
        dependencies=package.dependencies,
        source="workspace",
        editable=editable,
        path=package.path,
    )


@dataclass(frozen=True)
class RegistryEntry:
    """registry.json 中的包条目记录。"""

    name: str
    dist: str
    latest: str = ""
    kind: str = "module"
    requires_core_api: str = ""
    provides_modules: tuple[str, ...] = ()
    legacy_module_map: tuple[str, ...] = ()
    developers: tuple[str, ...] = ()
    summary: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], *, kind: str = "module") -> RegistryEntry:
        """通过 JSON 记录构造。"""
        summary = data.get("summary")
        return cls(
            name=str(data.get("name") or ""),
            dist=str(data.get("dist") or data.get("name") or ""),
            latest=str(data.get("latest") or data.get("version") or ""),
            kind=str(data.get("kind") or kind),
            requires_core_api=str(data.get("requires_core_api") or ""),
            provides_modules=tuple(str(item) for item in (data.get("provides_modules") or ())),
            legacy_module_map=tuple(str(item) for item in (data.get("legacy_module_map") or ())),
            developers=tuple(str(item) for item in (data.get("developers") or data.get("authors") or ())),
            summary={str(key): str(value) for key, value in summary.items()} if isinstance(summary, Mapping) else {},
        )


@dataclass
class RegistryCatalog:
    """远程 registry.json 的本机视图。"""

    entries: dict[str, RegistryEntry] = field(default_factory=dict)
    generated_at: str = ""
    source: str = ""
    from_cache: bool = False

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any], *, source: str = "") -> RegistryCatalog:
        """由 registry.json 的内容构造。"""
        catalog = cls(generated_at=str(payload.get("generated_at") or ""), source=source)
        core = payload.get("core")
        if isinstance(core, Mapping):
            entry = RegistryEntry.from_mapping(core, kind="core")
            if entry.dist:
                catalog.entries[canonical(entry.dist)] = entry
        for group, kind in (("modules", "module"), ("adapters", "adapter")):
            for item in payload.get(group) or ():
                if not isinstance(item, Mapping):
                    continue
                entry = RegistryEntry.from_mapping(item, kind=kind)
                if entry.dist:
                    catalog.entries[canonical(entry.dist)] = entry
        # 兼容单个 packages 列表按 kind 字段逐项分类的格式。
        for item in payload.get("packages") or ():
            if not isinstance(item, Mapping):
                continue
            entry = RegistryEntry.from_mapping(item, kind=str(item.get("kind") or "module"))
            if entry.dist:
                catalog.entries[canonical(entry.dist)] = entry
        return catalog

    @classmethod
    def load(
        cls,
        sources: Sequence[str] | None = None,
        *,
        cache_dir: Path | None = None,
        ttl: float | None = None,
        offline: bool = False,
    ) -> RegistryCatalog:
        """获取 registry.json 并支持 ETag 缓存，请求失败时回退至本机缓存。

        :param sources: 来源 URL 列表，按序尝试，为空时使用 CLI 包内默认配置。
        :param cache_dir: 缓存目录，默认为 ``$AKARIBOT_CACHE_DIR`` 或 ``~/.cache/akaribot``。
        :param ttl: 缓存的软过期秒数，为空时使用 CLI 包内默认配置。
        :param offline: 为 ``True`` 时仅使用缓存。
        :return: 远程索引视图。
        :raises CliError: 全部来源不可用且无可用缓存。
        """
        resolved_sources = default_registry_sources() if sources is None else tuple(sources)
        resolved_ttl = default_registry_cache_ttl() if ttl is None else ttl
        directory = cache_dir or default_cache_dir()
        cache_path = directory / "registry.json"
        stamp_path = directory / "registry.stamp.json"
        cached = _read_json(cache_path)
        if offline:
            if cached is None:
                raise CliError(i18n.t("cli.venv_engine.offline_no_cache", path=cache_path))
            return cls.from_payload(cached, source=str(cache_path)).mark_cached()
        stamp = _read_json(stamp_path)
        if cached is not None and resolved_ttl > 0 and isinstance(stamp, Mapping):
            fetched_at = stamp.get("fetched_at")
            cached_source = stamp.get("source")
            if (
                cached_source in resolved_sources
                and isinstance(fetched_at, (int, float))
                and not isinstance(fetched_at, bool)
                and (time.time() - float(fetched_at)) < resolved_ttl
            ):
                return cls.from_payload(cached, source=str(cached_source)).mark_cached()
        import httpx

        errors: list[str] = []
        for url in resolved_sources:
            etag = ""
            if isinstance(stamp, Mapping) and stamp.get("source") == url:
                etag = str(stamp.get("etag") or "")
            headers = {"If-None-Match": etag} if etag else {}
            try:
                response = httpx.get(url, headers=headers, timeout=15.0, follow_redirects=True)
            except httpx.HTTPError as exc:
                errors.append(i18n.t("cli.venv_engine.registry_source_error", url=url, error=exc))
                continue
            if response.status_code == 304 and cached is not None:
                directory.mkdir(parents=True, exist_ok=True)
                stamp_path.write_text(
                    json.dumps(
                        {"source": url, "etag": response.headers.get("etag") or etag, "fetched_at": time.time()}
                    ),
                    encoding="utf-8",
                )
                return cls.from_payload(cached, source=url).mark_cached()
            if response.status_code != 200:
                errors.append(
                    i18n.t("cli.venv_engine.registry_source_error", url=url, error=f"HTTP {response.status_code}")
                )
                continue
            try:
                payload = response.json()
            except ValueError as exc:
                errors.append(
                    i18n.t(
                        "cli.venv_engine.registry_source_error",
                        url=url,
                        error=i18n.t("cli.venv_engine.registry_bad_json", error=exc),
                    )
                )
                continue
            if not isinstance(payload, Mapping):
                errors.append(i18n.t("cli.venv_engine.registry_not_object", url=url))
                continue
            directory.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            stamp_path.write_text(
                json.dumps({"source": url, "etag": response.headers.get("etag", ""), "fetched_at": time.time()}),
                encoding="utf-8",
            )
            return cls.from_payload(payload, source=url)
        if cached is not None:
            console.print(f"[yellow]{i18n.t('cli.venv_engine.registry_cache_fallback')}[/yellow]")
            return cls.from_payload(cached, source=str(cache_path)).mark_cached()
        detail = i18n.t("cli.common.clause_separator").join(errors) or i18n.t("cli.venv_engine.registry_no_source")
        raise CliError(i18n.t("cli.venv_engine.registry_unavailable", detail=detail))

    def mark_cached(self) -> RegistryCatalog:
        """标记为来自缓存。"""
        self.from_cache = True
        return self

    def find(self, name: str) -> RegistryEntry | None:
        """按照包名、简称、``provides_modules`` 或旧版名称查找。"""
        wanted = canonical(name)
        if wanted in self.entries:
            return self.entries[wanted]
        for entry in self.entries.values():
            names = {canonical(entry.dist), canonical(entry.name)}
            names.update(canonical(item) for item in (*entry.provides_modules, *entry.legacy_module_map))
            if wanted in names:
                return entry
        return None

    def latest(self, dist: str) -> str | None:
        """指定包在 registry 中的最新版本。"""
        entry = self.entries.get(canonical(dist))
        return entry.latest if entry and entry.latest else None


def default_cache_dir() -> Path:
    """返回 registry 缓存目录，优先使用 ``$AKARIBOT_CACHE_DIR``，默认回退至 ``~/.cache/akaribot``。"""
    override = os.environ.get(CACHE_DIR_ENV)
    if override:
        return Path(override).expanduser()
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "akaribot"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def registry_target(
    catalog: RegistryCatalog,
    name: str,
    *,
    version: str | None = None,
    kind: str | None = None,
    extra: Sequence[str] = (),
) -> InstallTarget | None:
    """在 registry 中解析包名，获取完整包名与版本约束。"""
    entry = catalog.find(name)
    if entry is None:
        return None
    if kind and entry.kind not in (kind, "unknown"):
        return None
    spec_version = version or (entry.latest or None)
    return InstallTarget(
        dist=entry.dist,
        version=entry.latest,
        specs=(_spec_with_version(entry.dist, spec_version, extra=extra),),
        requires_core_api=entry.requires_core_api,
        provides_modules=entry.provides_modules,
        source="registry",
    )


def _candidate_hint(names: Sequence[str]) -> str:
    if not names:
        return ""
    return "\n" + i18n.t("cli.venv_engine.candidate_hint", names=i18n.t("cli.common.list_separator").join(names))


def available_names(
    *,
    workspace_root: Path | None = None,
    catalog: RegistryCatalog | None = None,
    kind: str | None = None,
    limit: int = 24,
) -> list[str]:
    """列出该来源下可安装的简称，供未找到包时提供候选列表。

    :param workspace_root: 工作区根目录，非空时读取本机工作区成员。
    :param catalog: 已加载的 registry。
    :param kind: ``module`` 或 ``adapter``，``None`` 表示两者均包含。
    :param limit: 最多返回的名称数量。
    :return: 排序后的简称列表。
    """
    names: list[str] = []
    if workspace_root is not None:
        for package in workspace_index(workspace_root).values():
            if canonical(package.dist) == CORE_DIST:
                continue
            if kind == "adapter" and not package.adapter_names:
                continue
            if kind == "module" and not package.module_names:
                continue
            names.extend(package.adapter_names or package.module_names)
    elif catalog is not None:
        for entry in catalog.entries.values():
            if entry.kind == "core" or (kind is not None and entry.kind != kind):
                continue
            names.append(entry.name)
    return sorted(dict.fromkeys(names))[:limit]


def resolve_target(
    name: str | None,
    *,
    workspace_root: Path | None = None,
    catalog: RegistryCatalog | None = None,
    dist: str | None = None,
    version: str | None = None,
    editable_path: Path | None = None,
    extra: Sequence[str] = (),
    kind: str | None = None,
) -> InstallTarget:
    """将命令行提供的名称解析为安装目标，工作区与 registry 2 条路径共用。

    解析优先级依次为 ``-e/--editable`` 本机目录、工作区本机源码、registry 与分发名约定。

    :param name: 包名（简称或分发名）。
    :param workspace_root: 本机工作区根目录，非空时优先使用本机路径。
    :param catalog: 已加载的 registry，为 ``None`` 时跳过 registry 解析。
    :param dist: 直接指定分发名，跳过 registry 名称查找。
    :param version: 版本或版本区间。
    :param editable_path: ``-e`` 指定的本机目录。
    :param extra: 需要安装的 extra。
    :param kind: ``module`` 或 ``adapter``。
    :return: 安装目标。
    :raises CliError: 名称无法解析，或 registry 中不存在该包。
    """
    if editable_path is not None:
        target = path_target(editable_path, editable=True, extra=extra, workspace_root=workspace_root)
        return target
    query = dist or name
    if not query:
        raise CliError(i18n.t("cli.venv_engine.package_name_required"))
    if workspace_root is not None:
        target = workspace_target(workspace_root, query, kind=kind, extra=extra)
        if target is not None and dist is None:
            return target
        if target is not None and canonical(target.dist) == canonical(dist or ""):
            return target
        if target is None and dist is None:
            raise CliError(
                i18n.t("cli.venv_engine.workspace_package_missing", root=workspace_root, name=query)
                + _candidate_hint(available_names(workspace_root=workspace_root, kind=kind))
            )
    if not dist and catalog is not None:
        target = registry_target(catalog, query, version=version, kind=kind, extra=extra)
        if target is None:
            raise CliError(
                i18n.t("cli.venv_engine.registry_package_missing", name=query)
                + _candidate_hint(available_names(catalog=catalog, kind=kind))
            )
        return target
    if not dist:
        prefix = f"akari-bot-{kind}-" if kind else "akari-bot-module-"
        dist = prefix + canonical(query)
    return InstallTarget(
        dist=dist, version=version or "", specs=(_spec_with_version(dist, version, extra=extra),), source="dist"
    )


@dataclass(frozen=True)
class VenvStatus:
    """``akaribot venv status`` 的数据。

    :param mode: ``managed`` 或 ``external``。
    :param venv_dir: 托管 venv 的目标目录。
    :param python: 当前生效的解释器。
    :param exists: 解释器是否存在。
    :param packages: 已安装的 akaribot 包，探测失败时为 ``None``。
    :param error: 探测失败的原因。
    :param installed: 环境中的全部已安装包（包含间接依赖），未探测时为 ``None``。
    :param requirements: 实例清单中记录的运行库依赖声明。
    """

    mode: str
    venv_dir: Path
    python: Path
    exists: bool
    packages: Mapping[str, InstalledDist] | None = None
    error: str = ""
    installed: Mapping[str, InstalledDist] | None = None
    requirements: tuple[str, ...] = ()

    @property
    def package_count(self) -> int:
        """已安装的 akaribot 包数量。"""
        return len(self.packages or {})

    @property
    def installed_count(self) -> int:
        """当前环境中已安装包的总数。未探测时为 ``-1``。"""
        return -1 if self.installed is None else len(self.installed)

    @property
    def core_version(self) -> str | None:
        """core 的版本号。未安装时为 ``None``。"""
        info = (self.packages or {}).get(CORE_DIST)
        return info.version if info else None


def venv_status(instance: Instance, *, all_distributions: bool = True) -> VenvStatus:
    """采集 venv 状态。解释器缺失或探测失败均不抛出异常，交由命令层展示。

    :param instance: 目标实例。
    :param all_distributions: 设为 ``True`` 时一并返回环境中的全部已安装包，供界面展示清单。
    """
    mode = "managed" if instance.managed else "external"
    python = instance.python
    requirements = instance.meta.requirements
    if not instance.python_exists:
        return VenvStatus(
            mode,
            instance.venv_dir,
            python,
            False,
            None,
            i18n.t("cli.venv_engine.interpreter_missing_bare"),
            None,
            requirements,
        )
    try:
        installed = probe_environment(python, all_distributions=all_distributions)
    except CliError as exc:
        return VenvStatus(mode, instance.venv_dir, python, True, None, str(exc), None, requirements)
    packages = {name: info for name, info in installed.items() if is_akari_dist(info)}
    return VenvStatus(mode, instance.venv_dir, python, True, packages, "", installed, requirements)


def requirement_names(specs: Sequence[str]) -> dict[str, str]:
    """将记录的依赖声明映射到分发名，无法识别分发名的声明（例如直接 URL）直接跳过。

    :param specs: 依赖声明列表。
    :return: 规范化分发名到原始依赖声明的映射。
    """
    result: dict[str, str] = {}
    for spec in specs:
        try:
            name = canonical(Requirement(str(spec)).name)
        except InvalidRequirement:
            continue
        result.setdefault(name, str(spec))
    return result


def install_runtime_requirements(
    instance: Instance,
    python: Path,
    *,
    runner: CommandRunner,
) -> tuple[str, ...]:
    """将实例清单中记录的运行库安装至目标环境，返回实际传递给 uv 的依赖声明。

    adopt / recreate 会新建环境，仅当运行库记录在清单中时才会迁移至新环境。
    “仅安装至当前环境”的部分按约定保留在原有环境中。
    """
    specs = instance.meta.requirements
    if not specs:
        return ()
    runner.run_checked(
        install_argv(python, specs),
        what=i18n.t("cli.venv_engine.what_install_runtime"),
        stream=True,
        env=uv_environment(instance),
    )
    return specs


@dataclass(frozen=True)
class HostingReport:
    """adopt / release / recreate 的结果。

    :param action: 操作名称。
    :param source: 源解释器。
    :param target: 目标解释器。
    :param moved: 重新安装的分发名。
    :param removed_from_source: 从源环境卸载的分发名。
    :param detail: 面向用户的简要说明。
    """

    action: str
    source: Path
    target: Path
    moved: tuple[str, ...] = ()
    removed_from_source: tuple[str, ...] = ()
    detail: str = ""


def environment_root(python: Path) -> Path:
    """返回解释器所属的环境根目录。

    venv 中的解释器为 ``<环境>/bin/python``（Windows 为 ``<环境>\\Scripts\\python.exe``），
    仅当目录中包含 ``pyvenv.cfg`` 时才判定为虚拟环境。独立解释器按自身真实路径归入唯一位置。

    :param python: 解释器路径。
    :return: 环境根目录。
    """
    for candidate in (python.parent.parent, python.parent):
        if (candidate / VENV_MARKER_FILENAME).is_file():
            try:
                return candidate.resolve()
            except OSError:
                return candidate
    try:
        return python.resolve().parent
    except OSError:
        return python.parent


def _check_distinct(source: Path, target: Path) -> None:
    # 此处比较虚拟环境根目录。uv 创建的 venv 均将 bin/python 指向同一基础解释器，
    # 若按 resolve() 后的文件比较，会将 2 个不同的 venv 误判定为同一环境。
    if environment_root(source) == environment_root(target):
        raise CliError(i18n.t("cli.venv_engine.same_interpreter", python=source))


def adopt(
    instance: Instance,
    *,
    runner: CommandRunner | None = None,
    host_python: Path | None = None,
    python: str | None = None,
    keep_source: bool = False,
    force: bool = False,
) -> HostingReport:
    """从“使用当前环境”切换为“CLI 托管 venv”。

    执行步骤严格按以下顺序运行：

    - 枚举源环境已安装的 akaribot 包与版本。
    - 在目标环境全部安装完成并验证 entry points 一致。
    - 卸载源环境的包并更新实例元数据。

    先完成安装与验证再卸载源环境，避免中途失败导致 2 个环境均不完整且无法回退。

    :param instance: 目标实例。
    :param runner: 命令执行器。
    :param host_python: 源解释器，默认由 :func:`system_python` 解析。
    :param python: 创建 venv 使用的解释器，默认与源解释器相同以保持版本一致。
    :param keep_source: 设为 ``True`` 时不卸载源环境的包。
    :param force: 目标 venv 已存在时是否覆盖重建。
    :return: 结果报告。
    """
    runner = runner or CommandRunner()
    source_python = Path(host_python) if host_python else system_python()
    target_python = venv_python_path(instance.venv_dir)
    _check_distinct(source_python, target_python)

    step(1, 5, i18n.t("cli.venv_engine.step_enumerate_source", python=source_python))
    source_dists = probe_environment(source_python)
    if CORE_DIST not in source_dists:
        raise CliError(i18n.t("cli.venv_engine.source_missing_core", python=source_python))
    names = i18n.t("cli.common.list_separator").join(sorted(source_dists))
    console.print("  " + i18n.t("cli.venv_engine.package_count", count=len(source_dists), names=names))

    step(2, 5, i18n.t("cli.venv_engine.step_create_and_install", venv_dir=instance.venv_dir))
    if instance.venv_dir.exists() and any(instance.venv_dir.iterdir()) and not force:
        raise CliError(i18n.t("cli.venv_engine.target_venv_exists", venv_dir=instance.venv_dir))
    runner.run_checked(
        create_venv_argv(instance.venv_dir, python=python or str(source_python), clear=force),
        what=i18n.t("cli.venv_engine.what_create_venv"),
        env=uv_environment(instance),
    )
    specs = [info.requirement() for info in source_dists.values()]
    runner.run_checked(
        install_argv(target_python, specs),
        what=i18n.t("cli.venv_engine.what_install_to_venv"),
        stream=True,
        env=uv_environment(instance),
    )
    install_runtime_requirements(instance, target_python, runner=runner)

    step(3, 5, i18n.t("cli.venv_engine.step_verify_source"))
    if runner.dry_run:
        consumed = [info.requirement() for info in source_dists.values() if canonical(info.dist) != CLI_DIST]
        plan = i18n.t("cli.common.list_separator").join(consumed) or i18n.t("cli.venv_engine.none")
        console.print(f"[dim]{i18n.t('cli.venv_engine.adopt_dry_run', names=plan)}[/dim]")
        return HostingReport(
            "adopt",
            source_python,
            target_python,
            tuple(source_dists),
            (),
            i18n.t("cli.venv_engine.detail_dry_run"),
        )
    target_dists = probe_environment(target_python)
    problems = compare_entry_points(source_dists, target_dists)
    if problems:
        for item in problems[:10]:
            console.print(f"[red]  {escape(str(item))}[/red]")
        raise CliError(i18n.t("cli.venv_engine.entry_points_mismatch_source"))
    ok(i18n.t("cli.venv_engine.entry_points_consistent", count=len(source_dists)))

    step(4, 5, i18n.t("cli.venv_engine.step_uninstall_source"))
    removed: tuple[str, ...] = ()
    if keep_source:
        console.print(f"[dim]{i18n.t('cli.venv_engine.adopt_keep_source')}[/dim]")
    else:
        removable = [info.dist for info in source_dists.values() if canonical(info.dist) != CLI_DIST]
        if CLI_DIST in {canonical(item) for item in source_dists}:
            warn(i18n.t("cli.venv_engine.keep_cli_in_source", dist=CLI_DIST))
        if removable:
            runner.run_checked(
                uninstall_argv(source_python, removable),
                what=i18n.t("cli.venv_engine.what_uninstall_from_source"),
                stream=True,
                env=uv_environment(instance),
            )
            removed = tuple(removable)

    step(5, 5, i18n.t("cli.venv_engine.step_update_metadata"))
    relative = os.path.relpath(instance.venv_dir, instance.root)
    if Path(relative).is_absolute() or relative.startswith(".."):
        raise CliError(i18n.t("cli.venv_engine.venv_outside_instance", venv_dir=instance.venv_dir))
    if not runner.dry_run:
        instance.meta.set_venv(relative)
        instance.meta.save()
        instance.invalidate()
    ok(i18n.t("cli.venv_engine.switched_to_managed", venv=relative))
    return HostingReport(
        "adopt",
        source_python,
        target_python,
        tuple(source_dists),
        removed,
        i18n.t("cli.venv_engine.detail_venv_written", venv=relative),
    )


def release(
    instance: Instance,
    *,
    runner: CommandRunner | None = None,
    host_python: Path | None = None,
    keep_source: bool = False,
) -> HostingReport:
    """放弃托管，将实例 venv 中的包迁移至当前环境。

    执行顺序与 :func:`adopt` 相同且同样为强制约束。先在目标环境安装完成并验证，
    随后再卸载源环境的包，中途失败时实例 venv 仍完整可用。
    """
    runner = runner or CommandRunner()
    if not instance.managed:
        raise CliError(i18n.t("cli.venv_engine.release_not_managed"))
    source_python = venv_python_path(instance.venv_dir)
    target_python = Path(host_python) if host_python else system_python()
    _check_distinct(source_python, target_python)
    if not source_python.is_file():
        raise CliError(i18n.t("cli.venv_engine.instance_venv_python_missing", python=source_python))

    step(1, 4, i18n.t("cli.venv_engine.step_enumerate_venv", python=source_python))
    source_dists = probe_environment(source_python)
    if not source_dists:
        raise CliError(i18n.t("cli.venv_engine.instance_venv_no_packages", venv_dir=instance.venv_dir))
    names = i18n.t("cli.common.list_separator").join(sorted(source_dists))
    console.print("  " + i18n.t("cli.venv_engine.package_count", count=len(source_dists), names=names))

    step(2, 4, i18n.t("cli.venv_engine.step_install_current", python=target_python))
    specs = [info.requirement() for info in source_dists.values()]
    runner.run_checked(
        install_argv(target_python, specs),
        what=i18n.t("cli.venv_engine.what_install_to_current"),
        stream=True,
        env=uv_environment(instance),
    )
    install_runtime_requirements(instance, target_python, runner=runner)

    step(3, 4, i18n.t("cli.venv_engine.step_verify_venv"))
    if runner.dry_run:
        console.print(f"[dim]{i18n.t('cli.venv_engine.release_dry_run')}[/dim]")
        return HostingReport(
            "release",
            source_python,
            target_python,
            tuple(source_dists),
            (),
            i18n.t("cli.venv_engine.detail_dry_run"),
        )
    target_dists = probe_environment(target_python)
    problems = compare_entry_points(source_dists, target_dists)
    if problems:
        for item in problems[:10]:
            console.print(f"[red]  {escape(str(item))}[/red]")
        raise CliError(i18n.t("cli.venv_engine.entry_points_mismatch_venv"))
    ok(i18n.t("cli.venv_engine.entry_points_consistent", count=len(source_dists)))

    step(4, 4, i18n.t("cli.venv_engine.step_uninstall_venv_and_metadata"))
    removed: tuple[str, ...] = ()
    if keep_source:
        console.print(f"[dim]{i18n.t('cli.venv_engine.release_keep_source')}[/dim]")
    else:
        running_inside = target_python.resolve() == source_python.resolve()
        removable = [
            info.dist for info in source_dists.values() if not (running_inside and canonical(info.dist) == CLI_DIST)
        ]
        if running_inside and len(removable) != len(source_dists):
            warn(i18n.t("cli.venv_engine.keep_cli_in_venv", dist=CLI_DIST))
        if removable:
            runner.run_checked(
                uninstall_argv(source_python, removable),
                what=i18n.t("cli.venv_engine.what_uninstall_from_venv"),
                stream=True,
                env=uv_environment(instance),
            )
            removed = tuple(removable)
    instance.meta.set_venv("")
    instance.meta.save()
    instance.invalidate()
    ok(i18n.t("cli.venv_engine.switched_to_external", venv_dir=instance.venv_dir))
    return HostingReport(
        "release",
        source_python,
        target_python,
        tuple(source_dists),
        removed,
        i18n.t("cli.venv_engine.detail_venv_cleared"),
    )


def recreate(
    instance: Instance,
    *,
    runner: CommandRunner | None = None,
    python: str | None = None,
    force: bool = False,
) -> HostingReport:
    """重建实例 venv，用于 Python 升级后修复。

    新环境在临时目录中安装完成并验证通过后再替换原目录，失败时旧 venv 保持原样。
    """
    runner = runner or CommandRunner()
    if not instance.managed:
        raise CliError(i18n.t("cli.venv_engine.recreate_not_managed"))
    old_python = venv_python_path(instance.venv_dir)
    if not old_python.is_file():
        raise CliError(i18n.t("cli.venv_engine.recreate_python_missing", python=old_python))

    step(1, 4, i18n.t("cli.venv_engine.step_enumerate_existing"))
    source_dists = probe_environment(old_python)
    names = i18n.t("cli.common.list_separator").join(sorted(source_dists))
    console.print("  " + i18n.t("cli.venv_engine.package_count", count=len(source_dists), names=names))

    staging = instance.venv_dir.with_name(instance.venv_dir.name + ".new")
    step(2, 4, i18n.t("cli.venv_engine.step_create_staging", staging=staging))
    if staging.exists():
        if not force:
            raise CliError(i18n.t("cli.venv_engine.staging_exists", staging=staging))
        if not runner.dry_run:
            shutil.rmtree(staging)
    interpreter = Path(python) if python else system_python()
    console.print("  " + i18n.t("cli.venv_engine.new_interpreter", python=interpreter))
    runner.run_checked(
        create_venv_argv(staging, python=interpreter, relocatable=True),
        what=i18n.t("cli.venv_engine.what_create_new_venv"),
        env=uv_environment(instance),
    )
    specs = [info.requirement() for info in source_dists.values()]
    runner.run_checked(
        install_argv(venv_python_path(staging), specs),
        what=i18n.t("cli.venv_engine.what_install_to_new_venv"),
        stream=True,
        env=uv_environment(instance),
    )
    install_runtime_requirements(instance, venv_python_path(staging), runner=runner)

    step(3, 4, i18n.t("cli.venv_engine.step_verify_new_venv"))
    if runner.dry_run:
        console.print(f"[dim]{i18n.t('cli.venv_engine.recreate_dry_run')}[/dim]")
        return HostingReport(
            "recreate",
            old_python,
            venv_python_path(staging),
            tuple(source_dists),
            (),
            i18n.t("cli.venv_engine.detail_dry_run"),
        )
    target_dists = probe_environment(venv_python_path(staging))
    problems = compare_entry_points(source_dists, target_dists)
    if problems:
        for item in problems[:10]:
            console.print(f"[red]  {escape(str(item))}[/red]")
        raise CliError(i18n.t("cli.venv_engine.entry_points_mismatch_new", staging=staging))

    step(4, 4, i18n.t("cli.venv_engine.step_swap_and_cleanup"))
    retired = instance.venv_dir.with_name(instance.venv_dir.name + ".old")
    if retired.exists():
        raise CliError(i18n.t("cli.venv_engine.retired_exists", path=retired))
    try:
        instance.venv_dir.rename(retired)
    except OSError as exc:
        raise CliError(i18n.t("cli.venv_engine.swap_failed", error=exc)) from exc
    try:
        staging.rename(instance.venv_dir)
        _verify_recreated_environment(instance, staging, source_dists)
    except (OSError, CliError) as exc:
        try:
            if instance.venv_dir.exists():
                instance.venv_dir.rename(staging)
            retired.rename(instance.venv_dir)
        except OSError as restore_error:
            raise CliError(i18n.t("cli.venv_engine.restore_failed", path=retired, error=restore_error)) from exc
        raise CliError(i18n.t("cli.venv_engine.swap_failed", error=exc)) from exc
    shutil.rmtree(retired, ignore_errors=True)
    instance.invalidate()
    ok(i18n.t("cli.venv_engine.venv_recreated", venv_dir=instance.venv_dir))
    return HostingReport(
        "recreate",
        old_python,
        venv_python_path(instance.venv_dir),
        tuple(source_dists),
        (),
        i18n.t("cli.venv_engine.detail_old_venv_removed"),
    )


def _verify_recreated_environment(instance: Instance, staging: Path, source_dists: Mapping[str, InstalledDist]) -> None:
    installed = probe_environment(instance.python, all_distributions=True)
    if compare_entry_points(source_dists, installed):
        raise CliError(i18n.t("cli.venv_engine.entry_points_mismatch_new", staging=instance.venv_dir))
    scripts = venv_scripts_dir(instance.venv_dir)
    stale = str(staging).encode()
    for info in installed.values():
        for entry in info.entry_points:
            group, _, name = entry.partition("|")
            if group not in ("console_scripts", "gui_scripts"):
                continue
            script = scripts / (f"{name}.exe" if _windows_platform() else name)
            if not script.is_file() or stale in script.read_bytes():
                raise CliError(i18n.t("cli.venv_engine.script_invalid", path=script))
    if any("console_scripts|akaribot" in info.entry_points for info in installed.values()):
        script = scripts / ("akaribot.exe" if _windows_platform() else "akaribot")
        try:
            completed = subprocess.run([str(script), "--version"], capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CliError(i18n.t("cli.venv_engine.script_invalid", path=script)) from exc
        if completed.returncode != 0:
            raise CliError(i18n.t("cli.venv_engine.script_invalid", path=script))


def unmet_dependencies(
    candidate: InstallTarget,
    installed: Mapping[str, InstalledDist],
) -> list[tuple[Requirement, InstalledDist]]:
    """列出待安装包要求但已安装版本不满足的依赖。

    这类依赖会由 uv 在安装时升级或降级版本。是否会破坏其他已安装包由
    :func:`requirements_broken_by` 按 uv 生成的安装计划判断。

    :param candidate: 待安装目标，``dependencies`` 仅在本机模式可读。
    :param installed: 目标环境的已安装包。
    :return: ``(依赖要求, 当前已安装包)`` 列表。
    """
    unmet: list[tuple[Requirement, InstalledDist]] = []
    for text in candidate.dependencies:
        try:
            requirement = Requirement(text)
        except InvalidRequirement:
            continue
        info = installed.get(canonical(requirement.name))
        if (
            info is not None
            and requirement.specifier
            and not requirement.specifier.contains(info.version, prereleases=True)
        ):
            unmet.append((requirement, info))
    return unmet


def dependency_conflicts(
    candidate: InstallTarget,
    installed: Mapping[str, InstalledDist],
) -> list[str]:
    """检查已安装包对待安装包本身的版本要求。

    发现的矛盾以“谁要求什么、实际是什么”的可读形式返回，避免将 uv 解析器的原始错误信息直接呈现给用户。
    待安装包自身依赖的版本调整参见 :func:`unmet_dependencies`。

    :param candidate: 待安装目标，包含包名及已知的目标版本。
    :param installed: 目标环境的已安装包。
    :return: 冲突说明列表，为空表示检查通过。
    """
    problems: list[str] = []
    candidate_key = canonical(candidate.dist)
    for info in installed.values():
        for text in info.requires:
            try:
                requirement = Requirement(text)
            except InvalidRequirement:
                continue
            if canonical(requirement.name) != candidate_key or not requirement.specifier:
                continue
            if candidate.version:
                try:
                    satisfied = requirement.specifier.contains(Version(candidate.version), prereleases=True)
                except InvalidVersion:
                    satisfied = True
                if not satisfied:
                    problems.append(
                        i18n.t(
                            "cli.venv_engine.conflict_installed_needs_pending",
                            installed=info.dist,
                            requirement=requirement.name,
                            specifier=requirement.specifier,
                            version=candidate.version,
                        )
                    )
            elif not requirement.specifier.contains(info.version, prereleases=True):
                problems.append(
                    i18n.t(
                        "cli.venv_engine.conflict_installed_needs_conflict",
                        installed=info.dist,
                        requirement=requirement.name,
                        specifier=requirement.specifier,
                    )
                )
    return problems


_PLANNED_INSTALL = re.compile(r"^\s*\+\s+(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>\S+)\s*$")


def planned_versions(output: str) -> dict[str, str]:
    """从 ``uv pip install --dry-run`` 的输出读取计划安装的版本。

    直接引用与可编辑安装的行缺少版本号，解析时自动跳过。

    :param output: uv 的标准输出与标准错误。
    :return: 规范化分发名到版本。
    """
    planned: dict[str, str] = {}
    for line in output.splitlines():
        match = _PLANNED_INSTALL.match(line)
        if match:
            planned[canonical(match.group("name"))] = match.group("version")
    return planned


def current_requires(info: InstalledDist) -> tuple[str, ...]:
    """返回已安装包当前生效的依赖声明。

    可编辑安装的元数据仅在安装时生成，运行时实际加载的是源码。修改源码 ``pyproject.toml`` 中的依赖后，
    需要重新安装才会更新元数据。因此以源码声明为准，无法读取或依赖为动态字段时回退至元数据。
    """
    if info.editable and info.path is not None:
        try:
            project = tomllib.loads((info.path / "pyproject.toml").read_text(encoding="utf-8")).get("project")
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            project = None
        if isinstance(project, Mapping) and isinstance(project.get("dependencies"), list):
            return tuple(str(item) for item in project["dependencies"])
    return info.requires


def requirements_broken_by(changes: Mapping[str, str], installed: Mapping[str, InstalledDist]) -> list[str]:
    """列出安装计划会破坏的已安装包依赖。

    ``uv pip install`` 求解时不考虑其他已安装包的依赖，版本调整必须在此逐条核对。依赖来自
    :func:`current_requires`，仅检查未请求 extra 时生效的依赖。会被一并替换的包直接按新版本处理，
    跳过其旧版本依赖核对。

    :param changes: 规范化分发名到计划版本的映射，来自 :func:`planned_versions`。
    :param installed: 目标环境的全部已安装包。
    :return: 冲突说明列表，为空表示调整不影响其他已安装包。
    """
    problems: list[str] = []
    for info in installed.values():
        if canonical(info.dist) in changes:
            continue
        for text in current_requires(info):
            try:
                requirement = Requirement(text)
            except InvalidRequirement:
                continue
            version = changes.get(canonical(requirement.name))
            if version is None or not requirement.specifier:
                continue
            if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
                continue
            if requirement.specifier.contains(version, prereleases=True):
                continue
            problems.append(
                i18n.t(
                    "cli.venv_engine.conflict_change_breaks",
                    installed=info.dist,
                    requirement=requirement.name,
                    specifier=requirement.specifier,
                    version=version,
                )
            )
    return problems


def installed_api_requirements(candidate: InstallTarget, installed: Mapping[str, InstalledDist]) -> list[str]:
    """列出已安装包对待安装包的依赖声明，供冲突说明引用。"""
    candidate_key = canonical(candidate.dist)
    result: list[str] = []
    for info in installed.values():
        for text in info.requires:
            try:
                requirement = Requirement(text)
            except InvalidRequirement:
                continue
            if canonical(requirement.name) == candidate_key:
                result.append(
                    i18n.t(
                        "cli.venv_engine.requires_line",
                        dist=info.dist,
                        requirement=requirement.name,
                        specifier=requirement.specifier,
                    )
                )
    return result


def run_core_checked(instance: Instance, entrypoint: str, *args: str, what: str) -> None:
    """执行 core 入口，失败时抛出包含原因说明的异常。

    :param instance: 目标实例。
    :param entrypoint: 入口名称。
    :param what: 操作描述。
    """
    proc = instance.run_core_capture(entrypoint, *args, timeout=None)
    if proc.returncode != 0:
        raise CliError(explain_process_failure(proc, what))
    ok(i18n.t("cli.common.action_done", what=what))


@dataclass(frozen=True)
class ConfigSnapshot:
    """安装前对 ``config/`` 目录的快照，用于失败回滚。

    :param files: 相对实例根目录的 POSIX 路径到文件内容的映射。
    """

    files: Mapping[str, bytes]

    @classmethod
    def take(cls, instance: Instance) -> ConfigSnapshot:
        """获取当前配置目录的快照。"""
        files: dict[str, bytes] = {}
        config_dir = instance.config_dir
        if config_dir.is_dir():
            for path in sorted(config_dir.rglob("*")):
                if path.is_file():
                    files[path.relative_to(instance.root).as_posix()] = path.read_bytes()
        return cls(files=files)

    def changed_paths(self, instance: Instance) -> tuple[Path, ...]:
        """列出快照创建之后新增或内容发生变化的配置文件。"""
        changed: list[Path] = []
        for relative, content in self.files.items():
            path = instance.root / relative
            if not path.is_file() or path.read_bytes() != content:
                changed.append(path)
        current = instance.config_dir
        if current.is_dir():
            for path in sorted(current.rglob("*")):
                if path.is_file() and path.relative_to(instance.root).as_posix() not in self.files:
                    changed.append(path)
        return tuple(changed)

    def restore(self, instance: Instance) -> tuple[Path, ...]:
        """将配置目录恢复至快照状态，返回被修改的文件列表。"""
        touched: list[Path] = []
        for relative, content in self.files.items():
            path = instance.root / relative
            if not path.is_file() or path.read_bytes() != content:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                touched.append(path)
        current = instance.config_dir
        if current.is_dir():
            for path in sorted(current.rglob("*"), reverse=True):
                if path.is_file() and path.relative_to(instance.root).as_posix() not in self.files:
                    path.unlink()
                    touched.append(path)
            for path in sorted(current.rglob("*"), reverse=True):
                if path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
        return tuple(touched)


PLACEHOLDER_MARKER = "<Replace me>"


def count_placeholders(paths: Sequence[Path]) -> int:
    """统计指定配置文件中待填写占位符的数量。"""
    return config_files.count_placeholders(paths)


def config_sync(instance: Instance, dist: str) -> None:
    """写入指定包的配置模板。

    机器人与 Server 一律以只读配置运行，``CFGManager._ensure_writable()`` 会拒绝其写入请求，
    因此写入必须发生在 CLI 子进程中。调用方应在调用前获取 :class:`ConfigSnapshot`，以便失败时回滚本次写入。
    """
    run_core_checked(
        instance, "config", "sync", "--package", dist, what=i18n.t("cli.venv_engine.what_config_sync", dist=dist)
    )


def config_sync_many(instance: Instance, dists: Sequence[str]) -> None:
    """在单次 core 子进程中批量写入多个包的配置模板。

    目标实例的 core 不支持 ``--packages`` 参数时，自动回退逐包调用 :func:`config_sync`。

    :param instance: 目标实例。
    :param dists: 需要同步配置的分发名序列。
    """
    ordered = tuple(dict.fromkeys(dist for dist in dists if dist))
    if not ordered:
        return
    if len(ordered) == 1:
        config_sync(instance, ordered[0])
        return
    names = i18n.t("cli.common.list_separator").join(ordered)
    what = i18n.t("cli.venv_engine.what_config_sync", dist=names)
    proc = instance.run_core_capture("config", "sync", "--packages", *ordered, "--json")
    if proc.returncode == 2 and "--packages" in (proc.stderr or ""):
        for dist in ordered:
            config_sync(instance, dist)
        return
    if proc.returncode != 0:
        raise CliError(explain_process_failure(proc, what))
    ok(i18n.t("cli.common.action_done", what=what))


def db_upgrade(instance: Instance, dist: str | None = None) -> None:
    """应用数据库迁移。``dist`` 为 ``None`` 时批量应用全部包的迁移。"""
    if dist is None:
        run_core_checked(
            instance,
            "db",
            "upgrade",
            what=i18n.t("cli.venv_engine.what_db_upgrade", dist=i18n.t("cli.venv_engine.all_packages")),
        )
        return
    run_core_checked(
        instance, "db", "upgrade", "--package", dist, what=i18n.t("cli.venv_engine.what_db_upgrade", dist=dist)
    )


PURGE_REASON_KEYS = ("error", "errors", "failures", "failed")
PURGE_TABLE_STATUS_KEYS = ("table", "name")


def _text_of(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        for key in ("message", "reason", "detail", "error", "code"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return text.strip()
    return ""


def purge_failure_reasons(payload: Any) -> tuple[str, ...]:
    """从 ``db purge --json`` 的返回结果中提取逐项失败原因。

    结构化错误的键名与嵌套结构由 core 定义，此处按“整体错误 → 逐表错误”的顺序整理为可读文本行。
    无法识别的结构一律忽略，由调用方回退至 stderr 摘要，避免直接展示不可读的原始输出。

    :param payload: ``--json`` 返回结果解析所得的对象。
    :return: 去重后的失败原因，每项一行。
    """
    if not isinstance(payload, Mapping):
        return ()
    reasons: list[str] = []
    for key in PURGE_REASON_KEYS:
        value = payload.get(key)
        for item in value if isinstance(value, list) else [value]:
            text = _text_of(item)
            if text:
                reasons.append(text)
    tables = payload.get("tables")
    for item in tables if isinstance(tables, list) else []:
        if not isinstance(item, Mapping) or item.get("ok") is True:
            continue
        status = str(item.get("status") or "")
        if status in ("ok", "dropped", "skipped"):
            continue
        text = _text_of(item)
        if not text:
            continue
        table = next((str(item[key]) for key in PURGE_TABLE_STATUS_KEYS if item.get(key)), "")
        reasons.append(f"{table}: {text}" if table else text)
    return tuple(dict.fromkeys(reasons))


def db_purge(instance: Instance, dist: str) -> bool:
    """删除该包拥有的数据表，返回是否成功。

    core 中以 ``db purge --package <包名> --json`` 执行，失败时以非零退出码退出并返回结构化原因。此处将
    原因逐条输出，使命令层能够逐项展示具体的成功与失败原因。

    :param instance: 目标实例。
    :param dist: 分发名。
    :return: 删除成功为 ``True``。
    """
    proc = instance.run_core_capture("db", "purge", "--package", dist, "--json", timeout=None)
    if proc.returncode == 0:
        ok(i18n.t("cli.venv_engine.tables_purged", dist=dist))
        return True
    reasons = purge_failure_reasons(extract_json(proc.stdout or ""))
    if reasons:
        for reason in reasons:
            warn(i18n.t("cli.venv_engine.tables_purge_failed", dist=dist, reason=reason))
    else:
        warn(explain_process_failure(proc, i18n.t("cli.venv_engine.what_purge_tables", dist=dist)))
    return False
