"""版本检查，当包内源码有改动但未更新 `[project].version` 时判定失败。

通过 `git diff --name-only <base>..<head>` 获取改动路径，识别受影响的成员包并对比提交前后的 `[project].version`。若包内源码有改动但未升级版本，则判定检查失败并返回退出码 1。

包内的 `tests/` 与缓存目录未打包进 wheel，改动这些目录默认无需升级版本。指定 `--strict` 时，包内任意文件改动均需要升级版本。

`pyproject.toml` 的依赖与入口点会写入 wheel 元数据，因此修改该文件同样按源码改动处理。

若 `base..head` 区间内有提交在末尾包含独立的 `Skip-Version` 提交尾注（trailer），则按声明范围跳过检查：

- `Skip-Version: true`：跳过全部成员。
- `Skip-Version: <包名>[, <包名>]`：仅跳过列出的成员。

有效声明必须作为提交信息最后一段中的独立整行书写。

未提供起始提交或无法将其解析为提交时，工具会跳过检查，输出提示信息后返回退出码 0。工具自身运行出错时返回退出码 2。

成员清单按根目录 `pyproject.toml` 的 `[tool.uv.workspace].members` 展开，判定标准与 `.agents/scripts/lint_versions.py` 一致。

各成员的包名与版本分别读取自其 `[project].name` 与 `[project].version`。

用法：
    uv run python .agents/scripts/check_versions.py --base <sha>              # PR base / push before
    uv run python .agents/scripts/check_versions.py --base <sha> --warn-only  # 仅输出报告并返回退出码 0
    uv run python .agents/scripts/check_versions.py --base <sha> --strict     # tests/ 改动也要求升级版本
    uv run python .agents/scripts/check_versions.py                           # 无起始提交时跳过检查并提示，退出码为 0
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from packaging.version import InvalidVersion, Version

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_PYPROJECT = PROJECT_ROOT / "pyproject.toml"

DEFAULT_SKIP_TRAILER = "Skip-Version"

# tests/ 与缓存目录未打包进 wheel，改动这些目录默认无需升级版本，指定 --strict 时同样检查。
# pyproject.toml 的依赖与入口点会写入 wheel 元数据，因此修改该文件同样需要升级版本。
NON_SHIPPED_SEGMENTS = {"tests", "__pycache__", ".pytest_cache"}

# 报告中每个包的改动文件显示上限，超出部分仅统计数量。
MAX_FILES_SHOWN = 8


class ConfigError(RuntimeError):
    """根目录或成员包的 pyproject.toml 不符合检查要求。"""


@dataclass(frozen=True)
class Member:
    """一个 workspace 成员。

    :param name: [project].name 书写形式的包名。
    :param version: 当前工作树的静态版本。声明为 dynamic 或缺失时为 None。
    :param directory: 包目录相对仓库根目录的 POSIX 路径，末尾不包含斜杠。
    :param pyproject: 该成员 pyproject.toml 相对仓库根目录的 POSIX 路径。
    """

    name: str
    version: str | None
    directory: str
    pyproject: str


@dataclass(frozen=True)
class Finding:
    """一个包的检查结论。

    :param name: 包名。
    :param base_version: 起始提交中的版本，新增包或动态版本时为 None。
    :param head_version: 当前版本。动态版本时为 None。
    :param files: 触发结论的包内改动路径。
    :param conclusion: 结论文本。
    :param is_violation: 是否未通过版本检查（用于确定退出码）。
    """

    name: str
    base_version: str | None
    head_version: str | None
    files: list[str] = field(default_factory=list)
    conclusion: str = ""
    is_violation: bool = False


def load_toml(path: Path) -> dict:
    """读取并解析 TOML 文件。"""
    with path.open("rb") as handle:
        return tomllib.load(handle)


def discover_members() -> list[Member]:
    """根据根目录 pyproject.toml 的 members 配置匹配成员，并读取各成员的 [project] 名称与版本。"""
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
            project = load_toml(pyproject).get("project", {})
            name = project.get("name")
            if not name:
                raise ConfigError(f"{pyproject.relative_to(PROJECT_ROOT).as_posix()} 缺少 [project].name")
            directory = candidate.relative_to(PROJECT_ROOT).as_posix()
            if name in found:
                raise ConfigError(f"成员名称重复：{name} 同时出现在 {found[name].directory} 与 {directory}")
            raw_version = project.get("version")
            found[name] = Member(
                name=name,
                version=raw_version if isinstance(raw_version, str) else None,
                directory=directory,
                pyproject=pyproject.relative_to(PROJECT_ROOT).as_posix(),
            )
    if not found:
        raise ConfigError(f"{ROOT_PYPROJECT.name} 的 [tool.uv.workspace].members 未匹配到任何成员")
    return sorted(found.values(), key=lambda member: member.directory)


def git_text(arguments: list[str]) -> str:
    """运行 git 并返回原始标准输出。

    统一关闭 core.quotePath，避免中文路径被转义为八进制序列。
    """
    command = ["git", "-c", "core.quotePath=false", *arguments]
    result = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    return result.stdout


def resolve_commit(ref: str) -> str | None:
    """将引用解析为提交 SHA。若无法解析则返回 None。"""
    try:
        lines = [
            line
            for line in git_text(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"]).splitlines()
            if line.strip()
        ]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return lines[0].strip() if lines else None


def resolve_base(base: str, head: str) -> str:
    """获取 base 与 head 的共同祖先，无法获取时使用 base 本身。

    拉取请求（PR）事件传入的是目标分支的最新提交，直接双点比对会将目标分支自身的改动视为 head 的改动，并在无关包上误报未升级版本，因此先获取共同祖先。

    当 base 为 head 的祖先时，结果与双点比对等价。
    """
    try:
        lines = [line for line in git_text(["merge-base", base, head]).splitlines() if line.strip()]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return base
    return lines[0].strip() if lines else base


def changed_files(base: str, head: str) -> list[str]:
    """获取 `git diff --name-only base..head` 的改动路径，形式为相对仓库根目录的 POSIX 路径。

    使用 NUL 分隔输出，确保包含空格或换行的路径完整保留。
    """
    output = git_text(["diff", "--name-only", "-z", "--no-color", f"{base}..{head}"])
    return [path for path in output.split("\0") if path.strip()]


def skip_commits(base: str, head: str, trailer: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """返回区间内带有 Skip-Version 标记的提交。

    仅识别位于行首的独立 trailer 行（`Token: 值` 或 `Token #值`），避免正文中提及该标记时误关闭整段区间的检查。取值含义参见 `parse_exemption`。

    :param base: 区间起点（不包含）。
    :param head: 区间终点（包含）。
    :param trailer: trailer 的 token，例如 `Skip-Version`。
    :return: 由短 SHA、标题与该提交跳过版本检查的包名元组组成的三元组列表（空元组表示跳过全部成员包）。
    """
    output = git_text(["log", "--format=%h%x1f%s%x1f%B%x1e", f"{base}..{head}"])
    hits: list[tuple[str, str, tuple[str, ...]]] = []
    for record in output.split("\x1e"):
        fields = record.split("\x1f")
        if len(fields) < 3:
            continue
        exemption = parse_exemption(fields[2], trailer)
        if exemption is None:
            continue
        hits.append((fields[0].strip(), fields[1].strip(), exemption))
    return hits


def trailer_block(message: str) -> list[str]:
    """获取提交信息的 trailer 段，即末尾的连续非空行。

    遵循 git 的 trailer 约定（trailer 位于最后一段），避免将正文或缩进代码块中的同类文本误判定为声明。
    仅当提交信息全为空白时返回空列表。
    """
    block: list[str] = []
    for line in reversed(message.rstrip().splitlines()):
        if not line.strip():
            break
        block.append(line)
    block.reverse()
    return block


def parse_exemption(message: str, trailer: str) -> tuple[str, ...] | None:
    """从提交信息的尾注段解析 Skip-Version 标记。

    填写 `Token: true` 时跳过全部成员包，填写 `Token: <包名>[, <包名>]` 时仅跳过列出的成员包。全局标记会跳过整个区间内所有成员包的版本检查，指定包名则仅对这些成员包生效。

    仅识别位于行首的独立整行（`Token: 值` 或 `Token #值`），避免正文或缩进内容中提及该字样时误关闭整段区间的检查。

    :param message: 提交信息全文。
    :param trailer: trailer 的 token。
    :return: 跳过版本检查的包名元组，空元组表示跳过全部，未找到标记时返回 `None`。
    :raises ConfigError: trailer 存在但取值为空。
    """
    pattern = re.compile(rf"{re.escape(trailer)}\s*[:#]\s*(.*)$", re.IGNORECASE)
    for line in trailer_block(message):
        match = pattern.match(line.rstrip())
        if match is None:
            continue
        value = match.group(1).strip()
        if value.lower() == "true":
            return ()
        names = tuple(part.strip() for part in value.split(",") if part.strip())
        if not names:
            raise ConfigError(f"提交信息中的 {trailer} 取值为空，应填写 true 或逗号分隔的包名")
        return names
    return None


def version_at(commit: str, pyproject: str) -> tuple[bool, str | None]:
    """读取指定提交下成员包 pyproject.toml 的 [project].version。

    :param commit: 提交 SHA。
    :param pyproject: 成员包 pyproject.toml 相对仓库根目录的 POSIX 路径。
    :return: 由文件存在标记与静态版本字符串组成的二元组（版本缺失、动态声明或无法解析时第二项为 None）。
    """
    try:
        raw = git_text(["show", f"{commit}:{pyproject}"])
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False, None
    try:
        project = tomllib.loads(raw).get("project", {})
    except tomllib.TOMLDecodeError:
        return True, None
    version = project.get("version")
    return True, version if isinstance(version, str) else None


def is_source_change(member: Member, path: str, strict: bool) -> bool:
    """判断包内某个改动路径是否需要升级版本。

    :param member: 该路径所属成员。
    :param path: 相对仓库根目录的 POSIX 路径，必须位于成员目录内。
    :param strict: 为 True 时包内任意文件改动都需要升级版本。
    :return: 需要升级版本时返回 True。
    """
    if strict:
        return True
    relative = path[len(member.directory) + 1 :]
    return not NON_SHIPPED_SEGMENTS & set(relative.split("/")[:-1])


def compare_versions(base_version: str | None, head_version: str | None) -> int | None:
    """比较 2 个版本号。若任一方无法解析则返回 None。"""
    try:
        return (Version(head_version) > Version(base_version)) - (Version(head_version) < Version(base_version))
    except (InvalidVersion, TypeError):
        return None


def inspect_member(member: Member, files: list[str], base: str, strict: bool) -> Finding | None:
    """对一个在区间内有改动的成员返回检查结论。

    :param member: 成员。
    :param files: 区间内该成员目录下的改动路径。
    :param base: 起始提交 SHA。
    :param strict: 为 True 时 tests/ 等非发布目录的改动也需要升级版本。
    :return: 该成员的检查结论（新增包、动态版本与仅改动非发布目录时均返回通过结论）。
    """
    sources = sorted(path for path in files if is_source_change(member, path, strict))
    if not sources:
        return Finding(
            name=member.name,
            base_version=None,
            head_version=member.version,
            files=files,
            conclusion=f"包内 {len(files)} 个改动文件均位于 tests/ 或缓存目录，无需升级版本",
        )

    exists, base_version = version_at(base, member.pyproject)
    if not exists:
        return Finding(
            name=member.name,
            base_version=None,
            head_version=member.version,
            files=sources,
            conclusion="起始提交中无此包（新增成员），无需升级版本",
        )
    if base_version is None or member.version is None:
        return Finding(
            name=member.name,
            base_version=base_version,
            head_version=member.version,
            files=sources,
            conclusion="起始提交或当前工作树的 version 为动态声明或缺失，无法对比，已跳过",
        )

    order = compare_versions(base_version, member.version)
    if base_version == member.version or order == 0:
        return Finding(
            name=member.name,
            base_version=base_version,
            head_version=member.version,
            files=sources,
            conclusion="包内源码有改动，但未更新 version",
            is_violation=True,
        )
    return Finding(
        name=member.name,
        base_version=base_version,
        head_version=member.version,
        files=sources,
        conclusion=f"版本已更新 {base_version} → {member.version}",
        is_violation=order is None or order < 0,
    )


def print_finding(finding: Finding) -> None:
    """输出指定包的检查结论及其修改文件列表。"""
    level = "失败" if finding.is_violation else "通过"
    if finding.base_version is None:
        versions = f"{finding.head_version or '无版本'}"
    else:
        versions = f"{finding.base_version} → {finding.head_version or '无版本'}"
    print(f"{finding.name} {versions}：{level}，{finding.conclusion}")
    if not finding.files:
        return
    for path in finding.files[:MAX_FILES_SHOWN]:
        print(f"    {path}")
    if len(finding.files) > MAX_FILES_SHOWN:
        print(f"    另外省略了 {len(finding.files) - MAX_FILES_SHOWN} 个改动路径")
    if finding.is_violation:
        print("    处理建议：更新 [project].version，或在提交信息末尾添加独立的 Skip-Version trailer")


def build_parser() -> argparse.ArgumentParser:
    """配置命令行入口参数。"""
    parser = argparse.ArgumentParser(
        description="版本检查，包内源码有改动但未更新 version 时判定失败",
        epilog=(
            "该检查仅针对成员包内的改动，会跳过根目录配置、工具与脚本目录及文档改动。\n"
            "tests/ 与缓存目录未打包进 wheel，改动这些目录默认无需升级版本。\n"
            "指定 --strict 时，包内任意文件改动均需要升级版本。\n"
            "若提交信息末尾包含独立的 Skip-Version trailer，则按声明范围跳过检查。\n"
            "取值为 true 时跳过全部成员，为逗号分隔的包名时仅跳过列出的成员。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--base", metavar="REV", help="对比起始提交。省略时跳过检查，输出提示并返回退出码 0")
    parser.add_argument("--head", metavar="REV", default="HEAD", help="比较终点，默认为 HEAD")
    parser.add_argument(
        "--skip-trailer",
        metavar="TOKEN",
        default=DEFAULT_SKIP_TRAILER,
        help="用于跳过版本检查的提交尾注名称，默认为 Skip-Version",
    )
    parser.add_argument("--strict", action="store_true", help="包内任意文件（包含 tests/）改动均需要升级版本")
    parser.add_argument(
        "--warn-only",
        action="store_true",
        help="存在未升级版本的包时仅输出报告并返回退出码 0",
    )
    return parser


def main() -> int:
    """命令行主入口。

    :return: 进程退出码。0 表示通过、跳过或启用 --warn-only，1 表示存在待升级项，2 表示工具运行出错。
    """
    args = build_parser().parse_args()

    try:
        members = discover_members()
    except (ConfigError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"无法读取 workspace 成员：{error}", file=sys.stderr)
        return 2

    if not args.base:
        print("未提供 --base，无可对比的提交区间，已跳过版本检查（退出码 0）。")
        return 0

    resolved_head = resolve_commit(args.head)
    resolved_base = resolve_commit(args.base)
    if resolved_base is None or resolved_head is None:
        print(f"无法将 {args.base} 或 {args.head} 解析为有效提交，已跳过版本检查（退出码 0）。")
        return 0
    base = resolve_base(resolved_base, resolved_head)

    try:
        hits = skip_commits(base, resolved_head, args.skip_trailer)
    except ConfigError as error:
        print(f"无法解析 Skip-Version 标记：{error}", file=sys.stderr)
        return 2
    except (subprocess.CalledProcessError, FileNotFoundError) as error:
        print(f"读取提交信息失败：{error}", file=sys.stderr)
        return 2

    known = {member.name for member in members}
    exempt: set[str] = set()
    blanket = False
    for sha, subject, names in hits:
        if not names:
            blanket = True
            print(f"  {sha} {subject}：Skip-Version: true，跳过该区间内全部成员包的版本检查")
            continue
        unknown = [name for name in names if name not in known]
        if unknown:
            print(f"提交 {sha} 的 {args.skip_trailer} 列出了不属于当前 workspace 的成员包：{unknown}", file=sys.stderr)
            return 2
        exempt.update(names)
        print(f"  {sha} {subject}：跳过 {list(names)} 的版本检查")
    if blanket:
        print(f"区间 {base}..{resolved_head} 内有提交通过 Skip-Version 跳过全部成员包，已跳过版本检查（退出码 0）。")
        return 0
    if exempt:
        print(f"区间 {base}..{resolved_head} 内按 Skip-Version 跳过版本检查的成员包：{sorted(exempt)}")

    try:
        paths = changed_files(base, resolved_head)
    except (subprocess.CalledProcessError, FileNotFoundError) as error:
        print(f"git diff 执行失败：{error}", file=sys.stderr)
        return 2

    findings: list[Finding] = []
    touched = 0
    skipped = 0
    for member in members:
        files = [path for path in paths if path.startswith(member.directory + "/")]
        if not files:
            continue
        touched += 1
        if member.name in exempt:
            skipped += 1
            continue
        finding = inspect_member(member, files, base, args.strict)
        if finding is not None:
            findings.append(finding)

    violations = [finding for finding in findings if finding.is_violation]
    for finding in findings:
        print_finding(finding)

    stray = [
        path
        for path in paths
        if path.startswith("packages/") and not any(path.startswith(member.directory + "/") for member in members)
    ]
    if stray:
        print(f"区间内有 {len(stray)} 个改动路径不属于当前任何成员（可能已删除或重命名），无需升级版本：")
        for path in stray[:MAX_FILES_SHOWN]:
            print(f"    {path}")

    scope = f"区间 {base}..{resolved_head}"
    exemption_note = f"，按 Skip-Version 跳过 {skipped}" if skipped else ""
    print(
        f"{scope} 改动涉及 {touched} 个成员：待升级 {len(violations)}，"
        f"无需检查 {touched - len(findings) - skipped}，通过 {len(findings) - len(violations)}{exemption_note}。"
    )
    if violations:
        if args.warn_only:
            print(
                f"版本检查提示：有 {len(violations)} 个包源码有改动但未更新 version（已启用 --warn-only，退出码 0）。"
            )
            return 0
        print(f"版本检查失败：有 {len(violations)} 个包源码有改动但未更新 version（退出码 1）。")
        return 1
    print("版本检查通过：区间内未发现改动源码却未更新 version 的包（退出码 0）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
