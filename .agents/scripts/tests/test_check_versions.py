""".agents/scripts/check_versions.py 的 Skip-Version 标记解析测试。

仅提交信息最后一段中独立成行的 Skip-Version 尾注生效，避免正文中的说明文字意外跳过整段区间的版本检查。该标记支持指定具体包名。
"""

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from akaribot.testing import func_case, Tester

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOL_PATH = REPO_ROOT / ".agents" / "scripts" / "check_versions.py"
TOKEN = "Skip-Version"
# 回归测试使用的真实提交哈希，其提交正文 2 次提及 `[skip-version]`，未包含独立尾注。
POISONED_COMMIT = "b337364d3"
# 版本检查依赖真实历史时易受区间内 Skip-Version 尾注影响，因此用例创建独立仓库测试数据。
FIXTURE_ROOT_PYPROJECT = '[tool.uv.workspace]\nmembers = ["packages/*"]\n'
FIXTURE_MEMBER_PYPROJECT = '[project]\nname = "example"\nversion = "0.1.0"\ndependencies = []\n'

PROSE_WITH_OLD_MARKER = (
    "feat(tools): 变更检测与版本守卫（T6.1/T6.2）\n"
    "\n"
    "提交信息写 [skip-version] 时放行。\n"
    "注意 [skip-version] 只是说明，不是声明。\n"
)


def _tool():
    spec = importlib.util.spec_from_file_location("check_versions_under_test", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _commit_exists(ref: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _test_prose_mention_is_not_an_exemption():
    tool = _tool()
    return tool.parse_exemption(PROSE_WITH_OLD_MARKER, TOKEN) is None


def _test_real_guard_commit_is_not_an_exemption():
    if not _commit_exists(POISONED_COMMIT):
        return True
    message = subprocess.run(
        ["git", "log", "-1", "--format=%B", POISONED_COMMIT],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return "[skip-version]" in message and _tool().parse_exemption(message, TOKEN) is None


def _test_only_last_paragraph_counts():
    tool = _tool()
    trailing = "fix: x\n\nSkip-Version: true\n\n后面还有正文。\n"
    proper = "fix: x\n\n说明文字。\n\nSkip-Version: true\n"
    indented = "fix: x\n\n示例：\n\n    Skip-Version: true\n\n说明。\n"
    return (
        tool.parse_exemption(trailing, TOKEN) is None
        and tool.parse_exemption(proper, TOKEN) == ()
        and tool.parse_exemption(indented, TOKEN) is None
    )


def _test_exemption_can_name_packages():
    tool = _tool()
    named = tool.parse_exemption("fix: x\n\nSkip-Version: akari-bot-core, akari-bot-module-wiki\n", TOKEN)
    hash_form = tool.parse_exemption("fix: x\n\nSkip-Version #akari-bot-core\n", TOKEN)
    return named == ("akari-bot-core", "akari-bot-module-wiki") and hash_form == ("akari-bot-core",)


def _test_empty_exemption_value_is_an_error():
    tool = _tool()
    try:
        tool.parse_exemption("fix: x\n\nSkip-Version:\n", TOKEN)
    except tool.ConfigError:
        return True
    return False


def _init_fixture_repo(root: Path) -> str:
    member = root / "packages" / "example"
    member.mkdir(parents=True)
    (root / "pyproject.toml").write_text(FIXTURE_ROOT_PYPROJECT, encoding="utf-8")
    (member / "pyproject.toml").write_text(FIXTURE_MEMBER_PYPROJECT, encoding="utf-8")
    (member / "example.py").write_text("VALUE = 1\n", encoding="utf-8")
    identity = ["-c", "user.name=fixture", "-c", "user.email=fixture@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", *identity, "commit", "-q", "-m", "init"], cwd=root, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def _test_guard_reports_unbumped_packages_after_split():
    with tempfile.TemporaryDirectory() as directory:
        tmp_root = Path(directory)
        return _run_fixture_guard(tmp_root)


def _run_fixture_guard(tmp_root: Path) -> bool:
    base = _init_fixture_repo(tmp_root)
    member = tmp_root / "packages" / "example"
    (member / "example.py").write_text("VALUE = 2\n", encoding="utf-8")
    identity = ["-c", "user.name=fixture", "-c", "user.email=fixture@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "add", "-A"], cwd=tmp_root, check=True)
    subprocess.run(["git", *identity, "commit", "-q", "-m", "fix: 改源码不升版本"], cwd=tmp_root, check=True)

    tool = _tool()
    received = {}
    original = sys.argv
    original_root = tool.PROJECT_ROOT
    original_pyproject = tool.ROOT_PYPROJECT
    try:
        tool.PROJECT_ROOT = tmp_root
        tool.ROOT_PYPROJECT = tmp_root / "pyproject.toml"
        sys.argv = ["check_versions.py", "--base", base]
        received["violation"] = tool.main()
        sys.argv = ["check_versions.py", "--base", base, "--warn-only"]
        received["warn_only"] = tool.main()
        (member / "example.py").write_text("VALUE = 3\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=tmp_root, check=True)
        subprocess.run(
            ["git", *identity, "commit", "-q", "-m", "fix: 改源码不升版本\n\nSkip-Version: true"],
            cwd=tmp_root,
            check=True,
        )
        sys.argv = ["check_versions.py", "--base", base]
        received["exempt"] = tool.main()
    finally:
        tool.PROJECT_ROOT = original_root
        tool.ROOT_PYPROJECT = original_pyproject
        sys.argv = original
    return received["violation"] == 1 and received["warn_only"] == 0 and received["exempt"] == 0


def _test_new_packages_do_not_count_as_unbumped():
    tool = _tool()
    original = sys.argv
    try:
        sys.argv = ["check_versions.py", "--base", "master"]
        code = tool.main()
    finally:
        sys.argv = original
    return code == 0


def _test_downgrade_is_a_violation():
    tool = _tool()
    member = tool.Member("example", "0.1.0", "packages/example", "packages/example/pyproject.toml")
    with patch.object(tool, "version_at", return_value=(True, "0.2.0")):
        finding = tool.inspect_member(member, ["packages/example/example.py"], "base", False)
    return finding.is_violation


@func_case
async def test_check_versions(tester: Tester):
    """check_versions 的 Skip-Version 标记解析测试。"""
    await tester.test(_test_prose_mention_is_not_an_exemption, "忽略正文段落中提及的 Skip-Version 标记")
    await tester.test(_test_real_guard_commit_is_not_an_exemption, "正文包含 [skip-version] 的真实提交仍执行版本检查")
    await tester.test(_test_only_last_paragraph_counts, "仅识别最后一段中的尾注")
    await tester.test(_test_exemption_can_name_packages, "Skip-Version 标记可指定具体包名")
    await tester.test(_test_empty_exemption_value_is_an_error, "尾注缺少取值时抛出异常")
    await tester.test(
        _test_guard_reports_unbumped_packages_after_split, "区间检查能找出未升级版本的包并按 Skip-Version 跳过指定包"
    )
    await tester.test(_test_new_packages_do_not_count_as_unbumped, "新增成员包无需升级版本")
    await tester.test(_test_downgrade_is_a_violation, "版本下调时判定检查失败")
    return tester
