import argparse
import html
import re
import shutil
from pathlib import Path

from PIL import Image, ImageDraw

from characters.akaribot import akaribot
from characters.akaribot.expressions_active import EXPRESSION_MOMENTS_ACTIVE
from characters.akaribot.expressions_comedy import EXPRESSION_MOMENTS_COMEDY
from characters.akaribot.expressions_creative import EXPRESSION_MOMENTS_CREATIVE
from characters.akaribot.expressions_kinetic import EXPRESSION_MOMENTS_KINETIC
from characters.akaribot.scenes import SCENES, clips, compact_jump
from characters.akaribot.stories_comedy import COMEDY_STORY_MOMENTS
from characters.akaribot.stories_entrances import ENTRANCE_STORY_MOMENTS
from characters.akaribot.stories_playful import PLAYFUL_STORY_MOMENTS
from characters.akaribot.stories_poetic import POETIC_STORY_MOMENTS
from characters.akaribot.stories_portals import PORTAL_STORY_MOMENTS
from pixel_actor.export import animation, export_library, pack_library, save_animation
from pixel_actor.layout import layout, pixel
from pixel_actor.model import DIRECTIONS, Pose
from pixel_actor.motion import Animator
from pixel_actor.playback import IndexedFrame
from pixel_actor.render import Renderer
from pixel_actor.terminal import XTERM, blocks
from preview import runtime_bundle_bytes

BASE = Path(__file__).parent
OUTPUT = BASE / "review"
WEB_ASSETS = ("index.html", "preview.css", "preview.js", "pyodide-worker.js")
STATIC_OVERVIEWS = ("adjacent.png", "directions.png", "expressions.png", "stories.png", "terminal.png")
_PYODIDE_META_RE = re.compile(r'(<meta\s+name="akari-pyodide-url"\s+content=")([^"]*)(")')
LIGHT = "#f6f3fc"
DARK = "#332b47"
HEADER = "#ebe5f6"
BORDER = "#d7cee8"
SUBDIVIDER = "#453b5e"
RENDERER = Renderer(akaribot)
EXPRESSION_MOMENTS = {
    "wink": 140,
    "surprise": 160,
    "proud": 200,
    "glitch": 240,
    "panic": 240,
    "angry": 280,
    "laugh": 480,
    "eureka": 640,
    "sleepy": 960,
    "revive": 1040,
    **EXPRESSION_MOMENTS_COMEDY,
    **EXPRESSION_MOMENTS_ACTIVE,
    **EXPRESSION_MOMENTS_KINETIC,
    **EXPRESSION_MOMENTS_CREATIVE,
}
STORY_MOMENTS = (
    ("read", (360, 960, 1240, 1680, 2400)),
    ("peek", (360, 880, 1320, 1840, 2600)),
    ("water", (640, 1480, 2480, 3200, 3840)),
    ("mirror_in", (280, 640, 960, 1280, 1760)),
    ("mirror_out", (640, 1240, 2040, 2680, 2960)),
    ("swing", (520, 960, 1880, 2880, 3760)),
    ("summon", (640, 1440, 2240, 3040, 3800)),
    ("sip_tea", (640, 1160, 1960, 2960, 3560)),
    ("cheer", (320, 920, 1800, 2560, 3160)),
    ("reminisce", (640, 1800, 2920, 3360, 3960)),
    *ENTRANCE_STORY_MOMENTS,
    *PLAYFUL_STORY_MOMENTS,
    *COMEDY_STORY_MOMENTS,
    *POETIC_STORY_MOMENTS,
    *PORTAL_STORY_MOMENTS,
)


def _paste(sheet, image, center, bottom, scale, ground=None):
    ground = layout(image.width).ground if ground is None else ground
    target = (
        image if scale == 1 else image.resize((image.width * scale, image.height * scale), Image.Resampling.NEAREST)
    )
    sheet.paste(target, (center - target.width // 2, bottom - (ground + 1) * scale), target)


def _adjacent():
    adjacent = (25, 26, 27, 31, 32, 37, 38, 49, 50, 51, 54, 55, 68, 69, 74, 75, 76, 98, 99, 100)
    sheet = Image.new("RGB", (1200, 1232), LIGHT)
    pen = ImageDraw.Draw(sheet)
    for index, size in enumerate(adjacent):
        column, row = index % 5 * 240 + 120, index // 5 * 308
        pen.rectangle((column - 120, row + 200, column + 119, row + 307), fill=DARK)
        image = RENDERER.render(Pose(), size).image
        grid = layout(size)
        body = image.crop((0, grid.crown, size, grid.ground + 1))
        enlarged = body.resize((pixel(size * 164 / body.height), 164), Image.Resampling.NEAREST)
        _paste(sheet, enlarged, column, row + 177, 1, ground=enlarged.height - 1)
        _paste(sheet, image, column, row + 303, 1)
        pen.text((column, row + 188), f"{size} px", anchor="mm", fill=DARK, font_size=13)
    sheet.save(OUTPUT / "adjacent.png")


def _directions():
    poses = [Pose.standing(direction) for direction in DIRECTIONS]
    sheet = Image.new("RGB", (len(poses) * 200, 640), LIGHT)
    pen = ImageDraw.Draw(sheet)
    pen.rectangle((0, 210, sheet.width - 1, 419), fill=DARK)
    for index, pose in enumerate(poses):
        for row, size in enumerate((100, 50, 25)):
            frame = RENDERER.render(pose, size)
            _paste(sheet, frame.image, index * 200 + 100, row * 210 + 205, 200 // size)
    sheet.save(OUTPUT / "directions.png")


def _expression(name):
    actor = Animator(akaribot, automatic=False)
    actor.express(name)
    return actor.advance_to(EXPRESSION_MOMENTS.get(name, 320))[0]


def _expressions():
    names = tuple(akaribot.expressions)
    columns = 6
    rows = (len(names) + columns - 1) // columns
    cell_width, cell_height = 320, 236
    sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), LIGHT)
    pen = ImageDraw.Draw(sheet)
    for index, name in enumerate(names):
        left = index % columns * cell_width
        top = index // columns * cell_height
        pen.rectangle((left, top, left + cell_width - 1, top + 25), fill=HEADER)
        pen.rectangle((left, top + 26, left + 199, top + cell_height - 1), fill=LIGHT)
        pen.rectangle((left + 200, top + 26, left + cell_width - 1, top + cell_height - 1), fill=DARK)
        pen.line((left + 204, top + 131, left + cell_width - 5, top + 131), fill=SUBDIVIDER)
        pose = _expression(name)
        _paste(sheet, RENDERER.render(pose, 100).image, left + 100, top + 230, 2)
        _paste(sheet, RENDERER.render(pose, 50).image, left + 260, top + 128, 2)
        _paste(sheet, RENDERER.render(pose, 25).image, left + 260, top + 232, 4)
        pen.text((left + cell_width // 2, top + 13), name, anchor="mm", fill=DARK, font_size=14)
        pen.rectangle((left, top, left + cell_width - 1, top + cell_height - 1), outline=BORDER)
    sheet.save(OUTPUT / "expressions.png")


def _stories():
    label_width, cell_width, row_height = 140, 240, 240
    columns = 5
    sheet = Image.new("RGB", (label_width + columns * cell_width, len(STORY_MOMENTS) * row_height), LIGHT)
    pen = ImageDraw.Draw(sheet)
    for row, (name, moments) in enumerate(STORY_MOMENTS):
        top = row * row_height
        background, text = (DARK, LIGHT) if row % 2 else (LIGHT, DARK)
        pen.rectangle((0, top, sheet.width - 1, top + row_height - 1), fill=background)
        pen.text((label_width // 2, top + row_height // 2), name, anchor="mm", fill=text, font_size=16)
        for column, moment in enumerate(moments):
            pose = next(SCENES[name].poses(start_ms=moment))[0]
            frame = RENDERER.render(pose, 100)
            across, down = frame.offset
            center = label_width + column * cell_width + cell_width // 2
            _paste(sheet, frame.image, center + 2 * across, top + 218 + 2 * down, 2)
            pen.text((center, top + 229), f"{moment} ms", anchor="mm", fill=text, font_size=12)
    sheet.save(OUTPUT / "stories.png")


def _library(size, output=None):
    folder = Path(output) if output is not None else OUTPUT / str(size)
    samples = clips(size)
    data = export_library(folder, akaribot, samples)
    for name, clip in samples.items():
        animation(folder / f"{name}.apng", clip.samples, plays=0 if clip.loop else 1)
    frames, durations = zip(*compact_jump(size))
    save_animation(folder / "compact_jump.apng", frames, durations)
    return data


def _terminal():
    data, _, indices = pack_library(akaribot, {"idle": SCENES["idle"].clip(25)}, indexed=True)
    raw_palette = tuple(bytes.fromhex(value) for value in data["palette"])
    clip = data["clips"]["idle"]
    first = clip["frames"][0]
    size = data["size"]
    start = size**2 * first["image"]
    frame = IndexedFrame(
        bytes(indices[start : start + size**2]),
        tuple(first["pivot2"]),
        tuple(first["offset"]),
        first["duration_ms"],
        first["image"],
    )
    cells = list(blocks(frame, size, clip["stage"]))
    sheet = Image.new("RGB", (1120, 322), DARK)
    pen = ImageDraw.Draw(sheet)
    levels = (0, 95, 135, 175, 215, 255)
    for index in range(4):
        background, text = ("#eeeeee", DARK) if index >= 2 else ("#262626", LIGHT)
        left = index * 280
        pen.rectangle((left, 0, left + 279, 321), fill=background)
        palette = [background]
        for position, color in enumerate(raw_palette[1:], 1):
            code = XTERM[position]
            if not index % 2:
                palette.append(tuple(color[:3]))
            elif code >= 232:
                palette.append((8 + (code - 232) * 10,) * 3)
            else:
                palette.append(tuple(levels[(code - 16) // step % 6] for step in (36, 6, 1)))
        for row, line in enumerate(cells):
            for column, (key, foreground, back) in enumerate(line):
                for half, symbol in enumerate(("▀", "▄")):
                    across = left + 15 + 10 * column
                    top = 20 + 20 * row + 10 * half
                    pen.rectangle((across, top, across + 9, top + 9), palette[foreground if symbol == key else back])
        caption = "xterm-256" if index % 2 else "True color"
        pen.text((left + 140, 295), f"{caption}  ·  25 x 13", anchor="mm", fill=text, font_size=16)
    sheet.save(OUTPUT / "terminal.png")


def _write_web_runtime(folder):
    folder.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(BASE / "akaribot_50.png", folder / "icon.png")
    (folder / "pixel_runtime.zip").write_bytes(runtime_bundle_bytes(BASE))


def build_web(output=None, *, pyodide_url=""):
    """导出可静态托管的无后端 Pyodide 预览站点目录。

    :param output: 目标输出目录，默认为 ``review/``。
    :param pyodide_url: 可选自定义 Pyodide ``indexURL``（例如自建镜像或同源 ``./pyodide/``）。
    :return: 导出目录路径。
    """
    folder = OUTPUT if output is None else Path(output)
    _write_web_runtime(folder)
    if folder.resolve() != OUTPUT.resolve():
        for name in WEB_ASSETS:
            source = OUTPUT / name
            if name == "index.html" and pyodide_url:
                text = source.read_text(encoding="utf-8")
                escaped = html.escape(pyodide_url, quote=True)
                text = _PYODIDE_META_RE.sub(rf"\g<1>{escaped}\g<3>", text, count=1)
                (folder / name).write_text(text, encoding="utf-8")
            else:
                shutil.copyfile(source, folder / name)
        for name in STATIC_OVERVIEWS:
            source = OUTPUT / name
            if source.is_file():
                shutil.copyfile(source, folder / name)
    return folder


def build():
    OUTPUT.mkdir(exist_ok=True, parents=True)
    _adjacent()
    _directions()
    _expressions()
    _stories()
    _terminal()
    _write_web_runtime(OUTPUT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--web", action="store_true")
    parser.add_argument("--pyodide-url", default="")
    args = parser.parse_args()
    if args.web:
        build_web(args.output, pyodide_url=args.pyodide_url)
    elif args.size is not None:
        layout(args.size)
        _library(args.size, args.output)
    else:
        build()
