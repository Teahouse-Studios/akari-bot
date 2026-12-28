"""TUI 应用初始化、页面注册、全局快捷键与启动入口。"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
from random import Random
import sys
import time
from collections.abc import Callable, Mapping, Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from akaribot.cli import i18n
from akaribot.cli.instances import InstanceRegistry
from akaribot.cli.tui import _compat as compat
from akaribot.cli.tui import context, layout_tree, slots
from akaribot.cli.tui.mascot import (
    DEFAULT_FLOAT_HEIGHT,
    DEFAULT_FLOAT_WIDTH,
    MASCOT_PLACEMENT_MODES,
    MASCOT_RENDER_MODES,
    MIN_CONTENT_WIDTH,
    MIN_DOCK_WIDTH,
    MIN_STAGE_HEIGHT,
    MIN_TERM_HEIGHT,
    MIN_TERM_WIDTH,
    NAV_WIDTH,
    SPLITTER_WIDTH,
    MascotDock,
    auto_content_min_width,
    clamp_float_geometry,
    clamp_pet_geometry,
    collect_page_context,
    detect_graphics_protocol,
    mascot_split_ratio,
    pet_floor_y,
    terminal_prefers_block_mode,
    width_for_pixel_size,
)
from akaribot.cli.tui_prefs import TuiPrefsStore, crash_log_path, normalize_placement_mode, normalize_render_mode

if TYPE_CHECKING:
    from akaribot.cli.tui.adapters import AdaptersPage as AdaptersPage
    from akaribot.cli.tui.config import ConfigPage as ConfigPage
    from akaribot.cli.tui.dashboard import DashboardPage as DashboardPage
    from akaribot.cli.tui.database import DatabasePage as DatabasePage
    from akaribot.cli.tui.dev import DevPage as DevPage
    from akaribot.cli.tui.docs import DocsPage as DocsPage
    from akaribot.cli.tui.doctor import DoctorPage as DoctorPage
    from akaribot.cli.tui.environment import EnvironmentPage as EnvironmentPage
    from akaribot.cli.tui.logs import LogsPage as LogsPage
    from akaribot.cli.tui.misc import MiscPage as MiscPage
    from akaribot.cli.tui.modules import (
        ModuleSource as ModuleSource,
        ModulesPage as ModulesPage,
        SubprocessModuleSource as SubprocessModuleSource,
    )
    from akaribot.cli.tui.run import RunPage as RunPage

_UNSET = object()
# 底部透明桌宠每秒移动的终端列数与起步转身引导时长。
_PET_WALK_SPEED_COLS = 6.0
_PET_TURN_LEAD_SECONDS = 0.18

# key 同时用于控件 id（page-<key> / nav-<key>），第二项为侧边栏标题的文案键，第三项为页面类的延迟导入路径。
PAGES: tuple[tuple[str, str, str], ...] = (
    ("dashboard", "cli.tui.nav.dashboard", "akaribot.cli.tui.dashboard:DashboardPage"),
    ("environment", "cli.tui.nav.environment", "akaribot.cli.tui.environment:EnvironmentPage"),
    ("database", "cli.tui.nav.database", "akaribot.cli.tui.database:DatabasePage"),
    ("modules", "cli.tui.nav.modules", "akaribot.cli.tui.modules:ModulesPage"),
    ("adapters", "cli.tui.nav.adapters", "akaribot.cli.tui.adapters:AdaptersPage"),
    ("config", "cli.tui.nav.config", "akaribot.cli.tui.config:ConfigPage"),
    ("logs", "cli.tui.nav.logs", "akaribot.cli.tui.logs:LogsPage"),
    ("run", "cli.tui.nav.run", "akaribot.cli.tui.run:RunPage"),
    ("dev", "cli.tui.nav.dev", "akaribot.cli.tui.dev:DevPage"),
    ("docs", "cli.tui.nav.docs", "akaribot.cli.tui.docs:DocsPage"),
    ("doctor", "cli.tui.nav.doctor", "akaribot.cli.tui.doctor:DoctorPage"),
    ("misc", "cli.tui.nav.misc", "akaribot.cli.tui.misc:MiscPage"),
)
_PAGE_SPECS: dict[str, str] = {key: spec for key, _, spec in PAGES}
_PAGE_CLASSES: dict[str, type] = {}
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    **{spec.rsplit(":", 1)[1]: (spec.rsplit(":", 1)[0], spec.rsplit(":", 1)[1]) for _, _, spec in PAGES},
    "ModuleSource": ("akaribot.cli.tui.modules", "ModuleSource"),
    "SubprocessModuleSource": ("akaribot.cli.tui.modules", "SubprocessModuleSource"),
}


def _resolve_page_class(key: str) -> type:
    cached = _PAGE_CLASSES.get(key)
    if cached is not None:
        return cached
    spec = _PAGE_SPECS.get(key)
    if spec is None:
        raise LookupError(f"Unknown page key: {key!r}")
    module_name, attr_name = spec.rsplit(":", 1)
    page_class = getattr(importlib.import_module(module_name), attr_name)
    _PAGE_CLASSES[key] = page_class
    return page_class


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(importlib.import_module(module_name), attr_name)
    globals()[name] = value
    return value


# 侧边栏分组同时控制阅读顺序与键盘翻页顺序。
NAV_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cli.tui.nav.group.runtime", ("dashboard", "run", "logs", "doctor")),
    ("cli.tui.nav.group.platform", ("config", "adapters", "modules")),
    ("cli.tui.nav.group.data", ("environment", "database")),
    ("cli.tui.nav.group.dev", ("dev", "docs", "misc")),
)

# 页面用途说明展示于快捷键帮助中。
PAGE_BLURB: dict[str, str] = {
    "dashboard": "cli.tui.nav.blurb.dashboard",
    "environment": "cli.tui.nav.blurb.environment",
    "database": "cli.tui.nav.blurb.database",
    "modules": "cli.tui.nav.blurb.modules",
    "adapters": "cli.tui.nav.blurb.adapters",
    "config": "cli.tui.nav.blurb.config",
    "logs": "cli.tui.nav.blurb.logs",
    "run": "cli.tui.nav.blurb.run",
    "dev": "cli.tui.nav.blurb.dev",
    "docs": "cli.tui.nav.blurb.docs",
    "doctor": "cli.tui.nav.blurb.doctor",
    "misc": "cli.tui.nav.blurb.misc",
}

# 分组标题参与侧边栏索引，页面按照 NAV_GROUPS 顺序排列。
NAV_PLAN: tuple[tuple[str, str], ...] = tuple(
    item
    for group_key, page_keys in NAV_GROUPS
    for item in (("group", group_key), *(("page", key) for key in page_keys))
)


def _nav_position(key: str) -> int:
    # 侧边栏包含分组标题，索引需要按照 NAV_PLAN 计算。
    return next((position for position, entry in enumerate(NAV_PLAN) if entry == ("page", key)), 0)


def _group_position(position: int) -> int:
    # 返回条目所属分组标题在 NAV_PLAN 中的索引，分组标题则返回自身。
    return next(index for index in range(position, -1, -1) if NAV_PLAN[index][0] == "group")


def _group_members(header: int) -> range:
    end = next((index for index in range(header + 1, len(NAV_PLAN)) if NAV_PLAN[index][0] == "group"), len(NAV_PLAN))
    return range(header + 1, end)


def _group_label(group_key: str, collapsed: bool) -> str:
    return f"{'▸' if collapsed else '▾'} {i18n.t(group_key)}"


class _NavList(compat.ListView):
    # 方向左右键沿用树形导航交互习惯，在页面条目上按向左键同样折叠其所属分组。
    BINDINGS = compat.bindings(
        ("left", "fold_group", i18n.t("cli.tui.app.bind_fold_group"), False),
        ("right", "unfold_group", i18n.t("cli.tui.app.bind_unfold_group"), False),
    )

    def action_fold_group(self) -> None:
        if self.index is not None:
            self.app.set_nav_group(self.index, collapsed=True)

    def action_unfold_group(self) -> None:
        if self.index is not None and NAV_PLAN[self.index][0] == "group":
            self.app.set_nav_group(self.index, collapsed=False)


INLINE_CSS = """
Screen {
    layout: vertical;
    layers: base shutdown mascot-float;
}

Header {
    dock: top;
}

Footer {
    dock: bottom;
}

TuiApp #shell {
    height: 1fr;
}

TuiApp #nav {
    width: 1fr;
    height: 1fr;
    border-right: none;
}

TuiApp #shell.-compact #nav {
    border-right: solid $panel;
}

TuiApp #nav ListItem {
    height: auto;
}

TuiApp #nav Label {
    width: 1fr;
    text-wrap: nowrap;
    text-overflow: ellipsis;
}

TuiApp #nav .nav-group {
    color: $text-muted;
    text-style: bold;
}

TuiApp #nav ListItem.-highlight .nav-group {
    color: $block-cursor-blurred-foreground;
}

TuiApp #nav:focus ListItem.-highlight .nav-group {
    color: $block-cursor-foreground;
}

TuiApp #content {
    width: 1fr;
    height: 1fr;
}

TuiApp .page {
    height: 1fr;
}

TuiApp .mascot-dock {
    width: 1fr;
    height: 1fr;
    background: $surface;
    padding: 0 1;
}

TuiApp .mascot-title {
    color: $primary;
    text-style: bold;
}

TuiApp DockPaneHeader.-dragging .mascot-title {
    color: $background;
}

TuiApp .mascot-stage {
    width: 1fr;
    height: 1fr;
    background: $surface;
}

TuiApp .mascot-canvas {
    width: 1fr;
    height: 1fr;
    background: $surface;
}

TuiApp .mascot-dock.-transparent-bg {
    background: transparent;
    padding: 0;
}

TuiApp .mascot-stage.-transparent-bg,
TuiApp .mascot-canvas.-transparent-bg {
    background: transparent;
}
"""

STYLESHEET, STYLESHEET_ORIGIN = compat.load_stylesheet(
    __package__ or "akaribot.cli.tui",
    "app.tcss",
    INLINE_CSS,
)


def stylesheet_summary() -> dict[str, str | int]:
    """返回样式表来源、长度与摘要，供 ``tui --self-check`` 打印。"""
    return {
        "origin": STYLESHEET_ORIGIN,
        "bytes": len(STYLESHEET.encode("utf-8")),
        "sha256": hashlib.sha256(STYLESHEET.encode("utf-8")).hexdigest()[:16],
        "lines": STYLESHEET.count("\n") + 1,
    }


class TuiApp(compat.FatalAppBase):
    """AkariBot 交互界面。

    :param source: 模块数据源，默认为 :class:`SubprocessModuleSource`。
    :param sources: 各页面数据源映射，键为页面标识。
    :param boot_started_at: 启动计时起点。
    :param cache_ttl: 页面缓存有效秒数。
    :param initial_page: 初始页面标识。
    :param boot_note: 界面启动时显示的通知内容。
    :param mascot_enabled: 本次会话是否启用角色装饰，为 ``None`` 时读取本机偏好。
    :param mascot_size: 角色装饰的初始像素分辨率，指定时覆盖本次会话的偏好设置。
    :param mascot_render: 本次会话的角色装饰渲染模式（``auto``、``image``、``block`` 或 ``half``），为 ``None`` 时读取本机偏好。
    :param mascot_placement: 本次会话的角色显示位置模式（``shell``、``page``、``floating`` 或 ``pet``），为 ``None`` 时读取本机偏好。
    :param mascot_provider: 角色装饰插槽提供方，未传入时自动由入口发现，传入 ``None`` 则跳过装饰区。
    :param mascot_exit_animation: 关闭角色或退出界面时是否播放退场演出，为 ``None`` 时在交互终端下自动启用。
    :param prefs_store: 本机界面偏好存储实例。
    :param persist_prefs: 交互变更角色装饰开关与尺寸时是否写入偏好文件。
    :param mouse_enabled: 是否启用鼠标交互提示。
    """

    # main.py 先于界面模块解析 --lang，类定义时文案已固定，更改语言后必须重启进程。
    TITLE = i18n.t("cli.tui.app.title")
    SUB_TITLE = i18n.t("cli.tui.app.subtitle")
    CSS = STYLESHEET
    ENABLE_COMMAND_PALETTE = False
    # 页面快捷键由各个页面独立声明，防止应用级绑定触发隐藏页面的操作。
    BINDINGS = compat.bindings(
        ("q", "quit", i18n.t("cli.tui.app.bind_quit")),
        ("ctrl+q", "quit", i18n.t("cli.tui.app.bind_quit")),
        ("question_mark", "show_help", i18n.t("cli.tui.app.bind_help")),
        ("f1", "show_help", i18n.t("cli.tui.app.bind_help")),
        ("ctrl+t", "toggle_theme", i18n.t("cli.tui.app.bind_toggle_theme"), False),
        ("ctrl+b", "toggle_mascot", i18n.t("cli.tui.app.bind_toggle_mascot"), False),
        ("f6", "interact_mascot", i18n.t("cli.tui.app.bind_interact_mascot"), False),
        ("f7", "choose_mascot_render", i18n.t("cli.tui.app.bind_mascot_render"), False),
        ("f8", "reset_layout", i18n.t("cli.tui.app.bind_reset_layout"), False),
        ("f9", "choose_mascot_placement", i18n.t("cli.tui.app.bind_mascot_placement"), False),
        # 页脚空间有限，页面切换快捷键仅在帮助界面中展示。
        ("ctrl+right", "next_page", i18n.t("cli.tui.app.bind_next_page"), False),
        ("ctrl+left", "previous_page", i18n.t("cli.tui.app.bind_previous_page"), False),
    )

    def __init__(
        self,
        source: ModuleSource | None = None,
        *,
        sources: dict[str, Any] | None = None,
        boot_started_at: float | None = None,
        cache_ttl: float = 30.0,
        initial_page: str = "dashboard",
        boot_note: str = "",
        mascot_enabled: bool | None = None,
        mascot_size: int | None = None,
        mascot_render: str | None = None,
        mascot_placement: str | None = None,
        mascot_provider: Any = _UNSET,
        mascot_exit_animation: bool | None = None,
        prefs_store: TuiPrefsStore | None = None,
        persist_prefs: bool = True,
        mouse_enabled: bool = True,
    ) -> None:
        super().__init__()
        # 首次解析样式表前必须注册主题，以提供 $primary 等变量。
        compat.install_akari_themes(self)
        self._module_source: ModuleSource | None = source
        # 数据源支持依赖注入，以便在无界面测试中隔离子进程。
        self.sources: dict[str, Any] = dict(sources or {})
        self.cache_ttl = cache_ttl
        self.boot_note = boot_note
        self.initial_page = initial_page if initial_page in _PAGE_SPECS else "dashboard"
        self.active_page = self.initial_page
        self._pages: dict[str, compat.Widget] = {}
        self._page_mounts: dict[str, Any] = {}
        self._page_show_seq: int = 0
        self._pending_show_events: set[asyncio.Event] = set()
        self.instance_root = context.active_root()
        self.startup_ms: float = 0.0
        self.first_paint_ms: float = 0.0
        self._quit_confirming = False
        self._quit_gate = compat.PendingConfirm()
        self._quit_exiting = False
        self._quit_exit_code = 0
        self._quit_fallback_timer: Any = None
        self._shutdown_overlay: compat.ShutdownOverlay | None = None
        self._quit_tick_index: int = 0
        self._shutdown_done_timers: bool = False
        self._shutdown_done_prefs: bool = False
        self._shutdown_done_services: bool = False
        self._mascot_hiding = False
        self._mascot_exit_animation_arg = mascot_exit_animation
        # 折叠状态仅在当前会话内有效，切换实例时侧边栏保持常驻，相关状态随之保留。
        self._collapsed_groups: set[str] = set()
        self._boot_started_at = boot_started_at if boot_started_at is not None else time.monotonic()
        self._explicit_prefs_store = prefs_store is not None
        self._host_prefs_isolated = False
        self._mascot_enabled_arg = mascot_enabled
        self._mascot_size_arg = mascot_size
        self._mascot_render_arg = normalize_render_mode(mascot_render) if mascot_render is not None else None
        if mascot_placement is not None:
            raw_placement = mascot_placement.strip().lower()
            if raw_placement == "pet":
                self._mascot_placement_arg: str | None = "floating"
                self._mascot_pet_arg: bool | None = True
            else:
                self._mascot_placement_arg = normalize_placement_mode(raw_placement)
                self._mascot_pet_arg = False
        else:
            self._mascot_placement_arg = None
            self._mascot_pet_arg = None
        self._mascot_provider_injected = mascot_provider is not _UNSET
        self._prefs_store = prefs_store if prefs_store is not None else TuiPrefsStore()
        self._persist_prefs = bool(persist_prefs)
        self._mouse_enabled = bool(mouse_enabled)
        prefs = self._prefs_store.load()
        self._mascot_enabled: bool = prefs.mascot.enabled if mascot_enabled is None else bool(mascot_enabled)
        # 未注入插槽提供方时延迟发现入口，停用时跳过资源导入，启用时推迟至首帧之后加载。
        self._mascot_slot: slots.MascotSlotProvider | None = None if mascot_provider is _UNSET else mascot_provider
        self._mascot_slot_deferred: bool = mascot_provider is _UNSET
        self._mascot_slot_resolved: bool = mascot_provider is not _UNSET
        self._mascot_render: str = (
            prefs.mascot.render_mode if self._mascot_render_arg is None else self._mascot_render_arg
        )
        self._mascot_placement: str = (
            prefs.mascot.placement if self._mascot_placement_arg is None else self._mascot_placement_arg
        )
        self._mascot_float_x: int = prefs.mascot.float_x
        self._mascot_float_y: int = prefs.mascot.float_y
        self._mascot_float_width: int = prefs.mascot.float_width
        self._mascot_float_height: int = prefs.mascot.float_height
        self._mascot_float_pet: bool = (
            prefs.mascot.float_pet if self._mascot_pet_arg is None else bool(self._mascot_pet_arg)
        )
        self._pet_rng = Random()
        self._pet_walk_state: str = "resting"
        self._pet_walk_dir: int = 1
        self._pet_walk_pos_x: float = 0.0
        self._pet_walk_target_x: int = 0
        self._pet_walk_timer_s: float = 2.4
        self._pet_walk_lead_s: float = 0.0
        self._pet_slot_notified: bool = False
        self._mascot_width = prefs.mascot.width
        self._mascot_initial_size: int | None = None
        if mascot_size is not None:
            self._apply_mascot_size_arg(mascot_size)
        self._drag_origin_pixel_size = 0
        self._mascot_mounted = False
        self._mascot_entered = False
        self._mascot_host_workspace_id = "shell"
        self._shell_mascot_dock: MascotDock | None = None
        self._floating_overlay: compat.FloatingMascotOverlay | None = None
        self._floating_dock: MascotDock | None = None
        self._page_mascot_providers: dict[str, slots.MascotSlotProvider] = {}
        self._page_mascot_panes: dict[str, tuple[compat.DockPane, MascotDock]] = {}
        self._page_mascot_entered: set[str] = set()
        self._page_mascot_mount_seq: dict[str, int] = {}
        self._mascot_mount_lock: asyncio.Lock | None = None

    @property
    def module_source(self) -> ModuleSource:
        """返回模块页数据源，未传入时按需构造默认子进程实现。"""
        if self._module_source is None:
            from akaribot.cli.tui.modules import SubprocessModuleSource as _SubprocessModuleSource

            self._module_source = _SubprocessModuleSource()
        return self._module_source

    @module_source.setter
    def module_source(self, value: ModuleSource) -> None:
        self._module_source = value

    def _apply_mascot_size_arg(self, mascot_size: int) -> None:
        descriptor = getattr(self._mascot_slot, "descriptor", None)
        min_px = int(getattr(descriptor, "min_size", 25))
        max_px = int(getattr(descriptor, "max_size", 100))
        width_mode = (
            "block"
            if self._mascot_render == "block"
            or (
                self._mascot_render in ("auto", "image")
                and not detect_graphics_protocol()
                and terminal_prefers_block_mode()
            )
            else "half"
        )
        self._mascot_width = width_for_pixel_size(mascot_size, min_size=min_px, max_size=max_px, render_mode=width_mode)
        self._mascot_initial_size = max(min_px, min(max_px, int(mascot_size)))

    def crash_context(self) -> dict[str, Any]:
        """采集界面当前运行状态摘要，写入致命错误崩溃报告。"""
        drag_sources: list[str] = []
        try:
            for workspace in self.query(compat.DockWorkspace):
                source = getattr(workspace, "_drag_source", None)
                if source:
                    drag_sources.append(f"{workspace.workspace_id}:{source}")
        except Exception:  # noqa: BLE001 - 采集崩溃上下文不得再次抛出异常。
            pass
        captured = getattr(self, "mouse_captured", None)
        size = getattr(self, "size", None)
        return {
            "page": self.active_page,
            "mascot_host": self._mascot_host_workspace_id,
            "mascot_placement": self._mascot_placement,
            "mascot_enabled": self._mascot_enabled,
            "terminal_size": f"{int(size.width)}x{int(size.height)}" if size is not None else "unknown",
            "mouse_captured": repr(captured) if captured is not None else "None",
            "active_drags": ", ".join(drag_sources) if drag_sources else "none",
        }

    def _instance_label(self) -> str:
        # 实例名称优先采用注册表记录，未记录时使用目录名。
        root = self.instance_root or context.active_root()
        if root is None:
            return i18n.t("cli.tui.app.instance_unknown")
        try:
            entry = InstanceRegistry().find_by_root(Path(root))
        except Exception:  # noqa: BLE001 - 注册表不可用时回退至路径名称。
            entry = None
        if entry is not None and entry.name:
            return entry.name
        return Path(root).name or str(root)

    def _sync_subtitle(self) -> None:
        # 标题栏标识当前实例，便于确认配置与数据操作的目标。
        self.sub_title = i18n.t("cli.tui.app.subtitle_with_instance", name=self._instance_label())

    def _running_workers(self) -> list[str]:
        names: list[str] = []
        for worker in self.workers:
            if worker.is_finished or worker.is_cancelled:
                continue
            names.append(worker.group or worker.name or i18n.t("cli.tui.app.worker_unnamed"))
        return names

    def action_next_page(self) -> None:
        """切换至下一页面的键位动作。"""
        self._step_page(1)

    def action_previous_page(self) -> None:
        """切换至上一页面的键位动作。"""
        self._step_page(-1)

    def _step_page(self, delta: int) -> None:
        keys = [key for kind, key in NAV_PLAN if kind == "page"]
        index = keys.index(self.active_page) if self.active_page in keys else 0
        self.show_page(keys[(index + delta) % len(keys)])

    def action_show_help(self) -> None:
        """列出当前页与全局键位的键位动作。"""
        page = self.page(self.active_page)
        rows: list[tuple[str, str]] = []
        seen: set[str] = set()
        for binding in [*getattr(page, "BINDINGS", ()), *self.BINDINGS]:
            key = str(getattr(binding, "key", ""))
            if not key or key in seen:
                continue
            seen.add(key)
            rows.append((key, str(getattr(binding, "description", ""))))
        compat.show_help(
            self,
            title=i18n.t("cli.tui.app.help_title", page=i18n.t(self._page_title_key(self.active_page))),
            hint=i18n.t("cli.tui.app.help_purpose", purpose=i18n.t(PAGE_BLURB[self.active_page])),
            nav_hint=i18n.t("cli.tui.app.help_nav"),
            rows=tuple(rows),
            close_label=i18n.t("cli.tui.app.help_close"),
        )

    @staticmethod
    def _page_title_key(key: str) -> str:
        for page_key, title_key, _ in PAGES:
            if page_key == key:
                return title_key
        return "cli.tui.app.title"

    def action_toggle_theme(self) -> None:
        """在品牌深色与浅色主题之间切换的键位动作。"""
        chosen = compat.toggle_akari_theme(self)
        name = i18n.t("cli.tui.app.theme_dark" if chosen == compat.AKARI_THEME_DARK else "cli.tui.app.theme_light")
        compat.notify(
            self,
            i18n.t("cli.tui.app.theme_switched", name=name),
            severity="information",
            title=i18n.t("cli.tui.app.bind_toggle_theme"),
        )
        self.emit_slot_event("theme_changed", {"dark": chosen == compat.AKARI_THEME_DARK})
        for dock in self._all_mascot_docks():
            if dock.display:
                dock.refresh_canvas()

    def action_toggle_mascot(self) -> None:
        """启用或停用角色装饰的键位动作。"""
        if self._mascot_slot is None:
            if not self._mascot_slot_resolved:
                self._request_deferred_mascot_load(
                    play_entrance=True,
                    on_ready=self._enable_mascot_after_load,
                    notify_unavailable=True,
                )
                return
            compat.notify(self, i18n.t("cli.tui.app.mascot_unavailable"), severity="warning")
            return
        self._apply_mascot_enabled(not self._mascot_enabled)

    def _enable_mascot_after_load(self) -> None:
        self._apply_mascot_enabled(True)

    def _should_play_mascot_exit(self) -> bool:
        if getattr(self, "_fatal_records", None) or getattr(self, "_exception", None) is not None:
            return False
        enabled = (
            (not self.is_headless) if self._mascot_exit_animation_arg is None else bool(self._mascot_exit_animation_arg)
        )
        if not enabled or self._mascot_slot is None:
            return False
        dock = self.mascot_dock()
        if dock is None or not dock.display or not dock.is_animating:
            return False
        return callable(getattr(dock.provider, "play_exit", None))

    def _complete_mascot_hide(self) -> None:
        if not self._mascot_hiding:
            return
        self._mascot_hiding = False
        dock = self.mascot_dock()
        if dock is not None:
            dock.cancel_exit()
        self._sync_mascot_layout(play_entrance=False)
        compat.notify(self, i18n.t("cli.tui.app.mascot_disabled"), severity="information")

    def _on_close_mascot(self) -> None:
        if self._mascot_hiding:
            self._complete_mascot_hide()
            return
        if self._mascot_enabled:
            self._apply_mascot_enabled(False)

    def _shutdown_stage_timers(self) -> None:
        if self._shutdown_done_timers:
            return
        self._shutdown_done_timers = True
        for page in list(self._pages.values()):
            for attr in ("_timer", "_refresh_timer", "_follow_timer"):
                timer = getattr(page, attr, None)
                pause = getattr(timer, "pause", None)
                if callable(pause):
                    try:
                        pause()
                    except Exception:  # noqa: BLE001 - 退出阶段忽略单页定时器暂停异常。
                        pass
        poll_groups = frozenset({"dashboard-load", "dashboard-setup", "run-status", "doctor-load", "rebuild-rows"})
        for worker in list(self.workers):
            if worker.is_finished or worker.is_cancelled:
                continue
            if getattr(worker, "group", "") in poll_groups:
                try:
                    worker.cancel()
                except Exception:  # noqa: BLE001 - 退出阶段忽略取消轮询任务异常。
                    pass

    def _shutdown_stage_prefs(self) -> None:
        if self._shutdown_done_prefs:
            return
        self._shutdown_done_prefs = True
        if not self._persist_prefs or self._host_prefs_isolated:
            return
        if self._mascot_placement_arg is None and self._mascot_pet_arg is None:
            self._persist_mascot_placement()
        if self._mascot_size_arg is None:
            shell = self.shell_workspace()
            if shell is not None and compat.mounted(shell) and shell.is_custom_layout:
                self.save_workspace_layout(shell.workspace_id, shell.tree, shell.default_tree)
        for page in list(self._pages.values()):
            if not self._is_page_ready(page):
                continue
            for workspace in page.query(compat.DockWorkspace):
                if workspace.is_custom_layout:
                    self.save_workspace_layout(workspace.workspace_id, workspace.tree, workspace.default_tree)

    def _shutdown_stage_services(self) -> None:
        if self._shutdown_done_services:
            return
        self._shutdown_done_services = True
        docs_page = self._pages.get("docs")
        if docs_page is not None:
            stop = getattr(docs_page, "_stop_in_background", None)
            if callable(stop):
                try:
                    stop()
                except Exception:  # noqa: BLE001 - 退出阶段忽略预览服务停止异常。
                    pass
        self._close_loaded_database_workers()
        if getattr(self, "mouse_captured", None) is not None:
            try:
                self.release_mouse()
            except Exception:  # noqa: BLE001 - 退出阶段忽略指针释放异常。
                pass

    def _run_all_shutdown_cleanup(self) -> None:
        self._shutdown_stage_timers()
        self._shutdown_stage_prefs()
        self._shutdown_stage_services()

    def _shutdown_tint_targets(self) -> list[compat.Widget]:
        targets: list[compat.Widget] = []
        for selector in (compat.Header, compat.Footer):
            try:
                targets.append(self.query_one(selector))
            except Exception:  # noqa: BLE001 - 顶栏或底栏未挂载时跳过渐隐。
                continue
        shell = self.shell_workspace()
        if shell is not None:
            nav_pane = shell.pane("nav")
            if nav_pane is not None:
                targets.append(nav_pane)
            if self._mascot_placement == "page":
                page_ws = self._active_page_workspace()
                if page_ws is not None:
                    for pane in page_ws.query(compat.DockPane):
                        if pane.pane_id != "mascot":
                            targets.append(pane)
                else:
                    content_pane = shell.pane("content")
                    if content_pane is not None:
                        targets.append(content_pane)
            else:
                content_pane = shell.pane("content")
                if content_pane is not None:
                    targets.append(content_pane)
        return targets

    def _apply_shutdown_tint(self, progress: float) -> None:
        clamped = min(1.0, max(0.0, float(progress)))
        alpha = min(0.88, 0.38 + 0.50 * clamped)
        rgb = (23, 16, 26) if self.theme == compat.AKARI_THEME_DARK else (253, 251, 245)
        tint = f"rgba({rgb[0]},{rgb[1]},{rgb[2]},{alpha:.3f})"
        for target in self._shutdown_tint_targets():
            if compat.mounted(target):
                target.styles.tint = tint
        dock = self.mascot_dock()
        if dock is not None and dock.transparent_bg:
            canvas = dock._canvas_widget()
            if canvas is not None:
                canvas.invalidate_backdrop()

    def _active_mascot_region(self) -> compat.Region | None:
        if self._mascot_placement == "floating":
            overlay = self._floating_overlay
            if overlay is not None and overlay.display:
                return overlay.region
            return None
        dock = self.mascot_dock()
        if dock is None or not dock.display:
            return None
        for ancestor in dock.ancestors:
            if isinstance(ancestor, compat.DockPane):
                return ancestor.region
        return dock.region

    def _place_shutdown_overlay(self) -> None:
        overlay = self._shutdown_overlay
        if overlay is None:
            return
        sw = max(1, int(self.size.width))
        sh = max(1, int(self.size.height))
        card_w = min(52, max(30, sw - 4))
        card_h = min(10, max(8, sh - 2))
        shell = self.shell_workspace()
        base = compat.Region(0, 1 if sh > 3 else 0, sw, max(1, sh - (2 if sh > 3 else 0)))
        if shell is not None:
            content_pane = shell.pane("content")
            if content_pane is not None and int(content_pane.region.width) >= card_w:
                base = content_pane.region
        cx = int(base.x) + max(0, (int(base.width) - card_w) // 2)
        cy = int(base.y) + max(0, (int(base.height) - card_h) // 2)
        m_reg = self._active_mascot_region()
        if m_reg is not None and compat.Region(cx, cy, card_w, card_h).overlaps(m_reg):
            min_y = 1 if sh > 3 else 0
            max_y = max(min_y, sh - (1 if sh > 3 else 0) - card_h)
            candidates: list[tuple[int, int]] = []
            # 依次尝试角色上方、左侧与右侧的可容纳区域，避免退出面板遮挡角色演出。
            if int(m_reg.y) - min_y >= card_h + 1:
                candidates.append((cx, min_y + max(0, (int(m_reg.y) - min_y - card_h) // 2)))
            if int(m_reg.x) >= card_w + 1:
                candidates.append((max(0, (int(m_reg.x) - card_w) // 2), cy))
            right_start = int(m_reg.right)
            if sw - right_start >= card_w + 1:
                candidates.append((right_start + max(0, (sw - right_start - card_w) // 2), cy))
            if candidates:
                cx, cy = candidates[0]
            cx = max(0, min(max(0, sw - card_w), cx))
            cy = max(min_y, min(max_y, cy))
        else:
            min_y = 1 if sh > 3 else 0
            max_y = max(min_y, sh - (1 if sh > 3 else 0) - card_h)
            cx = max(0, min(max(0, sw - card_w), cx))
            cy = max(min_y, min(max_y, cy))
        overlay.apply_geometry(cx, cy, card_w, card_h)

    def _on_shutdown_progress(self, elapsed_ms: int, total_ms: int) -> None:
        if not self._quit_exiting:
            return
        progress = min(1.0, max(0.0, elapsed_ms / max(1, total_ms)))
        self._quit_tick_index += 1
        self._apply_shutdown_tint(progress)
        completed = 1
        if progress >= 0.34:
            self._shutdown_stage_prefs()
            completed = 2
        if progress >= 0.68:
            self._shutdown_stage_services()
            completed = 3
        overlay = self._shutdown_overlay
        if overlay is not None:
            overlay.update_progress(progress, completed, self._quit_tick_index)

    def _enter_shutdown_visuals(self) -> None:
        self._quit_tick_index = 0
        self._shutdown_stage_timers()
        self._apply_shutdown_tint(0.0)
        overlay = self._shutdown_overlay
        if overlay is not None:
            overlay.display = True
            self._place_shutdown_overlay()
            overlay.update_progress(0.0, 1, 0)

    def _finish_quit_now(self, exit_code: int | None = None) -> None:
        if self._quit_fallback_timer is not None:
            self._quit_fallback_timer.stop()
            self._quit_fallback_timer = None
        self._run_all_shutdown_cleanup()
        self._quit_exiting = False
        self._mascot_hiding = False
        if self._shutdown_overlay is not None:
            self._shutdown_overlay.display = False
        for dock in self._all_mascot_docks():
            dock.cancel_exit()
            dock._clear_canvas_native()
        if not self._exit:
            code = self._quit_exit_code if exit_code is None else int(exit_code)
            self.exit(code)

    def _request_exit_with_mascot(self, exit_code: int = 0) -> None:
        self._quit_exit_code = int(exit_code)
        if self._quit_exiting:
            self._finish_quit_now(self._quit_exit_code)
            return
        if self._mascot_hiding:
            dock = self.mascot_dock()
            if dock is not None and dock.is_exiting:
                self._mascot_hiding = False
                self._quit_exiting = True
                dock._on_exit_finished = self._finish_quit_now
                dock._on_exit_progress = self._on_shutdown_progress
                self._enter_shutdown_visuals()
                remaining_s = max(0.5, dock._exit_remaining_ms / 1000.0) + 0.6
                self._quit_fallback_timer = self.set_timer(remaining_s, self._finish_quit_now)
                return
        if not self._should_play_mascot_exit():
            self._finish_quit_now(self._quit_exit_code)
            return
        dock = self.mascot_dock()
        if dock is None:
            self._finish_quit_now(self._quit_exit_code)
            return
        self._stop_pet_walk(notify_slot=False)
        duration_ms = dock.begin_exit(on_finished=self._finish_quit_now, on_progress=self._on_shutdown_progress)
        if duration_ms <= 0:
            self._finish_quit_now(self._quit_exit_code)
            return
        self._quit_exiting = True
        self._enter_shutdown_visuals()
        self._quit_fallback_timer = self.set_timer(duration_ms / 1000.0 + 0.6, self._finish_quit_now)

    def _apply_mascot_enabled(self, enabled: bool) -> None:
        if enabled:
            self._mascot_hiding = False
            self._mascot_enabled = True
            if self._persist_prefs:
                try:
                    self._prefs_store.update_mascot(enabled=True)
                except OSError:
                    pass
            if not self._mascot_fits():
                self._sync_mascot_layout(play_entrance=False)
                compat.notify(self, i18n.t("cli.tui.app.mascot_narrow"), severity="warning")
                return
            # 启用提示在停靠区激活之前发送，避免通知反馈打断登场演出。
            compat.notify(
                self, i18n.t("cli.tui.app.mascot_enabled", title=self._mascot_title()), severity="information"
            )
            self._sync_mascot_layout(play_entrance=True)
            return
        self._mascot_enabled = False
        if self._persist_prefs:
            try:
                self._prefs_store.update_mascot(enabled=False)
            except OSError:
                pass
        if self._mascot_hiding:
            self._complete_mascot_hide()
            return
        if self._should_play_mascot_exit():
            dock = self.mascot_dock()
            if dock is not None:
                self._stop_pet_walk(notify_slot=False)
                duration_ms = dock.begin_exit(on_finished=self._complete_mascot_hide)
                if duration_ms > 0:
                    self._mascot_hiding = True
                    return
        self._sync_mascot_layout(play_entrance=False)
        compat.notify(self, i18n.t("cli.tui.app.mascot_disabled"), severity="information")

    def action_interact_mascot(self) -> None:
        """触发当前可见角色装饰点击互动的键位动作。"""
        if self._mascot_slot is None:
            return
        dock = self.mascot_dock()
        if dock is None or not dock.display:
            return
        if self.mascot_pet_mode:
            self._stop_pet_walk(notify_slot=True)
            self._pet_walk_timer_s = 4.0
        dock.interact("click")

    def set_mascot_render_mode(self, mode: str) -> None:
        """设置角色装饰画布渲染方式，按需保存偏好并显示通知提示。

        :param mode: 目标渲染模式，支持 ``auto``、``image``、``block`` 与 ``half``。
        """
        if self._mascot_slot is None:
            return
        self._mascot_render = normalize_render_mode(mode, self._mascot_render)
        if self._persist_prefs:
            try:
                self._prefs_store.update_mascot(render_mode=self._mascot_render)
            except OSError:
                pass
        dock = self.mascot_dock()
        effective = "half"
        for instance in self._all_mascot_docks():
            result = instance.set_render_mode(self._mascot_render)
            if instance is dock:
                effective = result
        if dock is None and self._all_mascot_docks():
            effective = self._all_mascot_docks()[0].effective_render_mode
        if self._mascot_render == "image" and effective != "image":
            compat.notify(
                self,
                i18n.t("cli.tui.app.mascot_render_image_fallback", fallback=self._mascot_render_name(effective)),
                severity="warning",
            )
            return
        if self._mascot_render == "block" and effective != "block" and dock is not None:
            compat.notify(
                self,
                i18n.t("cli.tui.app.mascot_render_block_narrow", width=dock.min_size * 2, height=dock.min_size),
                severity="warning",
            )
            return
        compat.notify(
            self,
            i18n.t("cli.tui.app.mascot_render_switched", mode=self._mascot_render_name(self._mascot_render)),
            severity="information",
        )

    def action_choose_mascot_render(self) -> None:
        """打开角色渲染方式选择弹窗的键位动作。"""
        if self._mascot_slot is None:
            if not self._mascot_slot_resolved:
                self._request_deferred_mascot_load(
                    play_entrance=False,
                    on_ready=self.action_choose_mascot_render,
                    notify_unavailable=True,
                )
                return
            compat.notify(self, i18n.t("cli.tui.app.mascot_unavailable"), severity="warning")
            return
        dock = self.mascot_dock()
        effective = dock.effective_render_mode if dock is not None else "half"
        protocol = dock.graphics_protocol if dock is not None else detect_graphics_protocol()
        protocol_key = (
            f"cli.tui.mascot.render_protocol_{protocol}" if protocol else "cli.tui.mascot.render_protocol_none"
        )
        current_tag = i18n.t("cli.tui.mascot.render_current_tag")
        options: list[tuple[str, str]] = []
        for mode in MASCOT_RENDER_MODES:
            label = i18n.t(f"cli.tui.mascot.render_option_{mode}")
            if mode == self._mascot_render:
                label = f"{label}{current_tag}"
            options.append((mode, label))
        screen = compat.ChoiceScreen(
            title=i18n.t("cli.tui.mascot.render_dialog_title"),
            hint=i18n.t(
                "cli.tui.mascot.render_dialog_hint",
                current=self._mascot_render_name(self._mascot_render),
                effective=self._mascot_render_name(effective),
                protocol=i18n.t(protocol_key),
            ),
            options=options,
            cancel_label=i18n.t("cli.tui.mascot.render_dialog_cancel"),
            id="mascot-render-screen",
        )
        compat.push_screen(self, screen, self._apply_mascot_render_choice)

    def _apply_mascot_render_choice(self, chosen: str | None) -> None:
        if chosen in MASCOT_RENDER_MODES:
            self.set_mascot_render_mode(chosen)

    @property
    def mascot_placement(self) -> str:
        """返回当前角色显示位置模式（``shell``、``page`` 或 ``floating``）。"""
        return self._mascot_placement

    @property
    def mascot_pet_mode(self) -> bool:
        """返回独立浮层当前是否处于底部透明桌宠模式。"""
        return self._mascot_placement == "floating" and self._mascot_float_pet

    def floating_mascot_overlay(self) -> compat.FloatingMascotOverlay | None:
        """返回独立自由浮层控件，未启用品牌角色插槽或尚未挂载时返回 ``None``。"""
        return self._floating_overlay

    def _mascot_placement_name(self, mode: str | None = None) -> str:
        chosen = self._mascot_placement if mode is None else mode
        return i18n.t(f"cli.tui.mascot.placement_name_{chosen}")

    def action_choose_mascot_placement(self) -> None:
        """打开角色显示位置选择弹窗的键位动作。"""
        if self._mascot_slot is None:
            if not self._mascot_slot_resolved:
                self._request_deferred_mascot_load(
                    play_entrance=False,
                    on_ready=self.action_choose_mascot_placement,
                    notify_unavailable=True,
                )
                return
            compat.notify(self, i18n.t("cli.tui.app.mascot_unavailable"), severity="warning")
            return
        current_tag = i18n.t("cli.tui.mascot.render_current_tag")
        shell = self.shell_workspace()
        under_nav = (
            self._mascot_placement == "shell"
            and shell is not None
            and layout_tree.pane_axis_to_peer(shell.tree, "mascot", "nav") == "y"
        )
        is_pet = self.mascot_pet_mode
        choices: tuple[tuple[str, str, bool], ...] = (
            ("sidebar", "cli.tui.mascot.placement_option_sidebar", under_nav),
            ("shell", "cli.tui.mascot.placement_option_shell", self._mascot_placement == "shell" and not under_nav),
            ("page", "cli.tui.mascot.placement_option_page", self._mascot_placement == "page"),
            (
                "floating",
                "cli.tui.mascot.placement_option_floating",
                self._mascot_placement == "floating" and not is_pet,
            ),
            ("pet", "cli.tui.mascot.placement_option_pet", is_pet),
        )
        options = [
            (value, f"{i18n.t(label_key)}{current_tag if is_current else ''}")
            for value, label_key, is_current in choices
        ]
        current_key = "pet" if is_pet else ("sidebar" if under_nav else self._mascot_placement)
        current_label = self._mascot_placement_name(current_key)
        screen = compat.ChoiceScreen(
            title=i18n.t("cli.tui.mascot.placement_dialog_title"),
            hint=i18n.t("cli.tui.mascot.placement_dialog_hint", current=current_label),
            options=options,
            cancel_label=i18n.t("cli.tui.mascot.placement_dialog_cancel"),
            id="mascot-placement-screen",
        )
        compat.push_screen(self, screen, self._apply_mascot_placement_choice)

    def _apply_mascot_placement_choice(self, chosen: str | None) -> None:
        if chosen == "sidebar":
            self.set_mascot_placement("shell", sidebar_bottom=True)
        elif chosen == "pet":
            self.set_mascot_placement("floating", pet_mode=True)
        elif chosen == "floating":
            self.set_mascot_placement("floating", pet_mode=False)
        elif chosen in MASCOT_PLACEMENT_MODES:
            self.set_mascot_placement(chosen)

    def set_mascot_placement(
        self,
        mode: str,
        *,
        sidebar_bottom: bool = False,
        pet_mode: bool = False,
        float_pos: tuple[int, int] | None = None,
        notify_user: bool = True,
    ) -> None:
        """切换角色组件的显示位置模式并同步持久化偏好。

        :param mode: 目标位置模式，支持 ``shell``、``page`` 与 ``floating``。
        :param sidebar_bottom: 切换至 ``shell`` 模式时是否将角色直接停靠在侧边导航栏下方。
        :param pet_mode: 切换至 ``floating`` 模式时是否启用底部透明桌宠模式。
        :param float_pos: 切换至 ``floating`` 模式时的可选屏幕坐标 ``(x, y)``。
        :param notify_user: 是否在界面顶部发送切换结果通知。
        """
        if self._mascot_slot is None:
            return
        if self._mascot_hiding:
            self._complete_mascot_hide()
        chosen = normalize_placement_mode(mode, self._mascot_placement)
        self._mascot_placement = chosen
        next_pet = bool(pet_mode) if chosen == "floating" else False
        if not next_pet:
            self._stop_pet_walk(notify_slot=True)
        self._mascot_float_pet = next_pet
        shell = self.shell_workspace()
        if chosen == "shell":
            self._strip_mascot_from_all_pages(notify=True)
            if shell is not None:
                if sidebar_bottom:
                    nav = shell.pane("nav")
                    nw = int(nav.region.width) if nav is not None and nav.region.width > 0 else NAV_WIDTH
                    nh = int(nav.region.height) if nav is not None and nav.region.height > 0 else int(self.size.height)
                    ratio = mascot_split_ratio(nw, nh, "bottom")
                    shell.insert_external_pane("mascot", "nav", "bottom", ratio=ratio, notify=True)
                elif not shell.has_pane_in_tree("mascot"):
                    shell.insert_external_pane("mascot", "content", "right", ratio=0.74, notify=True)
                elif layout_tree.pane_axis_to_peer(shell.tree, "mascot", "nav") == "y":
                    shell.move_pane("mascot", "content", "right", ratio=0.74)
        elif chosen == "floating":
            sw, sh = max(1, int(self.size.width)), max(1, int(self.size.height))
            if next_pet:
                target_x = float_pos[0] if float_pos is not None else self._mascot_float_x
                fx, fy, fw, fh = clamp_pet_geometry(
                    sw, sh, target_x, self._mascot_float_width, self._mascot_float_height
                )
                self._mascot_float_x, self._mascot_float_y = fx, fy
                self._mascot_float_width, self._mascot_float_height = fw, fh
                self._pet_walk_state = "resting"
                self._pet_walk_pos_x = float(fx)
                self._pet_walk_timer_s = 2.0
            elif float_pos is not None:
                fx, fy, fw, fh = clamp_float_geometry(
                    sw,
                    sh,
                    float_pos[0],
                    float_pos[1],
                    self._mascot_float_width,
                    self._mascot_float_height,
                )
                self._mascot_float_x, self._mascot_float_y = fx, fy
                self._mascot_float_width, self._mascot_float_height = fw, fh
        self._persist_mascot_placement()
        self._sync_mascot_layout(play_entrance=False)
        if notify_user:
            label_key = "pet" if next_pet else ("sidebar" if (chosen == "shell" and sidebar_bottom) else chosen)
            label = self._mascot_placement_name(label_key)
            compat.notify(
                self,
                i18n.t("cli.tui.app.mascot_placement_switched", mode=label),
                severity="information",
            )

    def _persist_mascot_placement(self) -> None:
        if not self._persist_prefs:
            return
        try:
            self._prefs_store.update_mascot(
                placement=self._mascot_placement,
                float_x=self._mascot_float_x,
                float_y=self._mascot_float_y,
                float_width=self._mascot_float_width,
                float_height=self._mascot_float_height,
                float_pet=self._mascot_float_pet,
            )
        except OSError:
            return

    def action_reset_layout(self) -> None:
        """将主工作区、各页内容框与角色位置恢复为默认布局的键位动作。"""
        shell = self.shell_workspace()
        if shell is not None:
            shell.reset_layout(notify=False)
        if self._mascot_hiding:
            self._complete_mascot_hide()
        self._stop_pet_walk(notify_slot=True)
        self._mascot_width = 0
        self._mascot_placement = "shell"
        self._mascot_float_x = -1
        self._mascot_float_y = -1
        self._mascot_float_width = DEFAULT_FLOAT_WIDTH
        self._mascot_float_height = DEFAULT_FLOAT_HEIGHT
        self._mascot_float_pet = False
        self._strip_mascot_from_all_pages(notify=True)
        page = self._mounted_page(self.active_page)
        if page is not None and self._is_page_ready(page):
            for workspace in page.query(compat.DockWorkspace):
                workspace.reset_layout(notify=False)
                self.save_workspace_layout(workspace.workspace_id, workspace.default_tree, workspace.default_tree)
        if shell is not None:
            self.save_workspace_layout(shell.workspace_id, shell.default_tree, shell.default_tree)
        if self._persist_prefs:
            try:
                self._prefs_store.update_mascot(
                    width=0,
                    height=0,
                    placement="shell",
                    float_x=-1,
                    float_y=-1,
                    float_width=DEFAULT_FLOAT_WIDTH,
                    float_height=DEFAULT_FLOAT_HEIGHT,
                    float_pet=False,
                )
            except OSError:
                pass
        self._sync_mascot_layout(play_entrance=False)
        compat.notify(self, i18n.t("cli.tui.app.layout_reset"), severity="information")

    def shell_workspace(self) -> compat.DockWorkspace | None:
        """返回主工作区内容框容器，尚未挂载时返回 ``None``。"""
        try:
            return self.query_one("#shell", compat.DockWorkspace)
        except Exception:  # noqa: BLE001 - 主工作区尚未挂载时返回空值。
            return None

    def _active_page_workspace(self) -> compat.DockWorkspace | None:
        page = self._mounted_page(self.active_page)
        if page is None or not self._is_page_ready(page):
            return None
        for workspace in page.query(compat.DockWorkspace):
            return workspace
        return None

    def _workspace_by_id(self, workspace_id: str) -> compat.DockWorkspace | None:
        if workspace_id == "shell":
            return self.shell_workspace()
        for page in list(self._pages.values()):
            if not self._is_page_ready(page):
                continue
            for workspace in page.query(compat.DockWorkspace):
                if workspace.workspace_id == workspace_id:
                    return workspace
        return None

    def mascot_host_workspace(self) -> compat.DockWorkspace | None:
        """返回当前容纳角色内容框的工作区容器，处于独立自由浮层模式时返回 ``None``。"""
        if self._mascot_slot is None or self._mascot_placement == "floating":
            return None
        if self._mascot_placement == "page":
            return self._active_page_workspace()
        return self.shell_workspace()

    def portable_drop_workspaces(self) -> tuple[compat.DockWorkspace | None, compat.DockWorkspace | None]:
        """返回跨工作区拖拽时的主工作区与当前活跃页面内部工作区。"""
        return self.shell_workspace(), self._active_page_workspace()

    def portable_split_ratio(
        self,
        pane_id: str,
        width: int,
        height: int,
        zone: layout_tree.DropZone,
    ) -> float | None:
        """为可跨区停靠的内容框计算接近正方形的初始分割比例。"""
        if pane_id != "mascot":
            return None
        return mascot_split_ratio(width, height, zone)

    def _provider_for_page(self, page_key: str) -> slots.MascotSlotProvider:
        assert self._mascot_slot is not None
        existing = self._page_mascot_providers.get(page_key)
        if existing is not None:
            return existing
        if not self._mascot_provider_injected:
            seed = (sum(ord(ch) for ch in page_key) * 31) % 997 + 17
            created = slots.load_mascot_slot(seed=seed)
            provider = created if created is not None else self._mascot_slot
        elif not self._page_mascot_providers:
            # 注入单个插槽提供方用于测试时，首个激活页面复用该实例，其余页面优先创建独立实例。
            provider = self._mascot_slot
        else:
            seed = (sum(ord(ch) for ch in page_key) * 31) % 997 + 17
            created = slots.load_mascot_slot(seed=seed)
            provider = (
                created if (created is not None and type(created) is type(self._mascot_slot)) else self._mascot_slot
            )
        self._page_mascot_providers[page_key] = provider
        return provider

    def _build_mascot_pane(
        self,
        *,
        manual_layout: bool,
        page_key: str | None = None,
    ) -> tuple[compat.DockPane, MascotDock]:
        assert self._mascot_slot is not None
        provider = self._mascot_slot if page_key is None else self._provider_for_page(page_key)
        pane_id_attr = "pane-mascot" if page_key is None else f"pane-mascot-{page_key}"
        dock_id_attr = "mascot-dock" if page_key is None else f"mascot-dock-{page_key}"
        title_id_attr = "mascot-title" if page_key is None else f"mascot-title-{page_key}"
        stage_id_attr = "mascot-stage" if page_key is None else f"mascot-stage-{page_key}"
        canvas_id_attr = "mascot-canvas" if page_key is None else f"mascot-canvas-{page_key}"
        pane_holder: list[compat.DockPane] = []

        def _sync_title(title: str) -> None:
            if pane_holder:
                pane_holder[0].set_title(title)

        poll_cb = self._active_page_context if page_key is None else (lambda key=page_key: self._page_context_for(key))
        dock = MascotDock(
            provider,
            initial_size=self._mascot_initial_size,
            render_mode=self._mascot_render,
            manual_layout=manual_layout,
            on_title_changed=_sync_title,
            on_open_render_menu=self.action_choose_mascot_render,
            on_open_placement_menu=self.action_choose_mascot_placement,
            on_size_step=self._on_mascot_size_step,
            on_escape=self.focus_active_page,
            on_poll_page_context=poll_cb,
            stage_id=stage_id_attr,
            canvas_id=canvas_id_attr,
            id=dock_id_attr,
        )
        pane_mascot = compat.DockPane(
            "mascot",
            dock.header_text,
            min_width=MIN_DOCK_WIDTH,
            min_height=MIN_STAGE_HEIGHT,
            portable=True,
            title_id=title_id_attr,
            actions=(("mascot-close", i18n.t("cli.tui.mascot.action_close")),),
            on_action=self._on_mascot_header_action,
            id=pane_id_attr,
            classes="mascot-pane",
        )
        pane_holder.append(pane_mascot)
        return pane_mascot, dock

    def _build_floating_mascot(self) -> tuple[compat.FloatingMascotOverlay, MascotDock]:
        assert self._mascot_slot is not None
        overlay_holder: list[compat.FloatingMascotOverlay] = []

        def _sync_title(title: str) -> None:
            if overlay_holder:
                overlay_holder[0].set_title(title)

        dock = MascotDock(
            self._mascot_slot,
            initial_size=self._mascot_initial_size,
            render_mode=self._mascot_render,
            manual_layout=False,
            floating=True,
            transparent_bg=self._mascot_float_pet,
            on_title_changed=_sync_title,
            on_open_render_menu=self.action_choose_mascot_render,
            on_open_placement_menu=self.action_choose_mascot_placement,
            on_size_step=self._on_mascot_size_step,
            on_escape=self.focus_active_page,
            on_poll_page_context=self._active_page_context,
            on_tick_step=self._on_floating_tick_step,
            stage_id="mascot-stage-floating",
            canvas_id="mascot-canvas-floating",
            id="mascot-dock-floating",
        )
        overlay = compat.FloatingMascotOverlay(
            dock.header_text,
            close_label=i18n.t("cli.tui.mascot.action_close"),
            on_close=self._on_close_mascot,
            on_clamp_geometry=self._clamp_floating_geometry,
            on_geometry_changed=self._on_floating_geometry_changed,
            on_drag_probe=self._probe_floating_drop,
            on_dock_drop=self.dock_floating_mascot,
            on_check_bottom_pet=self._check_bottom_pet_zone,
            on_pet_mode_changed=self._on_floating_pet_mode_changed,
            on_pet_click=self._on_pet_click,
            on_pet_drag_start=self._on_pet_drag_start,
            on_pet_drag_end=self._on_pet_drag_end,
            on_transparent_preview=self._on_floating_transparent_preview,
            id="mascot-float",
        )
        overlay_holder.append(overlay)
        return overlay, dock

    def _clamp_floating_geometry(self, x: int, y: int, width: int, height: int) -> tuple[int, int, int, int]:
        sw = max(1, int(self.size.width))
        sh = max(1, int(self.size.height))
        if self._mascot_float_pet and self._floating_overlay is not None and not self._floating_overlay.is_interacting:
            return clamp_pet_geometry(sw, sh, x, width, height)
        return clamp_float_geometry(sw, sh, x, y, width, height)

    def _check_bottom_pet_zone(self, fx: int, fy: int, fw: int, fh: int, sx: int, sy: int) -> bool:
        del fx, fw, sx
        sh = max(1, int(self.size.height))
        floor_y = pet_floor_y(sh, fh)
        return fy >= floor_y or sy >= max(1, sh - 2)

    def _on_floating_transparent_preview(self, active: bool) -> None:
        if self._floating_dock is not None:
            self._floating_dock.set_transparent_bg(active)

    def _on_floating_pet_mode_changed(self, active: bool, x: int, y: int, width: int, height: int) -> None:
        sw = max(1, int(self.size.width))
        sh = max(1, int(self.size.height))
        self._mascot_float_pet = bool(active)
        if self._mascot_float_pet:
            fx, fy, fw, fh = clamp_pet_geometry(sw, sh, x, width, height)
            self._mascot_float_x, self._mascot_float_y = fx, fy
            self._mascot_float_width, self._mascot_float_height = fw, fh
            self._pet_walk_state = "resting"
            self._pet_walk_pos_x = float(fx)
            self._pet_walk_timer_s = 1.6
        else:
            self._stop_pet_walk(notify_slot=True)
            fx, fy, fw, fh = clamp_float_geometry(sw, sh, x, y, width, height)
            self._mascot_float_x, self._mascot_float_y = fx, fy
            self._mascot_float_width, self._mascot_float_height = fw, fh
        self._persist_mascot_placement()
        self._sync_mascot_layout(play_entrance=False)

    def _on_pet_click(self, is_double: bool) -> None:
        if self._floating_dock is None:
            return
        self._stop_pet_walk(notify_slot=True)
        self._pet_walk_timer_s = 9.0 if is_double else 4.0
        self._floating_dock.interact("double_click" if is_double else "click")

    def _on_pet_drag_start(self) -> None:
        self._stop_pet_walk(notify_slot=True)
        if self._floating_dock is not None:
            self._floating_dock.handle_event("drag_start")

    def _on_pet_drag_end(self) -> None:
        self._pet_walk_pos_x = float(self._mascot_float_x)
        self._pet_walk_timer_s = 2.0
        if self._floating_dock is not None:
            self._floating_dock.handle_event("drag_end")

    def _stop_pet_walk(self, *, notify_slot: bool) -> None:
        was_walking = self._pet_walk_state == "walking"
        self._pet_walk_state = "resting"
        self._pet_walk_lead_s = 0.0
        if notify_slot and was_walking and self._floating_dock is not None:
            self._floating_dock.handle_event("pet_stop", {"facing": "front"})

    def _on_floating_tick_step(self, dt_s: float, mood: str) -> None:
        self.advance_pet_walk(dt_s, mood=mood)

    def _is_pet_busy_mood(self, mood: str) -> bool:
        dock = self._floating_dock
        if dock is not None and (dock.is_exiting or bool(getattr(dock.provider, "is_busy", False))):
            return True
        return bool(mood and mood not in ("idle", "walk"))

    def advance_pet_walk(self, dt_s: float, *, mood: str = "idle") -> bool:
        """推进底部透明桌宠的自主漫步状态机并在移动时更新浮层横坐标。

        :param dt_s: 距上一帧的时间步长，单位为秒。
        :param mood: 角色当前情绪或场景状态。
        :return: 该次步进是否发生了浮层横坐标位移。
        """
        step_s = max(0.0, float(dt_s))
        if step_s <= 0.0 or not self.mascot_pet_mode:
            return False
        overlay = self._floating_overlay
        dock = self._floating_dock
        if overlay is None or dock is None or not overlay.display or overlay.is_interacting:
            return False
        try:
            if self.screen is not self.screen_stack[0]:
                return False
        except Exception:  # noqa: BLE001 - 屏幕栈尚未就绪时跳过漫步更新。
            return False
        provider_walking = getattr(dock.provider, "is_pet_walking", None)
        if self._is_pet_busy_mood(mood) or (self._pet_walk_state == "walking" and provider_walking is False):
            if self._pet_walk_state == "walking":
                self._stop_pet_walk(notify_slot=False)
                self._pet_walk_timer_s = self._pet_rng.uniform(2.5, 4.5)
            return False

        sw = max(1, int(self.size.width))
        sh = max(1, int(self.size.height))
        fw = self._mascot_float_width
        fh = self._mascot_float_height
        max_x = max(0, sw - fw)
        if max_x < 6:
            if self._pet_walk_state == "walking":
                self._stop_pet_walk(notify_slot=True)
            self._pet_walk_timer_s = 3.0
            return False

        if self._pet_walk_state == "resting":
            self._pet_walk_timer_s -= step_s
            if self._pet_walk_timer_s > 0.0:
                return False
            curr_x = max(0, min(max_x, int(self._mascot_float_x)))
            left_span = curr_x
            right_span = max_x - curr_x
            if left_span < 8 and right_span < 8:
                self._pet_walk_timer_s = 3.0
                return False
            if left_span < 8:
                direction = 1
            elif right_span < 8:
                direction = -1
            elif curr_x < max_x * 0.25:
                direction = 1
            elif curr_x > max_x * 0.75:
                direction = -1
            else:
                direction = self._pet_rng.choice((-1, 1))
            span = right_span if direction > 0 else left_span
            stride = self._pet_rng.randint(8, max(8, min(42, span)))
            self._pet_walk_dir = direction
            self._pet_walk_target_x = max(0, min(max_x, curr_x + direction * stride))
            self._pet_walk_pos_x = float(curr_x)
            self._pet_walk_state = "walking"
            self._pet_walk_lead_s = _PET_TURN_LEAD_SECONDS
            dock.handle_event("pet_walk", {"direction": "right" if direction > 0 else "left"})
            return False

        if self._pet_walk_lead_s > 0.0:
            self._pet_walk_lead_s = max(0.0, self._pet_walk_lead_s - step_s)
            return False

        self._pet_walk_pos_x += self._pet_walk_dir * _PET_WALK_SPEED_COLS * step_s
        arrived = (self._pet_walk_dir > 0 and self._pet_walk_pos_x >= self._pet_walk_target_x) or (
            self._pet_walk_dir < 0 and self._pet_walk_pos_x <= self._pet_walk_target_x
        )
        raw_x = self._pet_walk_target_x if arrived else round(self._pet_walk_pos_x)
        next_x = max(0, min(max_x, int(raw_x)))
        if next_x == 0 and self._pet_walk_dir < 0:
            arrived = True
        elif next_x == max_x and self._pet_walk_dir > 0:
            arrived = True

        moved = next_x != self._mascot_float_x
        if moved:
            fx, fy, fw, fh = overlay.apply_geometry(next_x, pet_floor_y(sh, fh), fw, fh)
            self._mascot_float_x, self._mascot_float_y = fx, fy
        if arrived:
            self._stop_pet_walk(notify_slot=True)
            self._pet_walk_timer_s = self._pet_rng.uniform(3.0, 6.5)
            self._persist_mascot_placement()
        return moved

    def _on_floating_geometry_changed(self, x: int, y: int, width: int, height: int) -> None:
        if self._mascot_float_pet:
            sw = max(1, int(self.size.width))
            sh = max(1, int(self.size.height))
            fx, fy, fw, fh = clamp_pet_geometry(sw, sh, x, width, height)
            if self._floating_overlay is not None:
                fx, fy, fw, fh = self._floating_overlay.apply_geometry(fx, fy, fw, fh)
            self._mascot_float_x, self._mascot_float_y = fx, fy
            self._mascot_float_width, self._mascot_float_height = fw, fh
            self._pet_walk_pos_x = float(fx)
        else:
            self._mascot_float_x = int(x)
            self._mascot_float_y = int(y)
            self._mascot_float_width = int(width)
            self._mascot_float_height = int(height)
        self._persist_mascot_placement()

    def _probe_floating_drop(
        self,
        screen_x: int,
        screen_y: int,
    ) -> tuple[compat.DockWorkspace, str, layout_tree.DropZone, layout_tree.Rect] | None:
        shell = self.shell_workspace()
        if shell is None:
            return None
        return shell.resolve_floating_drop("mascot", screen_x, screen_y)

    def _schedule_page_mascot_mount(self, page_key: str, *, play_entrance: bool = False) -> None:
        if self._mascot_slot is None:
            return
        seq = self._page_mascot_mount_seq.get(page_key, 0) + 1
        self._page_mascot_mount_seq[page_key] = seq
        self.call_later(self._mount_page_mascot, page_key, seq, play_entrance)

    async def _mount_page_mascot(self, page_key: str, seq: int, play_entrance: bool) -> None:
        if (
            seq != self._page_mascot_mount_seq.get(page_key)
            or self._mascot_slot is None
            or not compat.mounted(self)
            or self._mascot_placement != "page"
        ):
            return
        if self._mascot_mount_lock is None:
            self._mascot_mount_lock = asyncio.Lock()
        async with self._mascot_mount_lock:
            if (
                seq != self._page_mascot_mount_seq.get(page_key)
                or self._mascot_slot is None
                or not compat.mounted(self)
                or self._mascot_placement != "page"
            ):
                return
            page_ws = self._workspace_by_id(f"page-{page_key}")
            if page_ws is None or not compat.mounted(page_ws):
                return
            existing = page_ws.pane("mascot")
            if existing is not None:
                dock = existing.query_one(MascotDock)
                self._page_mascot_panes[page_key] = (existing, dock)
                self._sync_mascot_layout(play_entrance=play_entrance)
                return
            pane_mascot, dock = self._build_mascot_pane(manual_layout=True, page_key=page_key)
            pane_mascot.display = False
            dock.display = False
            await page_ws.mount(pane_mascot)
            await pane_mascot.mount(dock)
            self._page_mascot_panes[page_key] = (pane_mascot, dock)
            self._sync_mascot_layout(play_entrance=play_entrance)

    def _strip_mascot_from_all_pages(self, *, notify: bool) -> None:
        for key, _, _ in PAGES:
            ws = self._workspace_by_id(f"page-{key}")
            if ws is not None:
                ws.remove_external_pane("mascot", notify=notify)
                ws.set_pane_visible("mascot", False)
            entry = self._page_mascot_panes.get(key)
            if entry is not None:
                pane, dock = entry
                if pane.header is not None:
                    pane.header._finish_drag(pane.header._origin_x, pane.header._origin_y, commit=False)
                dock.set_active(False)
                dock.display = False
                pane.display = False
        if notify and self._persist_prefs:
            try:
                saved = self._prefs_store.load().layouts
                for ws_id, raw in list(saved.items()):
                    if not ws_id.startswith("page-"):
                        continue
                    # 清除已保存布局中未挂载页面残留的 mascot 节点，防止外层模式下切换页面时重新显示页内角色。
                    if isinstance(raw, Mapping) and "mascot" in str(raw):
                        self._prefs_store.update_layout(ws_id, None)
            except OSError:
                pass

    def _ensure_page_mascot_tree(self, page_ws: compat.DockWorkspace) -> None:
        if page_ws.has_pane_in_tree("mascot"):
            return
        width = int(page_ws.region.width) if page_ws.region.width > 0 else max(60, int(self.size.width) - NAV_WIDTH)
        height = int(page_ws.region.height) if page_ws.region.height > 0 else max(18, int(self.size.height) - 4)
        ratio = mascot_split_ratio(width, height, "root_right")
        page_ws.insert_external_pane("mascot", "", "root_right", ratio=ratio, notify=False)

    def _release_page_mascot_drag(self, page_key: str) -> None:
        entry = self._page_mascot_panes.get(page_key)
        if entry is None:
            return
        pane, _ = entry
        if pane.header is not None:
            pane.header._finish_drag(pane.header._origin_x, pane.header._origin_y, commit=False)

    def _drop_ratio(
        self,
        pane_id: str,
        target_ws: compat.DockWorkspace,
        target_id: str,
        zone: layout_tree.DropZone,
    ) -> float | None:
        if zone in layout_tree.ROOT_DROP_ZONES:
            width, height = int(target_ws.region.width), int(target_ws.region.height)
        else:
            pane = target_ws.pane(target_id)
            width = int(pane.region.width) if pane is not None else int(target_ws.region.width)
            height = int(pane.region.height) if pane is not None else int(target_ws.region.height)
        return self.portable_split_ratio(pane_id, width, height, zone)

    def transfer_portable_pane(
        self,
        pane_id: str,
        source_ws: compat.DockWorkspace,
        target_ws: compat.DockWorkspace,
        target_id: str,
        zone: layout_tree.DropZone,
    ) -> bool:
        """将可跨区停靠的内容框在主工作区与页面内部工作区之间转移并更新布局树与位置模式。"""
        if pane_id != "mascot" or self._mascot_slot is None:
            return False
        shell = self.shell_workspace()
        if shell is None:
            return False
        ratio = self._drop_ratio(pane_id, target_ws, target_id, zone)

        if target_ws is shell:
            self._mascot_placement = "shell"
            self._strip_mascot_from_all_pages(notify=True)
            shell.insert_external_pane(pane_id, target_id, zone, ratio=ratio, notify=True)
            self._persist_mascot_placement()
            self._sync_mascot_layout(play_entrance=False)
            return True

        self._mascot_placement = "page"
        if source_ws is not shell and source_ws is not target_ws:
            source_ws.remove_external_pane(pane_id, notify=True)
        target_ws.insert_external_pane(pane_id, target_id, zone, ratio=ratio, notify=True)
        shell.set_pane_visible(pane_id, False)
        self._persist_mascot_placement()
        self._sync_mascot_layout(play_entrance=False)
        return True

    def detach_portable_pane(self, pane_id: str, screen_x: int, screen_y: int) -> bool:
        """将已停靠的角色内容框脱离平铺布局框架，在指针位置切换为独立自由浮层。"""
        if pane_id != "mascot" or self._mascot_slot is None:
            return False
        self._mascot_placement = "floating"
        self._mascot_float_pet = False
        self._stop_pet_walk(notify_slot=True)
        sw = max(1, int(self.size.width))
        sh = max(1, int(self.size.height))
        fx, fy, fw, fh = clamp_float_geometry(
            sw,
            sh,
            int(screen_x) - self._mascot_float_width // 2,
            int(screen_y),
            self._mascot_float_width,
            self._mascot_float_height,
        )
        self._mascot_float_x, self._mascot_float_y = fx, fy
        self._mascot_float_width, self._mascot_float_height = fw, fh
        self._persist_mascot_placement()
        self._sync_mascot_layout(play_entrance=False)
        return True

    def dock_floating_mascot(
        self,
        target_ws: compat.DockWorkspace,
        target_id: str,
        zone: layout_tree.DropZone,
    ) -> None:
        """将独立自由浮层吸附停靠至外层主工作区或活跃页面内部工作区。"""
        shell = self.shell_workspace()
        if shell is None or self._mascot_slot is None:
            return
        self._stop_pet_walk(notify_slot=True)
        self._mascot_float_pet = False
        ratio = self._drop_ratio("mascot", target_ws, target_id, zone)
        if target_ws is shell:
            self._mascot_placement = "shell"
            self._strip_mascot_from_all_pages(notify=True)
            shell.insert_external_pane("mascot", target_id, zone, ratio=ratio, notify=True)
        else:
            self._mascot_placement = "page"
            target_ws.insert_external_pane("mascot", target_id, zone, ratio=ratio, notify=True)
            shell.set_pane_visible("mascot", False)
        self._persist_mascot_placement()
        self._sync_mascot_layout(play_entrance=False)

    def load_workspace_layout(
        self,
        workspace_id: str,
        valid_ids: AbstractSet[str],
    ) -> layout_tree.DockNode | None:
        """从本机偏好读取并校验指定工作区的内容框布局树。

        :param workspace_id: 工作区或页面标识。
        :param valid_ids: 该工作区允许的内容框标识集合。
        :return: 校验通过的布局树，无自定义布局或本机偏好被隔离时返回 ``None``。
        """
        if self._host_prefs_isolated:
            return None
        try:
            raw = self._prefs_store.load().layouts.get(workspace_id)
        except OSError:
            return None
        if raw is None:
            return None
        optional_ids = frozenset({"mascot"}) if workspace_id.startswith("page-") else frozenset()
        parsed = layout_tree.deserialize_tree(raw, valid_ids, optional_ids=optional_ids)
        if parsed is None:
            return None
        if self._mascot_slot is None and "mascot" in layout_tree.collect_leaf_ids(parsed):
            return layout_tree.remove_pane(parsed, "mascot")
        return parsed

    def save_workspace_layout(
        self,
        workspace_id: str,
        tree: layout_tree.DockNode,
        default_tree: layout_tree.DockNode,
    ) -> None:
        """保存或清除指定工作区的内容框布局树。

        :param workspace_id: 工作区或页面标识。
        :param tree: 当前布局树。
        :param default_tree: 默认布局树，与当前树相同时清除自定义记录。
        """
        if not self._persist_prefs:
            return
        payload = None if tree == default_tree else layout_tree.serialize_tree(tree)
        try:
            self._prefs_store.update_layout(workspace_id, payload)
        except OSError:
            return

    def _default_shell_tree(self) -> layout_tree.DockNode:
        if self._mascot_slot is None:
            return layout_tree.DockSplit(
                "shell-nav",
                "x",
                0.16,
                layout_tree.DockLeaf("nav"),
                layout_tree.DockLeaf("content"),
                fixed_first=NAV_WIDTH,
            )
        return layout_tree.DockSplit(
            "shell-nav",
            "x",
            0.16,
            layout_tree.DockLeaf("nav"),
            layout_tree.DockSplit(
                "shell-main",
                "x",
                0.74,
                layout_tree.DockLeaf("content"),
                layout_tree.DockLeaf("mascot"),
            ),
            fixed_first=NAV_WIDTH,
        )

    def _initial_shell_tree(self) -> layout_tree.DockNode:
        default_tree = self._default_shell_tree()
        valid_ids = {"nav", "content", "mascot"} if self._mascot_slot is not None else {"nav", "content"}
        if self._mascot_slot is not None and self._mascot_size_arg is not None:
            return layout_tree.DockSplit(
                "shell-nav",
                "x",
                0.16,
                layout_tree.DockLeaf("nav"),
                layout_tree.DockSplit(
                    "shell-main",
                    "x",
                    0.74,
                    layout_tree.DockLeaf("content"),
                    layout_tree.DockLeaf("mascot"),
                    fixed_second=self._mascot_width,
                ),
                fixed_first=NAV_WIDTH,
            )
        saved = self.load_workspace_layout("shell", valid_ids)
        if saved is not None:
            return saved
        if self._mascot_slot is not None and self._mascot_width > 0:
            return layout_tree.DockSplit(
                "shell-nav",
                "x",
                0.16,
                layout_tree.DockLeaf("nav"),
                layout_tree.DockSplit(
                    "shell-main",
                    "x",
                    0.74,
                    layout_tree.DockLeaf("content"),
                    layout_tree.DockLeaf("mascot"),
                    fixed_second=self._mascot_width,
                ),
                fixed_first=NAV_WIDTH,
            )
        return default_tree

    def emit_slot_event(self, kind: str, payload: Mapping[str, Any] | None = None) -> None:
        """向当前可见的角色装饰插槽派发界面事件。

        :param kind: 事件类型标识。
        :param payload: 可选事件数据。
        """
        if self._mascot_slot is None:
            return
        dock = self.mascot_dock()
        if dock is None or not dock.display:
            return
        dock.handle_event(kind, payload)
        if self.mascot_pet_mode and self._pet_walk_state == "walking":
            provider_walking = getattr(dock.provider, "is_pet_walking", None)
            if provider_walking is False or self._is_pet_busy_mood(dock.mood):
                self._stop_pet_walk(notify_slot=False)
                self._pet_walk_timer_s = self._pet_rng.uniform(2.5, 4.5)

    def _all_mascot_docks(self) -> list[MascotDock]:
        docks: list[MascotDock] = []
        if self._shell_mascot_dock is not None and compat.mounted(self._shell_mascot_dock):
            docks.append(self._shell_mascot_dock)
        if self._floating_dock is not None and compat.mounted(self._floating_dock):
            docks.append(self._floating_dock)
        for _, dock in self._page_mascot_panes.values():
            if compat.mounted(dock):
                docks.append(dock)
        return docks

    def mascot_dock(self) -> MascotDock | None:
        """返回当前激活的角色装饰控件，未安装插槽或尚未挂载时返回 ``None``。"""
        if self._mascot_slot is None:
            return None
        if self._mascot_placement == "floating":
            return (
                self._floating_dock
                if (self._floating_dock is not None and compat.mounted(self._floating_dock))
                else None
            )
        if self._mascot_placement == "page":
            entry = self._page_mascot_panes.get(self.active_page)
            if entry is not None and compat.mounted(entry[1]):
                return entry[1]
            return None
        if self._shell_mascot_dock is not None and compat.mounted(self._shell_mascot_dock):
            return self._shell_mascot_dock
        try:
            return self.query_one("#mascot-dock", MascotDock)
        except Exception:  # noqa: BLE001 - 停靠区未挂载时返回空值。
            return None

    def _isolate_host_prefs(self) -> None:
        # 未明确传入偏好存储的无界面测试隔离本机偏好文件，避免本机偏好影响测试结果或被写入。
        if self._explicit_prefs_store:
            return
        self._host_prefs_isolated = True
        self._persist_prefs = False
        self._mascot_enabled = True if self._mascot_enabled_arg is None else bool(self._mascot_enabled_arg)
        self._mascot_render = "auto" if self._mascot_render_arg is None else self._mascot_render_arg
        self._mascot_placement = "shell" if self._mascot_placement_arg is None else self._mascot_placement_arg
        self._mascot_float_x = -1
        self._mascot_float_y = -1
        self._mascot_float_width = DEFAULT_FLOAT_WIDTH
        self._mascot_float_height = DEFAULT_FLOAT_HEIGHT
        self._mascot_float_pet = False if self._mascot_pet_arg is None else bool(self._mascot_pet_arg)
        if self._mascot_size_arg is None:
            self._mascot_width = 0

    def _is_mascot_default_side_by_side(self) -> bool:
        if self._mascot_placement != "shell":
            return False
        if self._mascot_width > 0 or self._mascot_size_arg is not None:
            return False
        shell = self.shell_workspace()
        if shell is None:
            return True
        if shell.is_custom_layout:
            return False
        return layout_tree.pane_axis_to_peer(shell.tree, "mascot", "content") == "x"

    def _mascot_fits(self, width: int | None = None, height: int | None = None) -> bool:
        term_width = int(self.size.width if width is None else width)
        term_height = int(self.size.height if height is None else height)
        if self._mascot_placement == "floating":
            return term_width >= MIN_DOCK_WIDTH + 6 and term_height >= MIN_TERM_HEIGHT
        if self._mascot_placement == "page":
            return term_width >= 72 and term_height >= MIN_TERM_HEIGHT
        if term_width < MIN_TERM_WIDTH or term_height < MIN_TERM_HEIGHT:
            return False
        if not self._is_mascot_default_side_by_side():
            return True
        content_floor = auto_content_min_width(self.active_page)
        # 主工作区包含导航与主内容两侧 2 条分隔条，为宽表与多栏页面保留完整内容宽度。
        available = term_width - NAV_WIDTH - SPLITTER_WIDTH * 2 - content_floor
        return available >= MIN_DOCK_WIDTH

    def _mascot_title(self) -> str:
        descriptor = getattr(self._mascot_slot, "descriptor", None)
        return str(
            getattr(descriptor, "title", "")
            or getattr(descriptor, "provider_id", "")
            or i18n.t("cli.tui.mascot.default_title")
        )

    def _page_context_for(self, page_key: str) -> dict[str, Any] | None:
        page = self._mounted_page(page_key)
        if page is None or not self._is_page_ready(page):
            return None
        return collect_page_context(page_key, page)

    def _active_page_context(self) -> dict[str, Any] | None:
        return self._page_context_for(self.active_page)

    def _mascot_render_name(self, mode: str | None = None) -> str:
        chosen = self._mascot_render if mode is None else mode
        return i18n.t(f"cli.tui.mascot.render_name_{chosen}")

    def _on_mascot_header_action(self, action_id: str) -> None:
        if action_id == "mascot-close":
            self._on_close_mascot()

    def _sync_content_pane_title(self, page_key: str) -> None:
        shell = self.shell_workspace()
        if shell is None:
            return
        pane = shell.pane("content")
        if pane is not None:
            pane.set_title(i18n.t(self._page_title_key(page_key)))

    def _pause_hidden_page_mascots(self, *, keep_page: str | None = None) -> None:
        for key, (pane, dock) in list(self._page_mascot_panes.items()):
            if key == keep_page:
                continue
            dock.set_active(False)
            if self._mascot_placement != "page":
                dock.display = False
                pane.display = False
                ws = self._workspace_by_id(f"page-{key}")
                if ws is not None:
                    ws.set_pane_visible("mascot", False)

    def _sync_mascot_layout(
        self,
        *,
        play_entrance: bool = False,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        if self._mascot_slot is None:
            return
        shell = self.shell_workspace()
        if shell is None:
            return
        term_width = int(self.size.width if width is None else width)
        term_height = int(self.size.height if height is None else height)
        fits = self._mascot_fits(term_width, term_height)
        if not fits:
            if self._quit_exiting:
                self._finish_quit_now()
                return
            if self._mascot_hiding:
                self._mascot_hiding = False
        visible = (self._mascot_enabled or self._mascot_hiding or self._quit_exiting) and fits
        shell_dock = self._shell_mascot_dock
        float_overlay = self._floating_overlay
        float_dock = self._floating_dock

        if self._mascot_placement == "floating":
            self._mascot_host_workspace_id = "floating"
            shell.set_class(False, "-mascot-open")
            shell.set_pane_visible("mascot", False)
            if shell_dock is not None:
                shell_dock.display = False
                shell_dock.set_active(False)
            self._pause_hidden_page_mascots(keep_page=None)
            if float_overlay is not None and float_dock is not None:
                is_pet = self._mascot_float_pet
                float_overlay.set_pet_mode(is_pet)
                float_dock.set_transparent_bg(is_pet)
                if is_pet != self._pet_slot_notified:
                    self._pet_slot_notified = is_pet
                    float_dock.handle_event("pet_mode", {"active": is_pet})
                float_overlay.display = visible
                float_dock.display = visible
                if visible:
                    if is_pet:
                        fx, fy, fw, fh = clamp_pet_geometry(
                            term_width,
                            term_height,
                            self._mascot_float_x,
                            self._mascot_float_width,
                            self._mascot_float_height,
                        )
                    else:
                        fx, fy, fw, fh = clamp_float_geometry(
                            term_width,
                            term_height,
                            self._mascot_float_x,
                            self._mascot_float_y,
                            self._mascot_float_width,
                            self._mascot_float_height,
                        )
                    fx, fy, fw, fh = float_overlay.apply_geometry(fx, fy, fw, fh)
                    self._mascot_float_x, self._mascot_float_y = fx, fy
                    self._mascot_float_width, self._mascot_float_height = fw, fh
                    if is_pet:
                        self._pet_walk_pos_x = float(fx)
                    should_enter = (
                        False
                        if (self._mascot_hiding or self._quit_exiting)
                        else (play_entrance or not self._mascot_entered)
                    )
                    self._mascot_entered = True
                    float_dock.set_active(True, play_entrance=should_enter, instance_name=self._instance_label())
                else:
                    self._stop_pet_walk(notify_slot=True)
                    float_dock.set_active(False)
            return

        if float_overlay is not None and float_dock is not None:
            self._stop_pet_walk(notify_slot=True)
            if self._pet_slot_notified:
                self._pet_slot_notified = False
                float_dock.handle_event("pet_mode", {"active": False})
            float_overlay.set_pet_mode(False)
            float_dock.set_transparent_bg(False)
            float_overlay.display = False
            float_dock.display = False
            float_dock.set_active(False)

        if self._mascot_placement == "page":
            page_ws = self._active_page_workspace()
            self._mascot_host_workspace_id = page_ws.workspace_id if page_ws is not None else f"page-{self.active_page}"
            shell.set_class(False, "-mascot-open")
            shell.set_pane_visible("mascot", False)
            if shell_dock is not None:
                shell_dock.display = False
                shell_dock.set_active(False)
            self._pause_hidden_page_mascots(keep_page=self.active_page)
            if page_ws is None:
                return
            if visible:
                self._ensure_page_mascot_tree(page_ws)
                entry = self._page_mascot_panes.get(self.active_page)
                if entry is None or page_ws.pane("mascot") is None:
                    self._schedule_page_mascot_mount(self.active_page, play_entrance=play_entrance)
                    return
                pane, dock = entry
                pane.display = True
                dock.display = True
                page_ws.set_pane_visible("mascot", True)
                should_enter = (
                    False
                    if (self._mascot_hiding or self._quit_exiting)
                    else (play_entrance or (self.active_page not in self._page_mascot_entered))
                )
                self._page_mascot_entered.add(self.active_page)
                dock.set_manual_layout(True)
                dock.set_active(True, play_entrance=should_enter, instance_name=self._instance_label())
            else:
                page_ws.set_pane_visible("mascot", False)
                entry = self._page_mascot_panes.get(self.active_page)
                if entry is not None:
                    entry[1].display = False
                    entry[1].set_active(False)
            return

        self._mascot_host_workspace_id = "shell"
        self._pause_hidden_page_mascots(keep_page=None)
        shell.set_class(visible, "-mascot-open")
        shell.set_pane_visible("mascot", visible)
        if shell_dock is None:
            return
        shell_dock.display = visible
        if visible:
            should_enter = (
                False if (self._mascot_hiding or self._quit_exiting) else (play_entrance or not self._mascot_entered)
            )
            self._mascot_entered = True
            manual = shell.is_custom_layout or self._mascot_width > 0
            shell_dock.set_manual_layout(manual)
            shell_dock.set_active(True, play_entrance=should_enter, instance_name=self._instance_label())
        else:
            shell_dock.set_active(False)

    def _on_shell_layout_changed(self, tree: layout_tree.DockNode) -> None:
        shell = self.shell_workspace()
        if shell is None:
            return
        self.save_workspace_layout("shell", tree, shell.default_tree)
        dock = self.mascot_dock()
        if dock is not None:
            dock.set_manual_layout(shell.is_custom_layout)
        if not shell.is_custom_layout:
            self._mascot_width = 0
            if self._persist_prefs:
                try:
                    self._prefs_store.update_mascot(width=0, height=0)
                except OSError:
                    pass

    def _on_shell_split_drag_start(self, split_id: str) -> None:
        del split_id
        dock = self.mascot_dock()
        if dock is None or not dock.display:
            return
        self._drag_origin_pixel_size = dock.pixel_size
        dock.handle_event("drag_start")

    def _on_shell_split_drag_end(self, split_id: str) -> None:
        del split_id
        dock = self.mascot_dock()
        if dock is None or not dock.display:
            return
        old_size = self._drag_origin_pixel_size
        new_size = dock.pixel_size
        if old_size > 0 and new_size != old_size:
            dock.handle_event("resize", {"size": new_size, "delta": new_size - old_size})
        else:
            dock.handle_event("drag_end")

    def _on_mascot_size_step(self, delta: int) -> None:
        dock = self.mascot_dock()
        if dock is None or not dock.display:
            return
        if self._mascot_placement == "floating" and self._floating_overlay is not None:
            old_size = dock.pixel_size
            if delta == 0:
                self._mascot_float_x = -1
                self._mascot_float_y = -1
                self._mascot_float_width = DEFAULT_FLOAT_WIDTH
                self._mascot_float_height = DEFAULT_FLOAT_HEIGHT
                fx, fy, fw, fh = self._floating_overlay.apply_geometry(
                    -1, -1, DEFAULT_FLOAT_WIDTH, DEFAULT_FLOAT_HEIGHT
                )
                self._mascot_float_x, self._mascot_float_y = fx, fy
                self._mascot_float_width, self._mascot_float_height = fw, fh
                if self._mascot_float_pet:
                    self._pet_walk_pos_x = float(fx)
                self._persist_mascot_placement()
                dock.handle_event("resize", {"size": dock.pixel_size, "delta": 0, "reset": True})
                return
            step_w = 4 if delta > 0 else -4
            step_h = 2 if delta > 0 else -2
            fx, fy, fw, fh = self._floating_overlay.apply_geometry(
                self._mascot_float_x,
                self._mascot_float_y,
                self._mascot_float_width + step_w,
                self._mascot_float_height + step_h,
            )
            self._mascot_float_x, self._mascot_float_y = fx, fy
            self._mascot_float_width, self._mascot_float_height = fw, fh
            if self._mascot_float_pet:
                self._pet_walk_pos_x = float(fx)
            self._persist_mascot_placement()
            new_size = dock.pixel_size
            if new_size != old_size:
                dock.handle_event("resize", {"size": new_size, "delta": new_size - old_size})
            return
        host = self.mascot_host_workspace()
        if host is None:
            return
        if delta == 0:
            self._mascot_width = 0
            if host.workspace_id != "shell":
                self.action_reset_layout()
            else:
                host.reset_layout(notify=True)
            dock.handle_event("resize", {"size": dock.pixel_size, "delta": 0, "reset": True})
            return
        old_size = dock.pixel_size
        step_ratio = 0.05 if delta > 0 else -0.05
        host.adjust_pane_size("mascot", step_ratio, notify=True)
        new_size = dock.pixel_size
        if new_size != old_size:
            dock.handle_event("resize", {"size": new_size, "delta": new_size - old_size})

    def compose(self) -> compat.ComposeResult:
        """初始化主平铺工作区，包含导航框、主内容框与可选角色内容框。"""
        yield compat.Header()
        default_tree = self._default_shell_tree()
        initial_tree = self._initial_shell_tree()
        splitter_ids = (
            {"shell-main": "mascot-splitter"} if (self._mascot_slot is not None or self._mascot_slot_deferred) else None
        )
        with compat.DockWorkspace(
            "shell",
            default_tree,
            initial_tree=initial_tree,
            compact_min_width=MIN_TERM_WIDTH,
            compact_min_height=MIN_TERM_HEIGHT,
            compact_hide_splitters=True,
            splitter_ids=splitter_ids,
            on_layout_changed=self._on_shell_layout_changed,
            on_split_drag_start=self._on_shell_split_drag_start,
            on_split_drag_end=self._on_shell_split_drag_end,
            id="shell",
        ):
            with compat.DockPane(
                "nav",
                i18n.t("cli.tui.dock.pane_nav"),
                min_width=16,
                min_height=6,
                id="pane-nav",
            ):
                yield _NavList(*self._nav_items(), id="nav")
            with compat.DockPane(
                "content",
                i18n.t(self._page_title_key(self.initial_page)),
                min_width=MIN_CONTENT_WIDTH,
                min_height=10,
                id="pane-content",
            ):
                with compat.Vertical(id="content"):
                    # 启动阶段仅挂载初始页面，其余页面在首次切换或访问时按需导入与挂载。
                    yield self._build_page(
                        self.initial_page,
                        _resolve_page_class(self.initial_page),
                        visible=True,
                    )
            if self._mascot_slot is not None:
                pane_mascot, dock = self._build_mascot_pane(manual_layout=initial_tree != default_tree)
                self._shell_mascot_dock = dock
                dock.display = False
                pane_mascot.display = False
                with pane_mascot:
                    yield dock
        yield compat.Footer()
        shutdown = compat.ShutdownOverlay(
            title=i18n.t("cli.tui.app.shutdown_title"),
            steps=(
                i18n.t("cli.tui.app.shutdown_step_timers"),
                i18n.t("cli.tui.app.shutdown_step_prefs"),
                i18n.t("cli.tui.app.shutdown_step_services"),
            ),
            hint=i18n.t("cli.tui.app.shutdown_hint"),
            skip_label=i18n.t("cli.tui.app.shutdown_skip"),
            on_skip=self._finish_quit_now,
            id="tui-shutdown",
        )
        shutdown.display = False
        self._shutdown_overlay = shutdown
        yield shutdown
        if self._mascot_slot is not None:
            float_overlay, float_dock = self._build_floating_mascot()
            self._floating_overlay = float_overlay
            self._floating_dock = float_dock
            float_overlay.display = False
            float_dock.display = False
            with float_overlay:
                yield float_dock

    def _nav_items(self) -> list[compat.ListItem]:
        # 分组标题支持高亮，选中时仅折叠或展开对应分组。
        items: list[compat.ListItem] = []
        for position, (kind, value) in enumerate(NAV_PLAN):
            if kind == "group":
                items.append(
                    compat.ListItem(
                        compat.Label(_group_label(value, False), markup=False, classes="nav-group"),
                        id=f"navgroup-{position}",
                    )
                )
                continue
            items.append(
                compat.ListItem(
                    compat.Label(i18n.t(self._page_title_key(value)), markup=False),
                    id=f"nav-{value}",
                )
            )
        return items

    def _build_page(self, key: str, page_class: type, *, visible: bool | None = None) -> compat.Widget:
        source = self.sources.get(key)
        if key == "modules":
            module_source = source if source is not None else self.module_source
            page = page_class(module_source, cache_ttl=self.cache_ttl, id=f"page-{key}")
        elif key == "dashboard":
            # 概览页另有实例清单、服务控制与首次使用摘要 3 个数据源，分别由对应键注入。
            instances = self.sources.get("dashboard_instances")
            control = self.sources.get("dashboard_service")
            setup = self.sources.get("dashboard_setup")
            page = page_class(
                source,
                instances=instances,
                service_control=control,
                setup=setup,
                cache_ttl=self.cache_ttl,
                id=f"page-{key}",
            )
        elif source is None:
            page = page_class(id=f"page-{key}")
        else:
            page = page_class(source, id=f"page-{key}")
        # 各页面自行声明 __init__ 签名且未声明 classes 参数，因此样式类在此追加。
        page.add_class("page")
        # 仅保留当前活跃页面可见，避免在挂载阶段触发隐藏页面的布局计算。
        page.display = (key == self.active_page) if visible is None else visible
        # 统一保护渲染入口，避免异步读取在页面卸载后访问控件。
        compat.guard_renders(page)
        self._pages[key] = page
        return page

    @staticmethod
    def _is_page_ready(page: compat.Widget) -> bool:
        return bool(page.is_mounted) and compat.mounted(page)

    def _mounted_page(self, key: str) -> compat.Widget | None:
        cached = self._pages.get(key)
        if cached is not None and (self._is_page_ready(cached) or key in self._page_mounts):
            return cached
        return None

    def is_page_mounted(self, key: str) -> bool:
        """返回指定页面是否已完成挂载。

        :param key: 页面标识，取自 :data:`PAGES`。
        :return: 页面已挂载时返回 ``True``，否则返回 ``False``。
        """
        cached = self._pages.get(key)
        return cached is not None and self._is_page_ready(cached)

    def _ensure_page_mounted(self, key: str, *, visible: bool = False) -> tuple[compat.Widget, Any]:
        cached = self._pages.get(key)
        if cached is not None:
            pending = self._page_mounts.get(key)
            if self._is_page_ready(cached):
                self._page_mounts.pop(key, None)
                return cached, None
            if pending is not None:
                return cached, pending
        try:
            existing = self.query_one(f"#page-{key}")
        except Exception:  # noqa: BLE001 - 页面尚未挂载时按需创建并挂载。
            existing = None
        if existing is not None:
            self._pages[key] = existing
            pending = self._page_mounts.get(key)
            if self._is_page_ready(existing):
                self._page_mounts.pop(key, None)
                return existing, None
            return existing, pending
        page_class = _resolve_page_class(key)
        page = self._build_page(key, page_class, visible=visible)
        content = self.query_one("#content", compat.Vertical)
        pending = content.mount(page)
        self._page_mounts[key] = pending
        return page, pending

    async def wait_for_page_mounts(self, *, timeout: float = 10.0) -> None:
        """等待正在执行的按需页面挂载与激活流程完成。

        :param timeout: 最长等待秒数。
        """
        deadline = time.monotonic() + max(0.0, timeout)
        while self._page_mounts or self._pending_show_events:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                return
            for key, pending in list(self._page_mounts.items()):
                wait_s = max(0.01, deadline - time.monotonic())
                try:
                    await asyncio.wait_for(pending, timeout=wait_s)
                except TimeoutError:
                    return
                if self._page_mounts.get(key) is pending:
                    self._page_mounts.pop(key, None)
            for done in list(self._pending_show_events):
                wait_s = deadline - time.monotonic()
                if wait_s <= 0.0:
                    return
                try:
                    await asyncio.wait_for(done.wait(), timeout=wait_s)
                except TimeoutError:
                    return

    def switch_instance(self, root: Path) -> None:
        """切换管理实例并重新加载各页面。

        :param root: 目标实例的根目录。
        """
        notes = self._dirty_notes()
        if not notes:
            self._switch_instance(root)
            return
        target = Path(root).expanduser().resolve()

        def _decide(choice: str | None) -> None:
            if choice == "discard":
                self._switch_instance(target)

        compat.ask_choice(
            self,
            title=i18n.t("cli.tui.app.switch_dirty_title"),
            hint=i18n.t("cli.tui.app.switch_dirty_hint", notes=i18n.t("cli.common.list_separator").join(notes)),
            options=(("discard", i18n.t("cli.tui.app.switch_dirty_confirm")),),
            cancel_label=i18n.t("cli.tui.app.switch_dirty_cancel"),
            callback=_decide,
        )

    @staticmethod
    def _close_loaded_database_workers() -> None:
        # 仅在数据库页已加载时停止工作进程，避免启动或退出阶段额外导入数据库页模块。
        module = sys.modules.get("akaribot.cli.tui.database")
        close = getattr(module, "close_database_workers", None) if module is not None else None
        if callable(close):
            close()

    def _switch_instance(self, root: Path) -> None:
        from akaribot.cli.tui.client import invalidate_registry_cache

        invalidate_registry_cache(self.instance_root)
        invalidate_registry_cache(root)
        self._close_loaded_database_workers()
        context.set_active_root(root)
        self.instance_root = Path(root).expanduser().resolve()
        self._sync_subtitle()
        self.emit_slot_event("instance_switched", {"name": self._instance_label()})
        content = self.query_one("#content", compat.Vertical)
        self.run_worker(self._remount_pages(content), group="switch-instance", exclusive=True)

    async def _remount_pages(self, content: compat.Vertical) -> None:
        for pane, dock in self._page_mascot_panes.values():
            if pane.header is not None:
                pane.header._finish_drag(pane.header._origin_x, pane.header._origin_y, commit=False)
            dock.set_active(False)
        self._page_mascot_panes.clear()
        self._page_mascot_mount_seq.clear()
        self._pages.clear()
        self._page_mounts.clear()
        await content.remove_children()
        # 切换实例后仅重建当前活跃页面，其余页面在下次访问时重新按需挂载。
        active_page = self._build_page(self.active_page, _resolve_page_class(self.active_page), visible=True)
        await content.mount(active_page)
        self.show_page(self.active_page)

    def _request_deferred_mascot_load(
        self,
        *,
        play_entrance: bool,
        on_ready: Callable[[], None] | None = None,
        notify_unavailable: bool = False,
    ) -> None:
        if not compat.mounted(self):
            return
        self.run_worker(
            self._load_deferred_mascot(
                play_entrance=play_entrance,
                on_ready=on_ready,
                notify_unavailable=notify_unavailable,
            ),
            group="mascot-load",
            exclusive=True,
        )

    def _start_deferred_mascot_load(self) -> None:
        if self._mascot_slot_resolved or not self._mascot_enabled:
            return
        self._request_deferred_mascot_load(play_entrance=True)

    async def _load_deferred_mascot(
        self,
        *,
        play_entrance: bool,
        on_ready: Callable[[], None] | None = None,
        notify_unavailable: bool = False,
    ) -> None:
        if self._mascot_mount_lock is None:
            self._mascot_mount_lock = asyncio.Lock()
        async with self._mascot_mount_lock:
            if not self._mascot_slot_resolved:
                slot = await asyncio.to_thread(slots.load_mascot_slot)
                self._mascot_slot = slot
                self._mascot_slot_resolved = True
                self._mascot_slot_deferred = False
            if not compat.mounted(self) or not self.is_running:
                return
            if self._mascot_slot is None:
                if notify_unavailable:
                    compat.notify(self, i18n.t("cli.tui.app.mascot_unavailable"), severity="warning")
                return
            if self._mascot_size_arg is not None:
                self._apply_mascot_size_arg(self._mascot_size_arg)
            await self._mount_deferred_mascot_widgets()
        if not compat.mounted(self) or not self.is_running:
            return
        if self._mascot_placement_arg is None and self._mascot_placement == "shell":
            active_ws = self._active_page_workspace()
            if active_ws is not None and active_ws.has_pane_in_tree("mascot"):
                self._mascot_placement = "page"
        if on_ready is not None:
            on_ready()
            return
        self._sync_mascot_layout(play_entrance=play_entrance)

    async def _mount_deferred_mascot_widgets(self) -> None:
        shell = self.shell_workspace()
        if shell is None or not compat.mounted(shell):
            return
        default_tree = self._default_shell_tree()
        initial_tree = self._initial_shell_tree()
        if self._shell_mascot_dock is None and shell.pane("mascot") is None:
            pane_mascot, dock = self._build_mascot_pane(manual_layout=initial_tree != default_tree)
            pane_mascot.display = False
            dock.display = False
            self._shell_mascot_dock = dock
            await shell.mount(pane_mascot)
            await pane_mascot.mount(dock)
            shell.set_default_tree(default_tree, initial_tree=initial_tree)
        if self._floating_overlay is None:
            float_overlay, float_dock = self._build_floating_mascot()
            float_overlay.display = False
            float_dock.display = False
            self._floating_overlay = float_overlay
            self._floating_dock = float_dock
            await self.screen.mount(float_overlay)
            await float_overlay.mount(float_dock)

    def on_mount(self) -> None:
        """记录启动耗时、显示初始页面并设置焦点。"""
        self.startup_ms = (time.monotonic() - self._boot_started_at) * 1000.0
        self._sync_subtitle()
        self._collapse_default_groups()
        self.show_page(self.initial_page)
        self._announce_boot_note()
        self._mascot_mounted = True
        # 兼容仅在页内布局树中写入 mascot 节点但尚未声明 placement 字段的旧版偏好文件。
        if self._mascot_slot is not None and self._mascot_placement_arg is None and self._mascot_placement == "shell":
            active_ws = self._active_page_workspace()
            if active_ws is not None and active_ws.has_pane_in_tree("mascot"):
                self._mascot_placement = "page"
        self._sync_mascot_layout(play_entrance=True)
        self.call_after_refresh(self._mark_first_paint)
        # Textual 的默认聚焦发生在挂载后，页面焦点需要在首帧之后设置。
        self.call_after_refresh(self.focus_active_page)
        if self._mascot_slot_deferred and self._mascot_enabled:
            # 启用角色装饰时推迟至首帧渲染完成后加载，防止资源初始化阻塞首帧。
            self.call_after_refresh(self._start_deferred_mascot_load)

    def on_unmount(self) -> None:
        """应用卸载时唤醒尚未结束的页面挂载等待事件并停止数据库工作进程。"""
        self._close_loaded_database_workers()
        for done in list(self._pending_show_events):
            done.set()
        self._pending_show_events.clear()
        self._page_mounts.clear()

    def on_resize(self, event: compat.events.Resize) -> None:
        """终端尺寸变化时同步角色装饰停靠区可见性与列宽。"""
        if not self._mascot_mounted:
            return
        # 缩放事件回调触发时 self.size 尚未刷新，必须直接读取 event.size。
        self._sync_mascot_layout(play_entrance=False, width=int(event.size.width), height=int(event.size.height))
        if self._quit_exiting and self._shutdown_overlay is not None and self._shutdown_overlay.display:
            self._place_shutdown_overlay()

    def _collapse_default_groups(self) -> None:
        # 开发与迁移分组面向进阶使用场景，默认折叠以降低日常导航密度。
        for position, (kind, value) in enumerate(NAV_PLAN):
            if kind != "group" or value != "cli.tui.nav.group.dev":
                continue
            members = {NAV_PLAN[index][1] for index in _group_members(position)}
            if self.initial_page not in members:
                self.set_nav_group(position, collapsed=True)

    def _announce_boot_note(self) -> None:
        # 启动信息通过应用通知展示，以支持任意初始页面。
        if not self.boot_note:
            return
        compat.notify(self, self.boot_note, title=i18n.t("cli.tui.app.boot_note_title"))

    def _reset_pending(self, key: str) -> None:
        # 待确认状态由实现 reset_pending() 的页面管理。
        page = self._pages.get(key)
        if page is None:
            return
        reset = getattr(page, "reset_pending", None)
        if callable(reset):
            reset()

    # 页面通过 dirty_note() 提供未保存更改的文本摘要。
    def _dirty_notes(self) -> list[str]:
        notes: list[str] = []
        for page in list(self._pages.values()):
            probe = getattr(page, "dirty_note", None)
            if not callable(probe):
                continue
            note = str(probe() or "").strip()
            if note:
                notes.append(note)
        return notes

    def focus_active_page(self) -> None:
        """将焦点移至当前页面的主控件。"""
        page = self._mounted_page(self.active_page)
        if page is None or not self._is_page_ready(page):
            return
        focus_primary = getattr(page, "focus_primary", None)
        if callable(focus_primary):
            focus_primary()

    async def _finalize_page_show(
        self,
        key: str,
        target: compat.Widget,
        pending_mount: Any,
        seq: int,
        done: asyncio.Event,
    ) -> None:
        try:
            if pending_mount is not None:
                await pending_mount
            if self._page_mounts.get(key) is pending_mount:
                self._page_mounts.pop(key, None)
            if seq != self._page_show_seq or self.active_page != key or not self._is_page_ready(target):
                return
            activate = getattr(target, "activate", None)
            if callable(activate):
                activate()
            self.focus_active_page()
            if self._mascot_mounted:
                self._sync_mascot_layout(play_entrance=False)
                if (
                    self._mascot_slot is not None
                    and self._mascot_placement == "page"
                    and self._mascot_enabled
                    and self._mascot_fits()
                    and key not in self._page_mascot_panes
                ):
                    mount_seq = self._page_mascot_mount_seq.get(key)
                    if mount_seq is not None:
                        await self._mount_page_mascot(key, mount_seq, False)
            self.emit_slot_event("page_changed", {"page": key})
        finally:
            done.set()
            self._pending_show_events.discard(done)

    def show_page(self, key: str) -> None:
        """切换页面，同步侧边栏选中项与焦点。

        :param key: 页面键，取自 :data:`PAGES`。
        """
        target, pending_mount = self._ensure_page_mounted(key, visible=True)
        self._page_show_seq += 1
        seq = self._page_show_seq
        previous_page = self.active_page
        if previous_page != key:
            self._release_page_mascot_drag(previous_page)
            if self._mascot_hiding and self._mascot_placement == "page":
                self._complete_mascot_hide()
        # 切换页面会改变操作上下文，必须清除待确认状态。
        self._reset_pending(previous_page)
        # 先显示并聚焦目标页面，避免隐藏旧页面时 Textual 将焦点分配给隐藏容器。
        if not target.display:
            target.display = True
        self.active_page = key
        ready = pending_mount is None and self._is_page_ready(target)
        if ready:
            # 仅激活可见页面，避免隐藏页面执行无关的读取与轮询。
            activate = getattr(target, "activate", None)
            if callable(activate):
                activate()
            self.focus_active_page()
        for page_key, other in list(self._pages.items()):
            if page_key == key:
                continue
            if other.display:
                other.display = False
        self._sync_nav(key)
        self._sync_content_pane_title(key)
        if ready:
            if self._mascot_mounted:
                self._sync_mascot_layout(play_entrance=False)
            self.emit_slot_event("page_changed", {"page": key})
            return
        done = asyncio.Event()
        self._pending_show_events.add(done)
        self.call_later(self._finalize_page_show, key, target, pending_mount, seq, done)

    def nav_highlight_position(self, key: str) -> int:
        """返回页面在侧边栏中应高亮的位置，所属分组折叠时落在分组标题。"""
        index = _nav_position(key)
        header = _group_position(index)
        if NAV_PLAN[header][1] in self._collapsed_groups:
            return header
        return index

    def _sync_nav(self, key: str) -> None:
        # 仅在索引变化时更新，避免侧边栏事件重复触发页面同步。
        nav = self.query_one("#nav", compat.ListView)
        index = self.nav_highlight_position(key)
        if compat.highlighted_index(nav) != index:
            nav.index = index

    def set_nav_group(self, position: int, *, collapsed: bool | None = None) -> None:
        """折叠或展开侧边栏分组，并将高亮移至分组标题。

        :param position: 分组标题或组内页面条目在侧边栏中的下标。
        :param collapsed: 目标状态。``None`` 表示切换当前状态。
        """
        header = _group_position(position)
        group_key = NAV_PLAN[header][1]
        if collapsed is None:
            collapsed = group_key not in self._collapsed_groups
        if collapsed:
            self._collapsed_groups.add(group_key)
        else:
            self._collapsed_groups.discard(group_key)
        nav = self.query_one("#nav", compat.ListView)
        # 先移除高亮焦点再禁用条目，避免高亮停留在隐藏的页面条目上。
        nav.index = header
        nav.children[header].query_one(compat.Label).update(_group_label(group_key, collapsed))
        # 仅隐藏条目时方向键仍会选中该项，同时禁用后方向键才会自动跳过。
        for member in _group_members(header):
            item = nav.children[member]
            item.display = not collapsed
            item.disabled = collapsed

    @compat.on(compat.ListView.Selected, "#nav")
    def _on_nav_selected(self, event: compat.ListView.Selected) -> None:
        item_id = event.item.id or ""
        if item_id.startswith("navgroup-"):
            self.set_nav_group(int(item_id.removeprefix("navgroup-")))
            return
        key = item_id.removeprefix("nav-")
        if any(key == page_key for page_key, _, _ in PAGES):
            self.show_page(key)

    def page(self, key: str) -> compat.Widget:
        """按 ``key`` 获取页面控件，未挂载时按需挂载至主内容区。"""
        target, _ = self._ensure_page_mounted(key, visible=key == self.active_page)
        return target

    def _mark_first_paint(self) -> None:
        self.first_paint_ms = (time.monotonic() - self._boot_started_at) * 1000.0

    def modules_page(self) -> ModulesPage:
        """返回模块管理页面控件。"""
        return self.page("modules")  # type: ignore[return-value]

    def on_mouse_down(self, event: compat.events.MouseDown) -> None:
        """退出收尾期间拦截背景点击，避免误触下层页面控件。"""
        if not self._quit_exiting:
            return
        widget = getattr(event, "widget", None)
        if widget is not None and widget.id == "shutdown-skip":
            event.stop()
            event.prevent_default()
            self._finish_quit_now()
            return
        event.stop()
        event.prevent_default()

    def on_key(self, event: compat.events.Key) -> None:
        """退出收尾期间拦截按键，按下退出或确认键时跳过剩余退场动画并立即退出。"""
        if not self._quit_exiting:
            return
        event.stop()
        event.prevent_default()
        if event.key in ("q", "ctrl+q", "escape", "enter", "space"):
            self._finish_quit_now()

    def action_quit(self) -> None:
        """退出应用的键位动作。存在未保存更改或后台任务时先请求确认。"""
        if self._quit_exiting:
            self._finish_quit_now()
            return
        if self._quit_confirming:
            return
        notes = self._dirty_notes()
        pending = self._running_workers()
        if not notes and not pending:
            self._request_exit_with_mascot(0)
            return
        if not self._quit_gate.accept("quit"):
            return
        self._quit_confirming = True
        previous_focus = self.focused
        previous_screen = self.screen
        previous_page = self.active_page

        def _restore_focus() -> None:
            if (
                previous_focus is not None
                and compat.mounted(previous_focus)
                and previous_focus.is_mounted
                and self.screen is previous_screen
                and self.active_page == previous_page
            ):
                compat.focus_now(previous_focus)

        def _decide(choice: str | None) -> None:
            self._quit_confirming = False
            self._quit_gate.reset()
            if choice == "quit":
                self._request_exit_with_mascot(0)
            else:
                self.call_after_refresh(_restore_focus)

        hints = []
        if notes:
            hints.append(i18n.t("cli.tui.app.quit_dirty_hint", notes="\n".join(notes)))
        if pending:
            hints.append(
                i18n.t("cli.tui.app.quit_busy_hint", actions=i18n.t("cli.common.list_separator").join(pending[:6]))
            )
        compat.ask_choice(
            self,
            title=i18n.t("cli.tui.app.quit_busy_title"),
            hint="\n\n".join(hints),
            options=(("quit", i18n.t("cli.tui.app.quit_dirty_confirm" if notes else "cli.tui.app.quit_busy_confirm")),),
            cancel_label=i18n.t("cli.tui.app.quit_dirty_cancel" if notes else "cli.tui.app.quit_busy_cancel"),
            callback=_decide,
        )


@dataclass(frozen=True)
class TuiRunResult:
    """一次 TUI 运行的统计。

    :param exit_code: 进程退出码。
    :param startup_ms: 从进入 ``run_tui`` 到 ``on_mount`` 的毫秒数，包含 Textual 导入与样式解析。
    :param first_paint_ms: 到首帧渲染完成的毫秒数。
    :param total_ms: 应用运行的总毫秒数。
    :param error_traceback: 发生致命异常时的完整 traceback 报告文本，正常退出时为空字符串。
    :param crash_log: 崩溃日志写入路径，未发生异常或写入失败时为 ``None``。
    """

    exit_code: int
    startup_ms: float
    first_paint_ms: float
    total_ms: float
    error_traceback: str = ""
    crash_log: Path | None = None

    def summary(self) -> str:
        """返回单行文字摘要。"""
        return i18n.t(
            "cli.tui.app.run_summary",
            startup=f"{self.startup_ms:.0f}",
            first_paint=f"{self.first_paint_ms:.0f}",
            total=f"{self.total_ms:.0f}",
            exit_code=self.exit_code,
        )


def run_tui_app(
    app: TuiApp,
    *,
    mouse: bool = True,
    headless: bool = False,
    crash_log: Path | None = None,
    started_at: float | None = None,
) -> TuiRunResult:
    """运行已构造的 TUI 应用实例，并在发生未捕获异常时输出 traceback 与写入崩溃日志。

    :param app: 已构造的应用实例。
    :param mouse: 是否启用鼠标追踪。
    :param headless: 是否以无界面模式运行。
    :param crash_log: 可选崩溃日志路径，未指定时写入默认路径。
    :param started_at: 可选启动时间戳，默认以调用时刻为准。
    :return: 运行统计与异常信息。
    """
    started = time.monotonic() if started_at is None else started_at
    value = compat.run_app(app, mouse=mouse, headless=headless)
    total_ms = (time.monotonic() - started) * 1000.0
    fatal_errors = compat.extract_fatal_errors(app)
    app_return_code = getattr(app, "return_code", None)
    if fatal_errors:
        exit_code = app_return_code if isinstance(app_return_code, int) and app_return_code != 0 else 1
        report = compat.format_fatal_report(fatal_errors, context=app.crash_context())
        log_target = crash_log if crash_log is not None else crash_log_path()
        written = compat.write_crash_log(report, log_target)
        header = (
            i18n.t("cli.tui.app.fatal_crash_logged", path=str(written))
            if written is not None
            else i18n.t("cli.tui.app.fatal_crash")
        )
        compat.emit_fatal_stderr(header, report)
        return TuiRunResult(
            exit_code=exit_code,
            startup_ms=app.startup_ms,
            first_paint_ms=app.first_paint_ms,
            total_ms=total_ms,
            error_traceback=report,
            crash_log=written,
        )
    if isinstance(app_return_code, int) and app_return_code != 0:
        exit_code = app_return_code
    else:
        exit_code = value if isinstance(value, int) else 0
    return TuiRunResult(
        exit_code=exit_code,
        startup_ms=app.startup_ms,
        first_paint_ms=app.first_paint_ms,
        total_ms=total_ms,
    )


def run_tui(
    source: ModuleSource | None = None,
    *,
    sources: dict[str, Any] | None = None,
    initial_page: str = "dashboard",
    mouse: bool = True,
    headless: bool = False,
    boot_note: str = "",
    mascot_enabled: bool | None = None,
    mascot_size: int | None = None,
    mascot_render: str | None = None,
    mascot_placement: str | None = None,
    crash_log: Path | None = None,
) -> TuiRunResult:
    """启动 TUI 并阻塞至退出。

    :param source: 模块数据源，默认使用子进程实现。
    :param sources: 各页数据源映射，键为页面标识。
    :param initial_page: 初始页面标识。
    :param mouse: 是否启用鼠标追踪。
    :param headless: 是否以无界面模式运行，用于自检。
    :param boot_note: 启动通知，仅非空时显示。
    :param mascot_enabled: 本次会话是否启用角色装饰，为 ``None`` 时读取本机偏好。
    :param mascot_size: 角色装饰的初始像素分辨率，指定时覆盖本次会话的偏好设置。
    :param mascot_render: 本次会话的角色装饰渲染模式（``auto``、``image``、``block`` 或 ``half``），为 ``None`` 时读取本机偏好。
    :param mascot_placement: 本次会话的角色显示位置模式（``shell``、``page``、``floating`` 或 ``pet``），为 ``None`` 时读取本机偏好。
    :param crash_log: 可选崩溃日志写入路径。
    :return: 运行统计。
    """
    started = time.monotonic()
    app = TuiApp(
        source=source,
        sources=sources,
        initial_page=initial_page,
        boot_started_at=started,
        boot_note=boot_note,
        mascot_enabled=mascot_enabled,
        mascot_size=mascot_size,
        mascot_render=mascot_render,
        mascot_placement=mascot_placement,
        mouse_enabled=mouse,
    )
    return run_tui_app(app, mouse=mouse, headless=headless, crash_log=crash_log, started_at=started)
