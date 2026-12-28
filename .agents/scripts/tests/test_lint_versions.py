""".agents/scripts/lint_versions.py 的 V5 测试。

用 Nuitka 打包后的产物不包含 `.dist-info`，CLI 的 `--version` 会回退至包内常量。若常量与 `[project].version` 不一致，打包产物输出的版本会与实际发布版本不符，因此该用例校验两者是否一致。
"""

import importlib.util
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from akaribot.testing import func_case, Tester

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOL_PATH = REPO_ROOT / ".agents" / "scripts" / "lint_versions.py"

ROOT_PYPROJECT = '[tool.uv.workspace]\nmembers = ["packages/*"]\n'
MEMBER_PYPROJECT = '[project]\nname = "example"\nversion = "{version}"\n'


def _tool():
    spec = importlib.util.spec_from_file_location("lint_versions_under_test", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_fixture(root: Path, version: str, constant: str, tests_constant: str | None = None) -> None:
    member = root / "packages" / "example"
    package = member / "example"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text(ROOT_PYPROJECT, encoding="utf-8")
    (member / "pyproject.toml").write_text(MEMBER_PYPROJECT.format(version=version), encoding="utf-8")
    (package / "__init__.py").write_text(f'__version__ = "{constant}"\n', encoding="utf-8")
    if tests_constant is not None:
        tests = member / "tests"
        tests.mkdir()
        (tests / "__init__.py").write_text(f'__version__ = "{tests_constant}"\n', encoding="utf-8")


def _violations(root: Path):
    tool = _tool()
    with (
        patch.object(tool, "PROJECT_ROOT", root),
        patch.object(tool, "ROOT_PYPROJECT", root / "pyproject.toml"),
    ):
        return tool.check_version_constants(tool.discover_members())


def _test_mismatched_constant_is_reported():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        _write_fixture(root, "0.2.0", "0.1.0")
        violations = _violations(root)
        return (
            len(violations) == 1
            and violations[0].rule == "V5"
            and violations[0].path == "packages/example/example/__init__.py"
            and violations[0].line == 1
        )


def _test_matching_constant_passes():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        _write_fixture(root, "0.2.0", "0.2.0")
        return not _violations(root)


def _test_constant_under_tests_is_ignored():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        _write_fixture(root, "0.2.0", "0.2.0", tests_constant="0.1.0")
        return not _violations(root)


@func_case
async def test_lint_versions(tester: Tester):
    """lint_versions 版本常量一致性测试。"""
    await tester.test(_test_mismatched_constant_is_reported, "包内常量与包版本不一致时报告错误")
    await tester.test(_test_matching_constant_passes, "包内常量与包版本一致时通过")
    await tester.test(_test_constant_under_tests_is_ignored, "忽略 tests 目录下的常量")
    return tester
