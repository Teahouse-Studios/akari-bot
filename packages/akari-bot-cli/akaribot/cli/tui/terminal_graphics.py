"""终端原生图像协议探测与纯标准库像素图像编码器。

支持 Kitty Graphics Protocol、iTerm2 Inline Images（终端转义序列 OSC 1337）与 Sixel，编码过程仅依赖 Python 标准库。
"""

from __future__ import annotations

import base64
import os
import struct
import sys
import zlib
from collections.abc import Mapping, Sequence
from typing import Any

try:
    import fcntl
    import termios
except ImportError:  # pragma: no cover - Windows 平台无 POSIX 终端尺寸查询接口。
    fcntl = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]

GRAPHICS_PROTOCOLS: tuple[str, ...] = ("kitty", "iterm2", "sixel")
GRAPHICS_ENV_OVERRIDE = "AKARIBOT_TUI_GRAPHICS"

_KITTY_CHUNK_SIZE = 4096
_DEFAULT_TARGET_PX = 240
_DEFAULT_CELL_ASPECT = 2.0
_MIN_CELL_ASPECT = 1.2
_MAX_CELL_ASPECT = 3.5
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

__all__ = [
    "GRAPHICS_ENV_OVERRIDE",
    "GRAPHICS_PROTOCOLS",
    "compute_native_cell_box",
    "detect_cell_aspect_ratio",
    "detect_graphics_protocol",
    "encode_iterm2_image",
    "encode_kitty_clear",
    "encode_kitty_image",
    "encode_native_frame",
    "encode_png",
    "encode_sixel_image",
    "scale_indexed_to_rgba",
    "wrap_positioned_sequence",
]


def detect_graphics_protocol(env: Mapping[str, str] | None = None) -> str:
    """根据环境变量探测当前终端支持的原生图像协议。

    :param env: 可选环境变量映射，为 ``None`` 时读取当前进程环境。
    :return: ``kitty``、``iterm2`` 或 ``sixel``，终端不支持原生图像协议时返回空字符串。
    """
    source = os.environ if env is None else env
    override = str(source.get(GRAPHICS_ENV_OVERRIDE) or "").strip().lower()
    if override:
        if override in ("none", "off", "false", "0"):
            return ""
        if override in GRAPHICS_PROTOCOLS:
            return override

    term = str(source.get("TERM") or "").strip().lower()
    term_program = str(source.get("TERM_PROGRAM") or "").strip()
    term_program_lower = term_program.lower()
    lc_terminal = str(source.get("LC_TERMINAL") or "").strip().lower()

    # 多路复用器与哑终端通常拦截原生图像控制序列，默认回退至字符渲染。
    if source.get("TMUX") or term.startswith("screen") or term in ("", "dumb"):
        return ""
    if term_program in ("Apple_Terminal", "vscode"):
        return ""

    if (
        source.get("KITTY_WINDOW_ID")
        or source.get("GHOSTTY_RESOURCES_DIR")
        or source.get("WEZTERM_PANE")
        or term in ("xterm-kitty", "xterm-ghostty")
        or term_program_lower in ("kitty", "ghostty", "wezterm")
    ):
        return "kitty"

    if (
        term_program_lower in ("iterm.app", "warpterminal", "tabby")
        or lc_terminal == "iterm2"
        or source.get("ITERM_SESSION_ID")
    ):
        return "iterm2"

    if term.startswith(("foot", "mlterm", "yaft")) or "sixel" in term or term_program_lower == "mintty":
        return "sixel"

    return ""


def detect_cell_aspect_ratio(*, default: float = _DEFAULT_CELL_ASPECT) -> float:
    """读取终端单元格的高宽像素比（行高除以列宽），无法获取时返回默认值。

    :param default: 终端未上报像素尺寸或平台不支持时使用的默认高宽比。
    :return: 裁剪至合理区间的单元格高宽比。
    """
    fallback = float(default) if _MIN_CELL_ASPECT <= float(default) <= _MAX_CELL_ASPECT else _DEFAULT_CELL_ASPECT
    if fcntl is None or termios is None or not hasattr(termios, "TIOCGWINSZ"):
        return fallback
    for stream in (sys.stdout, sys.stdin, sys.stderr):
        if stream is None:
            continue
        try:
            fd = stream.fileno()
            if not os.isatty(fd):
                continue
            packed = fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\x00" * 8)
            rows, cols, xpixel, ypixel = struct.unpack("HHHH", packed)
        except (OSError, ValueError, AttributeError):
            continue
        if rows > 0 and cols > 0 and xpixel > 0 and ypixel > 0:
            # 高宽比由像素宽高的商计算，可自动抵消高分辨率屏幕的缩放倍率差异。
            ratio = (ypixel / rows) / (xpixel / cols)
            if _MIN_CELL_ASPECT <= ratio <= _MAX_CELL_ASPECT:
                return ratio
    return fallback


def compute_native_cell_box(
    canvas_cols: int,
    canvas_rows: int,
    img_width: int,
    img_height: int,
    *,
    cell_aspect: float = _DEFAULT_CELL_ASPECT,
) -> tuple[int, int]:
    """按目标图像宽高比与终端单元格高宽比计算画布内最大等比占位单元格尺寸。

    :param canvas_cols: 画布可用终端列数。
    :param canvas_rows: 画布可用终端行数。
    :param img_width: 图像逻辑宽度，单位为像素。
    :param img_height: 图像逻辑高度，单位为像素。
    :param cell_aspect: 终端单元格高宽像素比（行高除以列宽）。
    :return: ``(目标列数, 目标行数)``，保证不超出画布且贴近原图真实比例。
    """
    max_cols = max(1, int(canvas_cols))
    max_rows = max(1, int(canvas_rows))
    ratio = float(cell_aspect) if _MIN_CELL_ASPECT <= float(cell_aspect) <= _MAX_CELL_ASPECT else _DEFAULT_CELL_ASPECT
    img_ratio = max(1, int(img_width)) / max(1, int(img_height))
    # 按单列宽度换算视觉高度，确保高度受限与宽度受限 2 种场景均保持等比。
    visual_width_if_full_height = max_rows * ratio * img_ratio
    if visual_width_if_full_height <= max_cols:
        target_rows = max_rows
        target_cols = max(1, min(max_cols, round(visual_width_if_full_height)))
    else:
        target_cols = max_cols
        target_rows = max(1, min(max_rows, round((max_cols / img_ratio) / ratio)))
    return target_cols, target_rows


def _palette_rgba(palette: Sequence[Any]) -> list[bytes]:
    entries: list[bytes] = [b"\x00\x00\x00\x00"]
    for idx, entry in enumerate(palette):
        if idx == 0:
            continue
        if entry is None:
            entries.append(b"\x00\x00\x00\x00")
        elif isinstance(entry, str):
            raw = entry.lstrip("#")
            if len(raw) == 6:
                entries.append(bytes((int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16), 255)))
            else:
                entries.append(b"\x00\x00\x00\x00")
        else:
            entries.append(bytes((int(entry[0]) & 0xFF, int(entry[1]) & 0xFF, int(entry[2]) & 0xFF, 255)))
    return entries


def _palette_rgb_tuples(palette: Sequence[Any]) -> list[tuple[int, int, int] | None]:
    entries: list[tuple[int, int, int] | None] = [None]
    for idx, entry in enumerate(palette):
        if idx == 0:
            continue
        if entry is None:
            entries.append(None)
        elif isinstance(entry, str):
            raw = entry.lstrip("#")
            if len(raw) == 6:
                entries.append((int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)))
            else:
                entries.append(None)
        else:
            entries.append((int(entry[0]) & 0xFF, int(entry[1]) & 0xFF, int(entry[2]) & 0xFF))
    return entries


def _extract_row(pixels: Any, size: int, sy: int) -> Sequence[int]:
    if not isinstance(pixels, (bytes, bytearray)) and len(pixels) == size:
        row = pixels[sy]
        if isinstance(row, (bytes, bytearray, list, tuple)):
            return row
    start = sy * size
    return pixels[start : start + size]


def _bg_rgba_bytes(bg_rgb: tuple[int, int, int] | None) -> bytes:
    if bg_rgb is None:
        return b"\x00\x00\x00\x00"
    return bytes((int(bg_rgb[0]) & 0xFF, int(bg_rgb[1]) & 0xFF, int(bg_rgb[2]) & 0xFF, 255))


def scale_indexed_to_rgba(
    pixels: Any,
    size: int,
    palette: Sequence[Any],
    *,
    scale: int = 1,
    bg_rgb: tuple[int, int, int] | None = None,
    pad_top: int = 0,
    offset_y: int = 0,
) -> tuple[bytes, int, int]:
    """将索引化像素帧按整数倍最近邻放大并展开为 RGBA 字节序列。

    :param pixels: 行优先索引像素数据。
    :param size: 原图边长，单位为像素。
    :param palette: 调色板序列，索引 0 表示透明像素。
    :param scale: 整数放大倍数，用于避免高分辨率终端采用双线性插值导致像素边缘模糊。
    :param bg_rgb: 可选不透明背景 RGB 三元组，传入后用于填充透明像素与留白区域。
    :param pad_top: 图像顶部额外保留的逻辑像素行数，用于容纳跳跃与漂浮位移。
    :param offset_y: 原图在画布内的纵向逻辑像素偏移，负值表示向上移动。
    :return: ``(RGBA 字节流, 目标宽度, 目标高度)``。
    """
    side = max(1, int(size))
    factor = max(1, int(scale))
    top_pad = max(0, int(pad_top))
    logical_h = side + top_pad
    sprite_top = top_pad + int(offset_y)
    rgba_table = _palette_rgba(palette)
    table_len = len(rgba_table)
    transparent = _bg_rgba_bytes(bg_rgb)
    transparent_chunk = transparent * factor
    scaled_table = [transparent_chunk] * max(256, table_len)
    for idx in range(1, table_len):
        if rgba_table[idx][3] > 0:
            scaled_table[idx] = rgba_table[idx] * factor
    blank_row = transparent * (side * factor)
    rows_out: list[bytes] = []
    fast_bytes = isinstance(pixels, (bytes, bytearray)) and len(pixels) >= side * side
    table_get = scaled_table.__getitem__
    for canvas_y in range(logical_h):
        sy = canvas_y - sprite_top
        if 0 <= sy < side:
            if fast_bytes:
                start = sy * side
                row_data = b"".join(map(table_get, pixels[start : start + side]))
            else:
                src_row = _extract_row(pixels, side, sy)
                src_len = len(src_row)
                row_chunks = [
                    scaled_table[idx] if 0 <= (idx := int(src_row[sx])) < len(scaled_table) else transparent_chunk
                    for sx in range(min(side, src_len))
                ]
                if src_len < side:
                    row_chunks.append(transparent_chunk * (side - src_len))
                row_data = b"".join(row_chunks)
        else:
            row_data = blank_row
        rows_out.extend((row_data,) * factor)
    return b"".join(rows_out), side * factor, logical_h * factor


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    body = chunk_type + data
    return struct.pack("!I", len(data)) + body + struct.pack("!I", zlib.crc32(body) & 0xFFFFFFFF)


def encode_png(rgba: bytes, width: int, height: int) -> bytes:
    """将 RGBA 字节流编码为标准 8 位真彩色 PNG 图像。

    :param rgba: 按行排列的 RGBA 原始像素字节。
    :param width: 图像宽度，单位为像素。
    :param height: 图像高度，单位为像素。
    :return: 完整 PNG 文件字节。
    """
    w = max(1, int(width))
    h = max(1, int(height))
    stride = w * 4
    mv = memoryview(rgba)
    raw = bytearray((stride + 1) * h)
    src_pos = 0
    dst_pos = 0
    for _ in range(h):
        raw[dst_pos] = 0
        raw[dst_pos + 1 : dst_pos + 1 + stride] = mv[src_pos : src_pos + stride]
        src_pos += stride
        dst_pos += stride + 1
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(raw, level=1)
    return _PNG_SIGNATURE + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def encode_kitty_image(
    png_bytes: bytes,
    cols: int,
    rows: int,
    *,
    image_id: int = 1,
    placement_id: int = 1,
) -> str:
    """生成 Kitty Graphics Protocol 图像传输与原地显示序列。

    :param png_bytes: PNG 图像字节。
    :param cols: 目标占位列数。
    :param rows: 目标占位行数。
    :param image_id: 复用图像编号，连续帧更新时覆盖旧帧。
    :param placement_id: 放置编号。
    :return: 完整的 APC 转义序列字符串。
    """
    encoded = base64.b64encode(png_bytes).decode("ascii")
    chunks = [encoded[i : i + _KITTY_CHUNK_SIZE] for i in range(0, len(encoded), _KITTY_CHUNK_SIZE)] or [""]
    parts: list[str] = []
    last_index = len(chunks) - 1
    for index, chunk in enumerate(chunks):
        more = 1 if index < last_index else 0
        if index == 0:
            header = (
                f"a=T,f=100,i={int(image_id)},p={int(placement_id)},"
                f"c={max(1, int(cols))},r={max(1, int(rows))},C=1,q=2,m={more}"
            )
        else:
            header = f"q=2,m={more}"
        parts.append(f"\x1b_G{header};{chunk}\x1b\\")
    return "".join(parts)


def encode_kitty_clear(*, image_id: int = 1) -> str:
    """生成清除指定 Kitty 图像放置记录的转义序列。

    :param image_id: 要清除的图像编号。
    :return: Kitty 图像清除转义序列。
    """
    return f"\x1b_Ga=d,d=I,i={int(image_id)},q=2;\x1b\\"


def encode_iterm2_image(png_bytes: bytes, cols: int, rows: int) -> str:
    """生成 iTerm2 Inline Images Protocol（OSC 1337）转义序列。

    :param png_bytes: PNG 图像字节。
    :param cols: 目标占位列数。
    :param rows: 目标占位行数。
    :return: 完整的 OSC 1337 转义序列。
    """
    encoded = base64.b64encode(png_bytes).decode("ascii")
    return (
        f"\x1b]1337;File=inline=1;size={len(png_bytes)};"
        f"width={max(1, int(cols))};height={max(1, int(rows))};preserveAspectRatio=1:{encoded}\x07"
    )


def _rle_sixel(line: Sequence[int], scale: int = 1) -> str:
    if not line:
        return ""
    out: list[str] = []
    prev = line[0]
    count = scale
    for value in line[1:]:
        if value == prev:
            count += scale
        else:
            char = chr(63 + prev)
            out.append(f"!{count}{char}" if count >= 4 else char * count)
            prev = value
            count = scale
    char = chr(63 + prev)
    out.append(f"!{count}{char}" if count >= 4 else char * count)
    return "".join(out)


def encode_sixel_image(
    pixels: Any,
    size: int,
    palette: Sequence[Any],
    *,
    scale: int = 2,
    bg_rgb: tuple[int, int, int] | None = None,
    pad_top: int = 0,
    offset_y: int = 0,
) -> str:
    """将索引化像素帧编码为 Sixel 转义序列。

    :param pixels: 行优先索引像素数据。
    :param size: 原图边长，单位为像素。
    :param palette: 调色板序列，索引 0 表示透明像素。
    :param scale: 整数放大倍数。
    :param bg_rgb: 可选不透明背景 RGB 三元组，传入后用于填充透明像素与留白区域。
    :param pad_top: 图像顶部额外保留的逻辑像素行数。
    :param offset_y: 原图纵向逻辑像素偏移，负值表示向上移动。
    :return: 完整的 DCS Sixel 转义序列。
    """
    side = max(1, int(size))
    factor = max(1, int(scale))
    top_pad = max(0, int(pad_top))
    logical_h = side + top_pad
    sprite_top = top_pad + int(offset_y)
    width = side * factor
    height = logical_h * factor
    rgb_table = _palette_rgb_tuples(palette)
    table_len = len(rgb_table)
    bg_color_idx = table_len if bg_rgb is not None else 0

    scaled_rows: list[bytes | list[int]] = []
    used_colors: set[int] = set()
    if bg_color_idx > 0:
        used_colors.add(bg_color_idx)
    fast_bytes = isinstance(pixels, (bytes, bytearray)) and len(pixels) >= side * side and bg_color_idx < 256
    if fast_bytes:
        trans_arr = bytearray([bg_color_idx] * 256)
        for idx in range(1, min(256, table_len)):
            if rgb_table[idx] is not None:
                trans_arr[idx] = idx
        trans_table = bytes(trans_arr)
        blank_row: bytes | list[int] = bytes((bg_color_idx,)) * side
    else:
        trans_table = b""
        blank_row = [bg_color_idx] * side

    for canvas_y in range(logical_h):
        sy = canvas_y - sprite_top
        if 0 <= sy < side:
            if fast_bytes:
                start = sy * side
                logical_row: bytes | list[int] = pixels[start : start + side].translate(trans_table)
                used_colors.update(logical_row)
            else:
                src_row = _extract_row(pixels, side, sy)
                src_len = len(src_row)
                row_list: list[int] = []
                for sx in range(side):
                    idx = int(src_row[sx]) if sx < src_len else 0
                    if 0 < idx < table_len and rgb_table[idx] is not None:
                        used_colors.add(idx)
                        row_list.append(idx)
                    else:
                        row_list.append(bg_color_idx)
                logical_row = row_list
        else:
            logical_row = blank_row
        scaled_rows.extend((logical_row,) * factor)
    used_colors.discard(0)

    parts = [f'\x1bP0;1;0q"1;1;{width};{height}']
    for idx in sorted(used_colors):
        rgb = bg_rgb if idx == bg_color_idx and bg_rgb is not None else (rgb_table[idx] if idx < table_len else None)
        if rgb is None:
            continue
        r_pct = round(rgb[0] * 100 / 255)
        g_pct = round(rgb[1] * 100 / 255)
        b_pct = round(rgb[2] * 100 / 255)
        parts.append(f"#{idx};2;{r_pct};{g_pct};{b_pct}")

    for band_start in range(0, height, 6):
        band = scaled_rows[band_start : band_start + 6]
        # 垂直放大后的相邻重复行共享同一对象，先合并掩码再按逻辑列宽扫描并放大 RLE 计数。
        grouped_rows: list[tuple[bytes | list[int], int]] = []
        for bit_pos, row in enumerate(band):
            bit = 1 << bit_pos
            if grouped_rows and grouped_rows[-1][0] is row:
                grouped_rows[-1] = (row, grouped_rows[-1][1] | bit)
            else:
                grouped_rows.append((row, bit))

        band_bits: dict[int, bytearray] = {}
        for row, mask in grouped_rows:
            if row is blank_row:
                if bg_color_idx > 0:
                    bits = band_bits.get(bg_color_idx)
                    if bits is None:
                        band_bits[bg_color_idx] = bytearray([mask]) * side
                    else:
                        for x in range(side):
                            bits[x] |= mask
                continue
            for x, val in enumerate(row):
                if val == 0:
                    continue
                bits = band_bits.get(val)
                if bits is None:
                    bits = bytearray(side)
                    band_bits[val] = bits
                bits[x] |= mask

        band_entries = [f"#{color_idx}{_rle_sixel(band_bits[color_idx], factor)}" for color_idx in sorted(band_bits)]
        parts.append("$".join(band_entries))
        if band_start + 6 < height:
            parts.append("-")
    parts.append("\x1b\\")
    return "".join(parts)


def encode_native_frame(
    frame: Any,
    protocol: str,
    cols: int,
    rows: int,
    *,
    image_id: int = 1,
    max_target_px: int = _DEFAULT_TARGET_PX,
    bg_rgb: tuple[int, int, int] | None = None,
    pad_top: int = 0,
    offset_y: int = 0,
) -> str:
    """将单帧像素对象编码为指定终端原生图像协议序列。

    :param frame: 满足像素帧协议的对象。
    :param protocol: 目标协议，支持 ``kitty``、``iterm2`` 与 ``sixel``。
    :param cols: 目标占位列数。
    :param rows: 目标占位行数。
    :param image_id: Kitty 协议使用的图像编号。
    :param max_target_px: 整数倍最近邻放大的目标像素上限。
    :param bg_rgb: 可选不透明背景 RGB 三元组，用于填充透明像素以支持原地无闪烁覆盖。
    :param pad_top: 图像顶部额外保留的逻辑像素行数。
    :param offset_y: 原图纵向逻辑像素偏移，负值表示向上移动。
    :return: 编码后的转义序列，协议不支持或帧为空时返回空字符串。
    """
    size = int(getattr(frame, "size", 0))
    if size <= 0 or protocol not in GRAPHICS_PROTOCOLS:
        return ""
    logical_h = size + max(0, int(pad_top))
    scale = max(1, min(8, int(max_target_px) // max(size, logical_h)))
    if protocol == "sixel":
        return encode_sixel_image(
            frame.pixels,
            size,
            frame.palette,
            scale=scale,
            bg_rgb=bg_rgb,
            pad_top=pad_top,
            offset_y=offset_y,
        )
    rgba, width, height = scale_indexed_to_rgba(
        frame.pixels,
        size,
        frame.palette,
        scale=scale,
        bg_rgb=bg_rgb,
        pad_top=pad_top,
        offset_y=offset_y,
    )
    png_bytes = encode_png(rgba, width, height)
    if protocol == "kitty":
        return encode_kitty_image(png_bytes, cols, rows, image_id=image_id)
    return encode_iterm2_image(png_bytes, cols, rows)


def wrap_positioned_sequence(payload: str, row_1based: int, col_1based: int) -> str:
    """为原生图像序列添加同步更新、光标保存与绝对定位控制码。

    :param payload: 原生图像协议转义序列。
    :param row_1based: 从 1 开始计数的终端目标行号。
    :param col_1based: 从 1 开始计数的终端目标列号。
    :return: 可直接写入终端驱动的原子输出数据包。
    """
    if not payload:
        return ""
    row = max(1, int(row_1based))
    col = max(1, int(col_1based))
    return f"\x1b[?2026h\x1b7\x1b[{row};{col}H{payload}\x1b8\x1b[?2026l"
