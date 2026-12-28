import argparse
from pathlib import Path

from pixel_actor.playback import IndexedFrame, Library
from pixel_actor.terminal import ansi_preview


class _MemoryLibrary:
    def __init__(self, size: int):
        from characters.akaribot import akaribot
        from characters.akaribot.scenes import SCENES
        from pixel_actor.export import Clip, Sample, pack_library
        from pixel_actor.layout import layout
        from pixel_actor.render import Renderer

        layout(size)
        pose, duration, _ = next(SCENES["idle"].poses())
        clip = Clip((Sample(Renderer(akaribot).render(pose, size), duration),), loop=True)
        data, _, indices = pack_library(akaribot, {"idle": clip}, indexed=True)
        self.size = data["size"]
        self.palette = tuple(bytes.fromhex(value) for value in data["palette"])
        self.clips = data["clips"]
        first = self.clips["idle"]["frames"][0]
        length = self.size**2
        start = length * first["image"]
        self._frame = IndexedFrame(
            bytes(indices[start : start + length]),
            tuple(first["pivot2"]),
            tuple(first["offset"]),
            first["duration_ms"],
            first["image"],
        )

    def at(self, name: str, time_ms: int) -> IndexedFrame:
        if name != "idle" or time_ms != 0:
            raise ValueError((name, time_ms))
        return self._frame


def _load_library(size: int, library_dir: Path | None):
    if library_dir is not None:
        return Library(library_dir)
    default_dir = Path(__file__).parent / "review" / str(size)
    if (default_dir / "manifest.json").is_file():
        return Library(default_dir)
    return _MemoryLibrary(size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, default=25)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--light", action="store_true")
    parser.add_argument("--256", dest="indexed", action="store_true")
    args = parser.parse_args()
    resources = _load_library(args.size, args.library)
    print(ansi_preview(resources, args.light, args.indexed))
