"""使用样例值渲染 CLI 包内 templates/ 目录的全部模板，并校验产物语法。

模板以 `.j2` 后缀存放，ruff 等工具默认不会读取，因此通过该脚本保证模板与接口约定同步，便于及时发现占位符名称失效、括号错误或语法错误。

用法：
    uv run python .agents/scripts/render_templates.py
"""

from __future__ import annotations

import ast
import html
import json
import re
import sys
import tomllib
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_ROOT = PROJECT_ROOT / "packages" / "akari-bot-cli" / "akaribot" / "cli" / "templates"

# 样例渲染上下文。模块名称采用纯小写与下划线格式，与模板 README 中的约束一致。
SAMPLE_CONTEXT = {
    "module_name": "sample",
    "module_class": "Sample",
    "module_desc": "渲染校验用的示例模块。",
    "author": "AkariBot",
    "license": "AGPL-3.0",
}

# 占位符形式为 `[@name@]`，2 处替换均必须执行。
# 路径占位符在复制目录时替换，文本占位符在渲染内容时替换。
PLACEHOLDER_PATTERN = re.compile(r"\[@([a-z_]+)@\]")

# 未替换占位符的识别规则宽于替换规则，任何 `[@ ... @]` 均视为残留，包括名称不合规的拼写错误。
UNRESOLVED_PATTERN = re.compile(r"\[@[^\]]*@\]")

VALIDATORS = {
    ".py": ("python", ast.parse),
    ".json": ("json", json.loads),
    ".toml": ("toml", tomllib.loads),
}


def fill_placeholders(text: str) -> str:
    """还原模板转义并替换占位符，未声明的名称原样保留。

    模板中的命令语法标记写为 HTML 实体（`&#123;&#123;I18N:...&#125;&#125;`），以免被 Jinja2 当作变量表达式。此处统一还原为 `{{I18N:...}}`。

    :param text: 模板路径或渲染后的文本。
    :return: 还原并替换后的文本。
    """
    return PLACEHOLDER_PATTERN.sub(
        lambda match: SAMPLE_CONTEXT.get(match.group(1), match.group(0)),
        html.unescape(text),
    )


def output_name(name: str) -> str:
    """移除模板路径的 `.j2` 后缀，并将路径占位符替换为样例值。

    :param name: 相对模板目录的模板路径。
    :return: 产物路径。
    """
    return fill_placeholders(name[: -len(".j2")])


def template_names() -> list[str]:
    """列出模板目录下的全部模板，返回相对于该目录的 POSIX 路径。"""
    return sorted(path.relative_to(TEMPLATE_ROOT).as_posix() for path in TEMPLATE_ROOT.rglob("*.j2"))


def describe_error(name: str, error: Exception) -> str:
    """将校验异常格式化为单行错误说明。

    仅在异常为 `SyntaxError` 时读取其 `lineno` 属性作为行号，其余异常省略行号。

    :param name: 模板路径。
    :param error: 捕获到的异常。
    :return: 说明文本。
    """
    line = error.lineno if isinstance(error, SyntaxError) else None
    detail = error.message if isinstance(error, RenderError) else str(error)
    if line:
        return f"{name}（第 {line} 行）：{detail}"
    return f"{name}：{detail}"


class RenderError(Exception):
    """渲染产物不符合接口约定。

    :param message: 说明文本。
    :param lineno: 产物中的行号，无对应行号时为 `None`。
    """

    def __init__(self, message: str, lineno: int | None = None):
        super().__init__(message)
        self.message = message
        self.lineno = lineno


def unresolved_placeholders(rendered: str) -> list[str]:
    """列出产物中尚未替换的占位符。

    拼错的占位符若出现在字符串字面量中，产物仍能通过语法校验并提供给模块作者。此处单独扫描并报告残留占位符。

    :param rendered: 渲染并还原后的文本。
    :return: 去重并排序后的占位符原文。
    """
    return sorted({match.group(0) for match in UNRESOLVED_PATTERN.finditer(rendered)})


def validate_render(name: str, rendered: str, label: str, check) -> None:
    """校验单个渲染产物。

    :param name: 模板路径，用于异常定位。
    :param rendered: 渲染并还原后的文本。
    :param label: 产物类型的展示名称。
    :param check: 校验函数，语法错误时抛出异常。
    :raises RenderError: 产物残留占位符，或缺失末尾换行。
    """
    check(rendered)
    leftover = unresolved_placeholders(rendered)
    if leftover:
        raise RenderError(f"产物残留未替换的占位符：{', '.join(leftover)}")
    if not rendered.endswith("\n"):
        raise RenderError("产物缺少末尾换行，请检查 Environment 是否设置了 keep_trailing_newline")


def main() -> int:
    """命令行主入口。

    :return: 进程退出码。0 表示全部模板的渲染产物语法均正确，1 表示模板目录缺失、无模板或存在校验失败。
    """
    if not TEMPLATE_ROOT.is_dir():
        print(f"未找到模板目录：{TEMPLATE_ROOT}", file=sys.stderr)
        return 1

    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATE_ROOT)),
        undefined=StrictUndefined,
        # Jinja2 默认会移除模板末尾的换行符，启用此项以符合仓库的 ruff format 规范。
        keep_trailing_newline=True,
    )

    names = template_names()
    if not names:
        print("templates/ 目录下未找到任何 .j2 模板。", file=sys.stderr)
        return 1

    failures: list[str] = []
    skipped: list[str] = []
    for name in names:
        target = output_name(name)
        suffix = Path(target).suffix
        validator = VALIDATORS.get(suffix)
        if validator is None:
            skipped.append(f"{name}（无适用于 {suffix or '无后缀'} 的校验器）")
            continue
        label, check = validator
        try:
            rendered = fill_placeholders(environment.get_template(name).render())
            validate_render(name, rendered, label, check)
        except Exception as error:  # noqa: BLE001
            failures.append(describe_error(name, error))
            continue
        print(f"OK    {name} -> {target}（{label}）")

    for item in skipped:
        print(f"SKIP  {item}")
    for failure in failures:
        print(f"FAIL  {failure}", file=sys.stderr)
    print(
        f"\n共检查 {len(names)} 个模板：通过 {len(names) - len(failures) - len(skipped)}，跳过 {len(skipped)}，失败 {len(failures)}。"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
