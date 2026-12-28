"""按钮排布工具，负责将扁平的按钮序列整理为消息底部键盘所需的按行结构。"""

import math
import uuid

from akaribot.core.builtins.message.elements import (
    ButtonElement,
    ButtonFrameElement,
    ButtonPermission,
    ButtonRows,
    I18NContextElement,
)
from akaribot.core.logger import Logger

# 平台单行按钮数量上限。
MAX_BUTTONS_PER_ROW = 10

# 平台按钮行数上限。
MAX_BUTTON_ROWS = 5

# 可读性上限，即默认的每行按钮数量。
DEFAULT_BUTTONS_PER_ROW = 3

# MessageChain 自动排布单个 Button 时，每行的按钮数量。
AUTO_BUTTONS_PER_ROW = 10

# MessageChain 自动排布单个 Button 时，允许生成的最大行数。
AUTO_BUTTON_MAX_ROWS = 5


def arrange_buttons(
    buttons: list[tuple[str, str]],
    per_row: int = DEFAULT_BUTTONS_PER_ROW,
    *,
    small: bool = True,
) -> list[ButtonRows]:
    """将 ``(展示文本, 点击数据)`` 序列整理为 ``ButtonFrame`` 所需的按钮行。

    行数通过 ``per_row`` 计算后固定，再将按钮均分至各行，使各行数量至多相差 1 个，避免末行出现 ``[3, 3, 3, 1]``
    一类的不均分布。

    行数超出平台上限时会压缩至上限，此时每行数量会超过 ``per_row``，至多达到 ``MAX_BUTTONS_PER_ROW``。

    :param buttons: ``(标签, 命令)`` 序列。标签表示按钮展示文本，命令表示点击后发送的内容。
    :param per_row: 每行按钮数量的可读性上限。
    :param small: 是否使用紧凑按钮样式。
    :return: 按钮行列表，输入为空时返回空列表。
    """
    if not buttons:
        return []

    capacity = MAX_BUTTONS_PER_ROW * MAX_BUTTON_ROWS
    if len(buttons) > capacity:
        Logger.warning(
            f"Got {len(buttons)} buttons but only {capacity} fit; dropped the last {len(buttons) - capacity}."
        )
        buttons = buttons[:capacity]

    per_row = max(1, min(per_row, MAX_BUTTONS_PER_ROW))
    rows_count = min(math.ceil(len(buttons) / per_row), MAX_BUTTON_ROWS)
    base, extra = divmod(len(buttons), rows_count)

    rows = []
    start = 0
    for index in range(rows_count):
        # 余数分配至靠前的若干行，使各行数量至多相差 1 个。
        size = base + 1 if index < extra else base
        row = buttons[start : start + size]
        start += size
        rows.append(ButtonRows.assign([ButtonElement.assign(show, value, small=small) for show, value in row]))
    return rows


def build_button_rows(rows: list[dict[str, str]]) -> list[ButtonRows]:
    """将按行映射转换为类型化按钮行。"""
    return [ButtonRows.assign([ButtonElement.assign(show, value) for show, value in row.items()]) for row in rows]


def _iter_buttons(value):
    if isinstance(value, ButtonElement):
        yield value
    elif isinstance(value, ButtonFrameElement):
        for row in value.rows:
            yield from row.buttons
    elif isinstance(value, I18NContextElement):
        for item in value.kwargs.values():
            yield from _iter_buttons(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_buttons(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_buttons(item)
    elif isinstance(getattr(value, "values", None), list):
        for item in value.values:
            yield from _iter_buttons(item)


def bind_callback_reply_ids(message, callback_id: str | None = None) -> list[str]:
    """为消息中的按钮绑定回调使用的虚拟 ``reply_id``。"""
    buttons = []
    reply_ids = []
    for button in _iter_buttons(message):
        payload = button.payload
        # 将内嵌编码立即规范化，之后各平台仅读取结构化字段。
        button.value = payload.value
        button.reply_id = payload.reply_id
        if payload.value.startswith(("http://", "https://")):
            continue
        buttons.append(button)
        if payload.reply_id is not None and payload.reply_id not in reply_ids:
            reply_ids.append(payload.reply_id)

    generated_reply_id = str(callback_id) if callback_id is not None else None
    if generated_reply_id is None and any(button.reply_id is None for button in buttons):
        generated_reply_id = str(uuid.uuid4())

    for button in buttons:
        if button.reply_id is None:
            button.reply_id = generated_reply_id
        if button.reply_id is not None and button.reply_id not in reply_ids:
            reply_ids.append(button.reply_id)

    # 兼容明确传入 callback_id 但消息内未包含按钮的既有调用。
    if generated_reply_id is not None and generated_reply_id not in reply_ids:
        reply_ids.append(generated_reply_id)
    return reply_ids


def public_button_reply_ids(message) -> set[str]:
    """返回消息中允许所有人点击的按钮回调 ID。"""
    return {
        button.reply_id
        for button in _iter_buttons(message)
        if button.payload.permission is ButtonPermission.ALL and button.reply_id is not None
    }
