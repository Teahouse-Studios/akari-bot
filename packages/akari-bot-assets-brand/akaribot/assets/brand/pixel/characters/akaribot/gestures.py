from dataclasses import replace
from math import cos, sin, tau

from PIL import Image

from pixel_actor.face import smooth
from pixel_actor.layout import pixel

from .expressions_active import ACCENTS_ACTIVE
from .expressions_comedy import ACCENTS_COMEDY
from .expressions_creative import draw_creative_accent
from .expressions_kinetic import draw_kinetic_accent
from .ink import Ink


def gesture_pose(pose):
    weight = pose.gesture_weight
    face = pose.face
    if pose.gesture == "read":
        scan = (pose.gesture_ms - 320) % 1120
        gaze = -0.8 + 1.6 * (smooth(scan / 720) - smooth((scan - 800) / 320))
        face = replace(face, down=weight, gaze=gaze * weight, lift=face.lift - 0.5 * weight)
    if pose.gesture == "peek":
        glance = smooth((pose.gesture_ms - 1080) / 240) - smooth((pose.gesture_ms - 1600) / 320)
        face = replace(face, gaze=weight * (glance - 1), down=weight * 0.35, lift=face.lift + 0.4 * glance)
    return replace(pose, face=face)


def _spark(ink, column, row, radius):
    for level in range(-radius, radius + 1):
        half = radius if not level else max(0, radius // 2 - abs(level))
        ink.span("O", column - half, column + half, row + level)
        if half:
            ink.span("G", column - half + 1, column + half - 1, row + level)
    ink.span("W", column, column, row)


def _clamp_stamp(ink, left, top, pattern, size, max_row, pad=0):
    height = len(pattern)
    width = len(pattern[0])
    if width + 2 * pad > size or height + pad > max_row + 1:
        return
    left = max(pad, min(size - width - pad, left))
    top = max(pad, min(max_row - height + 1, top))
    ink.stamp(left, top, pattern)


def _outlined_stamp(ink, left, top, pattern, size, max_row):
    height = len(pattern)
    width = len(pattern[0])
    if width + 2 > size or height + 1 > max_row:
        return
    clamped_left = max(1, min(size - width - 1, left))
    clamped_top = max(1, min(max_row - height, top))
    ink.stamp_outlined(clamped_left, clamped_top, pattern)


def _safe_spark(ink, column, row, radius, size, max_row):
    radius = max(1, radius)
    if 2 * radius + 1 > size or 2 * radius + 1 > max_row + 1:
        return
    column = max(radius, min(size - 1 - radius, column))
    row = max(radius, min(max_row - radius, row))
    _spark(ink, column, row, radius)


def _recolor(pattern, mapping):
    table = str.maketrans(mapping)
    return tuple(line.translate(table) for line in pattern)


def _gear_pattern(size, rotated, dull=False):
    if size < 40:
        pattern = (
            ("U...U", ".VGV.", ".GWG.", ".VGV.", "U...U") if rotated else ("..U..", ".VGV.", "UGWGU", ".VGV.", "..U..")
        )
    elif size < 70:
        pattern = (
            (".U...U.", ".UVGVU.", "UVGWVVU", ".GWWWG.", "UVVWGVU", ".UVGVU.", ".U...U.")
            if rotated
            else ("...U...", ".UVGVU.", ".VGWVV.", "UGWWWGU", ".VVWGV.", ".UVGVU.", "...U...")
        )
    else:
        pattern = (
            (
                ".UU...UU.",
                ".UVGVGVU.",
                "UVGWWWGVU",
                ".VGWWWGV.",
                ".GWWUWWG.",
                ".VGWWWGV.",
                "UVGWWWGVU",
                ".UVGVGVU.",
                ".UU...UU.",
            )
            if rotated
            else (
                "...UUU...",
                "..UVGVU..",
                ".UVGGGVV.",
                "UVGWWWGVU",
                "UGWWUWWGU",
                "UVGWWWGVU",
                ".VVGGGVU.",
                "..UVGVU..",
                "...UUU...",
            )
        )
    if dull:
        return _recolor(pattern, {"G": "V", "W": "v"})
    return pattern


def _draw_exclaim(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    if size < 40:
        mark = ("G", "W", "G", ".", "G")
    elif size < 70:
        mark = ("GG", "WW", "GG", "OO", "..", "GG")
    else:
        mark = (
            ".GG.",
            "GWWG",
            "GWWG",
            "GGOG",
            "GGOG",
            ".GO.",
            ".OO.",
            "....",
            "....",
            ".GG.",
            ".OO.",
        )
    if face.accent_level > 0.85:
        mark = _recolor(mark, {"O": "G", "G": "W"})
    margin = grid.at(2, 3, 6)
    column = margin if pose.gesture == "peek" else size - len(mark[0]) - margin
    bounce = -pixel(max(0.0, face.lift) * size * 0.05)
    top = max(1, grid.at(1, 3, 6) + bounce)
    _outlined_stamp(ink, column, top, mark, size, max_row)
    if size >= 50 and face.accent_level > 0.8:
        tick_col = column + len(mark[0]) + 1 if pose.gesture == "peek" else column - 2
        _clamp_stamp(ink, tick_col, top, ("G", "."), size, max_row, pad=1)


def _draw_blush_puff(ink, grid, pose, max_row):
    size = grid.size
    wave = tau * pose.time_ms / 1280
    if size < 40:
        puff = ("xp", "pW")
        mini = None
    elif size < 70:
        puff = (".xx.", "xWWp", ".rp.")
        mini = ("xp", "pW")
    else:
        puff = (".xxx..", "xWWWhx", "xPWWpx", ".rrpp.")
        mini = ("x.x", "xWx", ".r.")
    margin = grid.at(1, 2, 5)
    for side in (0, 1):
        phase = (pose.time_ms / 1280 + 0.5 * side) % 1
        drift = pixel(sin(wave + side * 2.1) * size * 0.025)
        col = margin + drift if not side else size - len(puff[0]) - margin + drift
        top = pixel(size * (0.22 - 0.14 * phase))
        _clamp_stamp(ink, col, top, puff, size, max_row, pad=1)
        if mini is not None and phase < 0.7:
            mini_col = col + (len(puff[0]) if not side else -len(mini[0]))
            _clamp_stamp(ink, mini_col, top - grid.at(1, 2, 4), mini, size, max_row, pad=1)


def _draw_anger(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    if size < 40:
        vein = (".i.i.", "ii.ii", ".....", "ii.ii", ".i.i.")
        puff = ("xW", "rp")
    elif size < 70:
        vein = ("..j.j..", "..j.j..", "jjk.kjj", ".......", "jjk.kjj", "..j.j..", "..j.j..")
        puff = (".xx.", "xWhp", ".rp.")
    else:
        vein = (
            "...j.j...",
            "..jk.kj..",
            ".jjk.kjj.",
            "jjkk.kkjj",
            ".........",
            "jjkk.kkjj",
            ".jjk.kjj.",
            "..jk.kj..",
            "...j.j...",
        )
        puff = ("..xx..", ".xWWh.", "xWWhPx", ".rPPx.")
    pulse = face.eye_phase < 0.55 and face.blush > 0.8
    if pulse:
        vein = _recolor(vein, {"i": "j", "j": "k", "k": "p"})
    margin = grid.at(1, 2, 5)
    col = margin if pose.gesture == "peek" else size - len(vein[0]) - margin
    top = grid.at(1, 3, 6) - int(pulse)
    _outlined_stamp(ink, col, top, vein, size, max_row)
    exhale = (face.eye_phase - 0.55) / 0.45 if face.eye_phase >= 0.55 else 0.35 if face.eye_phase == 0 else -1
    if exhale >= 0:
        puff_col = size - len(puff[0]) - margin if pose.gesture == "peek" else margin + pixel(exhale * size * 0.04)
        puff_row = max_row - len(puff) - pixel(exhale * size * 0.08)
        _clamp_stamp(ink, puff_col, puff_row, puff, size, max_row, pad=1)


def _draw_zzz(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    if size < 40:
        big_z = ("vvv", "..v", ".v.", "vvv")
        small_z = None
    elif size < 70:
        big_z = ("llll", "..vl", ".vl.", "llll")
        small_z = ("vvv", ".v.", "vvv")
    else:
        big_z = ("lWWWWl", "...vl.", "..vl..", ".vl...", "lWWWWl")
        small_z = ("vllv", "..v.", ".v..", "vllv")
    margin = grid.at(1, 2, 5)
    for index, glyph in enumerate((big_z, small_z)):
        if glyph is None:
            continue
        progress = (pose.time_ms / 1600 + 0.5 * index) % 1
        if progress > 0.88:
            continue
        col = margin if pose.gesture == "peek" else size - len(glyph[0]) - margin - index * grid.at(0, 3, 6)
        col += pixel(sin(tau * progress) * size * 0.03)
        top = pixel(size * (0.24 - 0.2 * progress))
        _outlined_stamp(ink, col, top, glyph, size, max_row)
    phase = face.eye_phase
    bubble_col = grid.at(1, 3, 7) if pose.gesture != "peek" else size - grid.at(5, 8, 14)
    bubble_row = max(2, max_row - grid.at(4, 7, 11))
    if phase < 0.66:
        large = phase == 0 or 0.22 <= phase < 0.66
        if size < 40:
            bubble = (".u.", "uwu", ".g.") if large else ("uw", "gu")
        elif size < 70:
            bubble = (".ggg.", "guwwg", "guuug", "guuug", ".ggg.") if large else (".gg.", "guwg", "guug", ".gg.")
        else:
            bubble = (
                ("..ggg..", ".guwwg.", "guWuuug", "guuuuug", "guuuugg", ".guugg.", "..ggg..")
                if large
                else (".ggg.", "guwwg", "guuug", "guuug", ".ggg.")
            )
        _clamp_stamp(ink, bubble_col, bubble_row, bubble, size, max_row, pad=1)
    elif phase < 0.8:
        if size < 40:
            pop = ("w.w", ".u.", "w.w")
        elif size < 70:
            pop = ("w...w", ".u.u.", "..W..", ".u.u.", "w...w")
        else:
            pop = ("w..u..w", ".u...u.", "...W...", "u.W.W.u", "...W...", ".u...u.", "w..u..w")
        _clamp_stamp(ink, bubble_col, bubble_row, pop, size, max_row, pad=1)


def _draw_wink_star(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    wink_right = face.left < face.right
    pulse = 1.0 if face.eye_phase == 0 else sin(tau * min(1.0, face.eye_phase) / 2)
    if pulse < 0.25:
        return
    radius = max(1, pixel(size * (0.032 + 0.015 * pulse)))
    margin = grid.at(3, 6, 11)
    col = size - margin if wink_right else margin
    row = min(max_row - radius, max(radius + 1, grid.eye_top - grid.at(1, 2, 4)))
    _safe_spark(ink, col, row, radius, size, max_row)
    if size >= 50:
        side_sign = -1 if wink_right else 1
        _clamp_stamp(ink, col + side_sign * (radius + 2), row - radius, ("G", "W"), size, max_row, pad=1)


def _draw_gear(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    rotated = bool(int(face.eye_phase * 8) % 2)
    gear = _gear_pattern(size, rotated)
    margin = grid.at(1, 2, 5)
    col = margin if pose.gesture == "peek" else size - len(gear[0]) - margin
    top = grid.at(1, 3, 6)
    _outlined_stamp(ink, col, top, gear, size, max_row)
    active = int(face.eye_phase * 6) % 3
    if size < 40:
        dot_size = 1
        gap = 2
    elif size < 70:
        dot_size = 2
        gap = 4
    else:
        dot_size = 3
        gap = 6
    base_col = size - margin - 3 * gap if pose.gesture == "peek" else margin + grid.at(0, 1, 2)
    base_row = grid.at(2, 4, 8)
    for index in range(3):
        key = "G" if index == active else "v" if (index + 1) % 3 == active else "U"
        dot = tuple(key * dot_size for _ in range(dot_size))
        bob = -1 if index == active else 0
        _outlined_stamp(ink, base_col + index * gap, base_row + bob, dot, size, max_row)


def _draw_starburst(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    twinkle = int(face.eye_phase * 4) % 2
    if size < 40:
        emblem = (".G.", "GWG", ".G.") if twinkle else (".O.", "OGG", ".O.")
    elif size < 70:
        emblem = (
            ("..G..", ".VGV.", "GGWGG", ".VGV.", "..G..") if twinkle else ("..O..", ".UGG.", "OGWGO", ".GGU.", "..O..")
        )
    else:
        emblem = (
            (
                "...G...",
                "..VGV..",
                ".VGWVV.",
                "GGWWWGG",
                ".VVWGV.",
                "..VGV..",
                "...G...",
            )
            if twinkle
            else (
                "...O...",
                "..UGU..",
                ".UGWGU.",
                "OGWWWGO",
                ".UGWGU.",
                "..UGU..",
                "...O...",
            )
        )
    margin = grid.at(1, 3, 6)
    col = margin if pose.gesture == "peek" else size - len(emblem[0]) - margin
    row = grid.at(1, 3, 6)
    _outlined_stamp(ink, col, row, emblem, size, max_row)
    if size >= 40:
        other_col = size - grid.at(3, 7, 13) if pose.gesture == "peek" else grid.at(3, 7, 13)
        other_radius = max(1, pixel(size * (0.026 if not twinkle else 0.034)))
        _safe_spark(ink, other_col, grid.at(3, 7, 14), other_radius, size, max_row)
    if size >= 70:
        cx = col + len(emblem[0]) // 2
        cy = row + len(emblem) // 2
        for dx, dy in ((-6, -5), (6, -5), (-6, 5), (6, 5)):
            key = "G" if twinkle else "U"
            _clamp_stamp(ink, cx + dx, cy + dy, (key + key,), size, max_row, pad=1)
    if not pose.gesture and not pose.head:
        if size < 40:
            motes = (("G", "U"), ("W", "O"))
            p = face.eye_phase % 1
            curve = 1 - (1 - p) ** 3
            mote_col = pixel(size * (0.24 - 0.1 * curve))
            mote_row = pixel(max_row - 1 - p * max(1, max_row - grid.at(3, 6, 12)))
            _clamp_stamp(ink, mote_col, mote_row, motes[twinkle], size, max_row, pad=1)
        elif size < 70:
            motes = (("OG", "WU"), ("UG", "WO"))
            span_y = max(1, max_row - grid.at(3, 9, 18))
            page_glint = ("G", "O") if twinkle else ("W", "U")
            _clamp_stamp(ink, pixel(size * 0.36), max_row - 1, page_glint, size, max_row, pad=1)
            for index in range(2):
                p = (face.eye_phase + 0.5 * index) % 1
                curve = 1 - (1 - p) ** 3
                mote_col = pixel(size * (0.34 - 0.21 * curve) + sin(tau * p + index) * size * 0.015)
                mote_row = pixel(max_row - 1 - p * span_y)
                _clamp_stamp(ink, mote_col, mote_row, motes[(index + twinkle) % 2], size, max_row, pad=1)
        else:
            page_burst = (".O.", "GWG", ".U.") if twinkle else (".U.", "OWO", ".G.")
            _outlined_stamp(ink, pixel(size * 0.36) - 1, max_row - 3, page_burst, size, max_row)
            motes = (
                (".O.", "GWG", ".U."),
                (".U.", "OWO", ".G."),
                ("OG", "WU"),
            )
            span_y = max(1, max_row - grid.at(3, 8, 18))
            for index in range(3):
                p = (face.eye_phase + index / 3) % 1
                curve = 1 - (1 - p) ** 3
                mote_col = pixel(size * (0.35 - 0.22 * curve) + sin(tau * p + index) * size * 0.015)
                mote_row = pixel(max_row - 2 - p * span_y)
                _outlined_stamp(ink, mote_col, mote_row, motes[(index + twinkle) % len(motes)], size, max_row)
            arc_p = (face.eye_phase + 0.25) % 1
            arc_col = pixel(size * (0.72 + 0.12 * arc_p))
            arc_row = pixel(size * (0.32 - 0.16 * arc_p))
            _outlined_stamp(ink, arc_col, arc_row, ("OG", "WU") if twinkle else ("UG", "WO"), size, max_row)


def _draw_glitch(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    step = int(face.eye_phase * 8) % 8
    rotated = step in (1, 2, 5, 6)
    wobble = -1 if step in (1, 5) else 1 if step in (3, 7) else 0
    gear = _gear_pattern(size, rotated)
    margin = grid.at(1, 2, 5)
    col = margin if pose.gesture == "peek" else size - len(gear[0]) - margin
    top = grid.at(1, 3, 6) + wobble
    _outlined_stamp(ink, col, top, gear, size, max_row)
    if size < 40:
        small = ("xW", "rp")
        large = (".x.", "xWp", ".r.")
    elif size < 70:
        small = (".xx.", "xWhp", ".rp.")
        large = ("..xx.", ".xWWx", "xWhpx", ".rr..")
    else:
        small = ("..xx..", ".xWWhx", "xWhPPx", ".rrpp.")
        large = ("..xxx..", ".xWWWhx", "xWWhPPx", ".xPPpx.", "..rr...")
    steam_p = (pose.time_ms / 800) % 1
    puff = large if steam_p >= 0.25 else small
    sway = pixel(sin(tau * steam_p) * size * 0.025)
    steam_col = size - len(puff[0]) - margin + sway if pose.gesture == "peek" else margin + sway
    steam_row = pixel(size * (0.22 - 0.16 * steam_p))
    _clamp_stamp(ink, steam_col, steam_row, puff, size, max_row, pad=1)


def _draw_revive(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    phase = face.eye_phase
    margin = grid.at(1, 2, 5)
    if 0.01 <= phase < 0.35:
        gear = _gear_pattern(size, False, dull=True)
        col = margin if pose.gesture == "peek" else size - len(gear[0]) - margin
        _outlined_stamp(ink, col, grid.at(2, 4, 8), gear, size, max_row)
        return
    if 0.35 <= phase < 0.7:
        radius = max(1, pixel(size * 0.055))
        for side in (-1, 1):
            col = pixel(grid.axis2 * (0.5 + side * 0.36))
            _safe_spark(ink, col, grid.at(3, 7, 13), radius, size, max_row)
        return
    progress = (pose.time_ms / 880) % 1
    petal = ("xp", "r.") if size < 40 else (".xp", "xWr", "r..") if size < 70 else ("..xp", ".xWp", "xPr.", "r...")
    for side in (0, 1):
        p = (progress + 0.5 * side) % 1
        star_col = pixel(grid.axis2 * (0.14 if not side else 0.86))
        star_row = pixel(size * (0.24 - 0.18 * p))
        _safe_spark(ink, star_col, star_row, max(1, pixel(size * 0.032)), size, max_row)
        petal_col = pixel(grid.axis2 * (0.26 if not side else 0.74))
        petal_row = pixel(size * (0.2 - 0.15 * ((p + 0.35) % 1)))
        _clamp_stamp(ink, petal_col, petal_row, petal, size, max_row, pad=1)


def _draw_proud(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    swap = face.eye_phase >= 0.5
    puff = (
        ("xW", "rp")
        if size < 40
        else (".xx.", "xWhp", ".rp.")
        if size < 70
        else ("..xx..", ".xWWh.", "xWWhPx", ".rPPx.")
    )
    star_side = -1 if swap else 1
    star_col = pixel(grid.axis2 * (0.5 + star_side * 0.39))
    star_row = grid.at(3, 7, 13)
    _safe_spark(ink, star_col, star_row, max(1, pixel(size * 0.038)), size, max_row)
    if size >= 70:
        _safe_spark(ink, star_col - star_side * 7, star_row - 5, 2, size, max_row)
    margin = grid.at(1, 2, 5)
    puff_col = size - len(puff[0]) - margin if swap else margin
    puff_row = grid.at(4, 9, 17) - pixel(abs(sin(tau * face.eye_phase)) * size * 0.04)
    _clamp_stamp(ink, puff_col, puff_row, puff, size, max_row, pad=1)


def _draw_steam(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    if size < 40:
        small = ("xW", "rp")
        large = (".x.", "xWp", ".r.")
    elif size < 70:
        small = (".xx.", "xWhp", ".rp.")
        large = ("..xx.", ".xWWx", "xWhpx", ".rr..")
    else:
        small = ("..xx..", ".xWWhx", "xWhPPx", ".rrpp.")
        large = ("..xxx..", ".xWWWhx", "xWWhPPx", ".xPPpx.", "..rr...")
    margin = grid.at(1, 2, 5)
    for side in (0, 1):
        p = (face.eye_phase + 0.5 * side) % 1
        if p > 0.88:
            continue
        glyph = large if p >= 0.35 else small
        sway = pixel(sin(tau * p) * size * 0.03)
        col = margin + sway if not side else size - len(glyph[0]) - margin + sway
        row = pixel(size * (0.22 - 0.16 * p))
        _clamp_stamp(ink, col, row, glyph, size, max_row, pad=1)


def _draw_petal(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    if size < 40:
        pink = (("xp", "r."), ("rp", ".x"))
        violet = (("Uv", "V."), ("Vl", ".U"))
        flower = ((".x.", "xYx", ".x."), ("x.x", ".Y.", "x.x"))
        count = 3
    elif size < 70:
        pink = ((".xp", "xWp", "r.."), ("..x", ".xP", "r.."))
        violet = ((".Uv", "UWl", "V.."), ("..U", ".Ul", "V.."))
        flower = (
            ("..d..", ".dWd.", "dWYWd", ".dWd.", ".d.d."),
            (".d.d.", "dWWWd", ".WYW.", "dWWWd", "..d.."),
        )
        count = 4
    else:
        pink = (("..xp", ".xWp", "xPr.", "r..."), ("..x.", ".xP.", ".Wr.", "..r."))
        violet = (("..Uv", ".UWl", "UlV.", "V..."), ("..U.", ".Ul.", ".WV.", "..V."))
        flower = (
            ("..xWx..", ".xWWWx.", "xWWYWWx", "xWWWWWx", ".xWWWx.", ".xW.Wx.", "..x.x.."),
            (".xW.Wx.", "xWWWWWx", ".xWYWx.", "xWWWWWx", ".xWWWx.", "..xWx..", "...x..."),
        )
        count = 4
    rot = int(face.eye_phase * 4) % 2
    margin = grid.at(1, 2, 5)
    f_glyph = flower[rot]
    f_col = margin if pose.gesture == "peek" else size - len(f_glyph[0]) - margin
    f_row = grid.at(1, 3, 6) + pixel(sin(tau * face.eye_phase) * size * 0.025)
    _clamp_stamp(ink, f_col, f_row, f_glyph, size, max_row, pad=1)
    for index in range(count):
        p = (face.eye_phase + index / count) % 1
        glyph = (pink if index % 2 == 0 else violet)[int(p * 4) % 2]
        across = 0.12 + 0.76 * ((index + 0.5) / count) + 0.04 * sin(tau * p + index)
        col = pixel(grid.axis2 * across) - len(glyph[0]) // 2
        row = pixel(size * (0.04 + 0.14 * ((p + 0.25 * index) % 1)))
        _clamp_stamp(ink, col, row, glyph, size, max_row, pad=1)


def _draw_sweat(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    if size < 40:
        drop = (".g.", "gWg", "gug", ".g.")
    elif size < 70:
        drop = ("..g..", ".gug.", ".gug.", "gWuwg", "gWuug", "guuug", ".ggg.")
    else:
        drop = (
            "...g...",
            "..gug..",
            "..gug..",
            ".gWuwg.",
            "gWWuuug",
            "gWuuuug",
            "guuuuug",
            ".guuwg.",
            "..ggg..",
        )
    margin = grid.at(1, 2, 5)
    col = margin if pose.gesture == "peek" else size - len(drop[0]) - margin
    travel = min(grid.at(3, 7, 15), max(1, max_row - len(drop) - grid.at(1, 3, 6)))
    top = pixel(grid.at(1, 3, 6) + face.eye_phase * travel)
    _clamp_stamp(ink, col, top, drop, size, max_row, pad=1)


def _draw_note(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    if size < 40:
        notes = ((".vv", ".v.", "vv.", "vv."), (".pp", ".p.", "pp.", "pp."))
    elif size < 70:
        notes = (
            ("..vvv", "..v.v", "..v..", "..v..", "vvv..", "vvv.."),
            (".ppppp", ".p...p", ".p...p", ".p..pp", "pp.pp.", "pp.pp."),
        )
    else:
        notes = (
            ("..VVvv", "..Vllv", "..V..v", "..V...", "..V...", "VVV...", "VlV...", "VVV..."),
            (
                "..rrrrrrr",
                "..rpppppr",
                "..r.....r",
                "..r.....r",
                "..r....rr",
                "rrr...rpr",
                "rpr...rrr",
                "rrr......",
            ),
        )
    margin = grid.at(1, 2, 5)
    for side, glyph in enumerate(notes):
        p = (face.eye_phase + 0.5 * side) % 1
        if p > 0.88:
            continue
        sway = pixel(sin(tau * p) * size * 0.03)
        col = margin + sway if not side else size - len(glyph[0]) - margin + sway
        top = pixel(size * (0.22 - 0.18 * p))
        _outlined_stamp(ink, col, top, glyph, size, max_row)


_ACCENT_HANDLERS = {
    "exclaim": _draw_exclaim,
    "blush_puff": _draw_blush_puff,
    "anger": _draw_anger,
    "zzz": _draw_zzz,
    "wink_star": _draw_wink_star,
    "gear": _draw_gear,
    "starburst": _draw_starburst,
    "glitch": _draw_glitch,
    "revive": _draw_revive,
    "proud": _draw_proud,
    "steam": _draw_steam,
    "petal": _draw_petal,
    "sweat": _draw_sweat,
    "note": _draw_note,
    **ACCENTS_COMEDY,
    **ACCENTS_ACTIVE,
}


def accents(ink, grid, pose):
    face = pose.face
    size = grid.size
    phase = tau * pose.time_ms / 880
    if face.question > 0.4:
        if size < 40:
            mark = ("UUU", "..U", ".U.", "...", ".U.")
        elif size < 70:
            mark = (".UUU.", "UllvU", "U..vU", "..vU.", "..U..", ".....", "..U..")
        else:
            mark = (
                "..UUUUU..",
                ".UlllvvU.",
                "UlWWlvvvU",
                "UlvU.UvvU",
                "UUU..UvvU",
                "....UvvU.",
                "...UvvU..",
                "...UvU...",
                "...UUU...",
                ".........",
                "...UUU...",
                "...UlU...",
                "...UUU...",
            )
        rise = pixel((1 - face.question + 0.35 * sin(phase)) * size * 0.06)
        layer = Ink(size)
        margin = grid.at(1, 2, 5)
        column = margin if pose.gesture == "peek" else size - len(mark[0]) - margin
        layer.stamp(column, max(1, grid.at(1, 3, 7) + rise), mark)
        ink.paste(layer, outline=True)
    if face.heart > 0.45:
        pattern = (
            ("i.i", "iki", ".i.")
            if size < 45
            else (
                ".mm.mm.",
                "mkWmkkm",
                "mWkkkkm",
                "mkkkkjm",
                ".mkjjm.",
                "..mjm..",
                "...m...",
            )
        )
        for side in (0, 1):
            progress = (pose.time_ms / 1200 + 0.5 * side) % 1
            if progress < 0.85:
                column = grid.at(1, 2, 6) if not side else size - len(pattern[0]) - grid.at(1, 2, 6)
                ink.stamp(column, pixel(size * (0.24 - 0.24 * progress)), pattern)
    if face.spiral > 0.4:
        for index in range(3):
            angle = phase + tau * index / 3
            column = pixel(grid.axis2 * (0.5 + 0.35 * cos(angle)))
            level = pixel(size * (0.105 + 0.064 * sin(angle)))
            _spark(ink, column, level, max(1, pixel(size * 0.035)))
    if face.star > 0.4:
        for side in (-1, 1):
            wave = side * sin(phase)
            column = pixel(grid.axis2 * (0.5 + side * 0.415))
            level = pixel(size * (0.18 + 0.07 * wave))
            _spark(ink, column, level, max(1, pixel(size * (0.043 + 0.014 * wave))))
            if size >= 48:
                _spark(ink, column - side * pixel(size * 0.068), level - pixel(size * 0.07), pixel(size * 0.021))
    if face.accent and face.accent_level > 0.25:
        handler = _ACCENT_HANDLERS.get(face.accent)
        if handler is not None:
            handler(ink, grid, pose, max(2, grid.chin - 2))
        elif not draw_kinetic_accent(ink, grid, pose):
            draw_creative_accent(ink, grid, pose)


def _hand(ink, column, level, size, sign):
    if size < 40:
        pattern = (".x.", "xfx", ".x.")
    elif size < 70:
        pattern = (".xx.", "xffx", "xhfx", "xffx", ".xx.")
    else:
        pattern = ("..xxx..", ".xfffx.", "xffWffx", "xffWffx", "xhffffx", "xfffhfx", ".xhhhx.", "..xxx..")
    if sign < 0:
        pattern = tuple(line[::-1] for line in pattern)
    ink.stamp(column - len(pattern[0]) // 2, level - len(pattern) // 2, pattern)


def book(ink, grid, pose, shoulder):
    weight = pose.gesture_weight
    if weight < 0.1:
        return
    size = grid.size
    scale = size / 100
    center = grid.axis2 / 2
    spread = (21 + 2 * weight) * scale
    turn = smooth(((pose.gesture_ms - 720) % 1120 - 240) / 520) if pose.gesture_ms >= 720 else 0
    top = grid.at(15, 32, 64) + shoulder + pixel((1 - weight) * size * 0.1)
    height = max(2, pixel((6 + 12 * weight) * scale))
    bottom = top + height
    arch = max(1, pixel(3 * scale))
    depth = max(1, pixel(3 * scale))
    edge = Ink(size)
    if 0 < turn < 1:
        lift = sin(turn * tau / 2)
        across = center - (spread - depth) * cos(turn * tau / 2)
        tip = across, top - arch - depth - 7 * scale * lift
        fold = (center + across) / 2 - 3 * scale * lift, top - arch - depth - 4 * scale * lift
        edge.fill("W" if turn < 0.5 else "L", (center, top), fold, tip, (across, top))
        edge.line("v", (center, top), fold, tip, (across, top))
    for side in (-1, 1):
        outer = center + side * (spread - depth)
        crest = center + side * spread * 0.55, top - arch - depth
        corner = outer, top - arch - depth
        edge.fill("Y", (center, top), crest, corner, (outer, top))
        edge.line("W", (center, top - 1), crest, corner)
        end = center + side * spread
        outer_top = top - arch
        outer_base = bottom - arch - 1
        edge.fill("U", (center, top), (end, outer_top), (end, outer_base), (center, bottom))
        inset = center + side * depth
        lip = end - side
        edge.fill("V", (inset, top), (lip, outer_top), (lip, outer_base - 1), (inset, bottom - 1))
        edge.line("v", (inset, top), (lip, outer_top))
        if size >= 48 and weight > 0.5:
            corner = end - side * depth
            edge.line("Y", (corner, outer_top + depth), (lip, outer_top + 1), (corner, outer_top + 1))
            edge.line("G", (corner, outer_base - depth), (lip, outer_base - 1), (corner, outer_base - 1))
            edge.line("l", (inset, top + 1), (inset, bottom - 2))
        if size >= 65 and weight > 0.45:
            inside = inset + side * depth
            edge.line("v", (corner, outer_top + 2), (inside, top + 2), (inside, bottom - 3), (corner, outer_base - 2))
    if weight > 0.4:
        column = pixel(center + spread * 0.52)
        row = pixel((top + bottom - arch) / 2)
        if size >= 65:
            emblem = ("...G...", "..YGY..", ".YGWGY.", "GGWWWGG", ".YGWGY.", "..YGY..", "...G...")
            edge.stamp(column - 3, row - 3, emblem)
        else:
            edge.stamp(column - 1, row - 1, (".G.", "GWG", ".G."))
    spine = max(0, pixel(1.5 * scale))
    for level in range(top, bottom + 1):
        color = "G" if level in (top + depth, bottom - depth) else "U"
        edge.span(color, pixel(center) - spine, pixel(center) + spine, level)
    across = center - spread * 0.4
    edge.line("r", (across, bottom - 1), (across, bottom + depth), width=depth)
    if size >= 48:
        edge.line("p", (across, bottom - 1), (across, bottom + depth))
    for side in (-1, 1):
        _hand(edge, pixel(center + side * spread), pixel(top + 0.42 * height - arch / 2), size, side)
    ink.paste(edge, outline=True)


def _bent_sleeve(wall, grid, edge, angle, across):
    size = grid.size
    radians = angle * tau / 360
    elbow = across + size * (0.26 + 0.04 * cos(radians) - 0.67 * sin(radians))
    if elbow >= edge:
        return
    sleeve = Ink(size)
    width = edge - elbow

    def point(across, level):
        return elbow + width * across, size * level

    sleeve.fill(
        "x",
        point(0.24, 0.63),
        point(0.55, 0.62),
        point(0.72, 0.655),
        point(1, 0.66),
        point(1, 0.745),
        point(0.25, 0.765),
        point(0, 0.73),
        point(0, 0.68),
    )
    sleeve.fill(
        "P",
        point(0.26, 0.64),
        point(0.55, 0.635),
        point(0.72, 0.67),
        point(1, 0.67),
        point(1, 0.735),
        point(0.25, 0.75),
        point(0.06, 0.72),
        point(0.06, 0.68),
    )
    sleeve.line("h", point(0.18, 0.69), point(0.36, 0.66), point(0.52, 0.66), width=grid.at(1, 2, 4))
    sleeve.line("r", point(0.3, 0.745), point(0.63, 0.72), width=grid.at(1, 1, 2))
    sleeve.line("W", point(0.72, 0.66), point(0.57, 0.70), point(0.69, 0.75), width=grid.at(1, 2, 3))
    wall.paste(sleeve, outline=True)


def behind_wall(image, grid, pose):
    size = grid.size
    elapsed = pose.gesture_ms
    weight = pose.gesture_weight
    reveal = smooth((elapsed - 360) / 480) - 0.38 * smooth((elapsed - 1320) / 320)
    reveal += 0.38 * smooth((elapsed - 1720) / 360) - smooth((elapsed - 2480) / 400)
    edge = size - pixel(size * 0.36 * weight)
    if edge == size:
        return image
    angle = grid.at(31, 33, 34) * reveal
    across = pixel(size * (0.64 * weight - 0.1 * reveal) - grid.at(1, 0, 0) * reveal)
    down = pixel(size * 0.045 * sin(tau * reveal / 2))
    image = image.rotate(
        angle,
        resample=Image.Resampling.NEAREST,
        center=(size * 0.26, size * 1.32),
        translate=(across, down),
    )
    image.paste((0, 0, 0, 0), (edge, 0, size, size))
    wall = Ink(size)
    if reveal > 0.5:
        _bent_sleeve(wall, grid, edge, angle, across)
        accents(wall, grid, pose)
    lip = max(1, pixel(size * 0.045))
    block = max(3, pixel(size * 0.13))
    for row in range(grid.ground + 1):
        wall.span("l" if row % block else "v", edge, size - 1, row)
        seam = edge + lip + block + row // block % 2 * block
        if seam < size:
            wall.span("v", seam, seam, row)
        wall.span("V", edge, min(size - 1, edge + lip), row)
        wall.span("U", edge, edge, row)
        if edge + 1 < size:
            wall.span("L", edge + 1, edge + 1, row)
        if row % block == 1 and edge + lip + 2 < size:
            wall.span("L", edge + lip + 1, min(size - 1, seam - 1), row)
    if reveal > 0.08:
        _hand(wall, edge, pixel(0.55 * size), size, 1)
        _hand(wall, edge, pixel(0.71 * size), size, 1)
    image.alpha_composite(wall.finish()[0])
    return image
