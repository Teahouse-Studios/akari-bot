"""变更检测与选择性构建矩阵。

将 `git diff --name-only <base>..<head>` 的改动清单映射到 workspace 成员，输出 CI 的构建矩阵，归类规则如下：

- 包内文件改动：将该包加入矩阵。
- core 包（akari-bot-core）改动：触发全量构建（core 属于公开接口）。
- 根目录 pyproject.toml、uv.lock、tools/**、.agents/scripts/**、.github/scripts/**：触发全量构建（全局变更）。
- 其余不属于任何成员包的路径：触发全量构建，避免遗漏。
- 仅文档类路径（例如 *.md、generated_docs/**、LICENSE）：直接跳过构建。

成员清单与包名的判定标准与 `.agents/scripts/lint_versions.py` 一致。
成员列表根据根目录 `pyproject.toml` 的 `[tool.uv.workspace].members` 匹配展开，包名直接从各成员的 `[project].name` 读取。
`--json` 输出的 `packages` 在 `full` 为 `true` 时同样包含全部成员，CI 使用 matrix 时无需区分。

未指定 `--base` 或该引用无法解析为提交时，输出全部成员并将 `full` 设为 `true`，适用于 `workflow_dispatch` 等手动触发场景。

拉取请求（PR）与 push 事件传入的 `base` 是目标分支的最新提交而非共同祖先，因此先计算 merge-base 再比对。
直接双点对比会将目标分支自身的改动误判定为 head 的改动。

当 `base` 是 `head` 的祖先时，merge-base 就是 `base` 本身，结果与双点对比等价。

用法：
    uv run python .github/scripts/changed_packages.py --base <sha> --json   # PR base / push before
    uv run python .github/scripts/changed_packages.py --base <sha>          # 常规文本输出
    uv run python .github/scripts/changed_packages.py --json                # 无起始提交时返回全部成员且 full=true

退出码为 0 表示正常，2 表示 workspace 成员无法解析。git 调用失败按全量处理并返回 0。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_PYPROJECT = PROJECT_ROOT / "pyproject.toml"

# core 为公开接口层，其改动会影响全部成员包，因此按全量构建。
CORE_DISTRIBUTION = "akari-bot-core"
PACKAGES_ROOT = "packages"

# 全局变更涵盖根目录配置、锁文件与整个仓库通用的工具，均会改变每个包的构建与测试前提。
GLOBAL_FILES = {"pyproject.toml", "uv.lock"}
GLOBAL_PREFIXES = ("tools/", ".agents/scripts/", ".github/scripts/")

# 文档类路径未打包进 wheel 且不影响测试，变更时不触发构建。
DOC_FILES = {"LICENSE", ".gitignore", ".gitattributes", ".editorconfig", ".pre-commit-config.yaml"}
DOC_PREFIXES = ("generated_docs/",)
DOC_SUFFIXES = (".md",)

# 常规文本输出中触发点的显示上限，避免一次大范围修改导致输出过多。
MAX_REASONS = 20


class ConfigError(RuntimeError):
    """根目录或成员包的 pyproject.toml 不符合结构要求。"""


@dataclass(frozen=True)
class Member:
    """一个 workspace 成员。

    :param name: [project].name 书写形式的包名，即 CI 的构建单元。
    :param directory: 包目录相对仓库根目录的 POSIX 路径，末尾不包含斜杠。
    """

    name: str
    directory: str


@dataclass(frozen=True)
class Matrix:
    """一次变更检测的结果。

    :param packages: 需要构建的包名列表，按包目录排序。full 为 True 时表示全部成员。
    :param full: 是否需要全量构建。
    :param reasons: 触发全量构建的原因列表，用于文本输出。
    :param member_files: 包名到包内改动文件数的映射，仅定向构建时有意义。
    :param doc_files: 判定为无构建影响的文档类路径数。
    :param total_files: 改动路径总数。
    :param base: 实际使用的起始提交 SHA。未比对时为 None。
    :param head: 比较终点引用。
    """

    packages: list[str]
    full: bool
    reasons: list[str]
    member_files: dict[str, int] = field(default_factory=dict)
    doc_files: int = 0
    total_files: int = 0
    base: str | None = None
    head: str = "HEAD"


def load_toml(path: Path) -> dict:
    """读取并解析 TOML 文件。"""
    with path.open("rb") as handle:
        return tomllib.load(handle)


def discover_members() -> list[Member]:
    """根据根目录 pyproject.toml 的 members 配置匹配成员，并从各成员的 [project].name 读取包名。"""
    workspace = load_toml(ROOT_PYPROJECT).get("tool", {}).get("uv", {}).get("workspace", {})
    excluded = {path for pattern in workspace.get("exclude", []) for path in PROJECT_ROOT.glob(pattern)}
    found: dict[str, Member] = {}
    for pattern in workspace.get("members", []):
        for candidate in PROJECT_ROOT.glob(pattern):
            if not candidate.is_dir() or candidate in excluded:
                continue
            pyproject = candidate / "pyproject.toml"
            if not pyproject.is_file():
                continue
            name = load_toml(pyproject).get("project", {}).get("name")
            if not name:
                raise ConfigError(f"{pyproject.relative_to(PROJECT_ROOT).as_posix()} 缺少 [project].name")
            directory = candidate.relative_to(PROJECT_ROOT).as_posix()
            if name in found:
                raise ConfigError(f"成员名称重复：{name} 同时出现在 {found[name].directory} 与 {directory}")
            found[name] = Member(name=name, directory=directory)
    if not found:
        raise ConfigError(f"{ROOT_PYPROJECT.name} 的 [tool.uv.workspace].members 未匹配到任何成员")
    return sorted(found.values(), key=lambda member: member.directory)


def git_output(arguments: list[str], *, nul: bool = False) -> list[str]:
    """运行 git 并返回输出项，nul 为 True 时按 NUL 分隔。

    统一关闭 core.quotePath，避免中文路径被转义为八进制序列，并使用 NUL 分隔以完整保留包含空格的路径。
    """
    command = ["git", "-c", "core.quotePath=false", *arguments]
    result = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    separator = "\0" if nul else "\n"
    return [item for item in result.stdout.split(separator) if item.strip()]


def resolve_commit(ref: str) -> str | None:
    """将引用解析为提交 SHA。若无法解析则返回 None。"""
    try:
        lines = git_output(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return lines[0].strip() if lines else None


def resolve_base(base: str, head: str) -> str:
    """获取 base 与 head 的共同祖先。若无法获取则使用 base 本身。"""
    try:
        lines = git_output(["merge-base", base, head])
    except (subprocess.CalledProcessError, FileNotFoundError):
        return base
    return lines[0].strip() if lines else base


def changed_files(base: str, head: str) -> list[str]:
    """获取 `git diff --name-only base..head` 的修改路径，采用相对于仓库根目录的 POSIX 格式。"""
    return git_output(["diff", "--name-only", "-z", "--no-color", f"{base}..{head}"], nul=True)


def package_directory(path: str) -> str | None:
    """从 packages/ 下的路径推断包目录，用于识别未列入 workspace 的包（可能已删除或重命名）。"""
    parts = path.split("/")
    if len(parts) >= 2 and parts[0] == PACKAGES_ROOT and parts[1].startswith("akari-bot-"):
        return "/".join(parts[:2])
    if len(parts) >= 3 and parts[0] == PACKAGES_ROOT and parts[2].startswith("akari-bot-"):
        return "/".join(parts[:3])
    return None


def classify(path: str, members: list[Member]) -> tuple[str, str]:
    """将单个改动路径归类。

    :param path: 相对仓库根目录的 POSIX 路径。
    :param members: workspace 成员清单。
    :return: 由归类结果（member / core / global / doc / unknown）与说明文本组成的二元组。
    """
    for member in sorted(members, key=lambda item: len(item.directory), reverse=True):
        if path.startswith(member.directory + "/"):
            if member.name == CORE_DISTRIBUTION:
                return "core", path
            return "member", member.name
    if path in GLOBAL_FILES or path.startswith(GLOBAL_PREFIXES):
        return "global", f"{path}（全局变更）"
    directory = package_directory(path)
    if directory is not None:
        return "unknown", f"{directory}（该包不在当前 workspace 成员中，可能已删除或重命名）"
    if path in DOC_FILES or path.endswith(DOC_SUFFIXES) or path.startswith(DOC_PREFIXES):
        return "doc", f"{path}（文档）"
    return "unknown", f"{path}（不属于任何成员包）"


def build_matrix(paths: list[str], members: list[Member], note: str | None, base: str | None, head: str) -> Matrix:
    """将改动路径清单计算为构建矩阵。

    :param paths: 改动路径清单。
    :param members: workspace 成员清单。
    :param note: 未比对的原因（未提供起始提交、起始提交无法解析、git 失败）。非空时触发全量构建。
    :param base: 实际使用的起始提交 SHA，未比对时为 None。
    :param head: 比较终点引用。
    :return: 构建矩阵。
    """
    all_names = [member.name for member in members]
    member_files: dict[str, int] = {}
    triggers: dict[str, str] = {}
    doc_files = 0
    if note is not None:
        triggers[note] = note
    for path in paths:
        kind, detail = classify(path, members)
        if kind == "member":
            member_files[detail] = member_files.get(detail, 0) + 1
        elif kind == "doc":
            doc_files += 1
        elif kind == "core":
            triggers["core"] = f"{CORE_DISTRIBUTION}（公开接口，例如 {detail}）"
        else:
            triggers[detail] = detail
    if triggers:
        return Matrix(
            packages=all_names,
            full=True,
            reasons=sorted(triggers.values()),
            doc_files=doc_files,
            total_files=len(paths),
            base=base,
            head=head,
        )
    packages = [name for name in all_names if name in member_files]
    return Matrix(
        packages=packages,
        full=False,
        reasons=[],
        member_files=member_files,
        doc_files=doc_files,
        total_files=len(paths),
        base=base,
        head=head,
    )


def print_matrix(matrix: Matrix) -> None:
    """输出常规文本格式结果。"""
    scope = f"{matrix.base}..{matrix.head}" if matrix.base else "无起始提交"
    print(f"比较范围：{scope}，改动路径 {matrix.total_files} 个，其中文档类 {matrix.doc_files} 个。")
    if matrix.full:
        print(f"构建矩阵：全量（full=true），共 {len(matrix.packages)} 个包。")
        print("触发全量的原因：")
        for reason in matrix.reasons[:MAX_REASONS]:
            print(f"  {reason}")
        if len(matrix.reasons) > MAX_REASONS:
            print(f"  另外省略了 {len(matrix.reasons) - MAX_REASONS} 项")
        print("全量矩阵包含全部成员：")
    else:
        print(f"构建矩阵：定向（full=false），共 {len(matrix.packages)} 个包。")
    for name in matrix.packages:
        count = matrix.member_files.get(name)
        print(f"  {name}" if count is None else f"  {name}（改动 {count} 个路径）")


def build_parser() -> argparse.ArgumentParser:
    """配置命令行入口参数。"""
    parser = argparse.ArgumentParser(
        description="变更检测与选择性构建矩阵",
        epilog=(
            "core 属于公开接口，修改 core、根目录配置、锁文件或工具与脚本目录均会触发全量构建。\n"
            "其余不属于任何成员包的路径同样触发全量构建，以避免遗漏。\n"
            "仅改动文档类路径时，检测会直接跳过。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--base", metavar="REV", help="对比起始提交。省略或无法解析为提交时，输出全部成员并将 full 设为 true"
    )
    parser.add_argument("--head", metavar="REV", default="HEAD", help="比较终点，默认为 HEAD")
    parser.add_argument("--json", action="store_true", help='以 JSON 格式输出 {"packages": [...], "full": bool}')
    return parser


def main() -> int:
    """主入口函数，返回进程退出码，0 表示检测完成，2 表示 workspace 成员无法解析。"""
    args = build_parser().parse_args()

    try:
        members = discover_members()
    except (ConfigError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"无法读取 workspace 成员：{error}", file=sys.stderr)
        return 2

    base: str | None = None
    paths: list[str] = []
    note: str | None = None
    head = resolve_commit(args.head) or args.head
    if not args.base:
        note = "未提供 --base，按全量处理"
    else:
        resolved_base = resolve_commit(args.base)
        resolved_head = resolve_commit(args.head)
        if resolved_base is None or resolved_head is None:
            note = f"无法将 {args.base} 或 {args.head} 解析为有效提交，按全量处理"
            print(note + "。", file=sys.stderr)
        else:
            base = resolve_base(resolved_base, resolved_head)
            try:
                paths = changed_files(base, resolved_head)
            except (subprocess.CalledProcessError, FileNotFoundError) as error:
                note = "git diff 执行失败，按全量处理"
                base = None
                print(f"{note}：{error}", file=sys.stderr)

    matrix = build_matrix(paths, members, note, base, head)
    if args.json:
        print(json.dumps({"packages": matrix.packages, "full": matrix.full}, ensure_ascii=False))
    else:
        print_matrix(matrix)
    return 0


if __name__ == "__main__":
    sys.exit(main())
