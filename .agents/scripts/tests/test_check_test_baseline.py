""".agents/scripts/check_test_baseline.py 的失败用例清单对比测试。

本次失败用例必须与已知失败清单完全一致才通过。出现新增失败、清单中已修复的残留条目，或错误文本发生变化时，均判定失败。

仅对比失败数量会遗漏新增失败与已修复用例相互抵消的情况。
"""

import importlib.util
import sys
import tempfile
from pathlib import Path

from akaribot.testing import func_case, Tester

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOL_PATH = REPO_ROOT / ".agents" / "scripts" / "check_test_baseline.py"

JUNIT_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites tests="2" failures="{failures}">
  <testsuite name="Function Tests" tests="2" failures="{failures}">
    <testcase name="test_ok" classname="FunctionTest.1" time="0.1"/>
{body}  </testsuite>
</testsuites>
"""


def _tool():
    spec = importlib.util.spec_from_file_location("check_test_baseline_under_test", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(tmp: Path, failures: list[tuple[str, str, str]], name: str = "junit.xml") -> Path:
    body = "".join(
        f'    <testcase name="{name_}" classname="FunctionTest.{index}" time="0.1">\n'
        f'      <{kind} message="{message}">trace</{kind}>\n'
        f"    </testcase>\n"
        for index, (name_, kind, message) in enumerate(failures, start=2)
    )
    path = tmp / name
    path.write_text(JUNIT_TEMPLATE.format(failures=len(failures), body=body), encoding="utf-8")
    return path


def _write_baseline(tmp: Path, failures: list[tuple[str, str, str]]) -> Path:
    path = tmp / "baseline.txt"
    lines = ["# 注释行应被忽略", *(f"{name}\t{kind}\t{message}" for name, kind, message in failures)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run(junit: Path, baseline: Path, *extra: str) -> int:
    return _tool().main(["--junit", str(junit), "--baseline", str(baseline), *extra])


def _test_identical_sets_pass():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        failures = [("test_tos", "failure", "Function test failed")]
        code = _run(_write(tmp, failures), _write_baseline(tmp, failures))
    return code == 0


def _test_new_failure_fails():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        baseline = [("test_tos", "failure", "Function test failed")]
        actual = [*baseline, ("test_new", "failure", "Function test failed")]
        code = _run(_write(tmp, actual), _write_baseline(tmp, baseline))
    return code == 1


def _test_vanished_failure_fails():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        baseline = [
            ("test_tos", "failure", "Function test failed"),
            ("test_fixed", "failure", "Function test failed"),
        ]
        actual = [("test_tos", "failure", "Function test failed")]
        code = _run(_write(tmp, actual), _write_baseline(tmp, baseline))
    return code == 1


def _test_changed_message_fails_even_when_count_matches():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        baseline = [("test_tos", "failure", "Subtest raised KeyError")]
        actual = [("test_tos", "failure", "Subtest raised ValueError")]
        code = _run(_write(tmp, actual), _write_baseline(tmp, baseline))
    return code == 1


def _test_kind_change_is_reported_as_changed():
    tool = _tool()
    baseline = [tool.Failure("test_x", "failure", "boom")]
    actual = [tool.Failure("test_x", "error", "boom")]
    vanished, added, changed = tool.compare(baseline, actual)
    return vanished == [] and added == [] and len(changed) == 1


def _test_update_rewrites_baseline():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        failures = [("test_new", "error", "boom")]
        junit = _write(tmp, failures)
        baseline = _write_baseline(tmp, [])
        updated = _run(junit, baseline, "--update")
        checked = _run(junit, baseline)
    return updated == 0 and checked == 0


def _test_multiple_junit_files_are_unioned():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        first = ("test_one", "failure", "Function test failed")
        second = ("test_two", "error", "Subtest raised TimeoutError")
        code = _tool().main(
            [
                "--junit",
                str(_write(tmp, [first], "junit-1.xml")),
                "--junit",
                str(_write(tmp, [second], "junit-2.xml")),
                "--baseline",
                str(_write_baseline(tmp, [first, second])),
            ]
        )
    return code == 0


def _test_missing_junit_is_an_input_error():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        code = _run(tmp / "absent.xml", _write_baseline(tmp, []))
    return code == 2


def _test_malformed_baseline_line_is_an_input_error():
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        baseline = tmp / "baseline.txt"
        baseline.write_text("only-one-column\n", encoding="utf-8")
        code = _run(_write(tmp, []), baseline)
    return code == 2


@func_case
async def test_check_test_baseline(tester: Tester):
    """check_test_baseline 失败用例清单对比测试。"""
    await tester.test(_test_identical_sets_pass, "按名称一一对应时通过")
    await tester.test(_test_new_failure_fails, "新增失败时判定为失败")
    await tester.test(_test_vanished_failure_fails, "已知失败清单存在已修复的残留条目时判定失败")
    await tester.test(_test_changed_message_fails_even_when_count_matches, "失败数量不变但错误文本变化时判定为失败")
    await tester.test(_test_kind_change_is_reported_as_changed, "failure 变为 error 判定为变更")
    await tester.test(_test_update_rewrites_baseline, "指定 --update 重写已知失败清单后可通过核对")
    await tester.test(_test_multiple_junit_files_are_unioned, "多份 JUnit 文件合并后对比")
    await tester.test(_test_missing_junit_is_an_input_error, "缺少 JUnit 文件时返回输入错误")
    await tester.test(_test_malformed_baseline_line_is_an_input_error, "已知失败清单格式错误时返回输入错误")
    return tester
