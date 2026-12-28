import argparse
import base64
import json
import os
import tempfile
import zipfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from io import BytesIO
from math import dist
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageFilter, ImageSequence

from characters.akaribot import _figure, _has_face_transform, akaribot
from characters.akaribot.features import eye
from characters.akaribot.gestures import book, gesture_pose
from characters.akaribot.ink import PAD, Ink
from characters.akaribot.scenes import SCENES, clips, compact_jump, preview_scene
from characters.akaribot.stories import STORIES, Stage
from characters.akaribot.stories_comedy import COMEDY_ALLOW_SCALING, COMEDY_RESTING_START_MS
from characters.akaribot.stories_entrances import ENTRANCE_RESTING_START_MS, ENTRANCE_SCALING_END_MS
from characters.akaribot.stories_playful import PLAYFUL_RESTING_START_MS
from characters.akaribot.stories_poetic import POETIC_ALLOW_SCALING, POETIC_RESTING_START_MS
from characters.akaribot.stories_portals import (
    PORTAL_EMPTY_START_MS,
    PORTAL_RESTING_START_MS,
    PORTAL_SCALING_END_MS,
    PORTAL_SCALING_START_MS,
)
from draw import COLORS
from pixel_actor.export import animation, bounds, export_library, stage
from pixel_actor.layout import layout, pixel
from pixel_actor.model import DIRECTIONS, Face, Pose
from pixel_actor.motion import Animator
from pixel_actor.playback import Library, Player
from pixel_actor.render import Renderer
from pixel_actor.terminal import XTERM, blocks
from build import build_web
from preview import render_angles_raw, render_frame_raw, render_request, runtime_bundle_bytes


BASE = Path(__file__).parent
OUTPUT = BASE / "review"
RENDERER = Renderer(akaribot)
PALETTE = {(*color, 255) for color in COLORS.values()} | {(0, 0, 0, 0)}
IRIS = {COLORS[key] for key in "ijk"}
BOW = {COLORS[key] for key in "pPrR"}
BAND = {COLORS[key] for key in "UVvlL"}
NEIGHBORS = ImageFilter.Kernel((3, 3), (1, 1, 1, 1, 0, 1, 1, 1, 1), scale=1)
STATIC_OVERVIEWS = ("directions.png", "expressions.png", "adjacent.png", "stories.png", "terminal.png")


def _same(first, second, context):
    assert first.size == second.size and first.convert("RGBA").tobytes() == second.convert("RGBA").tobytes(), context


def _chest_bow(grid, view, context, profile):
    if profile:
        center = pixel(grid.axis2 / 2 + (0.10 if grid.size < 65 else 0.09) * grid.size)
        near = center - pixel(0.04 * grid.size)
        assert any(
            view.getpixel((center, row))[:3] in (COLORS["P"], COLORS["t"])
            and view.getpixel((near, row))[:3] in BAND
            and not view.getpixel((center + 3, row))[3]
            for row in range(grid.chin - 1, grid.chin + 3)
        ), (context, "profile bow")
        return
    center = pixel(grid.axis2 / 2 + 0.06 * grid.size) - int(grid.size < 31)
    near = center - pixel(0.08 * grid.size)
    far = center + max(2, pixel(0.04 * grid.size))
    assert any(
        view.getpixel((center, row))[:3] in (COLORS["P"], COLORS["t"])
        and view.getpixel((near, row))[:3] in BAND
        and view.getpixel((far, row))[:3] in BAND
        for row in (grid.chin + 1, grid.chin + 2)
    ), (context, "chest bow")


def _static():
    previous = ()
    fronts = {}
    for size in range(25, 101):
        grid = layout(size)
        profiles = []
        for index, angle in enumerate(DIRECTIONS):
            frame = RENDERER.render(Pose.standing(angle), size)
            image = frame.image
            oblique = angle in ("front_left", "front_right")
            profile = angle in ("left", "right")
            lift = grid.at(0, 1, 2) if oblique or profile else 0
            assert image.size == (size, size) and frame.pivot2 == (size - 1, grid.ground * 2)
            assert not frame.overflow and image.getbbox()[1::2] == (grid.crown - lift, grid.ground + 1), (size, angle)
            assert set(image.get_flattened_data()) <= PALETTE
            assert set(image.getchannel("A").get_flattened_data()) == {0, 255}
            view = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if angle.endswith("left") else image
            if size == 100:
                for column in {"front_right": (22, 40), "right": (33, 52), "front_left": (26, 38)}.get(angle, ()):
                    wing = [image.getpixel((column, row))[:3] for row in range(30)]
                    assert wing.index(COLORS["W"]) < wing.index(COLORS["R"]), (angle, column, "head bow stripe")
                flowers = [col for col in range(size) if view.getpixel((col, grid.ground - 3))[:3] == COLORS["Y"]]
                assert len(flowers) == (2, 2, 1, 0, 0, 0, 1, 2)[index], (angle, "shoe flowers")
                if index in (1, 2, 6, 7):
                    assert sum(flowers) / len(flowers) > grid.axis2 / 2, (angle, "shoe direction")
            if oblique or profile:
                _chest_bow(grid, view, (size, angle), profile)
                inhale = RENDERER.render(replace(Pose.standing(angle), breath=1, inhale=1), size).image
                if angle.endswith("left"):
                    inhale = inhale.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                _chest_bow(grid, inhale, (size, angle, "inhale"), profile)
                setback = grid.at(1, 1, 2) + lift
                bottom = grid.eye_bottom - lift
                level = grid.at(11, 26, 52) - lift
                edge = next(col for col in range(size // 3, size) if view.getpixel((col, level))[:3] == COLORS["f"])
                temple = pixel(grid.axis2 / 2 - 0.02 * size) + 1 if oblique else pixel(size * 0.59)
                anchor = temple - setback
                assert edge in (anchor, anchor + 1) and view.getpixel((edge - 1, level))[:3] in (
                    COLORS["c"],
                    COLORS["d"],
                ), (size, angle, "temple")
                row = grid.chin - pixel(size * 0.05)
                if size >= 75:
                    start, end = (0.25, 0.32) if oblique else (0.34, 0.40)
                    gap = view.crop((pixel(size * start), row, pixel(size * end), row + pixel(size * 0.03)))
                    assert gap.getchannel("A").getextrema()[0] == 0, (size, angle, "temple and ponytail")
                if oblique and size >= 50:
                    tips = view.crop((pixel(size * 0.65), row - 1, pixel(size * 0.69), row + 1))
                    assert any(
                        color[:3] in (COLORS["a"], COLORS["b"], COLORS["c"]) for color in tips.get_flattened_data()
                    ), (size, angle, "far temple")
            if profile:
                top = grid.eye_top - lift
                assert any(view.getpixel((col, bottom))[:3] in IRIS for col in range(size // 2, size)), (size, angle)
                edges = [
                    view.crop((0, row, size, row + 1)).getbbox()[2] for row in range(top - pixel(size / 50), bottom + 3)
                ]
                fringe = view.crop((0, grid.crown - lift, size, top))
                assert fringe.getbbox()[2] - edges[0] >= pixel(size * 0.04), (size, angle, "fringe volume")
                part = view.crop(
                    (pixel(size * 0.60) - setback, grid.at(5, 12, 25) - lift, pixel(size * 0.70) - setback, top - 1)
                )
                assert any(color[:3] == COLORS["f"] for color in part.get_flattened_data()), (size, angle, "parting")
                assert max(edges[:-3]) - min(edges[:-3]) <= 1, (size, angle, "bridge")
                assert edges[-4] + 1 == edges[-3] == edges[-2] == edges[-1] + 1, (size, angle, "nose")
                lip = grid.at(12, 26, 53) - lift
                edge = view.crop((0, lip, size, lip + 1)).getbbox()[2] - 2
                corner = edge - grid.at(2, 3, 4) + 1
                assert view.getpixel((edge, lip))[:3] == COLORS["m"], (size, angle, "lip")
                assert view.getpixel((corner, lip - 1))[:3] == COLORS["x"], (size, angle, "smile")
                profiles.append(edges)
            if oblique:
                center = pixel(grid.axis2 / 2 + pixel(0.11 * size)) - setback
                lip = grid.at(12, 26, 52) - lift - int(size >= 77)
                assert view.getpixel((center, lip))[:3] in (COLORS["x"], COLORS["m"]), (size, angle, "lip")
                eyes = [
                    max(
                        row
                        for row in range(grid.eye_top - 2, grid.chin)
                        if any(
                            view.getpixel((col, row))[:3] in IRIS
                            for col in range(pixel(start * size) - setback, pixel(end * size) - setback)
                        )
                    )
                    for start, end in ((0.4, 0.6), (0.6, 0.8))
                ]
                gap = (pixel(size / 50) if size >= 30 else 0) + int(size >= 54)
                assert eyes == [bottom, bottom - gap], (size, angle, "eye pitch")
            if angle == "back_right":
                bow = [
                    col
                    for col in range(size // 2, size)
                    for row in range(grid.eye_top)
                    if image.getpixel((col, row))[:3] in BOW
                ]
                assert bow and min(bow) >= size * 2 // 3, (size, angle, "bow")
            if index in (3, 4, 5):
                ribbons = image.crop((0, pixel(0.42 * size), size, pixel(0.56 * size)))
                colors = {color[:3] for color in ribbons.get_flattened_data()}
                assert colors & BOW and colors & BAND and COLORS["Y"] not in colors, (size, angle, "rear ponytail bows")
                assert all(
                    any(view.getpixel((column, row))[:3] in BAND for row in range(grid.crown, grid.eye_top // 2))
                    for column in range(pixel(0.32 * size), pixel(0.68 * size))
                ), (size, angle, "headband")
                other = RENDERER.render(replace(Pose.standing(angle), face=Face(right=0, left=0, jaw=1)), size)
                _same(image, other.image, (size, angle, "face"))
            if index:
                continue
            gem = [
                (column, row)
                for row in range(grid.crown, grid.eye_top)
                for column in range(size)
                if image.getpixel((column, row))[:3] in BAND
            ]
            assert any(abs(2 * column - grid.axis2) <= 1 for column, row in gem) and all(
                abs(2 * column - grid.axis2) <= size * 0.25 and row <= grid.crown + grid.at(2, 4, 6)
                for column, row in gem
            ), (size, "headband")
            strand = grid.at(8, 17, 37)
            tip = (0, strand, size // 5, strand + 1)
            _same(image.crop(tip), image.transpose(Image.Transpose.FLIP_LEFT_RIGHT).crop(tip), (size, "sidelocks"))
            fronts[size] = image
            if size in (25, 50, 100):
                _same(image, Image.open(BASE / f"akaribot_{size}.png"), size)
            edges = []
            for side, start in enumerate(grid.pair(grid.eye, grid.eye_width)):
                half = (size + 1) // 2 * side
                iris = [
                    (column, row)
                    for row in range(grid.eye_top - 3, grid.eye_bottom + 1)
                    for column in range(half, half + size // 2)
                    if image.getpixel((column, row))[:3] in IRIS
                ]
                edges.extend((min(iris)[0], max(iris)[0]))
                assert edges[-2:] == [start, start + grid.eye_width - 1], (size, side)
                rows = [row for column, row in iris]
                assert (min(rows), max(rows)) == (grid.eye_top, grid.eye_bottom)
            assert all(current - last in (0, 1) for current, last in zip(edges, previous))
            previous = edges
        assert profiles[0] == profiles[1], (size, "profile symmetry")
        _eye_highlights(grid)
    for size in reversed(range(25, 101)):
        _same(RENDERER.render(Pose(), size).image, fronts[size], size)
    for filename in STATIC_OVERVIEWS:
        path = OUTPUT / filename
        assert path.is_file() and path.stat().st_size > 0, filename
        with Image.open(path) as overview:
            assert overview.format == "PNG" and overview.size[0] > 0 and overview.size[1] > 0, filename
            overview.load()


def _time():
    for name, scene in SCENES.items():
        reference = None
        for rate in (20, 25, 50):
            poses, events = [], []
            for pose, _, emitted in scene.poses(1000 // rate):
                events.extend(emitted)
                if pose.time_ms % 200 == 0:
                    poses.append((pose, tuple(events)))
            if reference is not None:
                assert (poses, events) == reference, (name, rate)
            reference = poses, events
    sequence = list(SCENES["walk_jump"].poses())
    assert [(event.kind, event.time_ms) for _, _, emitted in sequence for event in emitted] == [
        ("contact", 320),
        ("takeoff", 760),
        ("apex", 960),
        ("land", 1160),
        ("recovered", 1360),
    ]
    assert all(pose.head == 0 for pose, _, _ in sequence if pose.action == "jump")
    actor = Animator(akaribot)
    actor.jump()
    initial = actor.advance_to(120)[0]
    actor.jump()
    actor.jump()
    actor.move("left")
    assert initial == actor.advance_to(120)[0]
    apex = actor.advance_to(320)[0]
    actor.express("surprise")
    assert actor.advance_to(320)[0].face == apex.face
    assert actor.advance_to(720)[0].action == "jump"
    actor.stop()
    actor.move("right")
    pose, events = actor.advance_to(1700)
    assert pose.action == "walk" and pose.head == 2
    assert [event.kind for event in events] == ["takeoff", "apex", "land", "recovered"]
    assert not actor.advance_to(1700)[1]
    for name in akaribot.expressions:
        actor = Animator(akaribot, seed=17)
        actor.express(name, 3400)
        actor.advance_to(2700)
        current = actor.advance_to(2780)[0].face
        actor.express("angry")
        assert actor.advance_to(2780)[0].face == current
    actors = [Animator(akaribot, seed=7) for _ in range(2)]
    for actor in actors:
        actor.express("happy", 3900)
    for moment in range(0, 5200, 20):
        actors[0].advance_to(moment)
    assert actors[0].advance_to(5200) == actors[1].advance_to(5200)
    actor = Animator(akaribot, automatic=False)
    actor.turn("back")
    assert [actor.advance_to(moment)[0].head for moment in (0, 100, 200, 300, 400)] == [0, 1, 2, 3, 4]
    actor.jump()
    assert actor.advance_to(800)[0].action == "jump"
    actor = Animator(akaribot)
    actor.move("left")
    actor.advance_to(70)
    actor.move("right")
    assert actor.advance_to(400)[0].action == "walk"


def _body_seams(grid, image, context, still=None):
    mask = image.getchannel("A")
    body = mask.crop((0, grid.chin - 1, grid.size, grid.size))
    assert not ImageChops.subtract(body, body.filter(NEIGHBORS)).getbbox(), (context, "isolated pixel")
    inset = grid.at(10, 22, 45)
    trunk = (inset, grid.chin - 1, grid.size - inset, grid.hem)
    assert mask.crop(trunk).getextrema()[0] == 255, (context, "torso")
    if still is None:
        return
    for top, margin in (
        (grid.waist, grid.at(8, 19, 40)),
        (grid.at(17, 35, 70), grid.at(7, 18, 36)),
        (grid.at(18, 36, 74), grid.at(6, 16, 30)),
    ):
        assert mask.crop((margin, top, grid.size - margin, grid.hem)).getextrema()[0] == 255, (context, "skirt")
    margin = grid.at(6, 14, 28)
    lower = (margin, grid.hem - grid.at(2, 3, 7), grid.size - margin, grid.size)
    _same(image.crop(lower), still.crop(lower), (context, "stationary hem"))


def _ribbon_edge(image, direction):
    color = COLORS["U" if direction == "right" else "r"]
    columns = range(40, 53) if direction == "right" else range(46, 60)
    return min(column for column in columns for row in range(60, 64) if image.getpixel((column, row))[:3] == color)


def _motion():
    for size in range(25, 101):
        for direction in ("right", "left"):
            actor = Animator(akaribot, automatic=False, direction=direction, walking=True)
            first = RENDERER.render(actor.advance_to(0)[0], size)
            for moment in range(0, 641, 20):
                pose, _ = actor.advance_to(moment)
                frame = RENDERER.render(pose, size)
                assert not frame.overflow, (size, direction, moment)
                if size == 100 and moment == 320:
                    travel = _ribbon_edge(frame.image, direction) - _ribbon_edge(first.image, direction)
                    assert travel >= 4, (direction, "sleeve ribbon", travel)
                foot = frame.soles[0 if pose.support == "right" else 1]
                assert frame.image.getpixel(foot)[3] == 255 and foot[1] * 2 == frame.pivot2[1]
                world = foot[0] + frame.offset[0]
                if moment % 320 == 0:
                    planted = world
                assert abs(world - planted) <= 1, (size, moment)
            _same(first.image, frame.image, (size, direction))
        actor = Animator(akaribot, automatic=False)
        first = RENDERER.render(actor.advance_to(0)[0], size)
        inhale = RENDERER.render(actor.advance_to(1300)[0], size)
        assert first.image.tobytes() != inhale.image.tobytes() and first.soles == inhale.soles
        _body_seams(layout(size), inhale.image, (size, "inhale"), first.image)
        _same(first.image, RENDERER.render(actor.advance_to(3200)[0], size).image, size)
        actor.blink()
        closed = RENDERER.render(actor.advance_to(3280)[0], size)
        assert not any(color[:3] in IRIS for color in closed.image.get_flattened_data())
        actor = Animator(akaribot, automatic=False)
        actor.jump()
        for moment in range(0, 721, 20):
            pose, _ = actor.advance_to(moment)
            frame = RENDERER.render(pose, size)
            assert not frame.overflow, (size, moment)
            if moment in (120, 320, 520):
                assert frame.offset == (0, -pixel(size * 0.12) if moment == 320 else 0)
            assert frame.image.getbbox()[3] == layout(size).ground + 1


def _replay(size):
    samples = clips(size)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        export_library(folder, akaribot, samples)
        for name, clip in samples.items():
            animation(folder / f"{name}.apng", clip.samples, plays=0 if clip.loop else 1)
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        library = Library(folder)
        with Image.open(folder / manifest["atlas"]) as atlas:
            for name, clip in samples.items():
                box = bounds(clip.samples)
                assert list(box) == library.clips[name]["stage"]
                assert list(bounds(clip.samples, True)) == library.clips[name]["bounds"]
                with Image.open(folder / f"{name}.apng") as animated:
                    if "empty" in (clip.entry, clip.exit):
                        entering = clip.exit == "empty"
                        assert animated.info["loop"] == 1
                        assert (clip.entry, clip.exit) == (("front", "empty") if entering else ("empty", "front"))
                        start = library.at(name, 0)
                        end = library.at(name, library.clips[name]["duration_ms"])
                        assert any(start.pixels) == entering and any(end.pixels) != entering
                        assert end.next_ms is None
                    player = Player(library, name)
                    elapsed = 0
                    deadline = animated.info["duration"]
                    for sample in clip.samples:
                        frame = sample.frame
                        assert not frame.overflow
                        data, events = player.advance_to(elapsed)
                        assert [asdict(event) for event in sample.events] == list(events), (size, name, elapsed)
                        assert data.offset == frame.offset and data.pivot2 == frame.pivot2
                        assert data.next_ms > elapsed
                        left, top, width, height = manifest["rectangles"][data.reference]
                        crop = atlas.crop((left, top, left + width, top + height))
                        _same(frame.image, crop, (size, name, elapsed, "atlas"))
                        decoded = b"".join(library.palette[index] for index in data.pixels)
                        assert frame.image.tobytes() == decoded, (size, name, elapsed, "idx")
                        while deadline <= elapsed:
                            animated.seek(animated.tell() + 1)
                            deadline += animated.info["duration"]
                        _same(stage(frame, box), animated, (size, name, elapsed, "apng"))
                        elapsed += sample.duration_ms
                    assert elapsed == deadline == library.clips[name]["duration_ms"]
                    if clip.loop:
                        assert library.at(name, elapsed).pixels == library.at(name, 0).pixels
        player = Player(library)
        for name in ("blink", "jump", "idle"):
            player.queue(name)
        frame, events = player.advance_to(4000)
        assert frame == replace(library.at("jump", 320), next_ms=frame.next_ms)
        assert [event["kind"] for event in events] == ["takeoff", "apex"]
        assert [event["kind"] for event in player.advance_to(6500)[1]] == ["land", "recovered"]
        assert not player.advance_to(6500)[1]
        player = Player(library, "walk_right")
        player.queue("walk_jump")
        player.queue("idle")
        frame, events = player.advance_to(640)
        assert frame.offset == (pixel(size * akaribot.stride), 0)
        assert [event["time_ms"] for event in events] == [0, 320]
        before, _ = player.advance_to(2200)
        after, _ = player.advance_to(2240)
        assert before.offset == after.offset and player.name == "idle"
        _terminal(library)


def _terminal(library):
    assert len(XTERM) == len(library.palette) and len({XTERM[index] for index in (1, 6, 8, 19, 22)}) == 5
    size = library.size
    frame = library.at("idle", 0)
    height = pixel(size * 0.12)
    left, top, right, bottom = library.clips["idle"]["stage"]
    for offset in range(height + 1):
        shifted = replace(frame, offset=(0, -offset))
        cells = list(blocks(shifted, size, (left, top - height, right, bottom)))
        assert len(cells) == (size + height + 1) // 2
        decoded = bytearray()
        for line in cells:
            decoded.extend(fore if key == "▀" else back for key, fore, back in line)
            decoded.extend(fore if key == "▄" else back for key, fore, back in line)
        expected = bytes((height - offset) * size) + frame.pixels + bytes((offset + (height + size) % 2) * size)
        assert decoded == expected


def _preview_gif(params, samples):
    name = params["clip"]
    mime, response = render_request("/api/animation.gif", params)
    box = bounds(samples)
    with Image.open(BytesIO(response)) as animated:
        assert mime == "image/gif" and animated.format == "GIF"
        assert animated.info.get("loop") == (None if "empty" in (SCENES[name].entry, SCENES[name].exit) else 0)
        elapsed = 0
        for image in ImageSequence.Iterator(animated):
            duration = image.info["duration"]
            assert duration > 0 and duration % 40 == 0
            for moment in range(elapsed, elapsed + duration, 40):
                _same(stage(samples[moment // 40].frame, box), image, (name, moment, "gif"))
            elapsed += duration
        assert elapsed == SCENES[name].duration


def _preview_webp(params, samples):
    name = params["clip"]
    mime, response = render_request("/api/animation.webp", params)
    box = bounds(samples)
    with Image.open(BytesIO(response)) as animated:
        assert mime == "image/webp" and animated.format == "WEBP"
        assert animated.info.get("loop") == (1 if "empty" in (SCENES[name].entry, SCENES[name].exit) else 0)
        elapsed = 0
        for image in ImageSequence.Iterator(animated):
            image.load()
            duration = image.info["duration"]
            assert duration > 0 and duration % 40 == 0
            for moment in range(elapsed, elapsed + duration, 40):
                _same(stage(samples[moment // 40].frame, box), image, (name, moment, "webp"))
            elapsed += duration
        assert elapsed == SCENES[name].duration


def _preview():
    scene, markers = preview_scene("random", seed=0)
    assert (scene, markers) == preview_scene("random", seed=0)
    assert markers != preview_scene("random", seed=8)[1]
    moves = set(SCENES) - set(akaribot.expressions) - {"expressions"}
    combinations = set()
    orders = set()
    for seed in range(len(akaribot.expressions)):
        _, group = preview_scene("random", seed=seed)
        assert {face for _, _, face in group} == set(akaribot.expressions)
        assert {move for _, move, _ in group} == moves
        orders.add(tuple(move for _, move, _ in group if move in ("mirror_in", "mirror_out")))
        combinations.update((move, face) for _, move, face in group)
    assert len(orders) == 2
    assert combinations == {(move, face) for move in moves for face in akaribot.expressions}
    poses = list(scene.poses())
    assert all(abs(pose.position) < 0.001 and pose.head == 0 for pose, _, _ in (poses[0], poses[-1]))
    for start, move, face in markers:
        if move in STORIES:
            local = min(3200, SCENES[move].duration - 400)
            moment = start + local
            random_pose = poses[moment // 40][0]
            assert random_pose.gesture == move and random_pose.gesture_ms == local
            expected = next(preview_scene(move, face)[0].poses(start_ms=local))[0]
            assert random_pose.face.smile == expected.face.smile and random_pose.face.curve == expected.face.curve
    events = [event for _, _, emitted in poses for event in emitted]
    for moment, size in ((0, 50), (scene.duration - 40, 25), (events[0].time_ms, 37), (960, 100), (960, 51)):
        params = {"clip": "random", "seed": "0", "size": str(size), "time_ms": str(moment)}
        sizes = {size, 25, 50, 100}
        with patch.object(Renderer, "render", wraps=RENDERER.render) as render:
            mime, response = render_request("/api/frame", params)
            assert render.call_count == len(sizes)
        data = json.loads(response)
        assert mime == "application/json" and data["size"] == size and data["time_ms"] == moment
        assert data["duration_ms"] == scene.duration and data["markers"] == [list(marker) for marker in markers]
        assert data["events"] == [asdict(event) for event in events if moment - 180 < event.time_ms <= moment]
        strip = Image.open(BytesIO(base64.b64decode(data["atlas"].split(",")[1])))
        assert strip.size == (sum(sizes), 100)
        for number in sizes:
            sample = data["samples"][str(number)]
            left, top, width, height = sample["rect"]
            expected = RENDERER.render(poses[moment // 40][0], number)
            assert sample["ground"] == layout(number).ground and tuple(sample["offset"]) == expected.offset
            assert sample["travel_x"] == pixel(poses[moment // 40][0].position * number)
            _same(strip.crop((left, top, left + width, top + height)), expected.image, (moment, number, "live"))
    for moment in (-1, scene.duration):
        try:
            render_request("/api/frame", {"clip": "random", "seed": "0", "time_ms": str(moment)})
        except ValueError:
            continue
        raise AssertionError(moment)
    for size in (25, 32, 50, 100):
        grid = layout(size)
        for pose, _, _ in poses:
            frame = RENDERER.render(pose, size)
            assert not frame.overflow, (size, pose.time_ms, "random")
            if pose.gesture in STORIES or pose.gesture in ("appear", "vanish"):
                box = frame.image.getbbox()
                assert box is None or box[3] <= grid.ground + 1, (size, pose.time_ms, pose.gesture)
            elif pose.gesture != "peek":
                body = (
                    _figure(grid, pose, apply_transform=False)[0]
                    if not pose.gesture and _has_face_transform(pose.face)
                    else frame.image
                )
                _body_seams(grid, body, (size, pose.time_ms, "random"))
    for name in ("read", "peek", "walk_jump", *STORIES):
        size = 32 if name == "walk_jump" else 37
        params = {"clip": name, "face": "love", "size": str(size)}
        mime, response = render_request("/api/frames", params)
        data = json.loads(response)
        atlas = Image.open(BytesIO(base64.b64decode(data["atlas"].split(",")[1])))
        assert mime == "application/json" and data["size"] == size
        assert sum(frame["duration_ms"] for frame in data["clip"]["frames"]) == SCENES[name].duration
        scene_obj = preview_scene(name, "love")[0]
        scene_poses = list(scene_obj.poses())
        samples = scene_obj.clip(size).samples
        if name == "walk_jump" or "empty" in (SCENES[name].entry, SCENES[name].exit):
            _preview_gif(params, samples)
            _preview_webp(params, samples)
        elapsed = 0
        for frame in data["clip"]["frames"]:
            left, top, width, height = data["rectangles"][frame["image"]]
            image = atlas.crop((left, top, left + width, top + height))
            sample_pose = scene_poses[elapsed // 40][0]
            _same(image, samples[elapsed // 40].frame.image, (name, elapsed, "dynamic"))
            if name != "peek" and name not in STORIES:
                body = (
                    _figure(layout(size), sample_pose, apply_transform=False)[0]
                    if not sample_pose.gesture and _has_face_transform(sample_pose.face)
                    else image
                )
                _body_seams(layout(size), body, (name, elapsed, "dynamic"))
            elapsed += frame["duration_ms"]
    raw_meta_json, raw_w, raw_h, raw_rgba = render_frame_raw(
        {"clip": "read", "face": "sparkle", "seed": "7", "size": "37", "time_ms": "960"}
    )
    raw_meta = json.loads(raw_meta_json)
    assert raw_meta["size"] == 37 and raw_meta["time_ms"] == 960
    assert raw_meta["width"] == raw_w and raw_meta["height"] == raw_h
    assert len(raw_rgba) == raw_w * raw_h * 4
    _, http_frame_bytes = render_request(
        "/api/frame", {"clip": "read", "face": "sparkle", "seed": "7", "size": "37", "time_ms": "960"}
    )
    http_frame = json.loads(http_frame_bytes)
    http_strip = Image.open(BytesIO(base64.b64decode(http_frame["atlas"].split(",")[1])))
    assert raw_rgba == http_strip.convert("RGBA").tobytes()
    ang_w, ang_h, ang_rgba = render_angles_raw({"size": "32"})
    assert (ang_w, ang_h) == (32 * len(DIRECTIONS), 32) and len(ang_rgba) == ang_w * ang_h * 4
    bundle = runtime_bundle_bytes()
    with zipfile.ZipFile(BytesIO(bundle)) as archive:
        names = set(archive.namelist())
        assert {"preview.py", "draw.py", "characters/akaribot/__init__.py", "pixel_actor/render.py"} <= names
        assert not ({"build.py", "verify.py", "terminal_preview.py"} & names)
    with tempfile.TemporaryDirectory() as folder:
        exported = build_web(Path(folder), pyodide_url="https://example.invalid/pyodide/v0.29.5/full/")
        for asset in ("index.html", "preview.css", "preview.js", "pyodide-worker.js", "icon.png", "pixel_runtime.zip"):
            assert (exported / asset).is_file(), asset
        html_text = (exported / "index.html").read_text(encoding="utf-8")
        assert 'content="https://example.invalid/pyodide/v0.29.5/full/"' in html_text


def _eye_highlights(grid):
    width, height = grid.eye_width, grid.eye_bottom - grid.eye_top + 1
    starts = grid.pair(grid.eye, width)
    iris = tuple(ord(key) for key in "ijk")
    for name, face in akaribot.expressions.items():
        if max(face.heart, face.star, face.spiral) >= 0.5 or face.eye_style in ("tight", "dull", "dot"):
            continue
        bright = (
            (ord("W"), ord("w"))
            if face.eye_style == "watery" or face.tear > 0.4
            else (ord("W"), ord("h"), ord("l"))
            if face.eye_style == "dazed"
            else (ord("W"), ord("Y"), ord("G"))
            if face.eye_style in ("spark", "fire")
            else (ord("W"),)
        )
        for side, start in enumerate(starts):
            if (face.left if side else face.right) <= 0.18:
                continue
            layer = Ink(grid.size)
            eye(layer, face, side, start, grid.eye_top, width, height)
            box = layer.image.crop((start + PAD, grid.eye_top + PAD, start + width + PAD, grid.eye_bottom + 1 + PAD))
            values = set(box.get_flattened_data())
            if any(code in values for code in iris):
                assert any(code in values for code in bright), (grid.size, name, side, "eye highlight")


def _symbol_eyes(grid):
    def measure(ink, face, side, start, top, width, height, *args):
        layer = Ink(grid.size)
        eye(layer, face, side, start, top, width, height, *args)
        image = layer.finish()[0]
        left, upper, right, lower = image.getbbox()
        shift = left + right - (2 * start + width)
        assert shift in (0, 1 if side else -1), (context, side, "eye center")
        stamps[side] = image.crop((left, upper, right, lower))

    with patch("characters.akaribot.features.eye", measure), patch("characters.akaribot.views.eye", measure):
        for direction in ("front", "front_right", "front_left"):
            for name in ("love", "sparkle", "dizzy"):
                context = grid.size, direction, name
                stamps = {}
                face = replace(akaribot.expressions[name], blush=0)
                _figure(grid, replace(Pose.standing(direction), face=face))
                _same(stamps[0], stamps[1], (context, "eye symbols"))


def _page_turn(grid):
    def draw_book(moment):
        ink = Ink(grid.size)
        book(ink, grid, Pose(gesture="read", gesture_ms=moment, gesture_weight=1), 0)
        return ink.image

    still = draw_book(960)
    fixed = still.point(lambda color: 0 if color in (0, ord("#")) else 255)
    moving = False
    for moment in range(1000, 1480, 40):
        change = ImageChops.difference(still, draw_book(moment))
        assert not ImageChops.multiply(change, fixed).getbbox(), (grid.size, moment, "page overlap")
        moving |= bool(change.getbbox())
    assert moving, (grid.size, "page turn")


def _checked_sleeve(stage, shoulder, wrist, sign, scale=1, folded=False, spine=None):
    assert dist(shoulder, wrist) <= 18 * scale, (stage.grid.size, shoulder, wrist, "arm reach")
    _sleeve(stage, shoulder, wrist, sign, scale, folded, spine)


_sleeve = Stage.sleeve


def _story(grid, pose, frame):
    size, name, moment = grid.size, pose.gesture, pose.gesture_ms
    context = size, name, moment
    image = frame.image
    assert image.size == (size, size), context
    if (
        (name == "mirror_in" and moment >= 2000)
        or (name in PORTAL_EMPTY_START_MS and moment >= PORTAL_EMPTY_START_MS[name])
        or (SCENES[name].entry == "empty" and moment == 0)
    ):
        assert image.getbbox() is None and not frame.soles and frame.offset == (0, 0), context
        return
    assert image.getbbox() and image.getbbox()[3] <= grid.ground + 1, context
    colors = image.getcolors(len(PALETTE))
    assert colors and all(color in PALETTE for _, color in colors), context
    if name == "water" and moment == 1480:
        assert any(color[:3] in IRIS for _, color in colors), (context, "eyes")
        assert any(color[:3] in (COLORS["g"], COLORS["u"]) for _, color in colors), (context, "drops")
    if name == "water" and size == 100 and moment in (640, 1480):
        eyes = [
            max(row for row in range(30, 51) for col in columns if image.getpixel((col, row))[:3] in IRIS)
            for columns in (range(30, 50), range(50, 70))
        ]
        assert eyes == ([47, 44] if moment == 640 else [47, 48]), (context, "watering pitch")
    if name == "water" and moment == 3200:
        flower = image.crop((size * 2 // 3, size // 4, size, size * 2 // 3))
        assert (*COLORS["G"], 255) in flower.get_flattened_data(), (context, "bloom")
    if (name == "mirror_in" and moment >= 1120) or (name == "mirror_out" and moment <= 720):
        assert not any(color[:3] in IRIS for _, color in colors), (context, "empty mirror")
        left, _, right, _ = image.getbbox()
        if moment in (640, 1360):
            assert right - left > size * 0.8, (context, "open mirror")
        if moment in (80, 1920):
            assert right - left < size * 0.4, (context, "glint")
    if name == "mirror_out" and moment == 1240:
        eyes = [index // size for index, color in enumerate(image.get_flattened_data()) if color[:3] in IRIS]
        assert eyes and min(eyes) > size / 2 and image.getbbox()[3] <= grid.ground, (context, "peek")
    if name == "mirror_out" and moment == 2680:
        assert image.getbbox()[3] == grid.ground + 1 and frame.offset == (0, 0), (context, "landing")
    if name == "mirror_out" and moment == 2120:
        assert frame.offset[1] < 0 and not frame.soles, (context, "leap")
    if name == "mirror_out" and moment >= 3400:
        standing = RENDERER.render(replace(pose, gesture=""), size)
        _same(image, standing.image, (context, "resting arms"))
    if name == "swing" and moment in (960, 1880):
        eyes = [index % size for index, color in enumerate(image.get_flattened_data()) if color[:3] in IRIS]
        sign = 1 if moment == 960 else -1
        assert eyes and sign * (sum(eyes) / len(eyes) + frame.offset[0] - grid.axis2 / 2) > size * 0.07, (
            context,
            "swing",
        )
    if name == "summon":
        if moment == 0 or moment >= 4560:
            standing = RENDERER.render(replace(pose, gesture=""), size)
            _same(image, standing.image, (context, "resting"))
        if moment == 2240:
            assert frame.offset[1] < 0 and not frame.soles, (context, "burst hop")
            assert any(color[:3] == COLORS["G"] for _, color in colors), (context, "burst spark")
        if moment == 3000:
            blossom = image.crop((size * 2 // 3, 0, size, size // 2))
            pixels = set(blossom.get_flattened_data())
            assert (*COLORS["G"], 255) in pixels and (*COLORS["W"], 255) in pixels, (context, "summoned flower")
    if name == "sip_tea":
        if moment == 0 or moment >= 4160:
            standing = RENDERER.render(replace(pose, gesture=""), size)
            _same(image, standing.image, (context, "resting"))
        if moment == 1160:
            assert any(color[:3] in (COLORS["M"], COLORS["O"], COLORS["G"]) for _, color in colors), (context, "teacup")
            assert any(color[:3] in (COLORS["w"], COLORS["u"]) for _, color in colors), (context, "steam")
        if moment == 2080:
            assert frame.offset == (0, 0) and frame.soles, (context, "sip grounded")
            assert not any(color[:3] in (COLORS["w"], COLORS["u"]) for _, color in colors), (context, "steam paused")
            lip_zone = image.crop((size // 4, grid.eye_bottom, size * 3 // 4, grid.waist))
            assert any(
                color[:3] in (COLORS["M"], COLORS["O"], COLORS["G"]) for color in lip_zone.get_flattened_data()
            ), (context, "cup at lips")
    if name == "cheer":
        if moment == 0 or moment >= 3800:
            standing = RENDERER.render(replace(pose, gesture=""), size)
            _same(image, standing.image, (context, "resting"))
        if moment == 1800:
            assert frame.offset[1] < 0 and not frame.soles, (context, "cheer hop")
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "cheer sparks")
            left_side = image.crop((0, 0, size // 4, size)).getbbox()
            right_side = image.crop((size * 3 // 4, 0, size, size)).getbbox()
            assert left_side and right_side, (context, "cheer petals")
        if moment == 2200:
            assert image.getbbox()[3] == grid.ground + 1 and frame.offset == (0, 0) and frame.soles, (
                context,
                "cheer land",
            )
    if name == "reminisce":
        if moment == 0 or moment >= 4960:
            standing = RENDERER.render(replace(pose, gesture=""), size)
            _same(image, standing.image, (context, "resting"))
        if moment == 1800:
            assert frame.offset[1] < 0 and not frame.soles, (context, "reminisce float")
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "hourglass gold")
            assert any(color[:3] in (COLORS["U"], COLORS["V"], COLORS["v"]) for _, color in colors), (
                context,
                "hourglass glass",
            )
        if moment == 2920:
            assert frame.offset[1] < 0 and not frame.soles, (context, "reminisce flip float")
            assert any(color[:3] == COLORS["G"] for _, color in colors), (context, "reminisce flip gold")
            assert not any(color[:3] in IRIS for _, color in colors), (context, "reminisce closed cast")
        if moment == 4440:
            assert image.getbbox()[3] == grid.ground + 1 and frame.offset == (0, 0) and frame.soles, (
                context,
                "reminisce land",
            )
    if name in ENTRANCE_RESTING_START_MS and moment >= ENTRANCE_RESTING_START_MS[name]:
        standing = RENDERER.render(replace(pose, gesture=""), size)
        _same(image, standing.image, (context, "entrance resting"))
    if name == "book_portal_in":
        if moment == 800:
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "portal light")
        if moment == 1480:
            assert frame.offset[1] < 0 and not frame.soles, (context, "portal leap")
    if name == "petal_drop_in":
        if moment in (480, 1040):
            assert not any(color[:3] in IRIS for _, color in colors), (context, "petals before morph")
        if moment == 2360:
            assert frame.offset[1] < 0 and not frame.soles, (context, "petal bloom hop")
    if name == "clockwork_in":
        if moment == 680:
            assert not any(color[:3] in IRIS for _, color in colors), (context, "gears before doll")
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "gear gold")
        if moment == 2280:
            assert frame.offset[1] < 0 and not frame.soles, (context, "clockwork wake hop")
    if name == "parasol_rain":
        if moment == 1280:
            assert frame.offset[1] < 0 and not frame.soles, (context, "parasol swing air")
            assert any(color[:3] in (COLORS["g"], COLORS["u"], COLORS["w"]) for _, color in colors), (context, "rain")
        if moment == 2240:
            assert frame.offset == (0, 0) and frame.soles, (context, "parasol land")
            assert any(color[:3] in (COLORS["g"], COLORS["u"], COLORS["w"]) for _, color in colors), (context, "rain")
    if name in PLAYFUL_RESTING_START_MS and (moment == 0 or moment >= PLAYFUL_RESTING_START_MS[name]):
        standing = RENDERER.render(replace(pose, gesture=""), size)
        _same(image, standing.image, (context, "playful resting"))
    if name == "bag_rummage" and moment == 2800:
        assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "bag crystal")
    if name == "butterfly_play" and moment == 2720:
        assert frame.offset[1] < 0 and not frame.soles, (context, "butterfly hop")
    if name == "windup_reboot":
        if moment == 1800:
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "windup key")
        if moment == 3440:
            assert frame.offset[1] < 0 and not frame.soles, (context, "windup jump")
    if name == "paper_plane" and moment == 2360:
        assert any(color[:3] == COLORS["W"] for _, color in colors), (context, "paper plane")
    if name in COMEDY_RESTING_START_MS and (moment == 0 or moment >= COMEDY_RESTING_START_MS[name]):
        standing = RENDERER.render(replace(pose, gesture=""), size)
        _same(image, standing.image, (context, "comedy resting"))
    if name == "book_avalanche":
        if moment == 2960:
            assert not frame.soles, (context, "book avalanche buried")
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "book pile")
        if moment == 3800:
            assert frame.offset[1] < 0 and not frame.soles, (context, "book avalanche hop")
    if name == "mirror_prank":
        if moment == 2480:
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "mirror frame")
        if moment == 3640:
            assert frame.offset[1] < 0 and not frame.soles, (context, "mirror prank hop")
    if name == "fishing_portal":
        if moment == 1880:
            assert any(color[:3] in (COLORS["g"], COLORS["u"], COLORS["w"]) for _, color in colors), (
                context,
                "fishing water",
            )
        if moment == 3240:
            assert frame.offset[1] < 0 and not frame.soles, (context, "fishing catch hop")
    if name == "snack_summon" and moment == 2200:
        assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "snack pudding")
    if name == "magnifier_hunt":
        if moment == 2520:
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "magnifier rim")
        if moment == 3400:
            assert frame.offset[1] < 0 and not frame.soles, (context, "magnifier eureka hop")
    if name in POETIC_RESTING_START_MS and (moment == 0 or moment >= POETIC_RESTING_START_MS[name]):
        standing = RENDERER.render(replace(pose, gesture=""), size)
        _same(image, standing.image, (context, "poetic resting"))
    if name == "music_box" and moment == 2320:
        assert not frame.soles, (context, "music box pedestal")
        assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "music box gold")
    if name == "starlight_lantern" and moment == 1720:
        assert frame.offset[1] < 0 and not frame.soles, (context, "lantern tiptoe")
        assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "lantern glow")
    if name == "flower_crown" and moment == 1960:
        assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "flower crown")
    if name == "dandelion_wish" and moment == 1920:
        assert any(color[:3] == COLORS["W"] for _, color in colors), (context, "dandelion fluff")
    if name == "ghost_sheet":
        if moment == 1480:
            assert any(color[:3] == COLORS["W"] for _, color in colors), (context, "ghost sheet")
            assert any(color[:3] in IRIS for _, color in colors), (context, "ghost sheet eyes")
        if moment == 3200:
            assert frame.offset[1] < 0 and not frame.soles, (context, "ghost toss hop")
    if name in PORTAL_RESTING_START_MS and moment >= PORTAL_RESTING_START_MS[name]:
        standing = RENDERER.render(replace(pose, gesture=""), size)
        _same(image, standing.image, (context, "portal entrance resting"))
    if name in PORTAL_EMPTY_START_MS and moment == 0:
        standing = RENDERER.render(replace(pose, gesture=""), size)
        _same(image, standing.image, (context, "portal exit start"))
    if name == "bubble_float_in":
        if moment == 1280:
            assert frame.offset[1] < 0 and not frame.soles, (context, "bubble float air")
            assert any(color[:3] in (COLORS["g"], COLORS["u"], COLORS["w"]) for _, color in colors), (
                context,
                "soap bubble",
            )
        if moment == 2120:
            assert frame.offset[1] < 0 and not frame.soles, (context, "bubble pop")
        if moment == 2880:
            assert frame.offset == (0, 0) and frame.soles, (context, "bubble land")
    if name == "book_portal_out":
        if moment == 520:
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "portal book")
        if moment == 1120:
            assert frame.offset[1] < 0 and not frame.soles, (context, "portal dive leap")
        if moment == 2360:
            assert not any(color[:3] in IRIS for _, color in colors), (context, "after book vanish")
            assert any(color[:3] in (COLORS["G"], COLORS["O"]) for _, color in colors), (context, "spinning grimoire")
    if name == "puddle_melt_out":
        if moment == 1680:
            assert not any(color[:3] in IRIS for _, color in colors), (context, "melted puddle")
        if moment == 2720:
            assert not any(color[:3] in IRIS for _, color in colors), (context, "sakura drop")


def _check_size_guarded(size):
    allow_scaling = (
        frozenset(("swing", "butterfly_play", "windup_reboot")) | COMEDY_ALLOW_SCALING | POETIC_ALLOW_SCALING
    )
    scaling_end_map = {**ENTRANCE_SCALING_END_MS, **PORTAL_SCALING_END_MS}

    def checked_figure(local, pose, **options):
        image, overflow, soles = _figure(local, pose, **options)
        if pose.gesture in STORIES:
            context = size, pose.gesture, pose.gesture_ms
            scaling_end = 2120 if pose.gesture == "mirror_out" else scaling_end_map.get(pose.gesture, 0)
            scaling_start = PORTAL_SCALING_START_MS.get(pose.gesture)
            in_exit_scaling = scaling_start is not None and pose.gesture_ms >= scaling_start
            if pose.gesture not in allow_scaling and pose.gesture_ms >= scaling_end and not in_exit_scaling:
                assert local.size == size, (context, "figure size")
            _body_seams(local, image, context)
        return image, overflow, soles

    with patch.object(Stage, "sleeve", _checked_sleeve), patch("characters.akaribot._figure", checked_figure):
        _check_size(size)


def _all_sizes(jobs=None):
    workers = max(1, (os.cpu_count() or 1) if jobs is None else int(jobs))
    if workers == 1:
        for size in range(25, 101):
            _check_size_guarded(size)
        return
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for _ in pool.map(_check_size_guarded, range(25, 101)):
            pass


def _check_size(size):
    grid = layout(size)
    _symbol_eyes(grid)
    _page_turn(grid)
    still = RENDERER.render(Pose(), size).image
    for direction in DIRECTIONS:
        for name, face in akaribot.expressions.items():
            pose = replace(Pose.standing(direction), face=face, breath=1, inhale=1)
            frame = RENDERER.render(pose, size)
            assert not frame.overflow, (size, direction, name)
            _body_seams(grid, frame.image, (size, direction, name), still if direction == "front" else None)
    for name, scene in SCENES.items():
        reference = still if name in ("idle", "blink", "breathe_blink", "smile", "interrupt", "expressions") else None
        for pose, _, _ in scene.poses():
            frame = RENDERER.render(pose, size)
            assert not frame.overflow, (size, name, pose.time_ms)
            if pose.gesture in STORIES:
                _story(grid, pose, frame)
                continue
            assert frame.image.getbbox()[3] == grid.ground + 1, (size, name, pose.time_ms)
            body = frame.image
            check_ref = reference
            if pose.gesture == "peek":
                body = RENDERER.render(replace(gesture_pose(pose), gesture=""), size).image
                if pose.gesture_weight == 1:
                    assert frame.image.getpixel((size - 1, grid.waist))[3] == 255, (size, "wall")
                edge = size - pixel(size * 0.36)
                if pose.gesture_ms == 360:
                    assert frame.image.getbbox()[0] == edge, (size, "behind wall")
                if pose.gesture_ms == 880:
                    for level in (0.55, 0.71):
                        hand = frame.image.getpixel((edge, pixel(size * level)))
                        assert hand[:3] == COLORS["f"], (size, level, "grip")
                    lower = frame.image.crop((0, grid.hem, edge, size)).getbbox()
                    assert lower and lower[0] > frame.image.getbbox()[0], (size, "lean")
            elif not pose.gesture and _has_face_transform(pose.face):
                body = _figure(grid, pose, apply_transform=False)[0]
                check_ref = None
            _body_seams(grid, body, (size, name, pose.time_ms), check_ref)
    jump = list(compact_jump(size))
    assert all(image.size == (size, size) for image, _ in jump)
    assert jump[0][0].getbbox()[3] - jump[8][0].getbbox()[3] == pixel(size * akaribot.peak)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--all-sizes", action="store_true")
    parser.add_argument("-j", "--jobs", type=int, default=None)
    args = parser.parse_args()
    _static()
    _time()
    _motion()
    _preview()
    for resolution in (25, 32, 50, 100):
        _replay(resolution)
    if args.all_sizes:
        _all_sizes(args.jobs)
    print(f"76 x 8 poses, 20/25/50 fps, 4 x {len(SCENES)} clips, dynamic preview: OK")
