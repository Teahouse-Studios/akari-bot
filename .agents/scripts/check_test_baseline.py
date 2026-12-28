"""对比本次失败用例与已知失败清单，两者按名称与错误内容完全一致时通过。

清单文件记录当前已知且允许存在的失败用例，用于区分历史失败与新增失败。

测试运行器遇到任何失败均会返回非 0 退出码。CI 会将 JUnit 报告传入该工具，并与已知失败清单逐项核对，最终成败以退出码为准。

出现新增失败、清单中已修复的残留条目，或同名用例的失败类型与错误消息发生变化时，均判定检查失败。已知失败修复后必须同步从清单中移除。

CI 将用例拆分为多个分片并行执行，每个分片生成 1 份 JUnit 报告。该工具会先合并所有报告再核对，因此整个仓库仅需维护 1 份已知失败清单。

用法：
    python .agents/scripts/check_test_baseline.py --junit junit.xml --baseline .agents/scripts/test_baseline.txt
    python .agents/scripts/check_test_baseline.py --junit junit-1.xml --junit junit-2.xml --baseline .agents/scripts/test_baseline.txt
    python .agents/scripts/check_test_baseline.py --junit junit.xml --baseline .agents/scripts/test_baseline.txt --update

返回退出码 0 表示核对一致或清单更新成功，1 表示存在差异，2 表示文件不可读、格式无效或写入失败。
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_JUNIT = PROJECT_ROOT / "junit.xml"
DEFAULT_BASELINE = PROJECT_ROOT / ".agents" / "scripts" / "test_baseline.txt"

FAILURE_TAGS = ("failure", "error")
SEPARATOR = "\t"
HEADER = "# 预期失败的测试清单，每行格式为 `<用例名称>\\t<failure|error>\\t<消息>`，由 .agents/scripts/check_test_baseline.py --update 生成。"


@dataclass(frozen=True)
class Failure:
    """一条失败记录。

    :param name: JUnit 中的用例名称（包含 `::` 子用例后缀）。
    :param kind: `failure` 或 `error`。
    :param message: JUnit 的 `message` 属性，缺失时为空字符串。
    """

    name: str
    kind: str
    message: str

    def line(self) -> str:
        """返回已知失败清单中的单行记录。"""
        return SEPARATOR.join((self.name, self.kind, self.message))


def read_failures(path: Path) -> list[Failure]:
    """从 JUnit XML 报告读取全部失败与错误记录。

    :param path: JUnit XML 报告路径。
    :return: 失败记录列表，按用例名称、类型与消息排序。
    :raises OSError: 文件不可读。
    :raises ET.ParseError: 文件内容不是有效的 XML。
    """
    root = ET.parse(path).getroot()
    found: list[Failure] = []
    for case in root.iter("testcase"):
        name = str(case.attrib.get("name") or "")
        for child in case:
            if child.tag not in FAILURE_TAGS:
                continue
            found.append(Failure(name=name, kind=child.tag, message=str(child.attrib.get("message") or "")))
    return sorted(found, key=lambda item: (item.name, item.kind, item.message))


def read_baseline(path: Path) -> list[Failure]:
    """读取已知失败清单，跳过空行与以 `#` 开头的注释行。

    :param path: 已知失败清单路径。
    :return: 清单中的失败记录列表。
    :raises OSError: 文件不可读。
    :raises ValueError: 文件中存在不符合 3 列制表符分隔格式的行。
    """
    entries: list[Failure] = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.rstrip("\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split(SEPARATOR)
        if len(parts) != 3:
            raise ValueError(f"{path}:{number} 不符合“用例名称\\t类型\\t消息”的 3 列格式：{line!r}")
        entries.append(Failure(name=parts[0], kind=parts[1], message=parts[2]))
    return sorted(entries, key=lambda item: (item.name, item.kind, item.message))


def compare(baseline: list[Failure], actual: list[Failure]) -> tuple[list[str], list[str], list[str]]:
    """比对已知失败清单与本次失败结果。

    比对结果分为 3 类，依次为已修复但仍留在清单中的条目、本次新增的失败，以及同名但失败类型或错误消息发生变化的条目。

    同名用例的内容变化仅归入第 3 类，避免同一条变动同时出现在已修复和新增列表中。

    :param baseline: 已知失败记录。
    :param actual: 实际记录。
    :return: 由已修复、新增失败与内容变化 3 组格式化文本行组成的三元组。
    """
    by_name_baseline: dict[str, list[Failure]] = {}
    by_name_actual: dict[str, list[Failure]] = {}
    for item in baseline:
        by_name_baseline.setdefault(item.name, []).append(item)
    for item in actual:
        by_name_actual.setdefault(item.name, []).append(item)

    shared = set(by_name_baseline) & set(by_name_actual)
    vanished = [
        item.line()
        for name in sorted(set(by_name_baseline) - shared)
        for item in sorted(by_name_baseline[name], key=str)
    ]
    added = [
        item.line() for name in sorted(set(by_name_actual) - shared) for item in sorted(by_name_actual[name], key=str)
    ]
    changed: list[str] = []
    for name in sorted(shared):
        before = sorted((item.kind, item.message) for item in by_name_baseline[name])
        after = sorted((item.kind, item.message) for item in by_name_actual[name])
        if before != after:
            changed.append(f"{name}：已记录 {before} → 本次 {after}")
    return vanished, added, changed


def write_baseline(path: Path, failures: list[Failure]) -> None:
    """将本次失败用例写入已知失败清单文件。

    :param path: 已知失败清单路径。
    :param failures: 要写入的记录。
    """
    lines = [HEADER, *(item.line() for item in failures)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    """配置命令行入口参数。"""
    parser = argparse.ArgumentParser(description="核对本次测试失败用例与已知失败清单")
    parser.add_argument(
        "--junit",
        metavar="PATH",
        type=Path,
        nargs="+",
        action="extend",
        help="JUnit XML 报告路径，省略时默认读取 junit.xml，可多次指定并在对比前合并",
    )
    parser.add_argument("--baseline", metavar="PATH", type=Path, default=DEFAULT_BASELINE, help="已知失败清单路径")
    parser.add_argument("--update", action="store_true", help="用本次失败结果覆盖已知失败清单，跳过核对")
    return parser


def main(argv: list[str] | None = None) -> int:
    """命令行主入口。

    :param argv: 命令行参数，省略时读取 `sys.argv[1:]`。
    :return: 进程退出码。0 表示核对一致或清单更新成功，1 表示存在差异，2 表示文件不可读、格式无效或写入失败。
    """
    args = build_parser().parse_args(argv)
    junit_paths = args.junit or [DEFAULT_JUNIT]
    actual: list[Failure] = []
    for path in junit_paths:
        try:
            actual.extend(read_failures(path))
        except (OSError, ET.ParseError) as error:
            print(f"无法读取 {path}：{error}", file=sys.stderr)
            return 2
    actual.sort(key=lambda item: (item.name, item.kind, item.message))

    if args.update:
        try:
            write_baseline(args.baseline, actual)
        except OSError as error:
            print(f"无法写入 {args.baseline}：{error}", file=sys.stderr)
            return 2
        print(f"已将 {len(actual)} 条失败记录写入 {args.baseline}。")
        return 0

    try:
        baseline = read_baseline(args.baseline)
    except (OSError, ValueError) as error:
        print(f"无法读取 {args.baseline}：{error}", file=sys.stderr)
        return 2

    vanished, added, changed = compare(baseline, actual)
    print(f"已知失败 {len(baseline)} 条，本次失败 {len(actual)} 条（共合并 {len(junit_paths)} 份 JUnit 报告）。")
    if not (vanished or added or changed):
        print("本次失败用例与已知失败清单完全一致。")
        return 0
    if added:
        print(f"新增 {len(added)} 条失败（未在已知失败清单中，请修复或在说明原因后更新清单）：")
        for line in added:
            print(f"  + {line}")
    if vanished:
        print(f"已知失败清单中有 {len(vanished)} 条用例本次通过（修复后应同步从清单中移除）：")
        for line in vanished:
            print(f"  - {line}")
    if changed:
        print(f"有 {len(changed)} 条同名用例的失败类型或错误消息发生变化：")
        for line in changed:
            print(f"  ~ {line}")
    print("本次失败用例与已知失败清单不一致，退出码 1。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
