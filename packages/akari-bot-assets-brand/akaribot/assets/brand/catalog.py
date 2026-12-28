"""品牌资源包的文档目录采集器。

供核心文档入口按需动态加载，从像素角色源码与全局文档元数据中提取表情、情景与品牌插槽表。
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path
from typing import Any

EXPRESSION_GROUPS: dict[str, str] = {
    "EXPRESSIONS": "基础",
    "EXPRESSIONS_COMEDY": "搞笑",
    "EXPRESSIONS_ACTIVE": "动作",
    "EXPRESSIONS_KINETIC": "动感",
    "EXPRESSIONS_CREATIVE": "创意",
}

STORY_GROUPS: dict[str, str] = {
    "STORIES": "基础情景",
    "ENTRANCE_STORIES": "入场与退场演出",
    "PLAYFUL_STORIES": "日常与互动",
    "COMEDY_STORIES": "日常与互动",
    "POETIC_STORIES": "魔书与奇幻",
    "PORTAL_STORIES": "入场与退场演出",
}

STORY_TITLES: dict[str, str] = {
    "water": "浇花",
    "mirror_in": "进入魔镜",
    "mirror_out": "跃出魔镜",
    "swing": "紫藤秋千",
    "summon": "魔书传送",
    "sip_tea": "喝茶",
    "cheer": "花瓣应援",
    "reminisce": "记忆沙漏",
    "book_portal_in": "魔书传送降临",
    "petal_drop_in": "花瓣化形登场",
    "clockwork_in": "发条齿轮显现",
    "parasol_rain": "洋伞花雨荡入",
    "bag_rummage": "翻找菱形小包",
    "butterfly_play": "鼻尖停蝴蝶",
    "windup_reboot": "发条上弦重启",
    "paper_plane": "魔书折纸飞机",
    "book_avalanche": "魔书叠叠乐",
    "mirror_prank": "魔镜恶作剧",
    "fishing_portal": "虚空垂钓",
    "snack_summon": "召唤布丁塔",
    "magnifier_hunt": "侦探放大镜",
    "music_box": "八音盒人偶",
    "starlight_lantern": "星愿折纸灯",
    "flower_crown": "花环停彩蝶",
    "dandelion_wish": "蒲公英许愿",
    "ghost_sheet": "白布小幽灵",
    "bubble_float_in": "泡泡飘落入场",
    "book_portal_out": "跃入魔书退场",
    "puddle_melt_out": "水珠消散退场",
}

BRAND_SLOTS: tuple[tuple[str, str, str], ...] = (
    ("logo", "日间标志，用于顶栏、侧边栏、页脚与首页", "使用内置的日间标志"),
    ("logo_dark", "夜间标志，用于深色模式的同一组位置", "使用内置的夜间标志"),
    ("avatar", "命令对话示例的机器人头像", "使用内置的日间标志"),
    ("character", "角色立绘", "使用内置的占位图片"),
    ("credits", "制作人员文本", "为空"),
)


def _dataset(
    columns: list[dict[str, Any]],
    rows: list[dict[str, str]],
    *,
    label_key: str,
    code_label: bool = True,
) -> dict[str, Any]:
    return {
        "columns": columns,
        "rows": rows,
        "labelKey": label_key,
        "codeLabel": code_label,
    }


def _parse_module(path: Path, package_dir: Path, warnings: list[str]) -> ast.Module | None:
    if not path.is_file():
        return None
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        message = f"{package_dir.name}: 解析 {path.name} 失败（{exc}），已跳过。"
        if message not in warnings:
            warnings.append(message)
        return None


def _dict_items_and_spreads(tree: ast.Module, var_name: str) -> tuple[list[tuple[str, ast.expr]], list[str]]:
    items: list[tuple[str, ast.expr]] = []
    spreads: list[str] = []
    for node in tree.body:
        value: ast.expr | None = None
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == var_name for target in node.targets
        ):
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == var_name:
            value = node.value
        if not isinstance(value, ast.Dict):
            continue
        for key_node, val_node in zip(value.keys, value.values):
            if key_node is None and isinstance(val_node, ast.Name):
                spreads.append(val_node.id)
            elif isinstance(key_node, ast.Constant) and isinstance(key_node.value, str):
                items.append((key_node.value, val_node))
    return items, spreads


def _relative_imports(tree: ast.Module) -> dict[str, tuple[str, str]]:
    mapping: dict[str, tuple[str, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level >= 1 and node.module:
            for alias in node.names:
                mapping[alias.asname or alias.name] = (f"{node.module}.py", alias.name)
    return mapping


def _resolve_grouped_dict(
    directory: Path,
    entry_file: str,
    var_name: str,
    package_dir: Path,
    warnings: list[str],
) -> list[tuple[str, str, ast.expr]]:
    tree = _parse_module(directory / entry_file, package_dir, warnings)
    if tree is None:
        return []
    imports = _relative_imports(tree)
    direct, spreads = _dict_items_and_spreads(tree, var_name)
    entries: list[tuple[str, str, ast.expr]] = [(key, var_name, val) for key, val in direct]
    for spread in spreads:
        target = imports.get(spread)
        if target is None:
            continue
        sub_tree = _parse_module(directory / target[0], package_dir, warnings)
        if sub_tree is None:
            continue
        sub_items, _ = _dict_items_and_spreads(sub_tree, target[1])
        entries.extend((key, target[1], val) for key, val in sub_items)
    return entries


def collect_brand_catalog(package_dir: Path, warnings: list[str]) -> dict[str, dict[str, Any]] | None:
    """静态采集品牌资源包的表情、情景与插槽目录。

    :param package_dir: 品牌资源包的导入目录。
    :param warnings: 用于追加采集过程中的失败说明。
    :return: 包含 ``expressions``、``scenes`` 或 ``slots`` 的目录映射，无匹配数据时返回 ``None``。
    """
    character_dir = package_dir / "pixel" / "characters" / "akaribot"
    docs_meta_path = package_dir / "docs" / "config" / "global" / "docs.global.toml"
    if not character_dir.is_dir() and not docs_meta_path.is_file():
        return None
    catalog: dict[str, dict[str, Any]] = {}
    if (character_dir / "features.py").is_file():
        durations_raw = _resolve_grouped_dict(character_dir, "features.py", "FACE_DURATIONS", package_dir, warnings)
        durations: dict[str, str] = {}
        for key, _, val in durations_raw:
            if isinstance(val, ast.Constant) and isinstance(val.value, (int, float)):
                durations[key] = str(val.value)
        expr_entries = _resolve_grouped_dict(character_dir, "features.py", "EXPRESSIONS", package_dir, warnings)
        if expr_entries:
            expr_rows = [
                {
                    "name": key,
                    "group": EXPRESSION_GROUPS.get(source_var, source_var),
                    "duration_ms": durations.get(key, "—"),
                }
                for key, source_var, _ in expr_entries
            ]
            catalog["expressions"] = _dataset(
                [
                    {"key": "name", "label": "表情标识", "code": True},
                    {"key": "group", "label": "分类"},
                    {"key": "duration_ms", "label": "默认时长（ms）"},
                ],
                expr_rows,
                label_key="name",
                code_label=True,
            )
    if (character_dir / "stories.py").is_file():
        story_entries = _resolve_grouped_dict(character_dir, "stories.py", "STORIES", package_dir, warnings)
        if story_entries:
            story_rows = [
                {
                    "name": key,
                    "title": STORY_TITLES.get(key, key),
                    "group": STORY_GROUPS.get(source_var, source_var),
                }
                for key, source_var, _ in story_entries
            ]
            catalog["scenes"] = _dataset(
                [
                    {"key": "name", "label": "场景标识", "code": True},
                    {"key": "title", "label": "场景名称"},
                    {"key": "group", "label": "分类"},
                ],
                story_rows,
                label_key="title",
                code_label=False,
            )
    if docs_meta_path.is_file():
        try:
            meta = tomllib.loads(docs_meta_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            warnings.append(f"{package_dir.name}: 解析 docs.global.toml 失败（{exc}），已跳过。")
            meta = {}
        if isinstance(meta, dict) and meta.get("brand") is True:
            slot_rows = [
                {
                    "slot": slot_name,
                    "file": str(meta.get(slot_name) or ""),
                    "purpose": purpose,
                    "fallback": fallback,
                }
                for slot_name, purpose, fallback in BRAND_SLOTS
                if slot_name in meta
            ]
            if slot_rows:
                catalog["slots"] = _dataset(
                    [
                        {"key": "slot", "label": "插槽", "code": True},
                        {"key": "file", "label": "默认文件", "code": True},
                        {"key": "purpose", "label": "用途"},
                        {"key": "fallback", "label": "未提供时"},
                    ],
                    slot_rows,
                    label_key="slot",
                    code_label=True,
                )
    return catalog or None


__all__ = ["BRAND_SLOTS", "EXPRESSION_GROUPS", "STORY_GROUPS", "STORY_TITLES", "collect_brand_catalog"]
