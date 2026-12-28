"""检查 workspace 内部版本约束是否一致。

对 workspace 的每个成员，检查其 [project].dependencies 中指向其他成员的条目：

- V1（error）：约束区间不包含目标成员的实际版本，并输出建议写法。
- V2（error）：各成员包对 akari-bot-core 的约束字符串必须一致。
- V3（warn）：指向其他成员的约束固定为具体版本（== 或 ~=）。
- V4（warn）：条目无法解析或目标成员无静态版本，跳过该条校验。
- V5（error）：包内模块级 __version__ 常量与 [project].version 不一致。

workspace 内部的 `[tool.uv.sources]` 仅在开发阶段生效，`uv.lock` 记录 editable 路径，成员声明的版本约束会被忽略。

因此 `uv lock` 与 `uv sync` 均不会发现约束冲突，但 `uv build` 生成的 wheel METADATA 仍原样携带这些约束，安装时包管理器会据此拒绝安装。

该检查覆盖开发阶段不生效、发布阶段才生效的约束校验，避免拉取请求（PR）阶段遗漏比对。

成员列表根据根目录 `pyproject.toml` 的 `[tool.uv.workspace].members` 匹配展开。V2 保证 core 升级主版本时仅需 1 次全局替换与 1 次 lint 复核，避免遗漏成员包。

V5 针对用 Nuitka 打包后的产物。Nuitka onefile 不包含 `.dist-info`，版本查询会回退至包内常量，常量必须与 `[project].version` 保持一致。

用法：
    uv run python .agents/scripts/lint_versions.py                  # 全量检查
    uv run python .agents/scripts/lint_versions.py --diff HEAD~1    # 仅报告该提交之后改动涉及的告警

无 error 级告警时返回退出码 0（warn 不影响退出码），存在 error 级告警时返回 1，工具运行出错时返回 2。
"""

from __future__ import annotations

import argparse
import ast
import collections
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_PYPROJECT = PROJECT_ROOT / "pyproject.toml"

# V2 仅约束对 core 的写法。包名按 PEP 503 规范化后比较，忽略大小写与连字符、下划线差异。
CORE_DISTRIBUTION = "akari-bot-core"
CORE_NAME = canonicalize_name(CORE_DISTRIBUTION)

LEVEL_ERROR = "error"
LEVEL_WARN = "warn"

RULE_DESCRIPTIONS = {
    "V1": "内部依赖约束不包含目标成员的实际版本",
    "V2": f"对 {CORE_DISTRIBUTION} 的约束字符串不一致",
    "V3": "内部依赖约束固定为具体版本",
    "V4": "依赖条目无法解析或目标成员缺少静态版本，已跳过校验",
    "V5": "包内 __version__ 常量与 [project].version 不一致",
}
RULE_LEVELS = {
    "V1": LEVEL_ERROR,
    "V2": LEVEL_ERROR,
    "V3": LEVEL_WARN,
    "V4": LEVEL_WARN,
    "V5": LEVEL_ERROR,
}

# 依赖字符串在 pyproject.toml 中以字面量形式出现，用于反向查找行号，跨行书写时定位至 dependencies 数组所在行。
QUOTED_PATTERN = re.compile(r'"([^"]*)"|\'([^\']*)\'')
DEPENDENCIES_ARRAY_PATTERN = re.compile(r"^dependencies\s*=\s*\[")
# 报告保留原始书写形式，因为 SpecifierSet 的 str 会按照字典序重新排列（例如 >=0.1.0,<1.0 会变为 <1.0,>=0.1.0）。
NAME_EXTRAS_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\s*(?:\[[^\]]*\])?\s*")
# 包内 tests/ 与缓存目录未打包进 wheel，其中的常量跳过 V5 检查。
NON_SHIPPED_SEGMENTS = {"tests", "__pycache__", ".pytest_cache"}


class ConfigError(RuntimeError):
    """根目录或成员包的 pyproject.toml 不符合检查要求。"""


@dataclass(frozen=True)
class Member:
    """一个 workspace 成员。

    :param name: 规范化包名，用于与依赖条目的名称比对。
    :param display: pyproject.toml 中声明的包名，用于报告。
    :param version: 静态版本。声明为 dynamic 或无法解析时为 None。
    :param path: 该成员 pyproject.toml 相对仓库根目录的 POSIX 路径。
    """

    name: str
    display: str
    version: Version | None
    path: str


@dataclass(frozen=True)
class Dependency:
    """成员声明的一条依赖。

    :param raw: pyproject.toml 中的原始书写形式。
    :param line: 该条目所在行号，从 1 开始。
    :param requirement: 解析结果，非 PEP 508 写法时为 None。
    :param written: 条目中约束部分的书写形式，无约束（包含直接引用）时为空字符串。
    """

    raw: str
    line: int
    requirement: Requirement | None
    written: str

    def display(self) -> str:
        """生成报告所使用的约束文本。"""
        return self.written or "无版本约束"


@dataclass(frozen=True, order=True)
class Violation:
    """一条版本约束告警。

    :param path: 相对仓库根目录的 POSIX 路径。
    :param line: 行号，从 1 开始。
    :param rule: 规则编号。
    :param detail: 追加在结论之后的证据与建议，可包含多行。
    :param scope: 触发该告警的 pyproject.toml 路径集合，仅供 --diff 过滤使用。
    """

    path: str
    line: int
    rule: str
    detail: str
    scope: frozenset[str] = field(default=frozenset(), compare=False)

    def __str__(self) -> str:
        head = f"{self.path}:{self.line}: {RULE_LEVELS[self.rule]} {self.rule} {RULE_DESCRIPTIONS[self.rule]}"
        body = "\n".join(f"    {line}" for line in self.detail.splitlines())
        return f"{head}\n{body}"


def load_toml(path: Path) -> dict:
    """读取并解析 TOML 文件。"""
    with path.open("rb") as handle:
        return tomllib.load(handle)


def member_pyprojects() -> list[Path]:
    """根据根目录 pyproject.toml 的 members 配置匹配成员清单，排除 exclude 项。"""
    workspace = load_toml(ROOT_PYPROJECT).get("tool", {}).get("uv", {}).get("workspace", {})
    excluded = {path for pattern in workspace.get("exclude", []) for path in PROJECT_ROOT.glob(pattern)}
    found: set[Path] = set()
    for pattern in workspace.get("members", []):
        for candidate in PROJECT_ROOT.glob(pattern):
            if not candidate.is_dir() or candidate in excluded:
                continue
            pyproject = candidate / "pyproject.toml"
            if pyproject.is_file():
                found.add(pyproject)
    if not found:
        raise ConfigError(f"{ROOT_PYPROJECT.name} 的 [tool.uv.workspace].members 未匹配到任何成员")
    return sorted(found)


def discover_members() -> dict[str, Member]:
    """读取全部成员的 [project] 名称与版本，返回规范化名称到成员对象的映射。"""
    members: dict[str, Member] = {}
    for pyproject in member_pyprojects():
        project = load_toml(pyproject).get("project", {})
        display = project.get("name")
        if not display:
            raise ConfigError(f"{pyproject.relative_to(PROJECT_ROOT).as_posix()} 缺少 [project].name")
        relative = pyproject.relative_to(PROJECT_ROOT).as_posix()
        name = canonicalize_name(display)
        if name in members:
            raise ConfigError(f"成员名称重复：{display} 同时出现在 {members[name].path} 与 {relative}")
        raw_version = project.get("version")
        try:
            version = Version(raw_version) if isinstance(raw_version, str) else None
        except InvalidVersion:
            version = None
        members[name] = Member(name=name, display=display, version=version, path=relative)
    return members


def dependency_lines(pyproject: Path) -> tuple[dict[str, int], int]:
    """建立依赖字面量到行号的映射。

    :return: 由字面量到行号的映射（记录首次出现）与 dependencies 数组回退行号组成的二元组。
    """
    mapping: dict[str, int] = {}
    array_line: int | None = None
    for number, raw in enumerate(pyproject.read_text(encoding="utf-8").splitlines(), start=1):
        if array_line is None and DEPENDENCIES_ARRAY_PATTERN.match(raw):
            array_line = number
        for double, single in QUOTED_PATTERN.findall(raw):
            mapping.setdefault(double or single, number)
    return mapping, array_line or 1


def written_specifier(raw: str) -> str:
    """获取条目中约束部分的书写形式，环境标记与直接引用不计入约束。"""
    tail = NAME_EXTRAS_PATTERN.sub("", raw).split(";")[0].strip()
    return tail if tail[:1] in ("=", "<", ">", "!", "~") else ""


def member_dependencies(member: Member) -> list[Dependency]:
    """读取成员包的 [project].dependencies，逐条解析为 Requirement。

    无法解析或不是 PEP 508 写法的条目保留为 requirement=None，交由 V4 报告。
    跳过 optional-dependencies 与 dependency-groups。
    """
    pyproject = PROJECT_ROOT / member.path
    declared = load_toml(pyproject).get("project", {}).get("dependencies", [])
    lines, fallback = dependency_lines(pyproject)
    dependencies: list[Dependency] = []
    for raw in declared:
        line = lines.get(raw, fallback) if isinstance(raw, str) else fallback
        try:
            requirement = Requirement(raw)
        except (InvalidRequirement, TypeError):
            requirement = None
        written = written_specifier(raw) if isinstance(raw, str) else ""
        dependencies.append(Dependency(raw=str(raw), line=line, requirement=requirement, written=written))
    return dependencies


def version_constants(member: Member) -> list[tuple[str, int, str]]:
    """查找成员包内声明的模块级 __version__ 常量。

    仅识别模块顶层的赋值，忽略函数内的同名变量与 getattr 读取。

    :return: 由相对仓库根目录的 POSIX 路径、行号与常量值组成的三元组列表。
    """
    root = (PROJECT_ROOT / member.path).parent
    found: list[tuple[str, int, str]] = []
    for path in sorted(root.rglob("*.py")):
        if NON_SHIPPED_SEGMENTS & set(path.relative_to(root).parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in tree.body:
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
                continue
            if not isinstance(node.value.value, str):
                continue
            if any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets):
                found.append((path.relative_to(PROJECT_ROOT).as_posix(), node.lineno, node.value.value))
    return found


def check_version_constants(members: dict[str, Member]) -> list[Violation]:
    """执行 V5，收集包内版本常量与 [project].version 不一致的条目。"""
    violations: list[Violation] = []
    for member in sorted(members.values(), key=lambda item: item.path):
        if member.version is None:
            continue
        for path, line, value in version_constants(member):
            if value == str(member.version):
                continue
            violations.append(
                Violation(
                    path,
                    line,
                    "V5",
                    f"__version__ 为 {value}，{member.path} 中的版本为 {member.version}。"
                    "用 Nuitka 打包后的产物不包含 .dist-info，版本查询会回退至该常量，两者必须一致。",
                    frozenset({member.path}),
                )
            )
    return violations


def suggest_constraint(version: Version) -> str:
    """提供与成员实际版本相兼容的区间写法，下界为实际版本，上界为下一个主版本。"""
    return f">={version},<{version.major + 1}.0"


def pinned_version(specifiers: SpecifierSet) -> str | None:
    """返回固定为具体版本的约束项，未固定时返回 None。

    == 与 === 视为固定版本（`==1.2.*` 通配除外）。~= 仅在版本包含 3 段以上时视为固定版本，`~=1.2` 等价于 `>=1.2,<2.0`，属于正常区间写法。
    """
    for specifier in sorted(specifiers, key=str):
        if specifier.operator in ("==", "===") and not specifier.version.endswith(".*"):
            return str(specifier)
        if specifier.operator == "~=" and len(specifier.version.split(".")) >= 3:
            return str(specifier)
    return None


def collect_dependencies(
    members: dict[str, Member],
) -> tuple[list[Violation], dict[str, list[tuple[Member, Dependency]]], int]:
    """遍历全部成员，执行 V1、V3 与 V4 检查，同时收集对 core 的约束写法。

    :return: 由告警列表、core 约束比较键到 `(来源成员, 条目)` 列表的映射以及内部依赖边总数组成的三元组。
    """
    violations: list[Violation] = []
    core_specs: dict[str, list[tuple[Member, Dependency]]] = collections.defaultdict(list)
    internal_edges = 0
    for member in sorted(members.values(), key=lambda item: item.path):
        for dependency in member_dependencies(member):
            if dependency.requirement is None:
                violations.append(
                    Violation(
                        member.path,
                        dependency.line,
                        "V4",
                        f"无法按 PEP 508 格式解析该依赖：{dependency.raw}",
                        frozenset({member.path}),
                    )
                )
                continue
            target = members.get(canonicalize_name(dependency.requirement.name))
            if target is None:
                continue
            internal_edges += 1

            specifiers = dependency.requirement.specifier
            written = dependency.display()
            if target.version is None:
                violations.append(
                    Violation(
                        member.path,
                        dependency.line,
                        "V4",
                        f"目标成员 {target.display} 未声明静态版本，无法校验：{dependency.raw}",
                        frozenset({member.path, target.path}),
                    )
                )
            elif not specifiers.contains(target.version, prereleases=True):
                violations.append(
                    Violation(
                        member.path,
                        dependency.line,
                        "V1",
                        f"{target.display} 的实际版本为 {target.version}，约束 {written} 不包含该版本，"
                        f"应修改为 {suggest_constraint(target.version)}",
                        frozenset({member.path, target.path}),
                    )
                )

            pinned = pinned_version(specifiers)
            if pinned:
                hint = f"，建议修改为 {suggest_constraint(target.version)}" if target.version else ""
                violations.append(
                    Violation(
                        member.path,
                        dependency.line,
                        "V3",
                        f"对 {target.display} 的约束 {pinned} 固定为具体版本，目标包升级后会导致依赖不匹配{hint}",
                        frozenset({member.path}),
                    )
                )

            if target.name == CORE_NAME:
                core_specs[str(specifiers)].append((member, dependency))
    return violations, core_specs, internal_edges


def check_core_consistency(core_specs: dict[str, list[tuple[Member, Dependency]]]) -> list[Violation]:
    """规则 V2，要求对 core 的约束字符串在整个仓库内保持一致。

    比较时先通过 packaging 规范化版本约束字符串，将出现次数最多的写法作为标准写法（并列时取字典序最小项），其余写法逐个报 error。

    报告输出各成员包的实际书写形式，仅比较依赖的版本区间（忽略 extra）。标准写法由全体成员包共同确定，scope 包含全部相关文件，任一成员包改动引起标准写法变化时，指定 `--diff` 即可报告受影响条目。
    """
    if len(core_specs) < 2:
        return []
    groups = sorted(core_specs.items(), key=lambda item: (-len(item[1]), item[0]))
    reference_edges = sorted(groups[0][1], key=lambda item: item[0].path)
    example_member, example_dependency = reference_edges[0]
    scope = frozenset(member.path for edges in core_specs.values() for member, _ in edges)
    violations: list[Violation] = []
    for _, edges in groups[1:]:
        for member, dependency in edges:
            violations.append(
                Violation(
                    member.path,
                    dependency.line,
                    "V2",
                    f"该包声明为 {dependency.display()}，其余 {len(reference_edges)} 处声明为 {example_dependency.display()}"
                    f"（例如 {example_member.path}:{example_dependency.line}）。"
                    f"{CORE_DISTRIBUTION} 升级版本时需要通过全局替换统一更新，整个仓库的约束写法必须保持一致",
                    scope,
                )
            )
    return violations


def changed_pyprojects(base_ref: str) -> set[str] | None:
    """获取 `git diff <base_ref>` 与未跟踪文件中改动过的 pyproject.toml。

    :param base_ref: 对比起始提交，例如 `HEAD~1` 或提交 SHA。
    :return: 相对仓库根目录的 POSIX 路径集合。git 调用失败时返回 None，调用方回退至全量检查。
    """
    commands = (
        ["git", "diff", "--name-only", "--no-color", base_ref, "--", "*pyproject.toml"],
        ["git", "ls-files", "--others", "--exclude-standard", "--", "*pyproject.toml"],
    )
    names: set[str] = set()
    for command in commands:
        try:
            result = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
        except (subprocess.CalledProcessError, FileNotFoundError) as error:
            print(f"{' '.join(command[:2])} 执行失败，回退至全量检查：{error}", file=sys.stderr)
            return None
        names.update(line.strip() for line in result.stdout.splitlines() if line.strip())
    return names


def build_parser() -> argparse.ArgumentParser:
    """配置命令行入口参数。"""
    parser = argparse.ArgumentParser(
        description="内部版本约束一致性检查",
        epilog=(
            "workspace 内部的 [tool.uv.sources] 仅在开发阶段生效，uv.lock 仅记录 editable 路径，\n"
            "成员声明的版本约束会被忽略，因此 uv lock 与 uv sync 无法发现约束不一致。\n"
            "uv build 生成的 wheel METADATA 仍会原样写入 Requires-Dist，安装时包管理器会据此拒绝安装。\n"
            "该检查在拉取请求（PR）阶段对比依赖声明与成员实际版本，覆盖开发阶段不生效、发布阶段才生效的约束校验。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--diff",
        metavar="BASE_REF",
        help="仅报告该提交之后改动的 pyproject.toml 涉及的告警（包含受 core 版本变化影响的下游包）",
    )
    return parser


def main() -> int:
    """命令行主入口。

    :return: 进程退出码。0 表示无 error 级告警，1 表示存在 error 级告警，2 表示工具运行出错。
    """
    args = build_parser().parse_args()

    try:
        members = discover_members()
    except (ConfigError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"无法读取 workspace 成员：{error}", file=sys.stderr)
        return 2

    violations, core_specs, internal_edges = collect_dependencies(members)
    violations.extend(check_core_consistency(core_specs))
    violations.extend(check_version_constants(members))
    violations.sort()

    scope = changed_pyprojects(args.diff) if args.diff else None
    reported = [v for v in violations if scope is None or v.scope & scope]

    for violation in reported:
        print(violation)

    core_edges = sum(len(edges) for edges in core_specs.values())
    total_counts = collections.Counter(v.rule for v in violations)
    scope_counts = collections.Counter(v.rule for v in reported)
    detail = "，".join(
        f"{rule} {RULE_LEVELS[rule]} {scope_counts.get(rule, 0)}/{total_counts.get(rule, 0)}" for rule in RULE_LEVELS
    )
    errors = [v for v in reported if RULE_LEVELS[v.rule] == LEVEL_ERROR]
    warns = [v for v in reported if RULE_LEVELS[v.rule] == LEVEL_WARN]
    specs = "，".join(f"{edges[0][1].display()}×{len(edges)}" for _, edges in sorted(core_specs.items()))

    scope_note = f"，范围为 {args.diff} 之后改动的 pyproject.toml 涉及的告警" if args.diff else ""
    print(f"各规则检查结果（本次/全量）：{detail}。")
    print(
        f"已检查 {len(members)} 个成员、{internal_edges} 条内部依赖边，其中 {core_edges} 条指向 {CORE_DISTRIBUTION}：{specs}。"
    )
    print(f"检查结果{scope_note}：error {len(errors)}，warn {len(warns)}。")
    print("仅 error 级告警会导致检查失败。固定具体版本仅影响下游跟随升级，因此归为 warn 级。")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
