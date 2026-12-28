from functools import lru_cache
from math import floor

from PIL import Image, ImageDraw

from draw import COLORS

RGB = {color: key for key, color in reversed(tuple(COLORS.items()))}
RGBA = [(*COLORS[chr(code)], 255) if chr(code) in COLORS else (0, 0, 0, 0) for code in range(256)]
PAD = 12
_MASK_LUT = [0] + [255] * 255
_R_LUT = [color[0] for color in RGBA]
_G_LUT = [color[1] for color in RGBA]
_B_LUT = [color[2] for color in RGBA]
_A_LUT = [color[3] for color in RGBA]
_OUTLINE_CODE = ord("#")


@lru_cache(maxsize=512)
def _outlined_pattern_sprite(pattern):
    height = len(pattern)
    if not height:
        return None
    width = max(len(row) for row in pattern)
    out_w = width + 2
    out_h = height + 2
    pixels = bytearray(out_w * out_h)
    mask = bytearray(out_w * out_h)
    filled = False
    outline = _OUTLINE_CODE
    for row_idx, row in enumerate(pattern):
        base_y = row_idx + 1
        for col_idx, key in enumerate(row):
            if key == ".":
                continue
            filled = True
            cx = col_idx + 1
            for dx, dy in ((0, -1), (-1, 0), (1, 0), (0, 1)):
                idx = (base_y + dy) * out_w + (cx + dx)
                pixels[idx] = outline
                mask[idx] = 255
    if not filled:
        return None
    for row_idx, row in enumerate(pattern):
        row_off = (row_idx + 1) * out_w + 1
        for col_idx, key in enumerate(row):
            if key == ".":
                continue
            idx = row_off + col_idx
            pixels[idx] = ord(key)
            mask[idx] = 255
    return (
        Image.frombytes("L", (out_w, out_h), bytes(pixels)),
        Image.frombytes("L", (out_w, out_h), bytes(mask)),
    )


class Ink:
    def __init__(self, size):
        self.size = size
        self.image = Image.new("L", (size + 2 * PAD,) * 2)
        self.draw = ImageDraw.Draw(self.image)
        core = self.draw.draw
        self._draw_lines = core.draw_lines
        self._draw_polygon = core.draw_polygon
        self._draw_points = core.draw_points
        self._draw_ellipse = core.draw_ellipse

    def line(self, key, *points, width=1):
        if width == 0:
            return
        pad = PAD
        self._draw_lines([(floor(col + 0.5) + pad, floor(row + 0.5) + pad) for col, row in points], ord(key), width)

    def fill(self, key, *points):
        pad = PAD
        self._draw_polygon([(floor(col + 0.5) + pad, floor(row + 0.5) + pad) for col, row in points], ord(key), 1)

    def span(self, key, start, end, row):
        if end >= start:
            pad = PAD
            self._draw_lines((start + pad, row + pad, end + pad, row + pad), ord(key), 1)

    def span_code(self, code, start, end, row):
        if end >= start:
            pad = PAD
            self._draw_lines((start + pad, row + pad, end + pad, row + pad), code, 1)

    def edge(self, row, sign):
        left, _, right, _ = self.image.crop((PAD, row + PAD, self.size + PAD, row + PAD + 1)).getbbox()
        return right - 1 if sign > 0 else left

    def stamp(self, left, top, pattern):
        pad = PAD
        draw_points = self._draw_points
        for index, row in enumerate(pattern):
            y = top + index + pad
            for column, key in enumerate(row):
                if key != ".":
                    draw_points((left + column + pad, y), ord(key))

    def stamp_outlined(self, left, top, pattern):
        sprite = _outlined_pattern_sprite(pattern if type(pattern) is tuple else tuple(pattern))
        if sprite is None:
            return
        outlined, mask = sprite
        self.image.paste(outlined, (left - 1 + PAD, top - 1 + PAD), mask)

    def paste(self, layer, offset=(0, 0), outline=False):
        bbox = layer.image.getbbox()
        if bbox is None:
            return
        src = layer.image.crop(bbox)
        mask = src.point(_MASK_LUT)
        ox = offset[0] + bbox[0]
        oy = offset[1] + bbox[1]
        if outline:
            for delta, rise in ((0, -1), (-1, 0), (1, 0), (0, 1)):
                self.image.paste(_OUTLINE_CODE, (ox + delta, oy + rise), mask)
        self.image.paste(src, (ox, oy), mask)

    def _crop_and_overflow(self):
        bounds = (PAD, PAD, PAD + self.size, PAD + self.size)
        output = self.image.crop(bounds)
        total_nz = self.image.width * self.image.height - self.image.histogram()[0]
        crop_nz = output.width * output.height - output.histogram()[0]
        return output, total_nz - crop_nz

    def finish(self):
        output, overflow = self._crop_and_overflow()
        image = Image.merge(
            "RGBA",
            (
                output.point(_R_LUT),
                output.point(_G_LUT),
                output.point(_B_LUT),
                output.point(_A_LUT),
            ),
        )
        return image, overflow

    def finish_indexed(self, trans_table):
        output, overflow = self._crop_and_overflow()
        return output.tobytes().translate(trans_table), overflow
