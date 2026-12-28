"""品牌资源包的内容与立绘保真度测试。"""

from pathlib import Path
import sys
import tomllib

from akaribot.assets.brand import brand_dir
from akaribot.assets.brand.tui_slot import PixelFrame, SlotDescriptor, create_mascot_slot
from akaribot.testing import Tester, func_case

# 原件规格为 2000 × 2000 全彩 RGBA，降采样或转换调色板均会导致画面明显模糊。
CHARACTER_SIZE = (2000, 2000)
CHARACTER_MODE = "RGBA"
# 体积下限设为原件的约 70%，正常重新导出高于该值，有损压缩远低于该值。
CHARACTER_MIN_BYTES = 2 * 1024 * 1024

REQUIRED_FILES = (
    "character_marked.png",
    "character_dress_detail.png",
    "akaribot_logo.png",
    "akaribot_logo_dark.png",
    "akaribot_avatar.jpg",
    "credits.txt",
    "LICENSE",
)


REQUIRED_PIXEL_FILES = (
    "preview.py",
    "characters/akaribot/arms.py",
    "characters/akaribot/expressions_comedy.py",
    "characters/akaribot/expressions_active.py",
    "characters/akaribot/expressions_kinetic.py",
    "characters/akaribot/expressions_creative.py",
    "characters/akaribot/stories_entrances.py",
    "characters/akaribot/stories_playful.py",
    "characters/akaribot/stories_comedy.py",
    "characters/akaribot/stories_poetic.py",
    "characters/akaribot/stories_portals.py",
    "review/index.html",
    "review/preview.js",
    "review/pyodide-worker.js",
    "review/icon.png",
    "review/pixel_runtime.zip",
    "review/directions.png",
    "review/expressions.png",
    "review/adjacent.png",
    "review/stories.png",
    "review/terminal.png",
)


def _test_brand_dir_holds_every_asset():
    directory = brand_dir()
    pixel = directory / "pixel"
    return (
        all((directory / name).is_file() for name in REQUIRED_FILES)
        and all((pixel / f"akaribot_{size}.png").is_file() for size in (25, 50, 100))
        and all((pixel / name).is_file() for name in REQUIRED_PIXEL_FILES)
    )


def _test_character_artwork_keeps_original_fidelity():
    from PIL import Image

    path = brand_dir() / "character_marked.png"
    with Image.open(path) as image:
        size = image.size
        mode = image.mode
    return size == CHARACTER_SIZE and mode == CHARACTER_MODE and path.stat().st_size >= CHARACTER_MIN_BYTES


def _test_logo_is_a_readable_png():
    from PIL import Image

    path = brand_dir() / "akaribot_logo.png"
    with Image.open(path) as image:
        image.verify()
        size = image.size
    return size[0] > 0 and size[1] > 0 and path.stat().st_size > 1024


def _test_dark_logo_is_a_readable_png():
    from PIL import Image

    path = brand_dir() / "akaribot_logo_dark.png"
    with Image.open(path) as image:
        image.verify()
        size = image.size
    return size[0] > 0 and size[1] > 0 and path.stat().st_size > 1024


def _test_credits_is_not_empty():
    text = (brand_dir() / "credits.txt").read_text(encoding="utf-8").strip()
    return len(text) > 0


def _test_license_is_bundled_with_the_artwork():
    text = (brand_dir() / "LICENSE").read_text(encoding="utf-8")
    return "OasisAkari" in text and "SAWARATSUKI" in text


def _test_no_stray_build_artifacts_beside_the_assets():
    directory = Path(brand_dir())
    # `.DS_Store` 由访达写入，列入允许集合以免干扰打包产物检查。
    allowed = {
        *REQUIRED_FILES,
        "__init__.py",
        "catalog.py",
        "tui_slot.py",
        "tui_slot.toml",
        "manifest.toml",
        "__pycache__",
        "docs",
        "pixel",
        ".DS_Store",
    }
    return all(child.name in allowed for child in directory.iterdir())


def _test_mascot_slot_descriptor():
    slot = create_mascot_slot(seed=7)
    if slot is None:
        return False
    desc = slot.descriptor
    return (
        isinstance(desc, SlotDescriptor)
        and desc.slot == "mascot"
        and desc.provider_id == "akaribot"
        and desc.title == "小可"
        and desc.min_size == 25
        and desc.max_size == 100
        and desc.default_size == 28
        and len(desc.expressions) == len(slot._runtime.akaribot.expressions)
        and len(desc.expressions) == 47
        and desc.gestures == ("read", "peek")
        and len(desc.stories) == len(slot._runtime.stories)
        and len(desc.stories) == 29
    )


def _test_mascot_slot_entrance_and_render_sizes():
    expected_entrances = {
        "mirror_out",
        "peek",
        "book_portal_in",
        "petal_drop_in",
        "clockwork_in",
        "parasol_rain",
        "bubble_float_in",
    }
    seen_entrances = set()
    for seed in range(120):
        probe = create_mascot_slot(seed=seed)
        if probe is None:
            return False
        probe.play_entrance({"instance": "demo"})
        seen_entrances.add(probe._last_entrance_scene)
        if seen_entrances == expected_entrances:
            break
    if seen_entrances != expected_entrances:
        return False

    slot = create_mascot_slot(seed=7)
    if slot is None:
        return False
    slot.play_entrance({"instance": "demo"})
    first_scene = slot._last_entrance_scene
    slot.play_entrance({"instance": "demo"})
    if slot._last_entrance_scene == first_scene:
        return False

    slot.play_entrance({"instance": "demo", "scene": "mirror_out"})
    if slot.render(28).mood != "entrance":
        return False
    slot.advance(0)
    slot.advance(-20)
    seen_faces = set()
    for _ in range(36):
        slot.advance(100)
        seen_faces.add(slot._animator.face.name)
    if not {"surprise", "laugh", "wink"} <= seen_faces:
        return False

    for entrance_name in ("book_portal_in", "petal_drop_in", "clockwork_in", "parasol_rain", "bubble_float_in"):
        entry_slot = create_mascot_slot(seed=17)
        if entry_slot is None:
            return False
        entry_slot.play_entrance({"instance": "demo", "scene": entrance_name})
        empty_frame = entry_slot.render(36)
        if empty_frame.mood != "entrance" or any(empty_frame.pixels):
            return False
        for _ in range(10):
            entry_slot.advance(160)
        mid_frame = entry_slot.render(36)
        if not any(mid_frame.pixels):
            return False
        for _ in range(20):
            entry_slot.advance(160)
        if entry_slot._pose.gesture != "":
            return False

    peek_slot = create_mascot_slot(seed=13)
    if peek_slot is None:
        return False
    peek_slot.play_entrance({"instance": "demo", "scene": "peek"})
    initial_peek = peek_slot.render(40)
    left_empty = all(initial_peek.pixels[row * 40 + col] == 0 for row in range(40) for col in range(16))
    wall_visible = any(initial_peek.pixels[row * 40 + 39] != 0 for row in range(40))
    if not (
        initial_peek.mood == "entrance"
        and peek_slot._pose.gesture == "peek"
        and peek_slot._pose.gesture_ms == 360
        and left_empty
        and wall_visible
    ):
        return False
    for _ in range(4):
        peek_slot.advance(130)
    peeking_frame = peek_slot.render(40)
    peeking_out = any(peeking_frame.pixels[row * 40 + col] != 0 for row in range(40) for col in range(16))
    for _ in range(13):
        peek_slot.advance(200)
    if not (peeking_out and peek_slot._pose.gesture == ""):
        return False

    for requested, expected in ((25, 25), (32, 32), (50, 50), (100, 100), (10, 25), (150, 100)):
        frame = slot.render(requested)
        if not (
            isinstance(frame, PixelFrame)
            and not hasattr(frame, "caption")
            and frame.size == expected
            and len(frame.pixels) == expected * expected
            and len(frame.palette) == len(frame.xterm)
            and frame.palette[0] is None
            and max(frame.pixels) < len(frame.palette)
            and frame.headroom > 0
            and len(frame.offset) == 2
            and len(frame.pivot2) == 2
        ):
            return False
    cached = slot.render(32)
    return cached.pixels == slot.render(32).pixels


def _test_mascot_slot_interactions():
    slot = create_mascot_slot(seed=11)
    if slot is None:
        return False
    moods = []
    for _ in range(6):
        slot.interact("click")
        slot.advance(200)
        moods.append(slot.render(28).mood)
    if moods[3] != "flustered" or moods[4] != "panic" or moods[5] != "dizzy":
        return False

    seen_perform = []
    for _ in range(22):
        slot.interact("double_click")
        slot.advance(160)
        seen_perform.append(slot.render(28).mood)
    non_showcase = {
        "peek",
        "mirror_in",
        "mirror_out",
        "book_portal_in",
        "petal_drop_in",
        "clockwork_in",
        "parasol_rain",
        "bubble_float_in",
        "book_portal_out",
        "puddle_melt_out",
    }
    if len(set(seen_perform)) != 22 or bool(non_showcase & set(seen_perform)):
        return False

    # 演出期间触发悬停会继续保持当前演出，演出结束并经过冷却间隔后即可触发悬停反馈。
    slot.interact("hover")
    if slot.render(28).mood != seen_perform[-1]:
        return False
    for _ in range(30):
        slot.advance(250)
    slot.interact("hover")
    hover_mood = slot.render(28).mood
    return hover_mood in {"smile", "wink"}


def _test_mascot_slot_events_and_idle():
    slot = create_mascot_slot(seed=19)
    if slot is None:
        return False
    slot.play_entrance({"instance": "alpha"})
    slot.advance(200)
    slot.react("page_changed", {"page": "logs"})
    if slot.render(28).mood != "entrance":
        return False

    for _ in range(20):
        slot.advance(250)

    pages = (
        "dashboard",
        "run",
        "logs",
        "doctor",
        "config",
        "adapters",
        "modules",
        "environment",
        "database",
        "dev",
        "docs",
        "misc",
    )
    for page in pages:
        slot.react("page_changed", {"page": page})
        slot.advance(120)
        if not slot.render(28).mood:
            return False

    state_samples = (
        {"page": "dashboard", "errors": 1},
        {"page": "dashboard", "placeholders": 2},
        {"page": "dashboard", "running": True},
        {"page": "dashboard", "running": False},
        {"page": "run", "busy": True},
        {"page": "run", "running": True},
        {"page": "run", "running": False},
        {"page": "logs", "has_error": True},
        {"page": "logs", "paused": True},
        {"page": "logs", "following": True},
        {"page": "doctor", "errors": 1},
        {"page": "doctor", "warnings": 1},
        {"page": "doctor", "loaded": True, "errors": 0, "warnings": 0},
        {"page": "config", "dirty": True},
        {"page": "config", "placeholders": 1},
        {"page": "config", "dirty": False},
        {"page": "adapters", "enabled": 1},
        {"page": "adapters", "missing": 1},
        {"page": "modules", "busy": True},
        {"page": "modules", "installed": 3},
        {"page": "environment", "busy": True},
        {"page": "environment", "missing": 1},
        {"page": "database", "dirty": True},
        {"page": "database", "table": "users"},
        {"page": "dev", "busy": True},
        {"page": "dev", "test_ok": True},
        {"page": "dev", "test_ok": False},
        {"page": "docs", "busy": True},
        {"page": "docs", "serving": True},
        {"page": "misc", "busy": True},
        {"page": "misc", "busy": False},
    )
    for sample in state_samples:
        slot.react("page_state", sample)
        slot.advance(250)
        for _ in range(22):
            slot.advance(250)
        slot.render(28)

    for severity in ("error", "warning", "information"):
        slot.react("notify", {"severity": severity, "title": "status"})
        slot.advance(160)
        if not slot.render(28).mood:
            return False

    slot.react("theme_changed", {"dark": True})
    if slot.render(28).mood not in {"wink", "preen"}:
        return False
    slot.react("theme_changed", {"dark": False})
    if slot.render(28).mood not in {"bloom", "preen"}:
        return False
    slot.react("instance_switched", {"name": "prod"})
    if slot.render(28).mood not in {"wave", "sparkle", "curtsy", "heart_toss"}:
        return False
    slot.react("resize", {"size": 40, "delta": 4})
    if slot.render(28).mood not in {"sparkle", "preen", "eager", "stare", "knock_glass"}:
        return False
    slot.react("resize", {"size": 26, "delta": -4})
    if slot.render(28).mood != "peek":
        return False
    slot.react("resize", {"size": 28, "delta": 0})
    if slot.render(28).mood != "happy":
        return False
    slot.react("drag_start")
    if slot.render(28).mood != "surprise":
        return False
    slot.react("drag_end")
    if slot.render(28).mood not in {"happy", "proud", "wave", "curtsy", "knock_glass"}:
        return False

    slot.reset_idle()
    max_abs_offset = 0
    idle_moods = set()
    idle_gestures = set()
    for step in range(450):
        slot.advance(120)
        idle_gestures.add(slot._pose.gesture)
        if step % 5 == 0:
            frame = slot.render(28)
            idle_moods.add(frame.mood)
            max_abs_offset = max(max_abs_offset, abs(frame.offset[0]))
    non_idle_portals = {
        "peek",
        "mirror_in",
        "mirror_out",
        "book_portal_in",
        "petal_drop_in",
        "clockwork_in",
        "parasol_rain",
        "bubble_float_in",
        "book_portal_out",
        "puddle_melt_out",
    }
    return max_abs_offset <= 16 and not (non_idle_portals & idle_moods) and not (non_idle_portals & idle_gestures)


def _test_mascot_slot_pet_walk_events():
    slot = create_mascot_slot(seed=17)
    if slot is None:
        return False
    slot.react("pet_mode", {"active": True})
    slot.react("pet_walk", {"direction": "right"})
    saw_walk = False
    max_offset_x = 0
    for _ in range(18):
        slot.advance(100)
        if slot._pose.action in ("turn", "walk"):
            saw_walk = True
        frame = slot.render(28)
        max_offset_x = max(max_offset_x, abs(frame.offset[0]))
    if not saw_walk or max_offset_x != 0 or slot.render(28).mood != "walk":
        return False

    slot.react("pet_stop", {"facing": "front"})
    for _ in range(10):
        slot.advance(100)
    stopped_front = slot._pose.action == "idle" and slot._pose.head == 0 and slot.render(28).mood == "idle"

    slot.react("pet_walk", {"direction": "left"})
    slot.advance(200)
    slot.interact("hover")
    hover_keeps_walk = slot.is_pet_walking and slot.render(28).mood == "walk"
    slot.react("notify", {"severity": "information", "title": "info"})
    notify_stops_walk = not slot.is_pet_walking and slot.render(28).mood != "walk"
    slot.react("pet_walk", {"direction": "right"})
    slot.advance(200)
    slot.interact("double_click", {"scene": "twirl"})
    twirl_stops_walk = not slot.is_pet_walking and slot.render(28).mood == "twirl"
    for _ in range(25):
        slot.advance(200)
    mood_resets_idle = slot.render(28).mood == "idle"
    slot.react("pet_walk", {"direction": "left"})
    slot.advance(200)
    slot.react("pet_mode", {"active": False})
    for _ in range(10):
        slot.advance(100)
    exited_cleanly = not slot._pet_mode and not slot._pet_walking and slot._pose.action == "idle"

    # 非桌宠模式下漫步途中被事件打断时，站立响应事件期间横向偏移保持不变，待机后通过行走回到中央。
    stroll_slot = create_mascot_slot(seed=23)
    if stroll_slot is None:
        return False
    stroll_slot._start_mini_stroll()
    for _ in range(6):
        stroll_slot.advance(100)
    stroll_slot.react("notify", {"severity": "error", "title": "stop"})
    for _ in range(6):
        stroll_slot.advance(100)
    held_offset = stroll_slot.render(28).offset[0]
    for _ in range(10):
        stroll_slot.advance(100)
    no_static_drift = abs(held_offset) > 0 and stroll_slot.render(28).offset[0] == held_offset
    stroll_slot._busy_until_ms = stroll_slot._now_ms
    stroll_slot._idle_next_ms = stroll_slot._now_ms
    stroll_slot.advance(100)
    returns_by_walk = stroll_slot._returning_center and stroll_slot._animator.walking
    for _ in range(30):
        stroll_slot.advance(100)
    returned_center = not stroll_slot._returning_center and abs(stroll_slot.render(28).offset[0]) <= 3

    return (
        stopped_front
        and hover_keeps_walk
        and notify_stops_walk
        and twirl_stops_walk
        and mood_resets_idle
        and exited_cleanly
        and no_static_drift
        and returns_by_walk
        and returned_center
    )


def _test_mascot_slot_exit_scenes():
    expected_exits = {"mirror_in", "book_portal_out", "puddle_melt_out"}
    seen_exits = set()
    for seed in range(60):
        probe = create_mascot_slot(seed=seed)
        if probe is None:
            return False
        duration = probe.play_exit()
        if duration <= 0:
            return False
        seen_exits.add(probe._last_exit_scene)
        if seen_exits == expected_exits:
            break
    if seen_exits != expected_exits:
        return False

    slot = create_mascot_slot(seed=7)
    if slot is None:
        return False
    slot.play_exit()
    first_exit = slot._last_exit_scene
    slot.play_exit()
    if slot._last_exit_scene == first_exit:
        return False

    for scene_name in ("mirror_in", "book_portal_out", "puddle_melt_out"):
        exit_slot = create_mascot_slot(seed=13)
        if exit_slot is None:
            return False
        duration = exit_slot.play_exit({"scene": scene_name})
        if duration <= 0 or not exit_slot.is_exiting or exit_slot.exit_completed:
            return False
        exit_slot.interact("click")
        exit_slot.react("page_changed", {"page": "logs"})
        if not exit_slot.is_exiting or exit_slot.render(32).mood != "exit":
            return False
        elapsed = 0
        while elapsed < duration:
            step = min(200, duration - elapsed)
            exit_slot.advance(step)
            elapsed += step
        if not exit_slot.exit_completed:
            return False
        final_frame = exit_slot.render(32)
        if final_frame.mood != "exit" or any(final_frame.pixels):
            return False
        # 退场结束后继续推进时间线仍保持全透明末帧，直到重新触发入场演出。
        exit_slot.advance(250)
        if any(exit_slot.render(32).pixels):
            return False
        exit_slot.play_entrance({"scene": "mirror_out"})
        exit_slot.advance(250)
        if exit_slot.is_exiting or exit_slot.exit_completed:
            return False
    return True


def _test_mascot_slot_missing_pillow_returns_none():
    saved_pil = sys.modules.get("PIL", ...)
    sys.modules["PIL"] = None  # type: ignore[assignment]
    try:
        return create_mascot_slot() is None
    finally:
        if saved_pil is ...:
            sys.modules.pop("PIL", None)
        else:
            sys.modules["PIL"] = saved_pil  # type: ignore[assignment]


def _test_pixel_animated_webp_export_and_runtime_bundle():
    import importlib.util
    from io import BytesIO
    import zipfile

    from PIL import Image, ImageSequence

    pixel_root = brand_dir() / "pixel"
    runtime_zip = pixel_root / "review" / "pixel_runtime.zip"
    with zipfile.ZipFile(runtime_zip) as archive:
        export_src = archive.read("pixel_actor/export.py").decode("utf-8")
        preview_src = archive.read("preview.py").decode("utf-8")
    if "def webp_animation(" not in export_src or "/api/animation.webp" not in preview_src:
        return False

    pixel_str = str(pixel_root)
    added_path = pixel_str not in sys.path
    if added_path:
        sys.path.insert(0, pixel_str)
    try:
        spec = importlib.util.spec_from_file_location("_akari_brand_preview_test", pixel_root / "preview.py")
        if spec is None or spec.loader is None:
            return False
        preview_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(preview_mod)
        for clip_name, expected_loop, expected_ms in (("read", 0, 3200), ("mirror_in", 1, 2080)):
            mime, raw = preview_mod.render_request(
                "/api/animation.webp", {"clip": clip_name, "size": "32", "face": "auto"}
            )
            if mime != "image/webp":
                return False
            with Image.open(BytesIO(raw)) as animated:
                if animated.format != "WEBP" or not animated.is_animated or animated.n_frames <= 1:
                    return False
                if animated.info.get("loop") != expected_loop:
                    return False
                total_ms = 0
                for frame in ImageSequence.Iterator(animated):
                    frame.load()
                    duration = frame.info.get("duration", 0)
                    if duration <= 0 or duration % 40 != 0:
                        return False
                    total_ms += duration
                if total_ms != expected_ms:
                    return False
    finally:
        if added_path and pixel_str in sys.path:
            sys.path.remove(pixel_str)
    return True


def _test_pyproject_declares_tui_mascot_entry_point():
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    project = data.get("project") or {}
    entry_points = project.get("entry-points") or {}
    slots = entry_points.get("akaribot.tui.slots") or {}
    return (
        project.get("dependencies") == [] and slots.get("mascot") == "akaribot.assets.brand.tui_slot:create_mascot_slot"
    )


@func_case
async def test_brand_assets(tester: Tester):
    """akaribot.assets.brand 品牌资产内容与保真度测试"""
    await tester.test(_test_brand_dir_holds_every_asset, "资产与许可证齐全")
    await tester.test(_test_character_artwork_keeps_original_fidelity, "立绘保持原件规格")
    await tester.test(_test_logo_is_a_readable_png, "日间标志可解码且非空")
    await tester.test(_test_dark_logo_is_a_readable_png, "夜间标志可解码且非空")
    await tester.test(_test_credits_is_not_empty, "制作人员名单非空")
    await tester.test(_test_license_is_bundled_with_the_artwork, "许可证随资源一同分发")
    await tester.test(_test_no_stray_build_artifacts_beside_the_assets, "资源目录无打包残留")
    await tester.test(_test_mascot_slot_descriptor, "像素插槽描述信息完整")
    await tester.test(_test_mascot_slot_entrance_and_render_sizes, "登场演出与多尺寸渲染有效")
    await tester.test(_test_mascot_slot_interactions, "点击、双击演出与悬停交互正常")
    await tester.test(_test_mascot_slot_events_and_idle, "页面事件反应与长时间待机正常")
    await tester.test(_test_mascot_slot_pet_walk_events, "底部桌宠模式行走转向、居中对齐与停止复原正常")
    await tester.test(_test_mascot_slot_exit_scenes, "退场演出覆盖 3 套场景、忽略中途事件并在末帧保持全透明")
    await tester.test(_test_mascot_slot_missing_pillow_returns_none, "缺少 Pillow 时插槽工厂返回 None")
    await tester.test(_test_pixel_animated_webp_export_and_runtime_bundle, "像素动态 WebP 导出与运行时包同步")
    await tester.test(_test_pyproject_declares_tui_mascot_entry_point, "包清单声明 TUI 插槽入口且零依赖")
    return tester
