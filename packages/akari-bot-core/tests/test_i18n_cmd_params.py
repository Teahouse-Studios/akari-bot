"""i18n 文案与调用点的参数一致性测试。"""

import json
import re
from pathlib import Path

from akaribot.core.logger import Logger
from akaribot.testing import func_case, Tester

REPO_ROOT = Path(__file__).resolve().parents[3]

# 由被调用方统一补充 `cmd` 参数的 i18n 键名清单。
# 调用方仅向 `issue_code()` 传入 `prompt_key`，由该函数在内部构造 `ActionText`。
# 逐调用点扫描无法直接识别此类间接调用，因此列为已知例外。
KNOWN_INDIRECT_KEYS = {
    "core.message.bind.start.private.prompt",
    "core.message.bind.target.code.prompt",
    "core.message.bind.merge.start.private.prompt",
    "core.message.bind.merge.start.prompt",
}

# 上述键的 `cmd` 参数实际由该文件中的 `issue_code()` 补充。
INDIRECT_PROVIDER = "packages/akari-bot-core/akaribot/modules/core/common_tools/_union_merge.py"


def _iter_call_args(source: str, key: str):
    # 从键名字面量所在位置出发，向前定位本次调用的左括号，再向后按括号匹配查找右括号。
    for match in re.finditer(re.escape(f'"{key}"'), source):
        depth = 0
        left = match.start()
        while left > 0:
            left -= 1
            if source[left] == ")":
                depth += 1
            elif source[left] == "(":
                if depth == 0:
                    break
                depth -= 1
        depth = 0
        right = left
        while right < len(source):
            if source[right] == "(":
                depth += 1
            elif source[right] == ")":
                depth -= 1
                if depth == 0:
                    break
            right += 1
        yield source[left : right + 1]


def _collect_cmd_keys() -> set[str]:
    keys = set()
    for path in (REPO_ROOT / "packages").glob("**/locales/zh_cn.json"):
        with path.open(encoding="utf-8") as f:
            for key, value in json.load(f).items():
                if "${cmd}" in value:
                    keys.add(key)
    return keys


def _collect_sources() -> dict[str, str]:
    sources = {}
    for path in (REPO_ROOT / "packages").glob("**/*.py"):
        if "tests" in path.relative_to(REPO_ROOT).parts:
            continue
        with path.open(encoding="utf-8") as f:
            sources[path.relative_to(REPO_ROOT).as_posix()] = f.read()
    return sources


def _test_every_call_passes_cmd():
    try:
        keys = _collect_cmd_keys()
        if not keys:
            return False
        sources = _collect_sources()
        for key in keys:
            if key in KNOWN_INDIRECT_KEYS:
                continue
            for path, source in sources.items():
                if f'"{key}"' not in source:
                    continue
                for call in _iter_call_args(source, key):
                    if "cmd=" not in call:
                        return False
        return True
    except Exception:
        return False


def _test_indirect_keys_have_provider():
    # 例外清单会掩盖真实遗漏的传入参数，因此要求对应的参数补充代码持续有效。
    # 若文件无法读取或 `issue_code()` 未构造 `ActionText`，则记录错误日志并判定校验失败。
    try:
        with (REPO_ROOT / INDIRECT_PROVIDER).open(encoding="utf-8") as f:
            provider = f.read()
    except OSError:
        Logger.error(f"{INDIRECT_PROVIDER} is unreadable; point INDIRECT_PROVIDER at where issue_code() now lives")
        return False
    if "cmd=ActionText(" not in provider:
        Logger.error(f"{INDIRECT_PROVIDER} no longer builds cmd=ActionText(); the whitelist would mask real omissions")
        return False
    # 例外清单中的键必须在源码中存在实际引用，避免残留已失效的条目。
    sources = _collect_sources()
    for key in KNOWN_INDIRECT_KEYS:
        if not any(f'"{key}"' in source for source in sources.values()):
            Logger.error(f"Whitelisted key {key} is referenced nowhere; drop it from KNOWN_INDIRECT_KEYS")
            return False
    return True


def _test_no_stale_cmd_placeholder():
    # 修改文案键但未同步更新调用点时，该键会失去引用，渲染结果会显示为原始字面量。
    try:
        keys = _collect_cmd_keys()
        sources = _collect_sources()
        for key in keys:
            if not any(f'"{key}"' in source for source in sources.values()):
                return False
        return True
    except Exception:
        return False


@func_case
async def test_i18n_cmd_params(tester: Tester):
    """i18n 参数传递一致性测试。"""
    await tester.test(_test_every_call_passes_cmd, "每处调用均传入 cmd 测试")
    await tester.test(_test_indirect_keys_have_provider, "间接传入参数键的补充代码有效性测试")
    await tester.test(_test_no_stale_cmd_placeholder, "无未引用的 cmd 键测试")

    return tester
