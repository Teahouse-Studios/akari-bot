"""TUI 模态对话框、按钮流式布局、快捷键帮助与渲染保护组件。"""

from __future__ import annotations

import functools
from collections.abc import Callable, Sequence
from typing import Any

from akaribot.cli.tui._compat.base import (
    App,
    Binding,
    Button,
    ComposeResult,
    Grid,
    Horizontal,
    Input,
    ListItem,
    ListView,
    NoMatches,
    ProgressBar,
    Screen,
    Static,
    Vertical,
    VerticalScroll,
    Widget,
    _logger,
    display_width,
    events,
    focus_now,
    highlighted_index,
    mounted,
    on,
    plain_text,
    progress_phase,
    push_screen,
    set_text_selection,
)


class TextPromptScreen(Screen[str | None]):
    """单行文本输入模态框，按 Enter 键或点击“确认”提交，按 Esc 键或点击“取消”返回 ``None``。

    :param title: 标题。
    :param hint: 操作后果说明。
    :param confirm_label: 确认按钮文字。
    :param cancel_label: 取消按钮文字。
    :param placeholder: 输入框占位符。
    :param initial: 输入框初始值。
    """

    DEFAULT_CSS = """
    TextPromptScreen {
        align: center middle;
    }
    TextPromptScreen #prompt-box {
        width: 72;
        max-width: 90%;
        height: auto;
        max-height: 90%;
        border: round $primary;
        background: $surface;
        padding: 1 1;
    }
    TextPromptScreen #prompt-title {
        text-style: bold;
    }
    TextPromptScreen #prompt-hint {
        color: $text-muted;
    }
    TextPromptScreen #prompt-description {
        height: 1fr;
        min-height: 1;
        overflow-x: hidden;
    }
    TextPromptScreen #prompt-actions {
        height: auto;
    }
    """

    def __init__(
        self,
        *,
        title: str,
        hint: str = "",
        confirm_label: str,
        cancel_label: str,
        placeholder: str = "",
        initial: str = "",
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.prompt_title = title
        self.prompt_hint = hint
        self.placeholder = placeholder
        self.initial = initial
        self.confirm_label = confirm_label
        self.cancel_label = cancel_label

    def compose(self) -> ComposeResult:
        """初始化输入框与确认及取消按钮。"""
        with Vertical(id="prompt-box"):
            with VerticalScroll(id="prompt-description"):
                yield Static(plain_text(self.prompt_title), id="prompt-title", markup=False)
                if self.prompt_hint:
                    yield Static(plain_text(self.prompt_hint), id="prompt-hint", markup=False)
            yield Input(value=self.initial, placeholder=self.placeholder, id="prompt-input")
            yield ButtonFlow(
                ("prompt-confirm", self.confirm_label, "primary"),
                ("prompt-cancel", self.cancel_label),
                id="prompt-actions",
            )

    def on_mount(self) -> None:
        """打开时立即聚焦输入框。"""
        focus_now(self.query_one("#prompt-input", Input))
        self.call_after_refresh(_fit_dialog, self, "prompt", 3)

    def on_resize(self, event: events.Resize) -> None:
        self.call_after_refresh(_fit_dialog, self, "prompt", 3)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """按 Enter 键提交。"""
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """点击按钮提交或取消。"""
        if event.button.id == "prompt-confirm":
            self._submit()
        elif event.button.id == "prompt-cancel":
            self.dismiss(None)

    def key_escape(self) -> None:
        """按 Esc 键取消。"""
        self.dismiss(None)

    def _submit(self) -> None:
        value = self.query_one("#prompt-input", Input).value.strip()
        self.dismiss(value or None)


def ask_text(
    app: App[Any],
    *,
    title: str,
    confirm_label: str,
    cancel_label: str,
    hint: str = "",
    placeholder: str = "",
    initial: str = "",
    callback: Callable[[str | None], None],
) -> None:
    """打开单行输入框，通过回调返回输入值。取消时返回 ``None``。"""
    screen = TextPromptScreen(
        title=title,
        hint=hint,
        confirm_label=confirm_label,
        cancel_label=cancel_label,
        placeholder=placeholder,
        initial=initial,
    )
    push_screen(app, screen, callback)


class ChoiceScreen(Screen[str | None]):
    """多选一模态框，每个选项对应 1 个按钮，按 Esc 键或点击“取消”返回 ``None``。

    :param title: 标题。
    :param hint: 选项说明。
    :param options: ``(取值, 按钮文字)`` 列表，按传入顺序排列。
    :param cancel_label: 取消按钮文字。
    """

    DEFAULT_CSS = """
    ChoiceScreen {
        align: center middle;
    }
    ChoiceScreen #choice-box {
        width: 72;
        max-width: 90%;
        height: auto;
        max-height: 90%;
        border: round $primary;
        background: $surface;
        padding: 1 1;
    }
    ChoiceScreen #choice-title {
        text-style: bold;
    }
    ChoiceScreen #choice-hint {
        color: $text-muted;
    }
    ChoiceScreen #choice-description {
        height: 1fr;
        min-height: 1;
        overflow-x: hidden;
    }
    ChoiceScreen #choice-actions {
        height: auto;
    }
    """

    def __init__(
        self,
        *,
        title: str,
        options: Sequence[tuple[str, str]],
        cancel_label: str,
        hint: str = "",
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.choice_title = title
        self.choice_hint = hint
        self.options = tuple(options)
        self.cancel_label = cancel_label

    def compose(self) -> ComposeResult:
        """初始化标题、说明及各选项对应的按钮。"""
        with Vertical(id="choice-box"):
            with VerticalScroll(id="choice-description"):
                yield Static(plain_text(self.choice_title), id="choice-title", markup=False)
                if self.choice_hint:
                    yield Static(plain_text(self.choice_hint), id="choice-hint", markup=False)
            yield ButtonFlow(
                *(
                    (f"choice-{index}", label, "primary" if index == 0 else "default")
                    for index, (_, label) in enumerate(self.options)
                ),
                ("choice-cancel", self.cancel_label),
                id="choice-actions",
            )

    def on_mount(self) -> None:
        """聚焦首个选项。无选项时聚焦取消按钮。"""
        if self.options:
            focus_now(self.query_one("#choice-0", Button))
        else:
            focus_now(self.query_one("#choice-cancel", Button))
        self.call_after_refresh(_fit_dialog, self, "choice")

    def on_resize(self, event: events.Resize) -> None:
        self.call_after_refresh(_fit_dialog, self, "choice")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """返回选项值。取消按钮返回 ``None``。"""
        button_id = event.button.id or ""
        if button_id == "choice-cancel":
            self.dismiss(None)
            return
        if button_id.startswith("choice-"):
            index = int(button_id.removeprefix("choice-"))
            if 0 <= index < len(self.options):
                self.dismiss(self.options[index][0])

    def on_key(self, event: events.Key) -> None:
        """按数字键 1–9 直接选择对应选项。"""
        if len(event.key) == 1 and "1" <= event.key <= "9":
            index = int(event.key) - 1
            if 0 <= index < len(self.options):
                event.stop()
                event.prevent_default()
                self.dismiss(self.options[index][0])

    def key_escape(self) -> None:
        """按 Esc 键取消。"""
        self.dismiss(None)


def ask_choice(
    app: App[Any],
    *,
    title: str,
    options: Sequence[tuple[str, str]],
    cancel_label: str,
    callback: Callable[[str | None], None],
    hint: str = "",
) -> None:
    """弹出多选一模态框，将所选取的取值传递给回调函数。取消时返回 ``None``。"""
    push_screen(app, ChoiceScreen(title=title, options=options, cancel_label=cancel_label, hint=hint), callback)


class _PickList(ListView):
    # 按 Enter 键提交对话框。单击仅移动高亮，避免因误点击而直接执行。
    BINDINGS = [Binding("enter", "submit_pick", show=False)]

    def action_submit_pick(self) -> None:
        screen = self.screen
        if isinstance(screen, PickTextScreen):
            screen.submit()


class PickTextScreen(Screen[tuple[str, str] | None]):
    """从列表选择 1 项并输入单行文本的模态框，确认时返回 ``(取值, 文本)``，按 Esc 键或点击“取消”返回 ``None``。

    输入框获得焦点时，按 ``↑`` 或 ``↓`` 键仍可移动列表高亮，便于边输入边切换选项。``with_input`` 为 ``False`` 时仅提供选择，
    文本恒为空字符串。

    :param title: 标题。
    :param hint: 操作说明。
    :param options: ``(取值, 显示文字)`` 列表，按传入顺序排列。
    :param confirm_label: 确认按钮文字。
    :param cancel_label: 取消按钮文字。
    :param placeholder: 输入框占位符。
    :param selected: 初始高亮的取值，未找到对应选项时高亮首项。
    :param validate: 接收取值与去除首尾空白的文本，返回错误说明。非空时显示在输入框下方并保持对话框打开。
    :param with_input: 是否显示输入框。
    """

    LIST_ROWS = 6

    BINDINGS = [
        Binding("up", "move_pick(-1)", show=False),
        Binding("down", "move_pick(1)", show=False),
    ]

    DEFAULT_CSS = """
    PickTextScreen {
        align: center middle;
    }
    PickTextScreen #pick-box {
        width: 72;
        max-width: 90%;
        height: auto;
        max-height: 90%;
        border: round $primary;
        background: $surface;
        padding: 1 1;
    }
    PickTextScreen #pick-title {
        text-style: bold;
    }
    PickTextScreen #pick-hint {
        color: $text-muted;
    }
    PickTextScreen #pick-description {
        height: 1fr;
        min-height: 1;
        overflow-x: hidden;
    }
    PickTextScreen #pick-list {
        border: round $panel;
    }
    PickTextScreen #pick-list Static {
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    PickTextScreen #pick-error {
        height: auto;
        min-height: 1;
        color: $error;
    }
    PickTextScreen #pick-actions {
        height: auto;
    }
    """

    def __init__(
        self,
        *,
        title: str,
        options: Sequence[tuple[str, str]],
        confirm_label: str,
        cancel_label: str,
        hint: str = "",
        placeholder: str = "",
        selected: str = "",
        validate: Callable[[str, str], str] | None = None,
        with_input: bool = True,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.pick_title = title
        self.pick_hint = hint
        self.options = tuple(options)
        self.confirm_label = confirm_label
        self.cancel_label = cancel_label
        self.placeholder = placeholder
        self.selected = selected
        self.validate = validate
        self.with_input = with_input

    def compose(self) -> ComposeResult:
        """初始化说明、选项列表、输入框、错误提示与 2 个按钮。"""
        values = [value for value, _ in self.options]
        initial = values.index(self.selected) if self.selected in values else 0
        with Vertical(id="pick-box"):
            with VerticalScroll(id="pick-description"):
                yield Static(plain_text(self.pick_title), id="pick-title", markup=False)
                if self.pick_hint:
                    yield Static(plain_text(self.pick_hint), id="pick-hint", markup=False)
            yield _PickList(
                *(ListItem(Static(plain_text(label), markup=False)) for _, label in self.options),
                initial_index=initial,
                id="pick-list",
            )
            if self.with_input:
                yield Input(placeholder=self.placeholder, id="pick-input")
            yield Static("", id="pick-error", markup=False)
            yield ButtonFlow(
                ("pick-confirm", self.confirm_label, "primary"),
                ("pick-cancel", self.cancel_label),
                id="pick-actions",
            )

    def on_mount(self) -> None:
        """限制列表高度，存在输入框时聚焦输入框，否则聚焦列表。"""
        self.query_one("#pick-list", ListView).styles.height = self._list_height()
        focus_now(self._entry())
        self.call_after_refresh(self._fit)

    def _entry(self) -> Widget:
        return self.query_one("#pick-input" if self.with_input else "#pick-list")

    def on_resize(self, event: events.Resize) -> None:
        self.call_after_refresh(self._fit)

    def _list_height(self) -> int:
        # 列表边框占 2 行。
        return min(max(len(self.options), 1), self.LIST_ROWS) + 2

    def _fit(self) -> None:
        if not self.is_mounted:
            return
        # 输入框占 3 行。错误提示在窄屏幕终端下可能折行，按实际内容计算高度。
        error = self.query_one("#pick-error", Static)
        width = max(self.query_one("#pick-box").content_region.width, 1)
        error_rows = max(error.get_content_height(self.size, self.size, width), 1)
        _fit_dialog(self, "pick", self._list_height() + (3 if self.with_input else 0) + error_rows)

    def action_move_pick(self, delta: int) -> None:
        """在输入框或按钮上移动列表高亮的键位动作。"""
        pick_list = self.query_one("#pick-list", ListView)
        if delta < 0:
            pick_list.action_cursor_up()
        else:
            pick_list.action_cursor_down()

    @on(ListView.Selected, "#pick-list")
    def _on_picked(self, event: ListView.Selected) -> None:
        # 单击选项后返回输入框继续输入。
        if self.with_input:
            focus_now(self._entry())

    def on_input_changed(self, event: Input.Changed) -> None:
        """修改输入内容时清除上一次的错误提示。"""
        error = self.query_one("#pick-error", Static)
        if str(error.content):
            error.update("")
            self.call_after_refresh(self._fit)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """按 Enter 键提交。"""
        self.submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """点击按钮提交或取消。"""
        if event.button.id == "pick-confirm":
            self.submit()
        elif event.button.id == "pick-cancel":
            self.dismiss(None)

    def key_escape(self) -> None:
        """按 Esc 键取消。"""
        self.dismiss(None)

    def submit(self) -> None:
        """校验并提交高亮项与输入文本。校验失败时显示原因并保持对话框打开。"""
        index = highlighted_index(self.query_one("#pick-list", ListView))
        if index is None or index >= len(self.options):
            return
        value = self.options[index][0]
        text = self.query_one("#pick-input", Input).value.strip() if self.with_input else ""
        error = self.validate(value, text) if self.validate is not None else ""
        if error:
            self.query_one("#pick-error", Static).update(plain_text(error))
            focus_now(self._entry())
            self.call_after_refresh(self._fit)
            return
        self.dismiss((value, text))


def ask_pick_text(
    app: App[Any],
    *,
    title: str,
    options: Sequence[tuple[str, str]],
    confirm_label: str,
    cancel_label: str,
    callback: Callable[[tuple[str, str] | None], None],
    hint: str = "",
    placeholder: str = "",
    selected: str = "",
    validate: Callable[[str, str], str] | None = None,
) -> None:
    """弹出“选一项并输入文本”模态框，将 ``(取值, 文本)`` 传递给回调函数。取消时返回 ``None``。"""
    screen = PickTextScreen(
        title=title,
        options=options,
        confirm_label=confirm_label,
        cancel_label=cancel_label,
        hint=hint,
        placeholder=placeholder,
        selected=selected,
        validate=validate,
    )
    push_screen(app, screen, callback)


def ask_pick(
    app: App[Any],
    *,
    title: str,
    options: Sequence[tuple[str, str]],
    confirm_label: str,
    cancel_label: str,
    callback: Callable[[str | None], None],
    hint: str = "",
    selected: str = "",
) -> None:
    """弹出列表单选模态框，将所选取的取值传递给回调函数。取消时返回 ``None``。"""
    screen = PickTextScreen(
        title=title,
        options=options,
        confirm_label=confirm_label,
        cancel_label=cancel_label,
        hint=hint,
        selected=selected,
        with_input=False,
    )
    push_screen(app, screen, lambda result: callback(None if result is None else result[0]))


def _fit_dialog(screen: Screen[Any], prefix: str, input_height: int = 0) -> None:
    if not screen.is_mounted:
        return
    box = screen.query_one(f"#{prefix}-box")
    description = screen.query_one(f"#{prefix}-description")
    actions = screen.query_one(f"#{prefix}-actions", ButtonFlow)
    actions.relayout()
    buttons = list(actions.query(Button))
    rows = (len(buttons) + actions._columns - 1) // max(actions._columns, 1)
    action_height = rows * max((button.region.height for button in buttons), default=3)
    width = max(description.scrollable_content_region.width, 1)
    text_height = sum(child.get_content_height(description.size, screen.size, width) for child in description.children)
    desired = text_height + action_height + input_height + box.styles.gutter.height
    box.styles.height = min(desired, max(int(screen.size.height * 0.9), 1))


ButtonSpec = tuple[str, str] | tuple[str, str, str]


class RenderGuard:
    """记录页面不可用时跳过的渲染次数及最近一次方法名称。"""

    def __init__(self) -> None:
        self._skipped_renders = 0
        self._last_skipped_method = ""

    @property
    def skipped_renders(self) -> int:
        """因页面不可用而跳过的渲染次数。"""
        return self._skipped_renders

    @property
    def last_skipped_method(self) -> str:
        """最近一次因页面不可用而跳过的渲染方法名称，未跳过时为空字符串。"""
        return self._last_skipped_method

    def _record_skip(self, method: str) -> None:
        self._skipped_renders += 1
        self._last_skipped_method = method


def guard_renders(page: Widget) -> None:
    """为页面渲染方法添加生命周期检查。

    页面不可用时跳过渲染并记录统计。页面可用时保留选择器异常。
    """
    page._tui_mounted_once = False
    page.render_guard = RenderGuard()
    _guard_mount(page)
    for name in dir(type(page)):
        if not name.startswith(("_render", "_sync", "_set_", "_paint")):
            continue
        method = getattr(page, name, None)
        if not callable(method):
            continue
        setattr(page, name, _guarded(page, method))


def _guard_mount(page: Widget) -> None:
    # 首次 on_mount 需要渲染界面，卸载检查仅适用于已完成挂载的页面。
    original = getattr(page, "on_mount", None)

    def on_mount() -> None:
        if original is not None:
            original()
        page._tui_mounted_once = True

    page.on_mount = on_mount


def _guarded(page: Widget, method: Callable[..., Any]) -> Callable[..., Any]:
    # 直接赋给实例属性的函数不会自动绑定 self，因此通过闭包保存页面对象与已绑定方法。
    name = getattr(method, "__name__", "")

    @functools.wraps(method)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not mounted(page):
            _record_skip(page, name)
            return None
        try:
            return method(*args, **kwargs)
        except NoMatches:
            # 检查后仍可能发生卸载，仅在控件不可用时忽略并发卸载产生的异常。
            if mounted(page):
                raise
            _record_skip(page, name)
            return None

    return wrapper


def _record_skip(page: Widget, method: str) -> None:
    guard = page.render_guard
    guard._record_skip(method)
    _logger.debug(
        "TUI render skipped: page=%s method=%s skipped=%d", type(page).__name__, method, guard.skipped_renders
    )


def button_width(button: Button) -> int:
    """返回按钮的自然列宽，包括左右内边距。"""
    return display_width(str(button.label)) + 2


class ButtonFlow(Grid):
    """按可用宽度折行排列按钮，并保留控件状态。

    :param specs: ``(id, 标签)`` 或 ``(id, 标签, variant)`` 序列。
    :param breaks: 优先断行位置，各项为分组末尾按钮的标识。
    """

    _COL_GUTTER = 1

    DEFAULT_CSS = """
    ButtonFlow {
        grid-columns: auto;
        grid-rows: auto;
        grid-gutter: 0 1;
        height: auto;
        width: 100%;
    }
    ButtonFlow Button {
        min-width: 0;
        max-width: 100%;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    """

    def __init__(self, *specs: ButtonSpec, breaks: tuple[str, ...] = (), id: str | None = None) -> None:
        super().__init__(id=id)
        self._specs = specs
        self._breaks = breaks
        # 重新排列时保留按钮实例，避免丢失标签、禁用状态或焦点。
        self._buttons: dict[str, Button] = {}
        self._columns = 0
        self._last_width = 0

    def compose(self) -> ComposeResult:
        """按声明顺序创建按钮。"""
        for spec in self._specs:
            yield self._build(spec[0])

    def on_mount(self) -> None:
        """首次布局前计算列数。"""
        self.relayout()

    def on_resize(self, event: events.Resize) -> None:
        """宽度变化后重新计算列数。"""
        self.relayout()

    def pre_layout(self, layout: Any) -> None:
        """布局前检查可用内容宽度变化（例如内边距变动），必要时重新计算列数。"""
        if self.is_mounted and self.size.width > 0:
            available = self.size.width - self.styles.gutter.width
            if available > 0 and available != self._last_width:
                self.relayout(available)

    def on_key(self, event: events.Key) -> None:
        """在按钮流内用左右方向键切换焦点。"""
        if event.key not in ("left", "right"):
            return
        buttons = [button for button in self.query(Button) if button.display is not False and not button.disabled]
        if len(buttons) < 2:
            return
        focused = self.screen.focused
        if focused not in buttons:
            return
        index = buttons.index(focused)
        delta = -1 if event.key == "left" else 1
        focus_now(buttons[(index + delta) % len(buttons)])
        event.stop()
        event.prevent_default()

    def relayout(self, width: int | None = None) -> None:
        """按 ``width`` 重新计算列数与列宽。

        :param width: 可用列数，默认使用当前控件内容区宽度。
        """
        if width is None:
            available = (self.size.width - self.styles.gutter.width) if self.size.width > 0 else self.content_size.width
        else:
            available = width
        if available <= 0:
            return
        self._last_width = available
        columns = self._columns_for(available)
        self._columns = columns
        self.styles.grid_size_columns = columns
        self.styles.grid_columns = " ".join(str(min(value, available)) for value in self._column_widths(columns))

    def _columns_for(self, width: int) -> int:
        # 网格按列对齐，必须复核每列最大宽度与列间距之和，避免长短标签混排时溢出。
        rows = self._pack(width)
        columns = max((len(row) for row in rows), default=1)
        while columns > 1 and sum(self._column_widths(columns)) + self._COL_GUTTER * (columns - 1) > width:
            columns -= 1
        return max(1, columns)

    def _column_widths(self, columns: int) -> list[int]:
        widest = [0] * columns
        visible = [spec[0] for spec in self._specs if self._natural_width(spec[0]) > 0]
        for index, button_id in enumerate(visible):
            column = index % columns
            widest[column] = max(widest[column], self._natural_width(button_id))
        return widest

    def _pack(self, width: int) -> tuple[tuple[str, ...], ...]:
        # 优先保留按钮分组。单个分组超出宽度时允许在组内换行。
        rows: list[list[str]] = []
        current: list[str] = []
        used = 0
        gutter = self._COL_GUTTER
        for group in self._groups():
            group_need = sum(self._natural_width(spec[0]) for spec in group) + gutter * max(len(group) - 1, 0)
            prefix = gutter if current else 0
            if current and used + prefix + group_need > width:
                rows.append(current)
                current, used = [], 0
            for spec in group:
                button_id = spec[0]
                item = self._natural_width(button_id)
                sep = gutter if current else 0
                if current and used + sep + item > width:
                    rows.append(current)
                    current, used = [], 0
                    sep = 0
                current.append(button_id)
                used += sep + item
        if current:
            rows.append(current)
        return tuple(tuple(row) for row in rows)

    def _natural_width(self, button_id: str) -> int:
        # 状态切换可能修改标签或隐藏按钮，宽度应以当前可见内容为准。
        button = self._buttons.get(button_id)
        if button is not None:
            return 0 if button.display is False else button_width(button)
        for spec in self._specs:
            if spec[0] == button_id:
                return display_width(spec[1]) + 2
        return 0

    def _groups(self) -> list[list[ButtonSpec]]:
        groups: list[list[ButtonSpec]] = []
        current: list[ButtonSpec] = []
        for spec in (item for item in self._specs if self._natural_width(item[0]) > 0):
            current.append(spec)
            if spec[0] in self._breaks:
                groups.append(current)
                current = []
        if current:
            groups.append(current)
        return groups

    def _build(self, button_id: str) -> Button:
        cached = self._buttons.get(button_id)
        if cached is not None:
            return cached
        for spec in self._specs:
            if spec[0] == button_id:
                variant = spec[2] if len(spec) > 2 else "default"
                button = Button(spec[1], id=button_id, variant=variant)
                self._buttons[button_id] = button
                return button
        raise KeyError(button_id)


class HelpScreen(Screen[None]):
    """快捷键帮助浮层，列出当前页面与全局快捷键，按 Esc、q、? 或 F1 键关闭。

    :param title: 标题。
    :param hint: 说明文字。
    :param rows: ``(键位, 说明)`` 列表，按展示顺序。
    :param close_label: 关闭按钮文字。
    :param nav_hint: 固定的导航说明，各页相同。
    """

    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
    }
    HelpScreen #help-box {
        width: 88;
        max-width: 94%;
        height: 80%;
        border: round $primary;
        background: $surface;
        padding: 1 1;
    }
    HelpScreen #help-title {
        text-style: bold;
    }
    HelpScreen #help-hint {
        color: $text-muted;
    }
    HelpScreen #help-nav {
        color: $text-muted;
    }
    HelpScreen #help-list {
        height: 1fr;
    }
    HelpScreen #help-actions {
        height: 3;
        align-horizontal: right;
    }
    """

    def __init__(
        self,
        *,
        title: str,
        rows: Sequence[tuple[str, str]],
        close_label: str,
        hint: str = "",
        nav_hint: str = "",
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.help_title = title
        self.help_hint = hint
        self.help_nav = nav_hint
        self.rows = tuple(rows)
        self.close_label = close_label

    def compose(self) -> ComposeResult:
        """初始化标题、说明与键位清单。"""
        with Vertical(id="help-box"):
            yield Static(plain_text(self.help_title), id="help-title", markup=False)
            if self.help_hint:
                yield Static(plain_text(self.help_hint), id="help-hint", markup=False)
            if self.help_nav:
                yield Static(plain_text(self.help_nav), id="help-nav", markup=False)
            yield ListView(
                *[
                    ListItem(Static(plain_text(_help_row(key, description)), markup=False))
                    for key, description in self.rows
                ],
                id="help-list",
            )
            with Horizontal(id="help-actions"):
                yield Button(self.close_label, id="help-close", variant="primary")

    def on_mount(self) -> None:
        """打开时立即聚焦关闭按钮。"""
        focus_now(self.query_one("#help-close", Button))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """点击关闭按钮时关闭当前窗口。"""
        if event.button.id == "help-close":
            self.dismiss(None)

    def key_escape(self) -> None:
        """按 Esc 键关闭。"""
        self.dismiss(None)

    def key_q(self) -> None:
        """按 q 键关闭。"""
        self.dismiss(None)

    def key_question_mark(self) -> None:
        """再次按 ? 键关闭。"""
        self.dismiss(None)

    BINDINGS = [Binding("f1", "close_help", show=False)]

    def action_close_help(self) -> None:
        """再次按 F1 键关闭帮助浮层的键位动作。"""
        self.dismiss(None)


def _help_row(key: str, description: str) -> str:
    return f"{key:<14} {description}"


def show_help(
    app: App[Any],
    *,
    title: str,
    rows: Sequence[tuple[str, str]],
    close_label: str,
    hint: str = "",
    nav_hint: str = "",
) -> None:
    """打开快捷键帮助。"""
    push_screen(app, HelpScreen(title=title, rows=rows, close_label=close_label, hint=hint, nav_hint=nav_hint))


_SHUTDOWN_SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


class ShutdownOverlay(Vertical):
    """退出界面期间展示收尾步骤、进度条与跳过操作的浮层面板。

    :param title: 面板标题文案。
    :param steps: 收尾步骤说明列表。
    :param hint: 底部快捷键提示文案。
    :param skip_label: 跳过按钮文案。
    :param on_skip: 点击跳过按钮时触发的回调函数。
    :param id: 控件 ID。
    """

    ALLOW_SELECT = False
    can_focus = False

    DEFAULT_CSS = """
    ShutdownOverlay {
        layer: shutdown;
        overlay: screen;
        border: round $primary;
        background: $surface;
        padding: 1 2;
    }
    ShutdownOverlay > #shutdown-title {
        width: 1fr;
        height: 1;
        color: $primary;
        text-style: bold;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    ShutdownOverlay > #shutdown-steps {
        width: 1fr;
        height: 3;
        margin-top: 1;
        color: $text;
    }
    ShutdownOverlay > #shutdown-progress {
        width: 1fr;
        height: 1;
        margin-top: 1;
    }
    ShutdownOverlay > #shutdown-footer {
        width: 1fr;
        height: 1;
        margin-top: 1;
    }
    ShutdownOverlay > #shutdown-footer > #shutdown-hint {
        width: 1fr;
        height: 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    ShutdownOverlay > #shutdown-footer > #shutdown-skip {
        width: auto;
        height: 1;
        padding: 0 1;
        background: $panel;
        color: $primary;
        text-wrap: nowrap;
    }
    ShutdownOverlay > #shutdown-footer > #shutdown-skip:hover {
        background: $primary;
        color: $background;
        text-style: bold;
    }
    """

    def __init__(
        self,
        *,
        title: str,
        steps: Sequence[str],
        hint: str,
        skip_label: str,
        on_skip: Callable[[], None] | None = None,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self._title = title
        self._steps = tuple(steps)
        self._hint = hint
        self._skip_label = skip_label
        self._on_skip = on_skip

    def compose(self) -> ComposeResult:
        """初始化退出标题、收尾步骤清单、进度条与跳过操作栏。"""
        title_widget = Static(
            plain_text(f"{_SHUTDOWN_SPINNER[0]} {self._title}"),
            id="shutdown-title",
            markup=False,
        )
        set_text_selection(title_widget, False)
        yield title_widget
        steps_widget = Static(
            plain_text(self._format_steps(0)),
            id="shutdown-steps",
            markup=False,
        )
        set_text_selection(steps_widget, False)
        yield steps_widget
        yield ProgressBar(total=100.0, show_eta=False, show_percentage=True, id="shutdown-progress")
        with Horizontal(id="shutdown-footer"):
            hint_widget = Static(plain_text(self._hint), id="shutdown-hint", markup=False)
            set_text_selection(hint_widget, False)
            yield hint_widget
            skip_widget = Static(plain_text(self._skip_label), id="shutdown-skip", markup=False)
            set_text_selection(skip_widget, False)
            yield skip_widget

    def _format_steps(self, completed_steps: int) -> str:
        lines: list[str] = []
        for idx, text in enumerate(self._steps):
            if idx < completed_steps:
                prefix = "✓ "
            elif idx == completed_steps:
                prefix = "▸ "
            else:
                prefix = "○ "
            lines.append(f"{prefix}{text}")
        return "\n".join(lines)

    def apply_geometry(self, x: int, y: int, width: int, height: int) -> None:
        """设置浮层面板的屏幕坐标与宽高。"""
        self.styles.offset = (int(x), int(y))
        self.styles.width = int(width)
        self.styles.height = int(height)

    def update_progress(self, progress: float, completed_steps: int, tick_index: int = 0) -> None:
        """更新进度条数值、旋转指示符与收尾步骤状态。

        :param progress: 退出进度比例，取值范围为 0.0 至 1.0。
        :param completed_steps: 已完成的收尾步骤数量。
        :param tick_index: 用于驱动标题旋转帧的步进计数。
        """
        clamped = min(1.0, max(0.0, float(progress)))
        if not mounted(self):
            return
        done_all = clamped >= 1.0 or completed_steps >= len(self._steps)
        glyph = "✓" if done_all else _SHUTDOWN_SPINNER[int(tick_index) % len(_SHUTDOWN_SPINNER)]
        try:
            self.query_one("#shutdown-title", Static).update(plain_text(f"{glyph} {self._title}"))
            self.query_one("#shutdown-steps", Static).update(plain_text(self._format_steps(completed_steps)))
            bar = self.query_one("#shutdown-progress", ProgressBar)
            progress_phase(bar, round(clamped * 100.0, 1), 100.0)
        except Exception:  # noqa: BLE001 - 退出阶段控件销毁期间忽略界面更新异常。
            return

    def _hit_skip(self, widget: Widget | None) -> bool:
        return widget is not None and widget.id == "shutdown-skip"

    def on_mouse_down(self, event: events.MouseDown) -> None:
        """点击跳过按钮时触发立即退出回调函数。"""
        if event.button != 1:
            return
        if self._hit_skip(event.widget):
            event.stop()
            event.prevent_default()
            if self._on_skip is not None:
                self._on_skip()

    def on_click(self, event: events.Click) -> None:
        """兼容通过模拟点击事件触发跳过按钮。"""
        if event.button != 1:
            return
        if self._hit_skip(event.widget):
            event.stop()
            if self._on_skip is not None:
                self._on_skip()
