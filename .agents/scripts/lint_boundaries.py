"""检查模块包与适配器包之间的导入分层。

对 monorepo 布局（packages[/<group>]/<dist>/akaribot/{core,modules,adapters}）执行 AST 静态检查，规则如下：

- B1（warn/error）：模块包导入其他模块包的非 .api 内部路径（packages/modules 下的官方包为 error）。
- B2（error）：模块包导入 akaribot.adapters.*（平台能力仅能通过 SessionInfo 与 Features 声明式获取）。
- B3（error）：模块包导入 akaribot.core.api.adapters（该接口仅供适配器使用）。
- B4（error）：akaribot.core.* 导入 akaribot.modules.* 或 akaribot.adapters.*（core 独立于可选包）。
- B5（error）：适配器包导入 akaribot.modules.*（适配器独立于具体模块）。
- B6（error）：模块包导入其他模块包，但未在自身 pyproject.toml 的 dependencies 中声明该分发名。
- B7（error）：包含 akaribot/{,modules/,adapters/}__init__.py（命名空间污染）。
- B8（warn）：模块包或适配器包导入的 akaribot.core 深路径符号未收录在 akaribot.core.api（包含 akaribot.core.api.adapters）中。
- B9（error）：适配器 entry point 名称包含 '-'（会与多实例分隔符冲突）。
- B10（error）：官方模块包（packages/modules/*）导入其他模块包（官方模块包之间不得互相依赖）。
- B11（error）：CLI 包内使用 sys.executable 启动实例进程（仅允许 invocation.py 与 instance.py）。
- B12（error）：CLI 非 TUI 模块（commands/tui.py 除外）导入 akaribot.cli.tui.*。
- B13（error）：TUI 模块（_compat.py 与 _compat/ 除外）直接导入 textual、rich、typer，或任一 TUI 模块导入 akaribot.core.*。
- B14（error）：CLI 非入口模块导入 akaribot.cli.commands.*（跨命令复用必须提取至独立模块）。

B7 检查文件是否存在，B9 读取 `pyproject.toml`，报错行号分别记在 `__init__.py` 第 1 行与 entry point 所在行。因此指定 `--diff` 时也会覆盖 `pyproject.toml`。

B1 与 B10 相互独立，官方模块包的非 `.api` 跨模块导入会同时触发 2 条规则。

B8 仅按被导入的符号判定，导出符号集合通过 AST 静态解析获取，无需导入目标模块。

解析来源为 `api/__init__.py`、`api/base.py` 与 `api/adapters.py` 中 3 处 `__all__` 字面量的并集。

通过 `akaribot.core.api` 及其子模块导入直接放行。深路径导入公开接口已导出的符号属于接口迁移过渡写法，同样跳过报错。

B6 与 B10 并存。B6 要求扫描到的所有模块包均遵循“使用即声明”原则，B10 仅约束 `packages/modules/` 下的官方模块包不得互相依赖。

B6 将 `akaribot.modules.<x>` 按源码目录与 entry point 双重索引映射到分发名，跳过无法映射的模块（例如安装至 `site-packages` 的第三方包）。

依赖声明解析支持可选依赖组（extra，例如 `akari-bot-core[s3]`）、`>=`、`==` 与直接引用等形式。星号导入（`from x import *`）与动态导入超出 AST 静态分析范围，均跳过检查。

已记录在 `.agents/scripts/boundary_lint_baseline.txt` 中的历史告警默认忽略，仅报告新增告警，指定 `--diff` 时仅检查新增与修改的行。

条目格式为 `<路径>\t<规则>\t<被导入的路径或名称>`（省略行号）。

用法：
    uv run python .agents/scripts/lint_boundaries.py                      # 全量检查，仅报告新增告警
    uv run python .agents/scripts/lint_boundaries.py --diff HEAD~1        # 仅检查该提交之后的新增或修改行
    uv run python .agents/scripts/lint_boundaries.py --generate-baseline  # 重建历史告警清单
    uv run python .agents/scripts/lint_boundaries.py --show-baseline      # 同时输出历史告警
"""

from __future__ import annotations

import argparse
import ast
import collections
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = PROJECT_ROOT / ".agents" / "scripts" / "boundary_lint_baseline.txt"

# 仅检查 packages/ 下的成员包源码。tests/、tools/ 与仓库脚本目录依赖全部架构层，属于例外目录。
SCAN_DIRS = ("packages",)
EXCLUDED_DIR_NAMES = {"__pycache__", ".venv", ".git"}
# 成员包清单涵盖 packages/<dist>/ 与 packages/<group>/<dist>/ 2 层，容器目录不包含 pyproject.toml。
DIST_PYPROJECT_PATTERNS = ("packages/*/pyproject.toml", "packages/*/*/pyproject.toml")

# 命名空间根目录标识对应位于 <dist>/akaribot/<layer>/… 的源码，据此定位架构分层与包路径。
NAMESPACE_ROOT = "akaribot"
# 根据命名空间根目录后的首段目录名确定架构分层。akaribot.testing 位于这 3 层之外，不适用分层规则。
LAYER_CORE = "core"
LAYER_MODULES = "modules"
LAYER_ADAPTERS = "adapters"
# 命名空间根目录与 2 个共享分层目录不得包含 __init__.py，以免截断命名空间包，此处按 akaribot 后的后缀禁止。
NAMESPACE_FORBIDDEN_INIT = {(), ("modules",), ("adapters",)}
# 官方模块包的判定前缀，B1 的 error 级别升级与 B10 规则均仅检查这一层目录。
OFFICIAL_MODULES_PREFIX = ("packages", "modules")

MODULES_ROOT = "akaribot.modules"
ADAPTERS_ROOT = "akaribot.adapters"
CORE_ROOT = "akaribot.core"
# core 包自身的目录，其内置模块不计入“模块包是否通过公开接口导入”的统计指标。
CORE_DIST_RELATIVE = "packages/akari-bot-core"
CORE_API_ROOT = "akaribot.core.api"
# 模块包对外公开的路径仅包含 akaribot.modules.<x>.api，包根目录与其余子路径均视为内部实现。
MODULE_PUBLIC_SEGMENT = "api"
# 适配器专用接口，模块导入该接口通常表明其正在执行应当属于适配器的逻辑。
ADAPTERS_FACADE = "akaribot.core.api.adapters"
MODULE_ENTRY_POINT_GROUP = "akaribot.modules"
ADAPTER_ENTRY_POINT_GROUP = "akaribot.adapters"
# 规则 B8 的导出符号来源于公开接口模块、实现模块与适配器接口。
CORE_API_ALL_SOURCES = ("__init__.py", "base.py", "adapters.py")

CLI_SOURCE_PREFIX = "packages/akari-bot-cli/akaribot/cli/"
CLI_TUI_ROOT = "akaribot.cli.tui"
CLI_COMMANDS_ROOT = "akaribot.cli.commands"
CLI_TUI_UI_FRAMEWORK_ROOTS = ("textual", "rich", "typer")
CLI_TUI_FORBIDDEN_ROOTS = (*CLI_TUI_UI_FRAMEWORK_ROOTS, CORE_ROOT)

LEVEL_ERROR = "error"
LEVEL_WARN = "warn"

RULE_DESCRIPTIONS = {
    "B1": f"模块包导入其他模块包的非 .{MODULE_PUBLIC_SEGMENT} 内部路径",
    "B2": f"模块包导入 {ADAPTERS_ROOT}.*",
    "B3": f"模块包导入 {ADAPTERS_FACADE}",
    "B4": f"core 导入 {MODULES_ROOT}.* 或 {ADAPTERS_ROOT}.*",
    "B5": f"适配器包导入 {MODULES_ROOT}.*",
    "B6": "模块包导入其他模块包，但未在自身 pyproject.toml 的 dependencies 中声明该分发名",
    "B7": f"包含 {NAMESPACE_ROOT}/{{,modules/,adapters/}}__init__.py，污染命名空间",
    "B8": f"模块包或适配器包通过 {CORE_ROOT} 深路径导入未收录在 {CORE_API_ROOT} 中的符号",
    "B9": "适配器 entry point 名称包含 '-'，与多实例分隔符冲突",
    "B10": "官方模块包（packages/modules/*）导入其他模块包",
    "B11": "CLI 包内使用 sys.executable 启动实例进程（用 Nuitka 打包后该属性指向二进制自身）",
    "B12": f"CLI 非 TUI 模块导入 {CLI_TUI_ROOT}.*（commands/tui.py 除外）",
    "B13": f"TUI 模块（_compat.py 与 _compat/ 除外）直接导入 textual、rich、typer，或任一 TUI 模块导入 {CORE_ROOT}.*",
    "B14": f"CLI 非入口模块导入 {CLI_COMMANDS_ROOT}.*（跨命令复用必须提取至独立模块）",
}

# B1 的基础级别为 warn，供第三方包跨模块导入内部路径时使用。
# 属于 OFFICIAL_MODULES_PREFIX 的官方包会升级为 error，因此该表仅存储静态基础级别，实际级别记录在 Violation 上。
RULE_LEVELS = {
    "B1": LEVEL_WARN,
    "B2": LEVEL_ERROR,
    "B3": LEVEL_ERROR,
    "B4": LEVEL_ERROR,
    "B5": LEVEL_ERROR,
    "B6": LEVEL_ERROR,
    "B7": LEVEL_ERROR,
    "B8": LEVEL_WARN,
    "B9": LEVEL_ERROR,
    "B10": LEVEL_ERROR,
    "B11": LEVEL_ERROR,
    "B12": LEVEL_ERROR,
    "B13": LEVEL_ERROR,
    "B14": LEVEL_ERROR,
}


@dataclass(frozen=True)
class Location:
    """文件所属的架构分层与成员包信息。

    :param relative: 相对仓库根目录的 POSIX 路径，仅基于该相对路径判断文件所属的分层与成员包。
    :param layer: 分层名称，取值为 LAYER_CORE、LAYER_MODULES 或 LAYER_ADAPTERS，位于命名空间外时为空字符串。
    :param owner: akaribot.modules.<x> 或 akaribot.adapters.<x> 的 <x>，位于这 2 层之外时为 None。
    :param package: 文件所属的点分包路径，用于解析相对导入。
    :param dist_relative: 文件所属成员包的目录（相对仓库根目录），位于成员包之外时为 None。
    :param official: 文件所属成员包是否为官方模块包（packages/modules/<dist>）。
    """

    relative: str
    layer: str
    owner: str | None
    package: str
    dist_relative: str | None = None
    official: bool = False


@dataclass(frozen=True)
class ImportRef:
    """一处导入。

    :param line: 行号，从 1 开始。
    :param target: 转换为绝对路径的被导入目标。`from a.b import c` 记录为 `a.b.c`，`import a.b` 记录为 `a.b`。
    :param symbol: 被导入的名称。处理 `from a.b import c [as d]` 时提取 c（别名仅用于局部重命名），处理 `import a.b [as d]` 时提取 d，无别名时提取末段 b。
    :param module_form: 是否为 `import …` 形式，即 target 本身是模块路径而非符号路径。
    """

    line: int
    target: str
    symbol: str
    module_form: bool = False


@dataclass(frozen=True, order=True)
class Violation:
    """一条导入分层告警。

    :param path: 相对仓库根目录的 POSIX 路径。
    :param line: 行号，从 1 开始。B7 固定在文件第 1 行。
    :param rule: 规则编号。
    :param target: 被导入的绝对点分路径、entry point 名称或命名空间路径。
    :param level: 告警级别，B1 随所属包类型变化，因此由告警记录直接携带。
    :param detail: 追加说明，例如 B8 触发报错的符号名称与深路径来源。
    """

    path: str
    line: int
    rule: str
    target: str
    level: str
    detail: str = ""

    def key(self) -> str:
        """生成历史告警清单使用的唯一键（省略行号，代码移动后仍能匹配）。"""
        return f"{self.path}\t{self.rule}\t{self.target}"

    def __str__(self) -> str:
        detail = f"\n    {self.detail}" if self.detail else ""
        return f"{self.path}:{self.line}: {self.level} {self.rule} {RULE_DESCRIPTIONS[self.rule]}\n    {self.target}{detail}"


@dataclass(frozen=True)
class Dist:
    """packages/ 下的一个成员包（pyproject.toml 所在目录）。

    :param relative: 包目录，相对仓库根目录的 POSIX 路径。
    :param name: `[project].name`，已按 PEP 503 规范化。
    :param dependencies: `[project].dependencies` 中的分发名，同样规范化。
    :param module_owners: 该成员包提供的 akaribot.modules.<x> 的 <x> 集合。
    :param adapter_entry_points: 适配器 entry point 的 `(名称, pyproject.toml 行号)` 元组。
    :param official: 是否位于 packages/modules/ 下，即官方模块包。
    """

    relative: str
    name: str
    dependencies: frozenset[str]
    module_owners: frozenset[str]
    adapter_entry_points: tuple[tuple[str, int], ...]
    official: bool


@dataclass(frozen=True)
class Workspace:
    """单次检查共用的仓库索引结构。"""

    dists: tuple[Dist, ...]
    owner_to_dists: dict[str, tuple[Dist, ...]]
    core_api_names: frozenset[str]

    def dist_for(self, relative: str) -> Dist | None:
        """获取包含该文件的成员包。发生嵌套时选取最长匹配的包目录。"""
        best: Dist | None = None
        for dist in self.dists:
            if relative.startswith(f"{dist.relative}/") and (best is None or len(dist.relative) > len(best.relative)):
                best = dist
        return best


def iter_source_files() -> list[Path]:
    """枚举需要检查的 Python 文件，按照路径排序。"""
    files: list[Path] = []
    for dir_name in SCAN_DIRS:
        base = PROJECT_ROOT / dir_name
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if EXCLUDED_DIR_NAMES & set(path.relative_to(PROJECT_ROOT).parts):
                continue
            files.append(path)
    return sorted(set(files))


def iter_pyproject_files() -> list[Path]:
    """枚举 packages/ 下各成员包的 pyproject.toml，按照路径排序。"""
    found: set[Path] = set()
    for pattern in DIST_PYPROJECT_PATTERNS:
        found.update(PROJECT_ROOT.glob(pattern))
    return sorted(found)


def normalize_dist_name(name: str) -> str:
    """按照 PEP 503 规范化包名，转换为小写并将 -、_、. 统一替换为 -。"""
    return re.sub(r"[-_.]+", "-", name).strip().lower()


def dependency_name(raw: str) -> str | None:
    """从单条 PEP 508 依赖声明中提取分发名。

    支持 `akari-bot-core[s3]>=0.1.0,<1.0`、`pkg @ git+https://…` 与环境标记等写法。
    """
    head = raw.split(";", 1)[0].strip()
    match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", head)
    return normalize_dist_name(match.group(1)) if match else None


def find_key_line(text: str, header: str, key: str) -> int:
    """在 TOML 文本中定位指定表下对应键的行号，未找到时返回 1。

    tomllib 不提供位置信息，因此按文本扫描。entry point 名称可能包含 '-'，匹配前必须转义。
    """
    pattern = re.compile(rf"^\s*(?:\"{re.escape(key)}\"|'{re.escape(key)}'|{re.escape(key)})\s*=")
    inside = False
    fallback = 1
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if stripped.startswith("["):
            inside = stripped == header
            continue
        if pattern.match(raw):
            if inside:
                return number
            if fallback == 1:
                fallback = number
    return fallback


def load_distributions() -> tuple[Dist, ...]:
    """读取各成员包的名称、依赖、提供的模块段与适配器 entry point 等元数据。"""
    dists: list[Dist] = []
    for path in iter_pyproject_files():
        relative = path.parent.relative_to(PROJECT_ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
            data = tomllib.loads(text)
        except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as error:
            print(f"无法解析 pyproject.toml，跳过 {relative}：{error}", file=sys.stderr)
            continue

        project = data.get("project") or {}
        name = normalize_dist_name(str(project.get("name") or path.parent.name))
        dependencies = frozenset(
            filter(None, (dependency_name(str(item)) for item in project.get("dependencies") or []))
        )
        entry_points = project.get("entry-points") or {}
        module_entry_points = entry_points.get(MODULE_ENTRY_POINT_GROUP) or {}
        module_owners = {
            str(value)[len(MODULES_ROOT) + 1 :].split(".")[0]
            for value in module_entry_points.values()
            if str(value).startswith(f"{MODULES_ROOT}.")
        }
        module_dir = source_root(path.parent.name) / LAYER_MODULES
        if module_dir.is_dir():
            module_owners.update(
                child.name for child in module_dir.iterdir() if child.is_dir() and child.name not in EXCLUDED_DIR_NAMES
            )
        adapter_header = f'[project.entry-points."{ADAPTER_ENTRY_POINT_GROUP}"]'
        adapter_points = tuple(
            (str(point), find_key_line(text, adapter_header, str(point)))
            for point in (entry_points.get(ADAPTER_ENTRY_POINT_GROUP) or {})
        )
        dists.append(
            Dist(
                relative=relative,
                name=name,
                dependencies=dependencies,
                module_owners=frozenset(module_owners),
                adapter_entry_points=adapter_points,
                official=tuple(relative.split("/")[:2]) == OFFICIAL_MODULES_PREFIX,
            )
        )
    return tuple(dists)


def extract_all_names(tree: ast.AST) -> set[str]:
    """获取模块级 `__all__ = [...]` 中的字符串字面量。星号展开元素由调用方合并。"""
    names: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, (ast.List, ast.Tuple)):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets):
            continue
        for element in node.value.elts:
            if isinstance(element, ast.Constant) and isinstance(element.value, str):
                names.add(element.value)
    return names


def source_root(dist_relative: str) -> Path:
    """返回包源码根目录，优先采用 `<dist>/akaribot`，缺失时回退至 `<dist>/src/akaribot`。

    源码根目录可能采用 `<dist>/akaribot` 或 `<dist>/src/akaribot` 布局，该函数同时兼容 2 种布局，避免按固定层级拼接路径导致 B8 的导出符号集合为空。

    :param dist_relative: 包目录，路径相对仓库根目录。
    :return: 源码根目录。
    """
    flat = PROJECT_ROOT / dist_relative / NAMESPACE_ROOT
    return flat if flat.is_dir() else PROJECT_ROOT / dist_relative / "src" / NAMESPACE_ROOT


def load_core_api_names(dists: tuple[Dist, ...]) -> frozenset[str]:
    """直接通过 AST 静态解析 __all__ 字面量，获取 akaribot.core.api 声明的导出符号集合。"""
    api_dir = next(
        (candidate for dist in dists if (candidate := source_root(dist.relative) / LAYER_CORE / "api").is_dir()),
        None,
    )
    if api_dir is None:
        print(f"未找到 {CORE_API_ROOT} 目录，B8 的导出符号集合为空，该规则不生效。", file=sys.stderr)
        return frozenset()

    names: set[str] = set()
    for file_name in CORE_API_ALL_SOURCES:
        path = api_dir / file_name
        if not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, UnicodeDecodeError, OSError) as error:
            print(f"无法解析 {path.name} 的 __all__：{error}", file=sys.stderr)
            continue
        names |= extract_all_names(tree)
    if not names:
        print(f"{CORE_API_ROOT} 的 __all__ 为空，B8 不生效。", file=sys.stderr)
    return frozenset(names)


def load_workspace() -> Workspace:
    """集中建立包索引、模块段索引与 core 公开接口导出符号集合。"""
    dists = load_distributions()
    owners: dict[str, list[Dist]] = collections.defaultdict(list)
    for dist in dists:
        for owner in sorted(dist.module_owners):
            owners[owner].append(dist)
    return Workspace(
        dists=dists,
        owner_to_dists={owner: tuple(items) for owner, items in owners.items()},
        core_api_names=load_core_api_names(dists),
    )


def locate(path: Path, workspace: Workspace) -> Location:
    """定位文件所属的架构分层与成员包。

    以路径中的 NAMESPACE_ROOT 段定位源码根目录，其后第一段是分层名称，第二段是模块包或适配器包名。
    package 一律使用点分导入路径，供相对导入解析使用。dist 由 Workspace 的最长前缀匹配确定。
    """
    relative = path.relative_to(PROJECT_ROOT).as_posix()
    dist = workspace.dist_for(relative)
    parts = relative.split("/")
    if NAMESPACE_ROOT not in parts:
        return Location(relative=relative, layer="", owner=None, package="")
    namespace = parts[parts.index(NAMESPACE_ROOT) :]
    layer = namespace[1] if len(namespace) > 2 else ""
    owner = namespace[2] if layer in (LAYER_MODULES, LAYER_ADAPTERS) and len(namespace) > 3 else None
    return Location(
        relative=relative,
        layer=layer,
        owner=owner,
        package=".".join(namespace[:-1]),
        dist_relative=dist.relative if dist else None,
        official=bool(dist and dist.official),
    )


def resolve_relative(node: ast.ImportFrom, package: str) -> str:
    """将相对导入的 module 与 level 解析为绝对包路径。

    :param node: ImportFrom 节点。
    :param package: 文件所属的点分包路径。
    :return: 绝对包路径，层级超出包根目录时返回空字符串。
    """
    if not node.level:
        return node.module or ""
    segments = package.split(".") if package else []
    keep = len(segments) - node.level + 1
    if keep < 0:
        return ""
    base = segments[:keep]
    if node.module:
        base = [*base, *node.module.split(".")]
    return ".".join(base)


def resolve_imports(tree: ast.AST, package: str) -> list[ImportRef]:
    """将文件内的导入语句全部规范化为绝对点分路径与绑定名称。

    `from a.b import c` 记录为 `a.b.c`，因为 c 既可能是子模块也可能是属性，2 种情形下“访问了 a.b 内部”的结论一致。`from … import c as d` 的局部别名不改变被导入的名称 c。

    :param tree: 已解析的语法树。
    :param package: 文件所属的点分包路径。
    :return: ImportRef 列表。
    """
    resolved: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            resolved.extend(
                ImportRef(node.lineno, alias.name, alias.asname or alias.name.split(".")[-1], True)
                for alias in node.names
            )
        elif isinstance(node, ast.ImportFrom):
            base = resolve_relative(node, package)
            if not base:
                continue
            resolved.extend(ImportRef(node.lineno, f"{base}.{alias.name}", alias.name) for alias in node.names)
    return resolved


def under(path: str, prefix: str) -> bool:
    """判断点分路径是否等于 prefix 或位于其子路径下。"""
    return path == prefix or path.startswith(f"{prefix}.")


def module_owner(target: str) -> str | None:
    """获取 akaribot.modules.<x> 中的 <x>。若不处于该前缀下则返回 None。"""
    if not target.startswith(f"{MODULES_ROOT}."):
        return None
    return target[len(MODULES_ROOT) + 1 :].split(".")[0] or None


def b1_level(location: Location) -> str:
    """B1 的级别对官方模块包升级为 error，其他（第三方在自己仓库中复用该工具）保留 warn。"""
    return LEVEL_ERROR if location.official else LEVEL_WARN


def check_declared_dependency(
    location: Location, line: int, target: str, owner: str, workspace: Workspace
) -> list[Violation]:
    """规则 B6，要求跨模块导入必须在自身 pyproject.toml 的 dependencies 列表中声明目标包。"""
    target_dists = workspace.owner_to_dists.get(owner)
    if not target_dists:
        return []
    declaring = workspace.dist_for(location.relative)
    if declaring is None:
        return []
    names = {dist.name for dist in target_dists}
    if names & declaring.dependencies:
        return []
    detail = f"{declaring.name} 的 dependencies 未声明 {' 或 '.join(sorted(names))}，跨模块导入必须先声明"
    return [Violation(location.relative, line, "B6", target, LEVEL_ERROR, detail)]


def check_core_symbol(location: Location, ref: ImportRef, workspace: Workspace) -> list[Violation]:
    """规则 B8，检查模块包或适配器包深路径导入的符号是否在 akaribot.core.api 公开接口集合内。

    仅按被导入的符号名称判定，深路径导入已在公开接口中导出的名称时跳过报告。

    导出符号集合为空（`akaribot.core.api` 缺失或解析失败）时整条规则不生效，避免所有深路径导入均触发告警。
    """
    if not workspace.core_api_names or ref.symbol == "*" or ref.symbol in workspace.core_api_names:
        return []
    source = ref.target if ref.module_form else ref.target.rsplit(".", 1)[0]
    detail = f"符号“{ref.symbol}”未收录在 {CORE_API_ROOT} 中（深路径来源 {source}）"
    return [Violation(location.relative, ref.line, "B8", ref.target, LEVEL_WARN, detail)]


def check_module_import(location: Location, ref: ImportRef, workspace: Workspace) -> list[Violation]:
    """规则 B1、B2、B3、B6、B8、B10，定义模块包的导入限制。"""
    found: list[Violation] = []
    target, line = ref.target, ref.line
    if under(target, ADAPTERS_ROOT):
        found.append(Violation(location.relative, line, "B2", target, LEVEL_ERROR))
    if under(target, ADAPTERS_FACADE):
        found.append(Violation(location.relative, line, "B3", target, LEVEL_ERROR))

    owner = module_owner(target)
    if owner and owner != location.owner:
        tail = target[len(MODULES_ROOT) + 1 :].split(".")
        public = len(tail) > 1 and tail[1] == MODULE_PUBLIC_SEGMENT
        if not public:
            found.append(Violation(location.relative, line, "B1", target, b1_level(location)))
        # B10 与 B1 相互独立，官方包不得依赖其他模块包的 .api 接口。
        if location.official:
            found.append(Violation(location.relative, line, "B10", target, LEVEL_ERROR))
        found.extend(check_declared_dependency(location, line, target, owner, workspace))

    if target != CORE_ROOT and under(target, CORE_ROOT) and not under(target, CORE_API_ROOT):
        found.extend(check_core_symbol(location, ref, workspace))
    return found


def check_adapter_import(location: Location, ref: ImportRef, workspace: Workspace) -> list[Violation]:
    """规则 B5、B8，定义适配器包的导入限制。"""
    found: list[Violation] = []
    target, line = ref.target, ref.line
    if under(target, MODULES_ROOT):
        found.append(Violation(location.relative, line, "B5", target, LEVEL_ERROR))
    if target != CORE_ROOT and under(target, CORE_ROOT) and not under(target, CORE_API_ROOT):
        found.extend(check_core_symbol(location, ref, workspace))
    return found


def check_cli_import(location: Location, ref: ImportRef) -> list[Violation]:
    """规则 B12、B13、B14，检查 CLI 与 TUI 之间的单向依赖、框架隔离与命令层隔离。"""
    if not location.relative.startswith(CLI_SOURCE_PREFIX):
        return []
    subpath = location.relative[len(CLI_SOURCE_PREFIX) :]
    found: list[Violation] = []
    if not subpath.startswith("tui/") and subpath != "commands/tui.py" and under(ref.target, CLI_TUI_ROOT):
        found.append(Violation(location.relative, ref.line, "B12", ref.target, LEVEL_ERROR))
    if subpath.startswith("tui/"):
        is_compat = subpath == "tui/_compat.py" or subpath.startswith("tui/_compat/")
        forbidden_roots = (CORE_ROOT,) if is_compat else CLI_TUI_FORBIDDEN_ROOTS
        for forbidden in forbidden_roots:
            if under(ref.target, forbidden):
                found.append(Violation(location.relative, ref.line, "B13", ref.target, LEVEL_ERROR))
    if subpath != "main.py" and under(ref.target, CLI_COMMANDS_ROOT):
        own_command = f"{CLI_COMMANDS_ROOT}.{Path(subpath).stem}" if subpath.startswith("commands/") else ""
        if not (own_command and under(ref.target, own_command)):
            found.append(Violation(location.relative, ref.line, "B14", ref.target, LEVEL_ERROR))
    return found


def check_import(location: Location, ref: ImportRef, workspace: Workspace) -> list[Violation]:
    """对单个导入语句应用全部校验规则。"""
    if location.relative.startswith(CLI_SOURCE_PREFIX):
        return check_cli_import(location, ref)
    if location.layer == LAYER_MODULES:
        return check_module_import(location, ref, workspace)
    if location.layer == LAYER_CORE and (under(ref.target, MODULES_ROOT) or under(ref.target, ADAPTERS_ROOT)):
        return [Violation(location.relative, ref.line, "B4", ref.target, LEVEL_ERROR)]
    if location.layer == LAYER_ADAPTERS:
        return check_adapter_import(location, ref, workspace)
    return []


# 允许使用 sys.executable 的位置仅限于检测 Nuitka 打包状态的 CLI 自调用（打包后为二进制自身，未打包时为解释器加 -m 模块名称）。
# 若将其作为解释器启动实例进程，用 Nuitka 打包后会重新启动 CLI，因此启动实例必须通过 system_python() 获取解释器。
SYS_EXECUTABLE_ALLOWED = (
    "akaribot/cli/invocation.py",  # CLI 子进程自调用的 argv 构造。
    "akaribot/cli/instance.py",  # system_python() 在未打包状态下返回当前解释器，打包后查找系统解释器。
)
# CLI 的 tests/ 位于 wheel 之外（hatchling 仅收录 akaribot/），随二进制打包时会自动排除，跳过该规则。
SYS_EXECUTABLE_EXEMPT_SEGMENTS = ("/tests/",)


def check_cli_sys_executable(location: Location, tree: ast.AST) -> list[Violation]:
    """规则 B11，检查 CLI 包内是否使用 sys.executable 启动实例进程。

    用 Nuitka 打包为 onefile 后，`sys.executable` 指向 CLI 二进制自身，用于启动实例进程会重新启动 CLI 而非 Python。

    启动实例一律通过 `Instance.python`（实例 venv 解释器或系统 Python）获取解释器。

    :param location: 文件位置。
    :param tree: 已解析的语法树。
    :return: 告警列表。
    """
    if not location.relative.startswith("packages/akari-bot-cli/"):
        return []
    if any(prefix in location.relative for prefix in SYS_EXECUTABLE_ALLOWED):
        return []
    if any(segment in f"/{location.relative}" for segment in SYS_EXECUTABLE_EXEMPT_SEGMENTS):
        return []
    found: list[Violation] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or node.attr != "executable":
            continue
        value = node.value
        if isinstance(value, ast.Name) and value.id == "sys":
            found.append(
                Violation(
                    path=location.relative,
                    line=node.lineno,
                    rule="B11",
                    target="sys.executable",
                    level=LEVEL_ERROR,
                    detail="请通过 Instance.python 获取解释器",
                )
            )
    return found


def check_file(path: Path, workspace: Workspace) -> tuple[list[Violation], bool, int]:
    """检查单个文件。

    :return: 由告警列表、文件是否解析成功，以及未通过公开接口的 core 深路径导入数量（仅作观察指标）组成的三元组。
    """
    location = locate(path, workspace)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=location.relative)
    except (SyntaxError, UnicodeDecodeError, OSError) as error:
        print(f"无法解析，跳过 {location.relative}：{error}", file=sys.stderr)
        return [], False, 0

    found: list[Violation] = check_cli_sys_executable(location, tree)
    deep_core = 0
    for ref in resolve_imports(tree, location.package):
        found.extend(check_import(location, ref, workspace))
        # core 内置的模块随 core 同步发布与维护，计入观察值会导致统计结果偏高。
        if location.layer not in (LAYER_MODULES, LAYER_ADAPTERS) or location.dist_relative == CORE_DIST_RELATIVE:
            continue
        if ref.target != CORE_ROOT and under(ref.target, CORE_ROOT) and not under(ref.target, CORE_API_ROOT):
            deep_core += 1
    return found, True, deep_core


def check_namespace_pollution(paths: list[Path], workspace: Workspace) -> list[Violation]:
    """规则 B7，检查 akaribot 命名空间根目录与 modules、adapters 分层目录是否包含 __init__.py。

    仅识别包源码根目录下的路径（`<dist>/src/akaribot` 或平铺布局的 `<dist>/akaribot`），避免将 `tests/fixtures` 下的同名目录误判定为命名空间污染。

    只要存在该文件即触发 B7，报错行号固定记在第 1 行。
    """
    found: list[Violation] = []
    for path in paths:
        relative = path.relative_to(PROJECT_ROOT).as_posix()
        if not relative.endswith("/__init__.py"):
            continue
        dist = workspace.dist_for(relative)
        if dist is None:
            continue
        parts = relative[len(dist.relative) + 1 :].split("/")
        if parts[0] == "src":
            parts = parts[1:]
        tail = tuple(parts[1:-1])
        if not parts or parts[0] != NAMESPACE_ROOT or tail not in NAMESPACE_FORBIDDEN_INIT:
            continue
        namespace = ".".join((NAMESPACE_ROOT, *tail))
        detail = f"{namespace} 是命名空间目录，其 __init__.py 会导致其他成员包的同名目录不可见"
        found.append(Violation(relative, 1, "B7", namespace, LEVEL_ERROR, detail))
    return found


def check_adapter_entry_points(workspace: Workspace) -> list[Violation]:
    """规则 B9，检查适配器 entry point 名称是否包含 '-' 而与多实例名称分隔符产生冲突。"""
    found: list[Violation] = []
    for dist in workspace.dists:
        for point, line in dist.adapter_entry_points:
            if "-" not in point:
                continue
            detail = "entry point 名称不得包含 '-'，否则会与多实例分隔符冲突"
            found.append(Violation(f"{dist.relative}/pyproject.toml", line, "B9", point, LEVEL_ERROR, detail))
    return found


def check_files(files: list[Path], workspace: Workspace) -> tuple[list[Violation], int, int]:
    """检查全部文件。

    :return: 由告警列表、因无法解析而跳过的文件数，以及 core 深路径导入数量（观察指标）组成的三元组。
    """
    violations: list[Violation] = []
    unparsed = 0
    deep_core = 0
    for path in files:
        found, parsed, deep = check_file(path, workspace)
        violations.extend(found)
        unparsed += 0 if parsed else 1
        deep_core += deep
    return violations, unparsed, deep_core


def load_baseline() -> set[str]:
    """读取历史告警清单。"""
    if not BASELINE_PATH.is_file():
        return set()
    keys: set[str] = set()
    for line in BASELINE_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        keys.add(line)
    return keys


def diff_scope(base_ref: str) -> set[tuple[str, int]] | None:
    """获取 `git diff <base_ref>` 中新增或修改的行号集合。

    相比 `.agents/scripts/lint_comments.py` 的 `changed_lines`，此处额外收录未跟踪的新文件，以覆盖尚未提交的新模块源码。

    B9 的报错位置位于 entry point 定义行，因此同步纳入 `pyproject.toml`。

    :param base_ref: 对比起始提交，例如 `HEAD~1` 或提交 SHA。
    :return: `(相对仓库根目录的 POSIX 路径, 行号)` 集合。git 调用失败时返回 `None`，调用方回退至全量检查。返回空集表示起始提交之后无改动。
    """
    try:
        result = subprocess.run(
            # git 的 pathspec 中不包含斜杠的模式按全路径通配（例如 `*.py` 能匹配任意深度）。
            # 字面量 `pyproject.toml` 仅匹配仓库根目录，因此嵌套清单使用 `*pyproject.toml`。
            ["git", "diff", "--unified=0", "--no-color", base_ref, "--", "*.py", "*pyproject.toml"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as error:
        print(f"git diff {base_ref} 执行失败，回退至全量检查：{error}", file=sys.stderr)
        return None

    lines: set[tuple[str, int]] = set()
    current: str | None = None
    hunk = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    for raw in result.stdout.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            current = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            continue
        match = hunk.match(raw)
        if match and current:
            start = int(match.group(1))
            count = int(match.group(2) or 1)
            for offset in range(count):
                lines.add((current, start + offset))

    lines.update(untracked_scope())
    return lines


def untracked_scope() -> set[tuple[str, int]]:
    """收集未跟踪的新增文件，将其全部行纳入检查范围。"""
    try:
        result = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "--", *SCAN_DIRS],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as error:
        print(f"git ls-files 执行失败，跳过未跟踪文件：{error}", file=sys.stderr)
        return set()

    scope: set[tuple[str, int]] = set()
    for raw in result.stdout.splitlines():
        relative = raw.strip()
        if not relative.endswith(".py") and Path(relative).name != "pyproject.toml":
            continue
        if EXCLUDED_DIR_NAMES & set(relative.split("/")):
            continue
        try:
            line_count = len((PROJECT_ROOT / relative).read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            continue
        # 空文件（例如新建的 __init__.py）同样需要提供第 1 行，避免 B7 规则在 --diff 模式下遗漏检查。
        for line in range(1, max(line_count, 1) + 1):
            scope.add((relative, line))
    return scope


def level_label(rule: str, violations: list[Violation]) -> str:
    """获取规则的级别标签，返回静态级别或该规则实际出现的级别（B1 可能同时包含 error 与 warn）。"""
    levels = sorted({violation.level for violation in violations if violation.rule == rule})
    return "/".join(levels) if levels else RULE_LEVELS[rule]


def generate_baseline(violations: list[Violation]) -> None:
    """将当前全部告警写入历史告警清单。"""
    keys = sorted({v.key() for v in violations})
    counts = collections.Counter(key.split("\t")[1] for key in keys)
    header = [
        "# 导入分层检查（.agents/scripts/lint_boundaries.py）的历史告警清单。",
        "# 每行一条，格式为 `<路径>\\t<规则编号>\\t<被导入的路径或名称>`，不包含行号，代码移动后条目仍然有效。",
        "# 每条记录由 .agents/scripts/lint_boundaries.py --generate-baseline 生成，随清理逐步减少。",
        "# 生成时的告警总数："
        + str(len(keys))
        + "（"
        + "，".join(f"{rule} {level_label(rule, violations)} {counts.get(rule, 0)}" for rule in RULE_LEVELS)
        + "）。",
        "",
    ]
    BASELINE_PATH.write_text("\n".join(header + keys) + "\n", encoding="utf-8")
    print(f"历史告警清单已写入 {BASELINE_PATH.relative_to(PROJECT_ROOT)}，共 {len(keys)} 条。")


def main() -> int:
    """命令行主入口。

    :return: 进程退出码。0 表示无新增 error 级告警，1 表示存在 error 级告警。
    """
    parser = argparse.ArgumentParser(description="导入分层检查")
    parser.add_argument("--diff", metavar="BASE_REF", help="仅检查该提交之后新增或修改的行")
    parser.add_argument("--generate-baseline", action="store_true", help="重建历史告警清单")
    parser.add_argument("--show-baseline", action="store_true", help="同时输出历史告警清单中的条目")
    args = parser.parse_args()

    workspace = load_workspace()
    files = iter_source_files()
    all_violations, unparsed, deep_core = check_files(files, workspace)
    all_violations.extend(check_namespace_pollution(files, workspace))
    all_violations.extend(check_adapter_entry_points(workspace))
    all_violations.sort()

    if args.generate_baseline:
        generate_baseline(all_violations)
        return 0

    baseline = load_baseline()
    scope = diff_scope(args.diff) if args.diff else None

    reported: list[Violation] = []
    baselined = 0
    for violation in all_violations:
        if scope is not None and (violation.path, violation.line) not in scope:
            continue
        if violation.key() in baseline:
            baselined += 1
            if args.show_baseline:
                reported.append(violation)
            continue
        reported.append(violation)

    for violation in reported:
        print(violation)

    total_counts = collections.Counter(v.rule for v in all_violations)
    scope_counts = collections.Counter(v.rule for v in reported)
    detail = "，".join(
        f"{rule} {level_label(rule, all_violations)} {scope_counts.get(rule, 0)}/{total_counts.get(rule, 0)}"
        for rule in RULE_LEVELS
    )
    errors = [v for v in reported if v.level == LEVEL_ERROR]
    warns = [v for v in reported if v.level == LEVEL_WARN]

    scope_note = f"，范围为 {args.diff} 之后新增或修改的行" if args.diff else ""
    unparsed_note = f"，跳过 {unparsed} 个无法解析的文件" if unparsed else ""
    print(f"各规则检查结果（本次/全量）：{detail}。")
    print(
        f"已检查 {len(files)} 个文件{scope_note}{unparsed_note}："
        f"error {len(errors)}，warn {len(warns)}，忽略已知项 {baselined}。"
    )
    print(f"观察指标：按 B8 标准，模块包与适配器包仍有 {deep_core} 处 core 深路径导入未通过公开接口。")
    print(
        "仅 error 级告警会导致检查失败。B1（针对第三方包）与 B8（公开接口尚未收录的符号）保留为 warn，历史告警默认忽略。"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
