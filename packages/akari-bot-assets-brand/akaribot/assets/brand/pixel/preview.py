import argparse
import json
import zipfile
from base64 import b64encode
from dataclasses import asdict
from functools import lru_cache
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from characters.akaribot import akaribot
from characters.akaribot.scenes import SCENES, preview_scene
from pixel_actor.export import animation, gif_animation, pack_library, webp_animation
from pixel_actor.layout import layout, pixel
from pixel_actor.model import DIRECTIONS, Pose
from pixel_actor.render import Renderer


BASE = Path(__file__).parent
ROOT = BASE / "review"
ICON = BASE / "akaribot_50.png"
_RENDERER = Renderer(akaribot)
_RUNTIME_EXCLUDED = frozenset(("build.py", "verify.py", "terminal_preview.py"))


def runtime_bundle_bytes(root=None):
    """将浏览器端 Pyodide 运行所需的全部像素引擎源码打包为确定性 zip 字节串。

    :param root: 像素资源根目录，默认使用当前模块所在目录。
    :return: 包含运行时 Python 源码的 zip 二进制数据。
    """
    base = BASE if root is None else Path(root)
    files = sorted(
        (
            path
            for path in base.rglob("*.py")
            if "__pycache__" not in path.parts and "review" not in path.parts and path.name not in _RUNTIME_EXCLUDED
        ),
        key=lambda path: path.relative_to(base).as_posix(),
    )
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(base).as_posix(), date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    return output.getvalue()


@lru_cache(maxsize=32)
def _cached_preview_scene(name, face, seed):
    return preview_scene(name, face, seed)


@lru_cache(maxsize=8)
def _cached_timeline(name, face, seed):
    scene, markers = _cached_preview_scene(name, face, seed)
    poses = []
    events = []
    for pose, _, emitted in scene.poses():
        poses.append(pose)
        events.extend(emitted)
    return scene, markers, tuple(poses), tuple(events)


def _json(data):
    return "application/json", json.dumps(data, separators=(",", ":")).encode()


def _png_url(image):
    output = BytesIO()
    image.save(output, format="PNG", compress_level=2)
    return "data:image/png;base64," + b64encode(output.getvalue()).decode("ascii")


def _frame_parts(name, face, seed, size, time_ms):
    scene, markers = _cached_preview_scene(name, face, seed)
    if not 0 <= time_ms < scene.duration:
        raise ValueError(time_ms)
    if time_ms % 40 == 0:
        _, _, poses, all_events = _cached_timeline(name, face, seed)
        pose = poses[time_ms // 40]
        recent_events = [asdict(event) for event in all_events if time_ms - 180 < event.time_ms <= time_ms]
    else:
        pose, _, events = next(scene.poses(start_ms=time_ms))
        recent_events = [asdict(event) for event in events if event.time_ms > time_ms - 180]
    sizes = tuple(dict.fromkeys((size, 25, 50, 100)))
    strip = Image.new("RGBA", (sum(sizes), max(sizes)))
    samples = {}
    left = 0
    for number in sizes:
        frame = _RENDERER.render(pose, number)
        strip.paste(frame.image, (left, 0))
        samples[str(number)] = {
            "rect": [left, 0, number, number],
            "offset": list(frame.offset),
            "travel_x": pixel(pose.position * number),
            "ground": frame.pivot2[1] // 2,
        }
        left += number
    meta = {
        "size": size,
        "time_ms": time_ms,
        "duration_ms": scene.duration,
        "markers": [list(marker) for marker in markers],
        "events": recent_events,
        "samples": samples,
    }
    return meta, strip


def _frame(name, face, seed, size, time_ms):
    meta, strip = _frame_parts(name, face, seed, size, time_ms)
    meta["atlas"] = _png_url(strip)
    return _json(meta)


def _parse_clip_params(params):
    size = int(params.get("size", "50"))
    layout(size)
    name = params.get("clip", "read")
    face = params.get("face", "auto")
    seed = int(params.get("seed", "0"))
    if name != "random" and name not in SCENES:
        raise ValueError(name)
    if face != "auto" and (name == "random" or face not in akaribot.expressions):
        raise ValueError(face)
    if not 0 <= seed <= 2**32 - 1:
        raise ValueError(seed)
    return size, name, face, seed


def render_frame_raw(params):
    """按预览参数渲染当前帧，返回 JSON 元数据与原始 RGBA 字节串，供浏览器 Worker 零拷贝传输。

    :param params: 查询参数字典，包含 ``size``、``clip``、``face``、``seed`` 与 ``time_ms``。
    :return: ``(元数据 JSON 文本, 宽, 高, RGBA 字节串)``。
    """
    size, name, face, seed = _parse_clip_params(params)
    meta, strip = _frame_parts(name, face, seed, size, int(params.get("time_ms", "0")))
    meta["width"] = strip.width
    meta["height"] = strip.height
    return json.dumps(meta, separators=(",", ":")), strip.width, strip.height, strip.tobytes()


def render_angles_raw(params):
    """渲染指定边长的八向静帧横条，返回宽高与原始 RGBA 字节串。

    :param params: 查询参数字典，包含 ``size`` 与可选 ``direction``。
    :return: ``(宽, 高, RGBA 字节串)``。
    """
    size = int(params.get("size", "50"))
    layout(size)
    angles = [params["direction"]] if "direction" in params else DIRECTIONS
    strip = Image.new("RGBA", (size * len(angles), size))
    for index, direction in enumerate(angles):
        strip.paste(_RENDERER.render(Pose.standing(direction), size).image, (size * index, 0))
    return strip.width, strip.height, strip.tobytes()


def render_request(path, params):
    if path == "/api/catalog":
        return _json({"clips": [*SCENES, "random"], "faces": list(akaribot.expressions), "step_ms": 40})
    size = int(params.get("size", "50"))
    layout(size)
    output = BytesIO()
    if path == "/api/angles.png":
        angles = [params["direction"]] if "direction" in params else DIRECTIONS
        strip = Image.new("RGBA", (size * len(angles), size))
        for index, direction in enumerate(angles):
            strip.paste(_RENDERER.render(Pose.standing(direction), size).image, (size * index, 0))
        strip.save(output, format="PNG")
        return "image/png", output.getvalue()
    size, name, face, seed = _parse_clip_params(params)
    if path == "/api/frame":
        return _frame(name, face, seed, size, int(params.get("time_ms", "0")))
    scene, markers = _cached_preview_scene(name, face, seed)
    clip = scene.clip(size)
    one_shot = "empty" in (clip.entry, clip.exit)
    if path == "/api/animation.gif":
        gif_animation(output, akaribot, clip.samples, loop=not one_shot)
        return "image/gif", output.getvalue()
    if path == "/api/animation.webp":
        webp_animation(output, clip.samples, plays=1 if one_shot else 0)
        return "image/webp", output.getvalue()
    if path == "/api/animation.apng":
        animation(output, clip.samples, plays=1 if one_shot else 0)
        return "image/apng", output.getvalue()
    data, atlas, _ = pack_library(akaribot, {name: clip})
    return _json(
        {
            "size": size,
            "seed": seed,
            "markers": markers,
            "rectangles": data["rectangles"],
            "clip": data["clips"][name],
            "atlas": _png_url(atlas),
        }
    )


class PreviewHandler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_request(self, code="-", size="-"):
        if code != 200 or not self.path.startswith("/api/frame?"):
            super().log_request(code, size)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store" if self.path.startswith("/api/") else "no-cache")
        super().end_headers()

    def _send_bytes(self, content_type, data):
        try:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/icon.png":
            self._send_bytes("image/png", ICON.read_bytes())
            return
        if url.path == "/pixel_runtime.zip":
            self._send_bytes("application/zip", runtime_bundle_bytes())
            return
        if not url.path.startswith("/api/"):
            return super().do_GET()
        if url.path not in (
            "/api/catalog",
            "/api/frame",
            "/api/frames",
            "/api/angles.png",
            "/api/animation.apng",
            "/api/animation.webp",
            "/api/animation.gif",
        ):
            self.send_error(404)
            return
        try:
            params = {key: values[0] for key, values in parse_qs(url.query, keep_blank_values=True).items()}
            content_type, data = render_request(url.path, params)
        except ValueError:
            self.send_error(400, "Invalid preview parameters")
            return
        self._send_bytes(content_type, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), PreviewHandler) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
