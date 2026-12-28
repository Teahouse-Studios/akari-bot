"""像素形象 TUI 装饰插槽提供方。

该模块仅依赖 Python 标准库与可选安装的 Pillow，元数据与动作配置从同目录 ``tui_slot.toml`` 读取。
"""

from __future__ import annotations

import secrets
import struct
import sys
import tomllib
from array import array
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from random import Random
from typing import Any

from . import brand_dir

__all__ = [
    "AkariMascotSlot",
    "PixelFrame",
    "SlotDescriptor",
    "create_mascot_slot",
]

_CONFIG_FILENAME = "tui_slot.toml"


@dataclass(frozen=True)
class SlotDescriptor:
    """TUI 装饰插槽描述信息。"""

    slot: str
    provider_id: str
    title: str
    min_size: int
    max_size: int
    default_size: int
    expressions: tuple[str, ...]
    gestures: tuple[str, ...]
    stories: tuple[str, ...]


@dataclass(frozen=True)
class PixelFrame:
    """单帧索引化像素画面与情绪状态。"""

    size: int
    palette: tuple[tuple[int, int, int] | None, ...]
    xterm: tuple[int, ...]
    pixels: bytes
    offset: tuple[int, int]
    pivot2: tuple[int, int]
    headroom: int
    mood: str = "idle"


@dataclass(frozen=True)
class _ReactionSpec:
    kind: str
    targets: tuple[str, ...]
    urgent: bool = False
    duration_ms: int = 2000
    jump: bool = False


@dataclass(frozen=True)
class _EntranceSpec:
    scene: str
    start_ms: int = 0


@dataclass(frozen=True)
class _SlotConfig:
    slot: str
    provider_id: str
    title: str
    min_size: int
    max_size: int
    default_size: int
    gestures: tuple[str, ...]
    max_step_ms: int
    frame_cache_limit: int
    hover_cooldown_ms: int
    click_streak_window_ms: int
    entrance_protect_ms: int
    entrance_scenes: tuple[_EntranceSpec, ...]
    exit_scenes: tuple[str, ...]
    showcase_scenes: tuple[str, ...]
    idle_expressions: tuple[str, ...]
    click_stage_1: tuple[tuple[str, bool], ...]
    click_stage_2: tuple[str, ...]
    click_stage_4: str
    click_stage_5: str
    click_stage_max: tuple[str, str]
    hover_expression: str
    default_page_expression: str
    page_reactions: Mapping[str, _ReactionSpec]
    state_reactions: Mapping[str, Mapping[str, _ReactionSpec]]
    event_reactions: Mapping[str, _ReactionSpec]


@dataclass(frozen=True)
class _PixelRuntime:
    config: _SlotConfig
    akaribot: Any
    scenes: Mapping[str, Any]
    stories: Mapping[str, Any]
    layout_fn: Any
    pixel: Any
    animator_cls: Any
    renderer_cls: Any
    paint_indexed: Any
    palette: tuple[tuple[int, int, int] | None, ...]
    xterm: tuple[int, ...]
    rgba_map: Mapping[bytes, int]
    rgba_u32_map: Mapping[int, int]
    rgb_map: Mapping[tuple[int, int, int], int]
    char_trans: bytes


_RUNTIME_CACHE: _PixelRuntime | None = None


def _as_int(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return 0


def _parse_reaction(raw: Mapping[str, Any]) -> _ReactionSpec:
    kind = str(raw["kind"])
    if "targets" in raw:
        targets = tuple(str(item) for item in raw["targets"])
    else:
        targets = (str(raw["target"]),)
    return _ReactionSpec(
        kind=kind,
        targets=targets,
        urgent=bool(raw.get("urgent", False)),
        duration_ms=int(raw.get("duration_ms", 2000)),
        jump=bool(raw.get("jump", False)),
    )


def _load_slot_config() -> _SlotConfig | None:
    config_path = brand_dir() / _CONFIG_FILENAME
    if not config_path.is_file():
        return None
    raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    descriptor = raw["descriptor"]
    timing = raw["timing"]
    animations = raw["animations"]
    stage_max = animations["click_stage_max"]
    page_reactions = {str(key): _parse_reaction(val) for key, val in raw.get("page_reactions", {}).items()}
    state_reactions = {
        str(page): {str(state): _parse_reaction(spec) for state, spec in table.items()}
        for page, table in raw.get("state_reactions", {}).items()
    }
    event_reactions = {str(key): _parse_reaction(val) for key, val in raw.get("event_reactions", {}).items()}
    entrance_scenes = tuple(
        _EntranceSpec(scene=str(item["scene"]), start_ms=max(0, int(item.get("start_ms", 0))))
        for item in animations["entrance_scenes"]
    )
    raw_exits = animations.get("exit_scenes", ())
    exit_scenes = tuple(str(item["scene"]) if isinstance(item, Mapping) else str(item) for item in raw_exits)
    return _SlotConfig(
        slot=str(descriptor["slot"]),
        provider_id=str(descriptor["provider_id"]),
        title=str(descriptor["title"]),
        min_size=int(descriptor["min_size"]),
        max_size=int(descriptor["max_size"]),
        default_size=int(descriptor["default_size"]),
        gestures=tuple(str(item) for item in descriptor["gestures"]),
        max_step_ms=int(timing["max_step_ms"]),
        frame_cache_limit=int(timing["frame_cache_limit"]),
        hover_cooldown_ms=int(timing["hover_cooldown_ms"]),
        click_streak_window_ms=int(timing["click_streak_window_ms"]),
        entrance_protect_ms=int(timing["entrance_protect_ms"]),
        entrance_scenes=entrance_scenes,
        exit_scenes=exit_scenes,
        showcase_scenes=tuple(str(item) for item in animations["showcase_scenes"]),
        idle_expressions=tuple(str(item) for item in animations["idle_expressions"]),
        click_stage_1=tuple(
            (str(item["expression"]), bool(item.get("jump", False))) for item in animations["click_stage_1"]
        ),
        click_stage_2=tuple(str(item) for item in animations["click_stage_2"]),
        click_stage_4=str(animations["click_stage_4"]),
        click_stage_5=str(animations["click_stage_5"]),
        click_stage_max=(str(stage_max[0]), str(stage_max[1])),
        hover_expression=str(animations["hover_expression"]),
        default_page_expression=str(animations["default_page_expression"]),
        page_reactions=page_reactions,
        state_reactions=state_reactions,
        event_reactions=event_reactions,
    )


def _load_pixel_runtime() -> _PixelRuntime | None:
    global _RUNTIME_CACHE
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        return None

    if _RUNTIME_CACHE is not None:
        return _RUNTIME_CACHE

    config = _load_slot_config()
    if config is None:
        return None

    pixel_dir = brand_dir() / "pixel"
    if not pixel_dir.is_dir():
        return None

    pixel_path = str(pixel_dir)
    if pixel_path not in sys.path:
        sys.path.append(pixel_path)

    try:
        from characters.akaribot import akaribot, paint_indexed
        from characters.akaribot.scenes import SCENES
        from characters.akaribot.stories import STORIES
        from pixel_actor.layout import layout, pixel
        from pixel_actor.motion import Animator
        from pixel_actor.render import Renderer
        from pixel_actor.terminal import XTERM
    except ImportError:
        return None

    palette_entries: list[tuple[int, int, int] | None] = [None]
    rgba_map: dict[bytes, int] = {b"\x00\x00\x00\x00": 0}
    rgba_u32_map: dict[int, int] = {0: 0}
    rgb_map: dict[tuple[int, int, int], int] = {}
    char_trans = bytearray(256)
    for index, (keys, hex_value) in enumerate(akaribot.palette.items(), start=1):
        rgb = (int(hex_value[0:2], 16), int(hex_value[2:4], 16), int(hex_value[4:6], 16))
        palette_entries.append(rgb)
        packed = bytes((*rgb, 255))
        rgba_map[packed] = index
        rgba_u32_map[struct.unpack("=I", packed)[0]] = index
        rgb_map[rgb] = index
        for ch in keys:
            char_trans[ord(ch)] = index

    palette = tuple(palette_entries)
    xterm = tuple(int(code) for code in XTERM)
    if len(palette) != len(xterm):
        raise ValueError(f"Palette/xterm length mismatch: {len(palette)} != {len(xterm)}")

    _RUNTIME_CACHE = _PixelRuntime(
        config=config,
        akaribot=akaribot,
        scenes=SCENES,
        stories=STORIES,
        layout_fn=layout,
        pixel=pixel,
        animator_cls=Animator,
        renderer_cls=Renderer,
        paint_indexed=paint_indexed,
        palette=palette,
        xterm=xterm,
        rgba_map=rgba_map,
        rgba_u32_map=rgba_u32_map,
        rgb_map=rgb_map,
        char_trans=bytes(char_trans),
    )
    return _RUNTIME_CACHE


def _nearest_palette_index(
    red: int,
    green: int,
    blue: int,
    palette: tuple[tuple[int, int, int] | None, ...],
) -> int:
    best_index = 1
    best_distance = 1 << 30
    for index, entry in enumerate(palette):
        if entry is None:
            continue
        dr = red - entry[0]
        dg = green - entry[1]
        db = blue - entry[2]
        distance = dr * dr + dg * dg + db * db
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def _encode_pixels(
    image: Any,
    rgba_map: Mapping[bytes, int],
    rgb_map: Mapping[tuple[int, int, int], int],
    palette: tuple[tuple[int, int, int] | None, ...],
    rgba_u32_map: Mapping[int, int] | None = None,
) -> bytes:
    raw = image.tobytes()
    if rgba_u32_map is not None:
        pixels_u32 = array("I")
        pixels_u32.frombytes(raw)
        try:
            return bytes(map(rgba_u32_map.__getitem__, pixels_u32))
        except KeyError:
            pass
    out = bytearray(len(raw) // 4)
    get_rgba = rgba_map.get
    get_rgb = rgb_map.get
    for index, offset in enumerate(range(0, len(raw), 4)):
        chunk = raw[offset : offset + 4]
        code = get_rgba(chunk)
        if code is not None:
            out[index] = code
        elif chunk[3] < 128:
            out[index] = 0
        else:
            rgb = (chunk[0], chunk[1], chunk[2])
            matched = get_rgb(rgb)
            out[index] = matched if matched is not None else _nearest_palette_index(rgb[0], rgb[1], rgb[2], palette)
    return bytes(out)


def _pose_cache_key(pose: Any, size: int) -> tuple[Any, int]:
    face = pose.face
    uses_time = (
        face.question > 0.4
        or face.heart > 0.45
        or face.spiral > 0.4
        or face.star > 0.4
        or (bool(face.accent) and face.accent_level > 0.25)
    )
    return (pose if uses_time else replace(pose, time_ms=0), size)


class AkariMascotSlot:
    """像素形象插槽提供方，负责驱动动作时间线、交互反馈与帧渲染。"""

    def __init__(self, seed: int | None = None, *, _runtime: _PixelRuntime | None = None) -> None:
        """初始化像素形象状态机。

        :param seed: 随机调度种子，为 ``None`` 时自动生成随机种子。
        """
        runtime = _runtime if _runtime is not None else _load_pixel_runtime()
        if runtime is None:
            raise RuntimeError("Pixel runtime is unavailable (Pillow or slot config missing).")
        self._runtime = runtime
        self._config = runtime.config
        self._seed = secrets.randbits(31) if seed is None else int(seed)
        self._rng = Random(self._seed)
        self._descriptor = SlotDescriptor(
            slot=self._config.slot,
            provider_id=self._config.provider_id,
            title=self._config.title,
            min_size=self._config.min_size,
            max_size=self._config.max_size,
            default_size=self._config.default_size,
            expressions=tuple(runtime.akaribot.expressions),
            gestures=self._config.gestures,
            stories=tuple(runtime.stories),
        )
        self._animator = runtime.animator_cls(runtime.akaribot, seed=self._seed, automatic=True)
        self._renderer = runtime.renderer_cls(runtime.akaribot)
        self._now_ms: int = 0
        self._pose: Any = self._animator.advance_to(0)[0]
        self._queue: list[tuple[int, str, tuple[Any, ...]]] = []
        self._busy_until_ms: int = 0
        self._entrance_until_ms: int = 0
        self._idle_next_ms: int = self._rng.randint(8000, 14000)
        self._story_cooldown_until_ms: int = self._rng.randint(18000, 26000)
        self._click_streak: int = 0
        self._last_click_ms: int = -self._config.click_streak_window_ms * 2
        self._last_hover_ms: int = -self._config.hover_cooldown_ms * 2
        self._perform_index: int = 0
        self._last_entrance_scene: str = ""
        self._last_exit_scene: str = ""
        self._last_idle_story: str = ""
        self._last_state_key: tuple[str, str] | None = None
        self._mood: str = "idle"
        self._strolling: bool = False
        self._stroll_until_ms: int = 0
        self._returning_center: bool = False
        self._return_sign: int = 0
        self._page_greeting_until_ms: int = 0
        self._last_resize_ms: int = -2000
        self._last_resize_dir: int = 99
        self._exiting: bool = False
        self._exit_until_ms: int = 0
        self._pet_mode: bool = False
        self._pet_walking: bool = False
        self._recenter_x: float = 0.0
        self._frame_cache: OrderedDict[tuple[Any, int], tuple[bytes, tuple[int, int], tuple[int, int], int]] = (
            OrderedDict()
        )

    @property
    def descriptor(self) -> SlotDescriptor:
        """返回静态插槽描述信息。"""
        return self._descriptor

    @property
    def is_busy(self) -> bool:
        """返回角色当前是否正在播放需要保持站立或禁止平移的动作。"""
        if self._pet_walking:
            return False
        return (
            self._exiting
            or self._now_ms < self._busy_until_ms
            or bool(self._queue)
            or self._pose.action != "idle"
            or bool(self._pose.gesture)
        )

    @property
    def is_pet_walking(self) -> bool:
        """返回角色当前是否处于桌宠模式的持续侧向行走状态。"""
        return self._pet_mode and self._pet_walking and self._animator.walking

    @property
    def is_exiting(self) -> bool:
        """返回角色当前是否正在播放退场演出。"""
        return self._exiting

    @property
    def exit_completed(self) -> bool:
        """返回已触发的退场演出是否播放完毕。"""
        return self._exiting and self._now_ms >= self._exit_until_ms

    def advance(self, dt_ms: int) -> None:
        """推进动画与待机调度时间线。

        :param dt_ms: 距离上一帧的毫秒增量。
        """
        step = max(0, min(int(dt_ms), self._config.max_step_ms))
        if step <= 0:
            return
        target_ms = self._now_ms + step
        self._advance_timeline(target_ms)
        if self._exiting:
            self._mood = "exit"
            return
        if self._strolling and self._now_ms >= self._stroll_until_ms:
            self._strolling = False
        if self._returning_center:
            if self._pet_mode or not self._animator.walking:
                self._returning_center = False
            elif self._pose.position * self._return_sign <= 0.05:
                self._returning_center = False
                self._queue.clear()
                lead = self._lead_to_front_ms()
                self._busy_until_ms = max(self._busy_until_ms, self._now_ms + lead)
                self._idle_next_ms = max(self._idle_next_ms, self._busy_until_ms + self._rng.randint(6000, 11000))
        if self._pet_mode:
            # 桌宠模式下由外层浮层平移驱动水平位置，画布内角色保持居中以消除双重偏移。
            self._recenter_x = self._pose.position
        if self._now_ms >= self._busy_until_ms and not self._queue and not self._pet_walking:
            if self._animator.face.name == "smile" and not self._pose.gesture and self._pose.action == "idle":
                self._mood = "idle"
                self._page_greeting_until_ms = 0
        if (
            self._now_ms >= self._busy_until_ms
            and not self._queue
            and not self._pet_walking
            and self._now_ms >= self._idle_next_ms
        ):
            self._trigger_idle()

    def render(self, size: int) -> PixelFrame:
        """按目标边长渲染当前帧并编码为调色板索引字节流。

        :param size: 目标画布边长，自动裁剪至描述信息允许范围。
        :return: 渲染生成的索引化像素帧。
        """
        clamped = max(self._config.min_size, min(self._config.max_size, int(size)))
        if self._exiting and self._now_ms >= self._exit_until_ms:
            grid = self._runtime.layout_fn(clamped)
            return PixelFrame(
                size=clamped,
                palette=self._runtime.palette,
                xterm=self._runtime.xterm,
                pixels=bytes(clamped * clamped),
                offset=(0, 0),
                pivot2=(int(grid.axis2), int(grid.ground * 2)),
                headroom=max(1, int(self._runtime.pixel(clamped * float(self._runtime.akaribot.peak))) + 1),
                mood="exit",
            )
        recenter_px = int(self._runtime.pixel(self._recenter_x * clamped))
        cache_key = _pose_cache_key(self._pose, clamped)
        cached = self._frame_cache.get(cache_key)
        if cached is not None:
            self._frame_cache.move_to_end(cache_key)
            pixels, raw_offset, pivot2, headroom = cached
        else:
            direct = (
                self._runtime.paint_indexed(self._runtime.layout_fn(clamped), self._pose, self._runtime.char_trans)
                if self._runtime.paint_indexed is not None
                else None
            )
            if direct is not None:
                pixels, raw_pivot2, raw_off, overflow, _ = direct
                raw_offset = (int(raw_off[0]), int(raw_off[1]))
                pivot2 = (int(raw_pivot2[0]), int(raw_pivot2[1]))
            else:
                rendered = self._renderer.render(self._pose, clamped)
                pixels = _encode_pixels(
                    rendered.image,
                    self._runtime.rgba_map,
                    self._runtime.rgb_map,
                    self._runtime.palette,
                    self._runtime.rgba_u32_map,
                )
                raw_offset = (int(rendered.offset[0]), int(rendered.offset[1]))
                pivot2 = (int(rendered.pivot2[0]), int(rendered.pivot2[1]))
                overflow = int(rendered.overflow)
            headroom = max(
                overflow,
                int(self._runtime.pixel(clamped * float(self._runtime.akaribot.peak))) + 1,
            )
            self._frame_cache[cache_key] = (pixels, raw_offset, pivot2, headroom)
            while len(self._frame_cache) > self._config.frame_cache_limit:
                self._frame_cache.popitem(last=False)
        offset = (raw_offset[0] - recenter_px, raw_offset[1])

        return PixelFrame(
            size=clamped,
            palette=self._runtime.palette,
            xterm=self._runtime.xterm,
            pixels=pixels,
            offset=offset,
            pivot2=pivot2,
            headroom=headroom,
            mood=self._mood,
        )

    def play_entrance(self, payload: Mapping[str, Any] | None = None) -> None:
        """播放开场演出，未指定场景时在已配置的入场动画中随机选择。

        :param payload: 可选上下文数据，可通过 ``scene`` 指定入场动画名称。
        """
        data = payload or {}
        requested = str(data.get("scene") or "").strip()
        spec = self._select_entrance(requested)
        self._last_entrance_scene = spec.scene
        self._exiting = False
        self._exit_until_ms = 0
        self._returning_center = False
        self._queue.clear()
        self._strolling = False
        self._page_greeting_until_ms = 0
        self._busy_until_ms = self._now_ms
        # 入场动画从正面起始状态播放，角色未归位或带有表情时重置动画器以消除残留状态。
        if (
            self._pose.action != "idle"
            or self._pose.head != 0
            or abs(self._pose.position - self._recenter_x) > 1e-6
            or self._animator.face.name != "smile"
        ):
            self._animator = self._runtime.animator_cls(
                self._runtime.akaribot,
                seed=self._seed + self._now_ms,
                automatic=True,
            )
            self._pose, _ = self._animator.advance_to(self._now_ms)
            self._recenter_x = 0.0
        duration = self._schedule_scene(
            spec.scene,
            mood="entrance",
            clear_queue=True,
            mark_story_cooldown=False,
            start_ms=spec.start_ms,
        )
        protect_until = self._now_ms + max(self._config.entrance_protect_ms, duration)
        self._busy_until_ms = max(self._busy_until_ms, protect_until)
        self._entrance_until_ms = protect_until
        self._idle_next_ms = max(self._idle_next_ms, protect_until + self._rng.randint(6000, 10000))

    def _select_entrance(self, requested: str) -> _EntranceSpec:
        if requested:
            for spec in self._config.entrance_scenes:
                if spec.scene == requested:
                    return spec
            if requested in self._runtime.scenes:
                return _EntranceSpec(scene=requested)
        candidates = [spec for spec in self._config.entrance_scenes if spec.scene != self._last_entrance_scene]
        return self._rng.choice(candidates or list(self._config.entrance_scenes))

    def _select_exit(self, requested: str) -> str:
        if requested and requested in self._runtime.scenes:
            return requested
        candidates = [scene for scene in self._config.exit_scenes if scene != self._last_exit_scene]
        pool = candidates or list(self._config.exit_scenes)
        return self._rng.choice(pool) if pool else ""

    def play_exit(self, payload: Mapping[str, Any] | None = None) -> int:
        """播放退场演出并返回本次退场总时长（毫秒）。

        :param payload: 可选上下文数据，可通过 ``scene`` 指定退场场景名称。
        :return: 本次退场演出预计持续毫秒数，无可用场景时返回 0。
        """
        data = payload or {}
        requested = str(data.get("scene") or "").strip()
        scene_name = self._select_exit(requested)
        if not scene_name or scene_name not in self._runtime.scenes:
            return 0
        self._last_exit_scene = scene_name
        was_in_entrance = self._now_ms < self._entrance_until_ms
        self._cancel_active(end_entrance=True)
        if was_in_entrance and self._pose.gesture:
            self._animator = self._runtime.animator_cls(
                self._runtime.akaribot,
                seed=self._seed + self._now_ms,
                automatic=True,
            )
            self._pose, _ = self._animator.advance_to(self._now_ms)
            self._recenter_x = 0.0
        duration_ms = self._schedule_scene(
            scene_name,
            mood="exit",
            clear_queue=False,
            mark_story_cooldown=False,
        )
        self._exiting = True
        self._exit_until_ms = self._now_ms + duration_ms
        self._busy_until_ms = self._exit_until_ms
        self._mood = "exit"
        return int(duration_ms)

    def interact(self, action: str = "click", payload: Mapping[str, Any] | None = None) -> None:
        """处理点击、双击表演与悬停等直接交互。

        :param action: 交互操作标识，支持 ``click``、``pet``、``double_click``、``perform`` 与 ``hover``。
        :param payload: 可选附加参数。
        """
        if self._exiting:
            return
        data = payload or {}
        if action in ("click", "pet"):
            self._handle_click()
            return
        if action in ("double_click", "perform"):
            requested = str(data.get("scene") or data.get("story") or "").strip()
            self._handle_perform(requested)
            return
        if action == "hover":
            self._handle_hover()

    def react(self, event_kind: str, payload: Mapping[str, Any] | None = None) -> bool | None:
        """响应 TUI 页面切换、状态变化与界面事件。

        :param event_kind: 事件类型标识。
        :param payload: 可选事件数据。
        :return: 对 ``page_state`` 事件返回是否已处理或无需重试，其余事件返回 ``None``。
        """
        data = payload or {}
        if event_kind == "pet_mode":
            self._react_pet_mode(data)
            return None
        if self._exiting:
            return False if event_kind == "page_state" else None
        if event_kind == "page_changed":
            self._react_page_changed(data)
        elif event_kind == "page_state":
            return self._react_page_state(data)
        elif event_kind == "notify":
            self._react_notify(data)
        elif event_kind == "theme_changed":
            self._react_theme_changed(data)
        elif event_kind == "instance_switched":
            self._react_instance_switched()
        elif event_kind == "resize":
            self._react_resize(data)
        elif event_kind == "drag_start":
            self._react_drag_start()
        elif event_kind == "drag_end":
            self._react_drag_end()
        elif event_kind == "pet_walk":
            self._react_pet_walk(data)
        elif event_kind == "pet_stop":
            self._react_pet_stop(data)
        return None

    def reset_idle(self) -> None:
        """清除队列中的待执行动作并重置待机计时器。"""
        self._queue.clear()
        self._strolling = False
        self._returning_center = False
        self._exiting = False
        self._exit_until_ms = 0
        self._page_greeting_until_ms = 0
        self._busy_until_ms = self._now_ms
        self._mood = "idle"
        self._idle_next_ms = self._now_ms + self._rng.randint(8000, 14000)

    def _advance_timeline(self, target_ms: int) -> None:
        while self._queue:
            self._queue.sort(key=lambda item: item[0])
            due_ms = self._queue[0][0]
            if due_ms > target_ms:
                break
            self._now_ms = due_ms
            self._pose, _ = self._animator.advance_to(self._now_ms)
            _, method, args = self._queue.pop(0)
            getattr(self._animator, method)(*args)
        self._now_ms = target_ms
        self._pose, _ = self._animator.advance_to(self._now_ms)

    def _lead_to_front_ms(self) -> int:
        if (
            not self._animator.walking
            and self._animator.segment.action == "idle"
            and self._pose.action == "idle"
            and self._pose.head == 0
        ):
            return 0
        self._animator.stop("front")
        seg = self._animator.segment
        now = self._animator.time_ms
        rem = max(0, (seg.end - now) if seg.end is not None else 0)
        if seg.action == "idle":
            return 0
        if seg.action == "turn":
            end_angle = (seg.angle + seg.turn) % 8
            dist = min(end_angle, 8 - end_angle)
            return rem + dist * 100 + 20
        dist = min(seg.angle % 8, (8 - (seg.angle % 8)) % 8)
        if seg.action in ("walk", "brake"):
            return rem + 120 + dist * 100 + 20
        return rem + dist * 100 + 20

    def _cancel_active(self, *, end_entrance: bool = False, stop_walk: bool = True) -> None:
        self._queue.clear()
        self._strolling = False
        self._returning_center = False
        self._pet_walking = False
        self._page_greeting_until_ms = 0
        self._animator.gesture("", 0)
        if stop_walk and self._animator.walking:
            self._animator.stop("front")
        if end_entrance:
            self._entrance_until_ms = self._now_ms

    def _enqueue(self, offset_ms: int, method: str, *args: Any) -> None:
        self._queue.append((self._now_ms + max(0, offset_ms), method, args))

    def _schedule_scene(
        self,
        scene_name: str,
        *,
        mood: str,
        clear_queue: bool = True,
        mark_story_cooldown: bool = False,
        start_ms: int = 0,
    ) -> int:
        scene = self._runtime.scenes[scene_name]
        if clear_queue:
            self._cancel_active()
        needs_front = scene.entry == "front"
        lead_ms = self._lead_to_front_ms() if needs_front else 0
        for command in scene.commands:
            offset_ms, method, *args = command
            self._enqueue(lead_ms + offset_ms, method, *args)
        # 跳过墙后探头前段的入墙退场阶段，使入场动画直接从墙后隐藏姿态开始。
        skip_ms = max(0, min(int(start_ms), scene.duration)) if lead_ms == 0 else 0
        self._advance_timeline(self._now_ms + skip_ms)
        remaining_ms = lead_ms + scene.duration - skip_ms
        self._busy_until_ms = max(self._busy_until_ms, self._now_ms + remaining_ms)
        self._mood = mood
        if mark_story_cooldown:
            self._story_cooldown_until_ms = self._now_ms + remaining_ms + self._rng.randint(20000, 32000)
        self._idle_next_ms = max(self._idle_next_ms, self._busy_until_ms + self._rng.randint(6000, 11000))
        return remaining_ms

    def _play_expression(
        self,
        name: str,
        *,
        duration_ms: int = 2000,
        mood: str | None = None,
        interrupt: bool = False,
        jump: bool = False,
        side: str = "right",
    ) -> None:
        needs_stop = (
            interrupt
            or jump
            or self._animator.walking
            or self._pet_walking
            or self._strolling
            or self._returning_center
            or self._pose.action != "idle"
            or self._pose.head != 0
        )
        if needs_stop:
            self._cancel_active()
        lead_ms = self._lead_to_front_ms() if needs_stop else 0
        if jump:
            self._enqueue(lead_ms, "jump")
        if name == "wink":
            self._enqueue(lead_ms, "express", "wink", 280, side)
            self._enqueue(lead_ms + 320, "express", "happy", max(600, duration_ms - 320))
        else:
            self._enqueue(lead_ms, "express", name, duration_ms, side)
        self._mood = mood or name
        self._busy_until_ms = max(self._busy_until_ms, self._now_ms + lead_ms + duration_ms)
        self._idle_next_ms = max(
            self._idle_next_ms, self._now_ms + lead_ms + duration_ms + self._rng.randint(5000, 9000)
        )
        self._advance_timeline(self._now_ms)

    def _apply_reaction(
        self,
        spec: _ReactionSpec,
        *,
        interrupt: bool = True,
        duration_override: int | None = None,
    ) -> None:
        target = self._rng.choice(spec.targets)
        if spec.kind == "scene":
            self._schedule_scene(target, mood=target, clear_queue=True)
            return
        self._play_expression(
            target,
            duration_ms=spec.duration_ms if duration_override is None else duration_override,
            mood=target,
            interrupt=interrupt,
            jump=spec.jump,
        )

    def _handle_click(self) -> None:
        if self._now_ms - self._last_click_ms <= self._config.click_streak_window_ms:
            self._click_streak += 1
        else:
            self._click_streak = 1
        self._last_click_ms = self._now_ms
        self._cancel_active(end_entrance=True)
        self._busy_until_ms = self._now_ms + 1200

        if self._click_streak == 1:
            expr, do_jump = self._rng.choice(self._config.click_stage_1)
            side = self._rng.choice(("right", "left"))
            self._play_expression(expr, duration_ms=1900, mood=expr, interrupt=True, jump=do_jump, side=side)
            return
        if self._click_streak <= 3:
            expr = self._rng.choice(self._config.click_stage_2)
            self._play_expression(expr, duration_ms=2000, mood=expr, interrupt=True)
            return
        if self._click_streak == 4:
            expr = self._config.click_stage_4
            self._play_expression(expr, duration_ms=2000, mood=expr, interrupt=True)
            return
        if self._click_streak == 5:
            expr = self._config.click_stage_5
            self._play_expression(expr, duration_ms=2000, mood=expr, interrupt=True)
            return

        first_expr, recovery_expr = self._config.click_stage_max
        lead_ms = self._lead_to_front_ms()
        self._enqueue(lead_ms, "express", first_expr, 2400)
        self._enqueue(lead_ms + 2520, "express", recovery_expr, 1800)
        self._busy_until_ms = self._now_ms + lead_ms + 2520
        self._mood = first_expr
        self._idle_next_ms = max(self._idle_next_ms, self._now_ms + lead_ms + 4800 + self._rng.randint(5000, 9000))
        self._advance_timeline(self._now_ms)

    def _handle_perform(self, requested: str) -> None:
        scenes = self._config.showcase_scenes
        if requested and requested in self._runtime.scenes:
            scene_name = requested
        else:
            scene_name = scenes[self._perform_index % len(scenes)]
            self._perform_index += 1
        self._entrance_until_ms = self._now_ms
        self._schedule_scene(scene_name, mood=scene_name, clear_queue=True, mark_story_cooldown=True)

    def _handle_hover(self) -> None:
        if self._exiting or self._now_ms < self._busy_until_ms:
            return
        if self._now_ms - self._last_hover_ms < self._config.hover_cooldown_ms:
            return
        if self._pet_walking or self._strolling or self._returning_center or self._animator.walking:
            self._last_hover_ms = self._now_ms
            self._animator.blink()
            self._advance_timeline(self._now_ms)
            return
        self._last_hover_ms = self._now_ms
        if self._rng.random() < 0.5:
            self._animator.blink()
            self._mood = "smile"
            self._busy_until_ms = max(self._busy_until_ms, self._now_ms + 320)
            self._advance_timeline(self._now_ms)
            return
        side = self._rng.choice(("right", "left"))
        hover_expr = self._config.hover_expression
        self._play_expression(hover_expr, duration_ms=900, mood=hover_expr, side=side)

    def _trigger_idle(self) -> None:
        if not self._pet_mode and self._pose.action == "idle":
            drift = self._pose.position - self._recenter_x
            if abs(drift) >= 0.04:
                self._start_return_stroll(drift)
                return

        if self._now_ms >= self._story_cooldown_until_ms and self._rng.random() < 0.4:
            candidates = [name for name in self._config.showcase_scenes if name != self._last_idle_story]
            story = self._rng.choice(candidates or list(self._config.showcase_scenes))
            self._last_idle_story = story
            self._schedule_scene(story, mood=story, clear_queue=True, mark_story_cooldown=True)
            return

        roll = self._rng.random()
        if roll < 0.55:
            expr = self._rng.choice(self._config.idle_expressions)
            duration = self._idle_expression_duration(expr)
            side = self._rng.choice(("right", "left"))
            self._play_expression(expr, duration_ms=duration, mood=expr, side=side)
            self._idle_next_ms = self._now_ms + duration + self._rng.randint(6000, 11000)
            return

        if roll < 0.8:
            look_dir = self._rng.choice(("front_left", "front_right"))
            self._cancel_active()
            self._enqueue(0, "turn", look_dir)
            self._enqueue(900, "blink")
            self._enqueue(1400, "turn", "front")
            self._busy_until_ms = self._now_ms + 1600
            self._mood = "idle"
            self._idle_next_ms = self._busy_until_ms + self._rng.randint(6000, 11000)
            self._advance_timeline(self._now_ms)
            return

        if (
            not self._pet_mode
            and self._pose.action == "idle"
            and self._pose.head == 0
            and abs(self._pose.position - self._recenter_x) < 0.02
        ):
            self._start_mini_stroll()
            return

        expr = self._rng.choice(self._config.idle_expressions)
        duration = self._idle_expression_duration(expr)
        self._play_expression(expr, duration_ms=duration, mood=expr)
        self._idle_next_ms = self._now_ms + duration + self._rng.randint(7000, 12000)

    def _idle_expression_duration(self, expr: str) -> int:
        if expr == "wink":
            return 280
        base = self._rng.randint(2000, 2600)
        scene = self._runtime.scenes.get(expr)
        if scene is not None:
            return max(base, int(scene.duration) - 200)
        return base

    def _start_return_stroll(self, drift: float) -> None:
        direction = "left" if drift > 0 else "right"
        self._cancel_active()
        self._enqueue(0, "move", direction)
        self._enqueue(2200, "stop", "front")
        self._returning_center = True
        self._return_sign = 1 if drift > 0 else -1
        self._mood = "stroll"
        self._idle_next_ms = self._now_ms + 3000
        self._advance_timeline(self._now_ms)

    def _start_mini_stroll(self) -> None:
        first_dir = self._rng.choice(("right", "left"))
        second_dir = "left" if first_dir == "right" else "right"
        self._cancel_active()
        # 往返 2 段均从正面站立起步且时长对称，完整执行后净水平位移为 0。
        self._enqueue(0, "move", first_dir)
        self._enqueue(620, "stop", "front")
        self._enqueue(1280, "blink")
        self._enqueue(1480, "move", second_dir)
        self._enqueue(2100, "stop", "front")
        self._strolling = True
        self._stroll_until_ms = self._now_ms + 2640
        self._busy_until_ms = self._now_ms + 2640
        self._mood = "stroll"
        self._idle_next_ms = self._busy_until_ms + self._rng.randint(7000, 12000)
        self._advance_timeline(self._now_ms)

    def _react_page_changed(self, data: Mapping[str, Any]) -> None:
        self._last_state_key = None
        if self._now_ms < self._entrance_until_ms:
            return
        page = str(data.get("page") or "").strip().lower()
        reaction = self._config.page_reactions.get(page)
        if reaction is None:
            default_expr = self._config.default_page_expression
            self._play_expression(default_expr, duration_ms=1600, mood=default_expr, interrupt=True)
            self._page_greeting_until_ms = self._busy_until_ms
            return
        self._apply_reaction(reaction, interrupt=True)
        self._page_greeting_until_ms = self._busy_until_ms if reaction.kind == "express" else 0

    def _react_page_state(self, data: Mapping[str, Any]) -> bool:
        if self._now_ms < self._entrance_until_ms:
            return False
        page = str(data.get("page") or "").strip().lower()
        resolved = self._classify_page_state(page, data)
        if resolved is None:
            return True
        dedupe_key, state_name = resolved
        table = self._config.state_reactions.get(page)
        if not table:
            return True
        spec = table.get(state_name)
        if spec is None:
            return True
        if self._last_state_key == (page, dedupe_key):
            return True
        greeting_only = self._page_greeting_until_ms > 0 and self._busy_until_ms <= self._page_greeting_until_ms
        if not spec.urgent and self._now_ms < self._busy_until_ms and not greeting_only:
            return False
        self._page_greeting_until_ms = 0
        self._last_state_key = (page, dedupe_key)
        self._apply_reaction(spec, interrupt=True, duration_override=2200)
        return True

    def _classify_page_state(self, page: str, data: Mapping[str, Any]) -> tuple[str, str] | None:
        if page == "dashboard":
            if _as_int(data.get("errors")) > 0:
                return ("errors", "errors")
            if _as_int(data.get("placeholders")) > 0 or bool(data.get("unconfigured")):
                return ("placeholders", "placeholders")
            if data.get("running") is True:
                return ("running", "running")
            if data.get("running") is False or bool(data.get("stopped")):
                return ("stopped", "stopped")
            return None

        if page == "run":
            if bool(data.get("busy")):
                return ("busy", "busy")
            if data.get("running") is True:
                return ("running", "running")
            if data.get("running") is False or bool(data.get("stopped")):
                return ("stopped", "stopped")
            return None

        if page == "logs":
            if bool(data.get("has_error")) or _as_int(data.get("errors")) > 0:
                return ("has_error", "has_error")
            if bool(data.get("paused")):
                return ("paused", "paused")
            if bool(data.get("following")):
                return ("following", "following")
            return None

        if page == "doctor":
            errors = _as_int(data.get("errors"))
            warnings = _as_int(data.get("warnings"))
            if errors > 0:
                return ("errors", "errors")
            if warnings > 0:
                return ("warnings", "warnings")
            if bool(data.get("loaded")) and errors == 0 and warnings == 0:
                return ("clean", "clean")
            return None

        if page == "config":
            if bool(data.get("dirty")):
                return ("dirty", "dirty")
            if _as_int(data.get("placeholders")) > 0:
                return ("placeholders", "placeholders")
            if data.get("dirty") is False or bool(data.get("clean")):
                return ("clean", "clean")
            return None

        if page == "adapters":
            if _as_int(data.get("enabled")) > 0:
                return ("enabled", "enabled")
            if _as_int(data.get("missing")) > 0:
                return ("missing", "missing")
            return None

        if page == "modules":
            if bool(data.get("busy")):
                return ("busy", "busy")
            if _as_int(data.get("installed")) > 0:
                return ("installed", "installed")
            return None

        if page == "environment":
            if bool(data.get("busy")):
                return ("busy", "busy")
            if _as_int(data.get("missing")) > 0:
                return ("missing", "missing")
            return None

        if page == "database":
            if bool(data.get("dirty")):
                return ("dirty", "dirty")
            table = data.get("table")
            if table:
                return (f"table:{table}", "table")
            return None

        if page == "dev":
            if bool(data.get("busy")):
                return ("busy", "busy")
            if data.get("test_ok") is True:
                return ("test_ok", "test_ok")
            if data.get("test_ok") is False:
                return ("test_fail", "test_fail")
            return None

        if page == "docs":
            if bool(data.get("busy")):
                return ("busy", "busy")
            if bool(data.get("serving")) or bool(data.get("dev")):
                return ("serving", "serving")
            return None

        if page == "misc":
            if bool(data.get("busy")):
                return ("busy", "busy")
            return ("idle", "idle")

        return None

    def _trigger_event_spec(self, key: str, *, interrupt: bool = True) -> None:
        spec = self._config.event_reactions.get(key)
        if spec is None:
            return
        self._apply_reaction(spec, interrupt=interrupt)

    def _react_notify(self, data: Mapping[str, Any]) -> None:
        severity = str(data.get("severity") or "information").strip().lower()
        if severity == "error":
            if self._now_ms < self._entrance_until_ms:
                self._mood = "error"
                return
            self._trigger_event_spec("notify_error", interrupt=True)
            return
        if self._now_ms < self._entrance_until_ms or self._now_ms < self._busy_until_ms:
            return
        key = "notify_warning" if severity == "warning" else "notify_info"
        self._trigger_event_spec(key, interrupt=True)

    def _react_theme_changed(self, data: Mapping[str, Any]) -> None:
        if self._now_ms < self._entrance_until_ms:
            return
        self._trigger_event_spec("theme_dark" if bool(data.get("dark")) else "theme_light", interrupt=True)

    def _react_instance_switched(self) -> None:
        self._last_state_key = None
        if self._now_ms < self._entrance_until_ms:
            return
        self._trigger_event_spec("instance_switched", interrupt=True)

    def _react_resize(self, data: Mapping[str, Any]) -> None:
        if self._now_ms < self._entrance_until_ms:
            return
        raw_delta = data.get("delta")
        delta = _as_int(raw_delta) if raw_delta is not None else 0
        if bool(data.get("reset")) or delta == 0:
            self._last_resize_ms = self._now_ms
            self._last_resize_dir = 0
            self._trigger_event_spec("resize_reset", interrupt=True)
            return
        direction = 1 if delta > 0 else -1
        if direction == self._last_resize_dir and self._now_ms - self._last_resize_ms < 600:
            return
        self._last_resize_ms = self._now_ms
        self._last_resize_dir = direction
        self._trigger_event_spec("resize_grow" if direction > 0 else "resize_shrink", interrupt=True)

    def _react_drag_start(self) -> None:
        if self._pet_walking:
            self._pet_walking = False
            self._animator.stop("front")
        if self._now_ms < self._entrance_until_ms:
            return
        self._trigger_event_spec("drag_start", interrupt=True)

    def _react_drag_end(self) -> None:
        if self._now_ms < self._entrance_until_ms:
            return
        self._trigger_event_spec("drag_end", interrupt=True)

    def _react_pet_mode(self, data: Mapping[str, Any]) -> None:
        active = bool(data.get("active"))
        self._pet_mode = active
        if active:
            self._strolling = False
            self._recenter_x = self._pose.position
            return
        if self._pet_walking:
            self._pet_walking = False
            self._animator.stop("front")
            if self._mood == "walk":
                self._mood = "idle"
            self._advance_timeline(self._now_ms)

    def _react_pet_walk(self, data: Mapping[str, Any]) -> None:
        direction = str(data.get("direction") or "").strip().lower()
        if direction not in ("left", "right"):
            return
        if self._now_ms < self._entrance_until_ms:
            return
        self._cancel_active()
        self._pet_mode = True
        self._pet_walking = True
        self._animator.move(direction)
        self._mood = "walk"
        self._advance_timeline(self._now_ms)

    def _react_pet_stop(self, data: Mapping[str, Any]) -> None:
        facing = str(data.get("facing") or "front").strip().lower()
        if facing not in ("front", "front_left", "front_right"):
            facing = "front"
        self._pet_walking = False
        self._animator.stop(facing)
        if self._mood == "walk":
            self._mood = "idle"
        self._idle_next_ms = max(self._idle_next_ms, self._now_ms + self._rng.randint(2500, 4500))
        self._advance_timeline(self._now_ms)


def create_mascot_slot(seed: int | None = None) -> AkariMascotSlot | None:
    """创建像素形象插槽提供方。

    未安装 Pillow、缺少配置文件或像素运行时不可用时返回 ``None``。

    :param seed: 随机调度种子，为 ``None`` 时自动生成随机种子。
    :return: 插槽提供方实例，依赖或运行时缺失时返回 ``None``。
    """
    runtime = _load_pixel_runtime()
    if runtime is None:
        return None
    return AkariMascotSlot(seed=seed, _runtime=runtime)
