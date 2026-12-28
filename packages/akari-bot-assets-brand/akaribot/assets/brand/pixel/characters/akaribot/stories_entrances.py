from dataclasses import replace
from math import cos, hypot, pi, sin, tau

from PIL import Image, ImageChops, ImageFilter

from draw import COLORS
from pixel_actor.face import smooth
from pixel_actor.layout import pixel

from .arms import Stage
from .ink import PAD


def _window(time, start, rise, end, fall):
    return smooth((time - start) / rise) - smooth((time - end) / fall)


def _arc(time, start, length):
    phase = (time - start) / length
    return max(0.0, 4.0 * phase * (1.0 - phase))


def _blend(base, target, amount):
    return base + (target - base) * amount


def _safe_wrist(shoulder, wrist, scale=1.0, max_reach=17.2):
    limit = max_reach * scale
    min_span = 2.0 * scale
    dx, dy = wrist[0] - shoulder[0], wrist[1] - shoulder[1]
    span = hypot(dx, dy)
    if span < min_span:
        return shoulder[0], shoulder[1] + min_span
    if span > limit:
        ratio = limit / span
        return shoulder[0] + dx * ratio, shoulder[1] + dy * ratio
    return wrist


def _draw_hand(stage, wrist, sign, scale=1.0):
    if stage.grid.size * scale >= 15:
        stage.hand(wrist, sign, scale)
    else:
        stage.oval("x", wrist[0], wrist[1], 1.1 * scale, 1.1 * scale)
        stage.line("f", wrist, wrist)


def _clamp_row(row, margin=2.0):
    return min(98.5 - margin, max(margin, row))


def _butterfly(stage, column, row, age, scale=1.0, sakura=False):
    if scale < 0.18:
        return
    width = scale * (3.1 + 2.3 * sin(tau * age / 260))
    row = _clamp_row(row, 4.4 * scale)
    edge, upper, lower = ("x", "p", "v") if sakura else ("U", "v", "p")
    for side in (-1, 1):
        tip = column + side * width
        stage.fill(
            edge,
            (column, row),
            (tip, row - 4.0 * scale),
            (tip, row + 1.2 * scale),
            (column, row + 2.1 * scale),
        )
        stage.line(upper, (column, row), (tip, row - 3.0 * scale), weight=max(0.9, 2.0 * scale))
        stage.line(lower, (column, row + 0.9 * scale), (tip, row + 1.5 * scale), weight=max(0.9, 1.8 * scale))
    stage.line("W", (column, row - scale), (column, row + scale))


def _petal(stage, x, y, angle, size_p, variant=0):
    if size_p < 0.55:
        return
    y = _clamp_row(y, size_p + 1.2)
    ca, sa = cos(angle), sin(angle)
    palettes = (
        ("x", "p", "h"),
        ("R", "P", "W"),
        ("U", "v", "l"),
        ("x", "a", "W"),
    )
    edge, body, sheen = palettes[variant % len(palettes)]
    if stage.grid.size < 42:
        dx, dy = size_p * 1.0 * ca, size_p * 1.0 * sa
        stage.line(edge, (x - dx, y - dy), (x + dx, y + dy), weight=max(1.4, size_p * 0.95))
        stage.line(body, (x - dx * 0.55, y - dy * 0.55), (x + dx * 0.55, y + dy * 0.55))
        return

    def pt(lx, ly):
        return x + lx * ca - ly * sa, y + lx * sa + ly * ca

    w = size_p * 1.25
    h = size_p * 0.74
    stage.fill(edge, pt(-w, 0.0), pt(-w * 0.15, -h), pt(w, 0.0), pt(-w * 0.15, h))
    stage.fill(body, pt(-w * 0.72, 0.0), pt(-w * 0.1, -h * 0.66), pt(w * 0.72, 0.0), pt(-w * 0.1, h * 0.66))
    if stage.grid.size >= 55:
        stage.line(sheen, pt(-w * 0.42, -h * 0.18), pt(w * 0.28, -h * 0.12))


def _portal_grimoire(stage, cx, cy, open_amt, scale, glow, time, flip=0.0):
    if scale < 0.08:
        return
    large = stage.grid.size >= 48
    mid = stage.grid.size >= 36
    # 书脊与书页在展开与合拢间连续变形，保持紫金魔法书轮廓。
    spread = (5.4 + 20.6 * open_amt) * scale
    half_h = (6.0 + 2.2 * (1.0 - open_amt)) * scale
    arch = 3.5 * open_amt * scale
    page_lift = 4.2 * open_amt * scale
    top = cy - half_h * 0.55
    bottom = min(97.0, cy + half_h * 0.75)

    # 展开状态下书底保留垂坠粉红书签丝带。
    if open_amt > 0.2:
        rib_x = cx - spread * 0.34 + 0.9 * sin(time * tau / 960)
        rib_end = min(97.5, bottom + 3.6 * open_amt * scale)
        stage.line("#", (rib_x, bottom - 0.6), (rib_x, rib_end), weight=max(1.4, 3.0 * scale))
        stage.line("r", (rib_x, bottom - 0.4), (rib_x, rib_end - 0.4), weight=max(0.9, 1.6 * scale))
        if large:
            stage.line("p", (rib_x, bottom), (rib_x, rib_end - 0.8))

    for side in (-1, 1):
        end = cx + side * spread
        outer_top = top - arch
        outer_bot = min(97.0, bottom - arch * 0.7)
        pad = 1.2 * scale
        stage.fill(
            "#",
            (cx, top - pad),
            (end + side * pad, outer_top - pad),
            (end + side * pad, outer_bot + pad),
            (cx, bottom + pad),
        )
        stage.fill("U", (cx, top), (end, outer_top), (end, outer_bot), (cx, bottom))
        inset = cx + side * 2.1 * scale
        lip = end - side * 1.1 * scale
        if abs(lip - inset) > 0.8:
            stage.fill("V", (inset, top + 0.5), (lip, outer_top + 0.5), (lip, outer_bot - 0.8), (inset, bottom - 0.8))

        if open_amt > 0.14:
            page_out = cx + side * max(1.8 * scale, spread - 2.4 * scale)
            crest = (cx + side * spread * 0.52, top - arch - page_lift)
            corner = (page_out, top - arch - page_lift * 0.72)
            stage.line(
                "#",
                (cx, top - 0.8),
                (crest[0], crest[1] - 0.9 * scale),
                (corner[0], corner[1] - 0.9 * scale),
                (page_out, top),
                weight=max(1.1, 2.2 * scale),
            )
            stage.fill("Y", (cx, top), crest, corner, (page_out, top + 0.4))
            stage.fill(
                "W",
                (cx + side * 0.7 * scale, top - 0.3),
                (crest[0], crest[1] + 0.3),
                (corner[0] - side * 0.6 * scale, corner[1] + 0.4),
                (page_out - side * 0.8 * scale, top - 0.2),
            )
            if glow > 0.12:
                stage.line(
                    "G" if glow > 0.45 else "l",
                    (cx, top - 0.5),
                    crest,
                    (corner[0], corner[1] + 0.2),
                    weight=max(1.0, 2.0 * glow * scale),
                )
        if large and scale > 0.55:
            mark = end - side * 3.0 * scale
            stage.line("O", (mark, outer_top + 2.6 * scale), (lip, outer_top + 0.8), (mark, outer_top + 0.8))
            stage.line("G", (mark, outer_bot - 2.6 * scale), (lip, outer_bot - 0.8), (mark, outer_bot - 0.8))
            if open_amt > 0.45:
                stage.line("v", (inset, top + 0.7), (lip, outer_top + 0.7))

    # 绘制翻页弧片，呈现魔法书自动翻页的过渡效果。
    if 0.05 < flip < 0.95 and open_amt > 0.35:
        flap = sin(pi * flip)
        page_x = cx - spread * 0.76 * cos(pi * flip)
        tip = (page_x, top - arch - page_lift - 7.8 * scale * flap)
        mid_pt = ((cx + page_x) * 0.5, top - arch - page_lift - 4.4 * scale * flap)
        stage.fill("W" if flip < 0.5 else "Y", (cx, top), mid_pt, tip, (page_x, top - 0.6))
        stage.line("G" if glow > 0.4 else "v", (cx, top), mid_pt, tip, weight=max(0.9, 1.3 * scale))

    # 书脊与镶金星徽。
    stage.line("#", (cx, top - 0.6), (cx, bottom + 0.8), weight=max(1.4, 3.6 * scale))
    stage.line("O", (cx, top + 0.4), (cx, bottom - 0.4), weight=max(1.0, 2.2 * scale))
    stage.line("G", (cx, top + 1.4 * scale), (cx, bottom - 1.4 * scale), weight=max(0.8, 1.2 * scale))
    if mid and scale > 0.45:
        badge_x = cx + spread * 0.54 if open_amt > 0.4 else cx
        badge_y = (top + bottom - arch * 0.5) * 0.5
        arm = (2.3 if large else 1.5) * scale
        stage.line("G", (badge_x - arm, badge_y), (badge_x + arm, badge_y), weight=max(1.0, 1.5 * scale))
        stage.line("G", (badge_x, badge_y - arm), (badge_x, badge_y + arm), weight=max(1.0, 1.5 * scale))
        stage.line("W", (badge_x, badge_y), (badge_x, badge_y))


def _magic_circle_half(stage, cx, cy, rx, ry, phase, strength, front):
    if strength < 0.08 or rx < 2.0 or ry < 1.0:
        return
    steps = 14 if stage.grid.size >= 45 else 9
    start = 0.0 if front else pi
    outer = [
        (cx + rx * cos(start + pi * step / steps), _clamp_row(cy + ry * sin(start + pi * step / steps), 1.5))
        for step in range(steps + 1)
    ]
    inner = [
        (
            cx + rx * 0.72 * cos(start + pi * step / steps),
            _clamp_row(cy + ry * 0.68 * sin(start + pi * step / steps), 1.5),
        )
        for step in range(steps + 1)
    ]
    stage.line("U", *outer, weight=max(1.2, 2.9 * strength))
    stage.line("V", *outer, weight=max(0.9, 1.6 * strength))
    stage.line("O" if not front else "G", *inner, weight=max(0.9, 1.5 * strength))
    if stage.grid.size >= 45:
        for offset in (0.0, pi):
            arc_pts = []
            for step in range(5):
                theta = (phase + offset + step * 0.24) % tau
                if (sin(theta) >= 0.0) == front:
                    arc_pts.append((cx + rx * 0.86 * cos(theta), _clamp_row(cy + ry * 0.84 * sin(theta), 1.5)))
            if len(arc_pts) >= 2:
                stage.line("l", *arc_pts, weight=max(0.9, 1.2 * strength))
    count = 6 if stage.grid.size >= 45 else 4
    for index in range(count):
        theta = (phase + index * tau / count) % tau
        if (sin(theta) >= 0.0) != front:
            continue
        sx = cx + rx * cos(theta)
        sy = _clamp_row(cy + ry * sin(theta), 2.5)
        r = (2.2 + 0.9 * abs(sin(theta))) * strength
        if r > 0.45:
            stage.spark(sx, sy, r)


def _portal_beam(stage, cx, base_y, width, height, strength, burst, time):
    if strength < 0.08 or height < 4.0:
        return
    top_y = max(6.0, base_y - height)
    half = width * (0.86 + 0.20 * burst)
    large = stage.grid.size >= 42
    # 光柱顶部逐层收尖并配合星芒高光，避免平顶柱体边缘生硬及小尺寸下出现模糊色块。
    if large:
        stage.fill(
            "l",
            (cx - half * 0.56, base_y),
            (cx - half * 0.24, top_y + 10.0),
            (cx, top_y + 2.0),
            (cx + half * 0.24, top_y + 10.0),
            (cx + half * 0.56, base_y),
        )
        for sign in (-1, 1):
            stage.line(
                "V",
                (cx + sign * half, base_y),
                (cx + sign * half * 0.55, top_y + 16.0),
                weight=max(1.0, 1.7 * strength),
            )
            stage.line(
                "G" if burst > 0.3 else "l",
                (cx + sign * half * 0.52, base_y),
                (cx + sign * half * 0.22, top_y + 9.0),
                weight=max(0.9, (1.3 + 0.9 * burst) * strength),
            )
    else:
        for sign in (-1, 1):
            stage.line(
                "l",
                (cx + sign * half * 0.65, base_y),
                (cx + sign * half * 0.25, top_y + 12.0),
                weight=1.0,
            )
    stage.line("G", (cx, base_y), (cx, top_y + 1.0), weight=max(1.0, (2.0 + 1.4 * burst) * strength))
    if burst > 0.25 or large:
        stage.line("W", (cx, base_y - 1.0), (cx, top_y + 4.0), weight=max(0.8, (1.0 + 0.8 * burst) * strength))
    if strength > 0.25:
        stage.spark(cx, top_y + 1.0, (2.4 + 1.8 * burst) * strength)
    mote_count = 5 if large else 2
    for index in range(mote_count):
        p = ((time - 240) / 840 + index / mote_count) % 1.0
        alpha = strength * min(1.0, p * 4.0, (1.0 - p) * 4.0)
        if alpha <= 0.24:
            continue
        mx = cx + (half * (0.85 - 0.45 * p)) * sin(tau * p * 1.2 + index * 2.1)
        my = _clamp_row(base_y - height * p, 4.0)
        stage.spark(mx, my, (1.6 + 1.2 * burst) * alpha)


def _book_portal_in(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0:
        return Image.new("RGBA", (grid.size, grid.size)), 0, (), (0, 0)
    if time >= ENTRANCE_RESTING_START_MS["book_portal_in"]:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    backdrop = Stage(grid)
    front = Stage(grid)

    # 40 至 840 ms 间金星亮起，魔法书展开并投射旋转光阵与星芒光柱。
    intro_star = _arc(time, 0, 380)
    if intro_star > 0.06:
        backdrop.spark(50.0, 77.0, 9.5 * intro_star)
        if grid.size >= 38:
            orbit = 16.0 * smooth(time / 380)
            for idx in range(4):
                theta = idx * tau / 4 + time / 240
                backdrop.spark(50.0 + orbit * cos(theta), 77.0 + orbit * 0.45 * sin(theta), 2.4 * intro_star)

    # 魔法书在 120 ms 浮现展开，1840 ms 后移向左下区域平滑合拢，并于 2540 ms 消散为星尘。
    book_enter = smooth((time - 120) / 420)
    book_exit = 1.0 - smooth((time - 2200) / 340)
    book_scale = book_enter * book_exit
    book_open = smooth((time - 240) / 460) * (1.0 - smooth((time - 1840) / 440))
    book_drift = smooth((time - 1780) / 520)
    book_cx = 50.0 - 36.5 * book_drift
    book_cy = 81.5 - 1.5 * book_drift + 1.4 * sin(time * tau / 920) * book_scale
    burst = _arc(time, 800, 560)
    ring_w = _window(time, 280, 400, 1740, 420)
    beam_w = _window(time, 400, 420, 1380, 420)
    spin = (time - 280) * tau / 1360 + 2.2 * smooth((time - 760) / 480)
    ring_rx = (26.5 + 5.5 * burst) * ring_w
    ring_ry = (7.4 + 2.2 * burst) * ring_w
    ring_y = book_cy - 6.8

    if ring_w > 0.08:
        _magic_circle_half(backdrop, book_cx, ring_y, ring_rx, ring_ry, spin, ring_w, front=False)
    if beam_w > 0.08:
        beam_h = (60.0 + 10.0 * burst) * smooth((time - 360) / 480)
        _portal_beam(backdrop, 50.0, 76.0, 16.5 * beam_w, beam_h, beam_w, burst, time)
    if book_scale > 0.08:
        flip = ((time - 400) / 460) if 400 < time < 860 else 0.0
        _portal_grimoire(
            backdrop,
            book_cx,
            book_cy,
            book_open,
            book_scale,
            max(0.45 * ring_w, burst),
            time,
            flip=flip,
        )

    picture = backdrop.image()
    overflow = 0
    soles = ()
    lift = 0

    if time >= 840:
        # 840 ms 起小可从书页光阵跃出，腾空后落地缓冲并回归站姿。
        emerge = smooth((time - 840) / 1080)
        scale = 1.0 if time >= ENTRANCE_SCALING_END_MS["book_portal_in"] else (0.42 + 0.58 * emerge)
        rise_out = smooth((time - 840) / 420)
        settle_bot = smooth((time - 1260) / 680)
        bottom = _blend(_blend(95.0, 79.0, rise_out), 100.0, settle_bot)
        air_arc = _arc(time, 1140, 1060)
        lift = pixel(grid.size * 0.082 * air_arc) if time < 2200 else 0
        land_crouch = 0.56 * _arc(time, 2200, 360)
        bob = 0.42 * air_arc
        body_shift = 3.8 * land_crouch - 2.0 * bob
        air_env = _window(time, 840, 260, 1960, 240)
        center = 50.0 + 2.2 * sin((time - 840) * pi / 1360) * air_env
        arm_blend = _window(time, 840, 160, 3060, 400)
        pose_actor = replace(
            pose,
            gesture="book_portal_in",
            crouch=land_crouch,
            bob=bob,
            hair_lift=pose.hair_lift + 1.65 * air_arc + 0.35 * rise_out * (1.0 - settle_bot),
            hair_swing=-0.75 * sin((time - 840) * tau / 1200) * air_env,
            ribbon_lift=1.25 * air_arc + 0.25 * air_env,
            ribbon_swing=-0.65 * sin((time - 840) * tau / 1200) * air_env,
            hem_swing=0.72 * sin((time - 840) * tau / 1120) * air_env,
            right_step=-0.065 * air_arc,
            left_step=0.055 * air_arc,
            right_lift=0.044 * air_arc,
            left_lift=0.026 * air_arc,
        )
        actor, overflow, soles = front.actor(paint, pose_actor, center=center, bottom=bottom, scale=scale)
        sleeves = Stage(grid)
        hands = Stage(grid)
        cheer_open = _window(time, 840, 280, 2060, 360)
        greet_pose = _window(time, 2520, 260, 2980, 300)
        for sign in (-1, 1):
            shoulder = (center + sign * 12.2 * scale, bottom - (38.0 - body_shift) * scale)
            rest = (center + sign * 19.0 * scale, bottom - (25.5 - body_shift) * scale)
            open_target = (
                center + sign * (22.5 + 1.8 * air_arc) * scale,
                bottom - (47.5 + (3.2 if sign < 0 else 1.2) * air_arc) * scale,
            )
            land_target = (
                center + sign * (20.8 * scale),
                bottom - (29.0 - body_shift) * scale,
            )
            wink_target = (
                center + sign * (17.8 if sign < 0 else 23.4) * scale,
                bottom - ((27.5 if sign < 0 else 45.5) - body_shift) * scale,
            )
            target = (
                _blend(_blend(land_target[0], open_target[0], cheer_open), wink_target[0], greet_pose),
                _blend(_blend(land_target[1], open_target[1], cheer_open), wink_target[1], greet_pose),
            )
            wrist = _safe_wrist(
                shoulder,
                (_blend(rest[0], target[0], arm_blend), _blend(rest[1], target[1], arm_blend)),
                scale=scale,
            )
            sleeves.sleeve(shoulder, wrist, sign, scale=scale, folded=False)
            _draw_hand(hands, wrist, sign, scale=scale)
        actor.alpha_composite(sleeves.image())
        actor.alpha_composite(hands.image())

        # 出阵初期按书页上沿裁切小可脚部，呈现从魔法书内跃出的穿出遮挡关系。
        if time < 1340:
            clip_stage = Stage(grid)
            open_clip = smooth((time - 1140) / 200)
            cut_y = _blend(76.5, 100.0, open_clip)
            clip_stage.fill("W", (0.0, 0.0), (100.0, 0.0), (100.0, cut_y), (0.0, cut_y))
            clip_mask = clip_stage.image().getchannel("A")
            actor = Image.composite(actor, Image.new("RGBA", actor.size), clip_mask)

        picture.alpha_composite(actor)

    if ring_w > 0.08:
        _magic_circle_half(front, book_cx, ring_y, ring_rx, ring_ry, spin, ring_w, front=True)

    # 爆发瞬间横向星芒与冲击光环。
    if burst > 0.08:
        shock_r = 16.0 + 22.0 * smooth((time - 800) / 560)
        shock_pts = [
            (50.0 + shock_r * cos(tau * step / 20), _clamp_row(74.0 + shock_r * 0.30 * sin(tau * step / 20), 2.0))
            for step in range(21)
        ]
        front.line("G" if burst > 0.45 else "l", *shock_pts, weight=max(1.0, 2.2 * burst))
        for idx in range(6 if grid.size >= 40 else 4):
            theta = idx * tau / (6 if grid.size >= 40 else 4) + time / 320
            sx = 50.0 + (12.0 + 24.0 * smooth((time - 800) / 560)) * cos(theta)
            sy = _clamp_row(66.0 - 26.0 * burst + 12.0 * sin(theta), 4.0)
            front.spark(sx, sy, 3.0 * burst)

    # 魔法书在左侧合拢化作金色星尘，2 只蝴蝶分别飞向画布左右外角。
    if 2160 < time < 3320:
        poof = _arc(time, 2240, 440)
        if poof > 0.08:
            front.spark(book_cx, book_cy, 8.2 * poof)
            for idx in range(5):
                theta = idx * tau / 5 + time / 260
                dist_p = 15.0 * smooth((time - 2240) / 440)
                front.spark(
                    max(4.0, book_cx + dist_p * cos(theta)),
                    _clamp_row(book_cy + dist_p * sin(theta), 4.0),
                    2.7 * poof,
                )
        bf_w = _window(time, 2240, 220, 2960, 340)
        flight = smooth((time - 2240) / 1060)
        if bf_w > 0.14:
            lx = max(8.5, 16.5 - 6.5 * flight + 2.4 * sin(tau * flight * 1.4))
            ly = max(11.0, 56.0 - 42.0 * flight + 3.0 * cos(tau * flight * 1.8))
            _butterfly(front, lx, ly, time, (0.82 + 0.28 * sin(pi * flight)) * bf_w, sakura=False)
            rx = min(91.5, 76.0 + 14.5 * flight - 2.6 * sin(tau * flight * 1.3))
            ry = max(12.0, 58.0 - 42.0 * flight - 4.0 * sin(pi * flight))
            _butterfly(front, rx, ry, time + 90, (0.76 + 0.28 * sin(pi * flight)) * bf_w, sakura=True)
            if grid.size >= 44:
                front.spark(min(94.0, lx + 4.5), _clamp_row(ly + 6.5, 3.0), 2.1 * bf_w)
                front.spark(max(6.0, rx - 4.5), _clamp_row(ry + 6.0, 3.0), 2.0 * bf_w)

    picture.alpha_composite(front.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _hero_petal(stage, x, y, angle, scale=1.0):
    if scale < 0.25:
        return
    y = _clamp_row(y, 4.2 * scale)
    ca, sa = cos(angle), sin(angle)

    def pt(lx, ly):
        return x + scale * (lx * ca - ly * sa), y + scale * (lx * sa + ly * ca)

    if stage.grid.size < 40:
        stage.fill("x", pt(-4.2, 0.0), pt(-0.4, -3.2), pt(4.0, -1.2), pt(2.4, 0.0), pt(4.0, 1.2), pt(-0.4, 3.2))
        stage.fill("p", pt(-2.8, 0.0), pt(-0.2, -2.0), pt(2.8, -0.8), pt(1.5, 0.0), pt(2.8, 0.8), pt(-0.2, 2.0))
        stage.line("W", pt(-1.2, -0.4), pt(1.0, -0.4))
        return
    stage.fill(
        "#",
        pt(-5.2, 0.0),
        pt(-2.2, -3.4),
        pt(2.6, -3.6),
        pt(5.2, -1.5),
        pt(3.2, 0.0),
        pt(5.2, 1.5),
        pt(2.6, 3.6),
        pt(-2.2, 3.4),
    )
    stage.fill(
        "p",
        pt(-4.1, 0.0),
        pt(-1.6, -2.5),
        pt(2.2, -2.6),
        pt(4.1, -1.0),
        pt(2.4, 0.0),
        pt(4.1, 1.0),
        pt(2.2, 2.6),
        pt(-1.6, 2.5),
    )
    stage.fill("P", pt(-2.9, -0.2), pt(-0.8, -1.8), pt(2.0, -1.7), pt(1.5, 0.0), pt(-0.6, 1.3))
    stage.line("W", pt(-2.2, -0.8), pt(1.2, -1.1), weight=max(0.9, 1.2 * scale))


def _petal_silhouette(grid, actor, time, coalesce):
    size = grid.size
    blank = Image.new("RGBA", (size, size))
    sil_mask = actor.getchannel("A")
    if coalesce < 0.99:
        asm = Stage(grid)
        rad = 11.0 + 54.0 * coalesce
        asm.oval("W", 50.0, 52.0, rad * 0.86, rad * 1.05)
        for idx in range(6):
            theta = idx * tau / 6 + time / 240.0
            orbit = 22.0 * (1.0 - coalesce * 0.55)
            pr = 7.5 + 18.0 * coalesce
            asm.oval("W", 50.0 + orbit * cos(theta), 52.0 + orbit * 1.1 * sin(theta), pr, pr * 0.85)
        active_mask = ImageChops.multiply(sil_mask, asm.image().getchannel("A"))
    else:
        active_mask = sil_mask

    mosaic = Stage(grid)
    # 剪影内部先以斜向樱粉与淡紫底色填充，再叠加密集旋转的樱花瓣。
    mosaic.fill("P", (0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))
    mosaic.fill("p", (0.0, 32.0), (100.0, 24.0), (100.0, 74.0), (0.0, 82.0))
    mosaic.fill("v", (0.0, 68.0), (100.0, 60.0), (100.0, 100.0), (0.0, 100.0))

    large = size >= 44
    count = 38 if large else 18
    colors = (
        ("r", "p", "h"),
        ("x", "P", "W"),
        ("U", "v", "l"),
        ("R", "p", "W"),
        ("p", "h", "W"),
    )
    for idx in range(count):
        base_x = 12.0 + ((idx * 23.7 + 5.0) % 76.0)
        flow_y = (idx * 15.9 - time * 0.044) % 96.0 + 2.0
        swirl_x = base_x + 4.8 * sin(time / 270.0 + idx * 1.3)
        ang = time / 250.0 + idx * 0.9
        ca, sa = cos(ang), sin(ang)
        rx = (5.0 + (idx % 3) * 1.5) if large else (5.4 + (idx % 2) * 1.6)
        ry = rx * 0.56
        edge, body, sheen = colors[idx % len(colors)]

        def pt(lx, ly):
            return swirl_x + lx * ca - ly * sa, flow_y + lx * sa + ly * ca

        mosaic.fill(edge, pt(-rx, 0.0), pt(-rx * 0.12, -ry), pt(rx, 0.0), pt(-rx * 0.12, ry))
        mosaic.fill(
            body, pt(-rx * 0.68, 0.0), pt(-rx * 0.08, -ry * 0.64), pt(rx * 0.68, 0.0), pt(-rx * 0.08, ry * 0.64)
        )
        if large and idx % 2 == 0:
            mosaic.line(sheen, pt(-rx * 0.4, -ry * 0.15), pt(rx * 0.3, -ry * 0.1))
    for idx in range(6 if large else 3):
        sx = 22.0 + ((idx * 19.0 + time * 0.018) % 56.0)
        sy = (idx * 23.0 - time * 0.036) % 84.0 + 8.0
        mosaic.spark(sx, sy, 2.2 if large else 1.5)

    sil_img = Image.composite(mosaic.image(), blank, active_mask)
    inner_mask = active_mask.filter(ImageFilter.MinFilter(3))
    edge_mask = ImageChops.subtract(active_mask, inner_mask)
    rim = Image.new("RGBA", (size, size), (*COLORS["R"], 255))
    sil_img = Image.composite(rim, sil_img, edge_mask)
    return sil_img, active_mask


def _morph_composite(grid, actor, petal_sil, sil_mask, time, scan_p):
    size = grid.size
    blank = Image.new("RGBA", (size, size))
    scan_row = -2.0 + 104.0 * scan_p
    wave_pts = [(float(col), scan_row + 2.6 * sin(col * tau / 54.0 + time / 130.0)) for col in range(0, 101, 5)]

    upper_stage = Stage(grid)
    upper_stage.fill(
        "W",
        (0.0, -14.0),
        (100.0, -14.0),
        (100.0, wave_pts[-1][1]),
        *reversed(wave_pts),
        (0.0, wave_pts[0][1]),
    )
    upper_mask = upper_stage.image().getchannel("A")
    lower_mask = ImageChops.invert(upper_mask)

    merged = Image.composite(actor, blank, upper_mask)
    merged.alpha_composite(Image.composite(petal_sil, blank, lower_mask))

    band = Stage(grid)
    large = size >= 45
    band.line("p", *wave_pts, weight=7.4 if large else 4.6)
    band.line("h", *wave_pts, weight=4.8 if large else 3.0)
    band.line("G", *wave_pts, weight=2.9 if large else 1.8)
    band.line("W", *wave_pts, weight=1.5 if large else 1.0)
    band_img = Image.composite(band.image(), blank, sil_mask)
    merged.alpha_composite(band_img)
    return merged, scan_row


def _petal_drop_in(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0:
        return Image.new("RGBA", (grid.size, grid.size)), 0, (), (0, 0)
    if time >= ENTRANCE_RESTING_START_MS["petal_drop_in"]:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    backdrop = Stage(grid)
    front = Stage(grid)
    large = grid.size >= 42

    # 40 至 520 ms 间单瓣樱花从画布顶部旋落至中心闪光，2 只蝴蝶俯冲引导花瓣聚集旋转。
    if time < 520:
        drop_p = smooth(time / 340.0)
        hx = 54.0 - 4.0 * drop_p + 7.5 * sin(pi * drop_p * 1.5)
        hy = 6.0 + 46.0 * drop_p
        h_fade = 1.0 - smooth((time - 360) / 160.0)
        if h_fade > 0.08:
            _hero_petal(front, hx, hy, 0.3 + 2.6 * drop_p, (0.95 + 0.25 * sin(pi * drop_p)) * h_fade)
        flash = _arc(time, 240, 260)
        if flash > 0.05:
            front.spark(50.0, 52.0, 8.5 * flash)
        elif time < 260:
            front.spark(hx, max(4.0, hy - 3.5), max(1.2, 3.2 * (1.0 - drop_p)))

    # 16 片樱粉、雪白与淡紫花瓣在 200 至 960 ms 间沿螺旋轨迹向中心高速汇流。
    if 180 < time < 1040:
        vortex_p = smooth((time - 200) / 740.0)
        vortex_fade = _window(time, 180, 120, 740, 280)
        if vortex_fade > 0.12:
            if large and vortex_p > 0.15:
                swirl_r = 36.0 - 15.0 * vortex_p
                for offset in (0.0, pi):
                    arc_pts = [
                        (
                            min(95.0, max(5.0, 50.0 + swirl_r * cos(offset + vortex_p * 4.5 + s * 0.28))),
                            _clamp_row(52.0 + swirl_r * 1.05 * sin(offset + vortex_p * 4.5 + s * 0.28), 4.0),
                        )
                        for s in range(7)
                    ]
                    backdrop.line("P" if offset == 0.0 else "v", *arc_pts, weight=max(1.0, 1.8 * vortex_fade))
            p_count = 16 if large else 10
            for idx in range(p_count):
                base_ang = idx * tau / p_count
                spin_ang = base_ang + 3.4 * vortex_p
                rad = (47.0 - 33.0 * vortex_p) * (0.85 + 0.25 * sin(idx * 2.1))
                px = min(95.0, max(5.0, 50.0 + rad * cos(spin_ang)))
                py = _clamp_row(52.0 + rad * 1.08 * sin(spin_ang), 4.0)
                target = front if idx % 2 == 0 else backdrop
                _petal(target, px, py, spin_ang + 0.9, (3.2 - 0.7 * vortex_p) * vortex_fade, idx % 4)

    # 2 只蝴蝶在 200 ms 俯冲入场，在化形阶段环绕飞舞，并在 3460 ms 后飞远消隐。
    bf_show = _window(time, 200, 180, 3160, 340)
    if bf_show > 0.14:
        gather = smooth((time - 200) / 480.0)
        depart = smooth((time - 2960) / 520.0)
        orb = (time - 680) * tau / 1720.0
        lx = _blend(10.0, 50.0 - 34.0 * cos(orb), gather) - 12.0 * depart
        ly = _blend(12.0, 44.0 + 18.0 * sin(orb * 1.3), gather) - 24.0 * depart
        rx = _blend(90.0, 50.0 + 34.0 * cos(orb + 0.7), gather) + 12.0 * depart
        ry = _blend(14.0, 36.0 - 16.0 * sin(orb * 1.2 + 0.6), gather) - 22.0 * depart
        _butterfly(backdrop if sin(orb) < 0 else front, max(8.0, min(92.0, lx)), ly, time, 0.96 * bf_show, sakura=True)
        _butterfly(
            front if sin(orb) >= 0 else backdrop, max(8.0, min(92.0, rx)), ry, time + 100, 0.92 * bf_show, sakura=False
        )

    # 第 2、3 幕期间绘制旋转樱粉魔力环与剪影边缘飘散碎瓣，呈现剪影逐步凝实的效果。
    if 680 <= time < 1980:
        aura_w = _window(time, 680, 220, 1740, 240)
        if aura_w > 0.12:
            ring_r = 34.5 + 2.5 * sin(time * tau / 820.0)
            for idx in range(8 if large else 4):
                theta = idx * tau / (8 if large else 4) + time / 420.0
                ex = min(94.0, max(6.0, 50.0 + ring_r * cos(theta)))
                ey = _clamp_row(54.0 + ring_r * 1.06 * sin(theta), 4.0)
                _petal(backdrop if idx % 2 else front, ex, ey, theta + 1.2, 2.9 * aura_w, idx)

    picture = backdrop.image()
    overflow = 0
    soles = ()
    lift = 0

    if time >= 680:
        # 680 ms 起以 scale=1.0 渲染小可，依次经历花瓣剪影、自上而下光带化形、花开轻跃与挥手归位。
        coalesce = smooth((time - 680) / 300.0)
        morph_lin = min(1.0, max(0.0, (time - 1240) / 720.0))
        morph_p = 0.58 * morph_lin + 0.42 * smooth(morph_lin)
        prep = 0.34 * _arc(time, 1960, 180)
        hop = _arc(time, 2140, 620)
        land = 0.54 * _arc(time, 2760, 340)
        crouch = prep + land
        bob = 0.46 * hop
        body_shift = 3.8 * crouch - 2.0 * bob
        lift = pixel(grid.size * 0.076 * hop) if time < 2760 else 0

        # 化形完成前保持闭眼微笑，抑制额外眼部特效以避免破坏花瓣剪影。
        sleep_close = 1.0 - smooth((time - 1900) / 80.0)
        face = pose.face
        if sleep_close > 0.02:
            face = replace(
                face,
                right=face.right * (1.0 - sleep_close),
                left=face.left * (1.0 - sleep_close),
                curve=face.curve * (1.0 - sleep_close),
                heart=face.heart * (1.0 - sleep_close),
                star=face.star * (1.0 - sleep_close),
                spiral=face.spiral * (1.0 - sleep_close),
                question=face.question * (1.0 - sleep_close),
                eye_style="" if sleep_close > 0.35 else face.eye_style,
                smile=_blend(face.smile, 0.58, sleep_close),
                jaw=face.jaw * (1.0 - sleep_close),
                accent_level=face.accent_level * (1.0 - sleep_close),
            )

        pose_actor = replace(
            pose,
            gesture="petal_drop_in",
            face=face,
            crouch=crouch,
            bob=bob,
            hair_lift=pose.hair_lift + 1.55 * hop + 0.22 * _window(time, 680, 220, 1860, 220),
            hair_swing=-0.65 * sin((time - 2140) * tau / 720.0) * hop,
            ribbon_lift=1.22 * hop + 0.18 * _window(time, 680, 220, 1860, 220),
            ribbon_swing=-0.55 * sin((time - 2140) * tau / 720.0) * hop,
            hem_swing=0.68 * sin((time - 2140) * tau / 680.0) * hop,
            right_step=-0.056 * hop,
            left_step=0.056 * hop,
            right_lift=0.044 * hop,
            left_lift=0.032 * hop,
        )
        actor, overflow, soles = front.actor(paint, pose_actor, center=50.0, bottom=100.0, scale=1.0)

        sleeves = Stage(grid)
        hands = Stage(grid)
        clasp = _window(time, 680, 140, 1880, 160)
        bloom_open = _window(time, 1960, 220, 2860, 320)
        wave_w = _window(time, 3040, 220, 3420, 240)
        arm_blend = _window(time, 680, 100, 3420, 240)
        wave_osc = sin((time - 3060) * tau / 340.0) * wave_w
        for sign in (-1, 1):
            shoulder = (50.0 + sign * 12.2, 62.0 + body_shift)
            rest = (50.0 + sign * 19.0, 74.5 + body_shift)
            clasp_pt = (50.0 + sign * 5.2, 67.5 + body_shift)
            bloom_pt = (50.0 + sign * (22.6 + 1.4 * hop), 54.0 - 2.4 * hop + body_shift)
            if sign > 0:
                greet_pt = (50.0 + 23.2 + 2.2 * wave_osc, 53.5 - 1.4 * abs(wave_osc) + body_shift)
            else:
                greet_pt = (50.0 - 18.2, 73.5 + body_shift)
            target = (
                _blend(_blend(_blend(rest[0], clasp_pt[0], clasp), bloom_pt[0], bloom_open), greet_pt[0], wave_w),
                _blend(_blend(_blend(rest[1], clasp_pt[1], clasp), bloom_pt[1], bloom_open), greet_pt[1], wave_w),
            )
            wrist = _safe_wrist(
                shoulder,
                (_blend(rest[0], target[0], arm_blend), _blend(rest[1], target[1], arm_blend)),
                scale=1.0,
            )
            folded = clasp > 0.45 and bloom_open < 0.35
            sleeves.sleeve(shoulder, wrist, sign, scale=1.0, folded=folded)
            _draw_hand(hands, wrist, sign, scale=1.0)
        actor.alpha_composite(sleeves.image())
        actor.alpha_composite(hands.image())

        if time < 1240:
            petal_sil, _ = _petal_silhouette(grid, actor, time, coalesce)
            picture.alpha_composite(petal_sil)
            soles = ()
        elif time < 1960:
            petal_sil, sil_mask = _petal_silhouette(grid, actor, time, 1.0)
            morphed, scan_row = _morph_composite(grid, actor, petal_sil, sil_mask, time, morph_p)
            picture.alpha_composite(morphed)
            soles = ()
            # 沿光带左右崩散的樱花瓣与金白星芒。
            if 2.0 <= scan_row <= 96.0:
                for side in (-1, 1):
                    for idx in range(2 if large else 1):
                        spread = 22.0 + 11.0 * sin(time / 120.0 + idx * 1.9) + idx * 7.0
                        px = min(95.0, max(5.0, 50.0 + side * spread))
                        py = _clamp_row(scan_row + (idx - 0.5) * 6.0, 4.0)
                        _petal(front, px, py, side * (0.7 + time / 160.0 + idx), 3.1, idx)
                    sx = min(94.0, max(6.0, 50.0 + side * (25.0 + 5.0 * cos(time / 140.0))))
                    front.spark(sx, _clamp_row(scan_row, 4.0), 3.0)
        else:
            picture.alpha_composite(actor)

    # 1960 ms 化形完成瞬间，脚边与四周绽开樱瓣浪花、小花与金色星尘。
    if 1940 <= time < 2960:
        burst_p = smooth((time - 1940) / 960.0)
        burst_fade = _window(time, 1940, 80, 2600, 340)
        if burst_fade > 0.18:
            for side in (-1, 1):
                for idx in range(4 if large else 2):
                    spread_x = 14.0 + (22.0 + idx * 7.5) * burst_p
                    lift_y = (11.0 + idx * 11.0) * sin(pi * min(1.0, burst_p * 1.05))
                    px = min(95.0, max(5.0, 50.0 + side * spread_x))
                    py = _clamp_row(88.0 - lift_y - idx * 4.5, 4.0)
                    _petal(front, px, py, side * (0.4 + 2.5 * burst_p + idx), 3.4 * burst_fade, idx)
                if grid.size >= 38 and burst_fade > 0.28:
                    fx = min(92.0, max(8.0, 50.0 + side * (22.0 + 14.0 * burst_p)))
                    fy = _clamp_row(82.0 - 16.0 * sin(pi * burst_p), 5.0)
                    front.flower(fx, fy, 4.3 * burst_fade, "d" if side < 0 else "U")
                if burst_fade > 0.24:
                    sx = min(94.0, max(6.0, 50.0 + side * (18.0 + 17.0 * burst_p)))
                    sy = _clamp_row(76.0 - 30.0 * burst_p, 5.0)
                    front.spark(sx, sy, 3.1 * burst_fade)

    picture.alpha_composite(front.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _hollow_gear(stage, cx, cy, radius, angle, show, teeth=10, gold=True):
    if show < 0.08:
        return
    r = radius * show
    if r * stage.scale < 1.8:
        return
    # 在独立图层先绘制齿轮本体，再用透明度 0 镂空辐条窗格，呈现钟表机芯质感。
    layer = Stage(stage.grid)
    large = stage.grid.size >= 46
    count = teeth if large else max(6, teeth - 2)
    half_base = 0.21 * tau / count
    half_tip = 0.13 * tau / count

    def tooth(index, inner, outer, extra=0.0):
        theta = angle + tau * index / count
        return (
            (cx + inner * cos(theta - half_base - extra), cy + inner * sin(theta - half_base - extra)),
            (cx + outer * cos(theta - half_tip - extra), cy + outer * sin(theta - half_tip - extra)),
            (cx + outer * cos(theta + half_tip + extra), cy + outer * sin(theta + half_tip + extra)),
            (cx + inner * cos(theta + half_base + extra), cy + inner * sin(theta + half_base + extra)),
        )

    rim_dark, rim_main, rim_hi, spoke_main, hub_hi = ("O", "G", "Y", "O", "W") if gold else ("U", "V", "v", "V", "l")
    for index in range(count):
        layer.fill("#", *tooth(index, r * 0.78, r * 1.20, 0.025))
    layer.oval("#", cx, cy, r * 0.98, r * 0.98)
    for index in range(count):
        layer.fill(rim_dark, *tooth(index, r * 0.80, r * 1.12))
    layer.oval(rim_dark, cx, cy, r * 0.90, r * 0.90)
    layer.oval(rim_main, cx, cy, r * 0.82, r * 0.82)
    if large:
        layer.oval(rim_hi, cx, cy, r * 0.75, r * 0.75)

    # 内圈镂空并保留深色内缘描边。
    hole_r = r * (0.61 if large else 0.54)
    if hole_r * layer.scale >= 1.6:
        layer.oval("#", cx, cy, r * (0.68 if large else 0.63), r * (0.68 if large else 0.63))
        left, top = layer.point(cx - hole_r, cy - hole_r)
        right, bottom = layer.point(cx + hole_r, cy + hole_r)
        layer.ink.draw.ellipse((left + PAD, top + PAD, right + PAD, bottom + PAD), fill=0)

    spoke_count = 4
    for spoke in range(spoke_count):
        theta = angle + spoke * tau / spoke_count
        end = (cx + r * 0.72 * cos(theta), cy + r * 0.72 * sin(theta))
        if large:
            layer.line("#", (cx, cy), end, weight=max(1.6, r * 0.19))
        layer.line(spoke_main, (cx, cy), end, weight=max(1.1, r * 0.12))
        if large:
            layer.line(rim_main, (cx, cy), end, weight=max(0.8, r * 0.06))

    layer.oval("#", cx, cy, r * 0.31, r * 0.31)
    layer.oval(rim_dark, cx, cy, r * 0.25, r * 0.25)
    layer.oval("G" if not gold else "U", cx, cy, r * 0.17, r * 0.17)
    if large:
        layer.oval(hub_hi, cx, cy, max(0.8, r * 0.08), max(0.8, r * 0.08))
    stage.ink.paste(layer.ink)


def _wisteria_wreath(stage, cx, cy, radius, progress, fade, time):
    if progress < 0.08 or fade < 0.08:
        return
    large = stage.grid.size >= 45
    steps = int(20 * progress)
    if steps < 2:
        return
    arc_pts = []
    for step in range(steps + 1):
        theta = -pi / 2 + tau * (step / 20.0)
        wave = 1.1 * sin(theta * 4.0 + time * tau / 1400)
        px = min(94.0, max(6.0, cx + (radius + wave) * cos(theta)))
        py = _clamp_row(cy + (radius + wave) * sin(theta), 4.0)
        arc_pts.append((px, py))
    stage.line("#", *arc_pts, weight=max(1.4, 3.0 * fade))
    stage.line("U", *arc_pts, weight=max(1.0, 2.0 * fade))
    if large:
        stage.line("v", *arc_pts, weight=max(0.8, 1.0 * fade))

    # 沿藤蔓顺时针绽放紫藤碎花与白色点缀小花。
    bud_count = 8 if large else 4
    for idx in range(bud_count):
        part = idx / bud_count
        if part > progress:
            continue
        bloom = min(1.0, (progress - part) * 5.0) * fade
        if bloom < 0.2:
            continue
        theta = -pi / 2 + tau * part
        bx = min(93.0, max(7.0, cx + (radius + 1.5) * cos(theta)))
        by = _clamp_row(cy + (radius + 1.5) * sin(theta), 5.0)
        if idx % 2 == 0:
            stage.flower(bx, by, (4.2 if large else 3.2) * bloom, "U" if idx % 4 == 0 else "d")
        else:
            drop = (3.8 if large else 2.2) * bloom
            stage.oval("U", bx, _clamp_row(by + drop * 0.35, 3.0), 2.1 * bloom, 2.5 * bloom)
            stage.oval("v", bx, _clamp_row(by + drop * 0.25, 3.0), 1.4 * bloom, 1.7 * bloom)
            if large:
                stage.oval("l", bx - 0.3, _clamp_row(by + drop * 0.15, 3.0), 0.7 * bloom, 0.9 * bloom)


def _cross_halo(stage, cx, cy, strength, time):
    if strength < 0.08:
        return
    span = (28.0 + 14.0 * strength) * (0.85 + 0.15 * sin(time * tau / 320))
    for dx, dy in ((span, 0.0), (0.0, span)):
        stage.line(
            "G",
            (max(4.0, cx - dx), _clamp_row(cy - dy, 3.0)),
            (min(96.0, cx + dx), _clamp_row(cy + dy, 3.0)),
            weight=max(1.2, 3.2 * strength),
        )
        stage.line(
            "W",
            (max(4.0, cx - dx * 0.78), _clamp_row(cy - dy * 0.78, 3.0)),
            (min(96.0, cx + dx * 0.78), _clamp_row(cy + dy * 0.78, 3.0)),
            weight=max(0.9, 1.6 * strength),
        )
    diag = span * 0.52
    for sx, sy in ((-1, -1), (-1, 1)):
        stage.line(
            "l",
            (max(4.0, cx + sx * diag), _clamp_row(cy + sy * diag, 3.0)),
            (min(96.0, cx - sx * diag), _clamp_row(cy - sy * diag, 3.0)),
            weight=max(0.8, 1.4 * strength),
        )
    stage.spark(cx, cy, 10.5 * strength)


def _clockwork_in(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0:
        return Image.new("RGBA", (grid.size, grid.size)), 0, (), (0, 0)
    if time >= ENTRANCE_RESTING_START_MS["clockwork_in"]:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    backdrop = Stage(grid)
    front = Stage(grid)

    # 齿轮按匀速启动、加速咬合、1160 ms 定格与 2080 ms 反转消散依次演化。
    gear_fade = 1.0 - smooth((time - 2120) / 720)
    main_show = smooth((time - 20) / 380) * gear_fade
    sub1_show = smooth((time - 200) / 380) * gear_fade
    sub2_show = smooth((time - 340) / 380) * gear_fade
    wreath_grow = smooth((time - 300) / 640)

    if time < 1160:
        accel = smooth((time - 760) / 400)
        spin = (time / 1500.0) * pi + 1.35 * accel
    elif time < 2040:
        recoil = -0.07 * _arc(time, 1160, 160)
        spin = (1160 / 1500.0) * pi + 1.35 + recoil
    else:
        spin = (1160 / 1500.0) * pi + 1.35 - 2.4 * smooth((time - 2040) / 800)

    # 40 ms 中心钟表宝石闪光保证首帧清晰呈现。
    init_glint = _arc(time, 0, 320)
    if init_glint > 0.06:
        backdrop.spark(50.0, 52.0, 7.5 * init_glint)

    # 2 枚副齿轮与主齿轮咬合，并在角色凝实后依然环绕肩裙四周。
    if sub1_show > 0.08:
        _hollow_gear(backdrop, 20.5, 25.0, 11.8, -spin * 1.5 + 0.25, sub1_show, teeth=8, gold=False)
    if sub2_show > 0.08:
        _hollow_gear(backdrop, 79.5, 76.0, 12.2, -spin * 1.5 + 0.55, sub2_show, teeth=8, gold=False)
    if main_show > 0.08:
        _hollow_gear(backdrop, 50.0, 52.0, 24.4, spin, main_show, teeth=12, gold=True)
    if wreath_grow > 0.08 and gear_fade > 0.08:
        _wisteria_wreath(backdrop, 50.0, 52.0, 33.2, wreath_grow, gear_fade, time)

    # 1120 ms 齿轮定格时触发十字光晕与时间光环。
    lock_flash = _arc(time, 1080, 560)
    if lock_flash > 0.08:
        _cross_halo(backdrop, 50.0, 52.0, lock_flash, time)
        pulse_r = 20.0 + 21.0 * smooth((time - 1080) / 560)
        ring = [
            (
                min(95.0, max(5.0, 50.0 + pulse_r * cos(tau * step / 24))),
                _clamp_row(52.0 + pulse_r * sin(tau * step / 24), 4.0),
            )
            for step in range(25)
        ]
        backdrop.line("G" if lock_flash > 0.45 else "l", *ring, weight=max(1.0, 2.0 * lock_flash))

    picture = backdrop.image()
    overflow = 0
    soles = ()
    lift = 0

    if time >= 1120:
        # 1120 至 1960 ms 呈现沉睡人偶凝实过程，1960 ms 苏醒轻跳后回归站姿。
        appear = smooth((time - 1120) / 800)
        scale = 1.0 if time >= ENTRANCE_SCALING_END_MS["clockwork_in"] else (0.56 + 0.44 * appear)
        bottom = _blend(95.0, 100.0, appear)
        prep = 0.34 * _arc(time, 1920, 160)
        hop = _arc(time, 2080, 560)
        land = 0.48 * _arc(time, 2640, 280)
        doll_hover = 0.026 * _window(time, 1120, 260, 1780, 180)
        lift = pixel(grid.size * (doll_hover + 0.072 * hop)) if time < 2640 else 0
        crouch = prep + land
        bob = 0.46 * hop
        body_shift = 3.8 * crouch - 2.0 * bob

        # 显现初期保持轻闭双眼与轻歪头的沉睡人偶神态，1960 ms 睁眼苏醒。
        sleep_doll = 1.0 - smooth((time - 1900) / 80)
        face = pose.face
        if sleep_doll > 0.02:
            face = replace(
                face,
                right=face.right * (1.0 - sleep_doll),
                left=face.left * (1.0 - sleep_doll),
                curve=face.curve * (1.0 - sleep_doll),
                heart=face.heart * (1.0 - sleep_doll),
                star=face.star * (1.0 - sleep_doll),
                spiral=face.spiral * (1.0 - sleep_doll),
                eye_style="" if sleep_doll > 0.35 else face.eye_style,
                smile=_blend(face.smile, 0.55, sleep_doll),
                jaw=face.jaw * (1.0 - sleep_doll),
                accent_level=face.accent_level * (1.0 - sleep_doll),
                lean=_blend(face.lean, -0.22, sleep_doll),
            )

        pose_actor = replace(
            pose,
            gesture="clockwork_in",
            face=face,
            crouch=crouch,
            bob=bob,
            hair_lift=pose.hair_lift + 1.45 * hop + 0.25 * sleep_doll,
            hair_swing=-0.55 * sin((time - 2080) * tau / 680) * hop,
            ribbon_lift=1.15 * hop + 0.22 * sleep_doll,
            ribbon_swing=-0.45 * sin((time - 2080) * tau / 680) * hop,
            hem_swing=0.62 * sin((time - 2080) * tau / 620) * hop,
            right_step=-0.055 * hop,
            left_step=0.055 * hop,
            right_lift=0.042 * hop,
            left_lift=0.032 * hop,
        )
        actor, overflow, soles = front.actor(paint, pose_actor, center=50.0, bottom=bottom, scale=scale)

        sleeves = Stage(grid)
        hands = Stage(grid)
        clasp = _window(time, 1120, 180, 1860, 180)
        joy_open = _window(time, 1980, 200, 2680, 420)
        arm_blend = _window(time, 1120, 120, 2900, 380)
        for sign in (-1, 1):
            shoulder = (50.0 + sign * 12.2 * scale, bottom - (38.0 - body_shift) * scale)
            rest = (50.0 + sign * 19.0 * scale, bottom - (25.5 - body_shift) * scale)
            clasp_pt = (50.0 + sign * 5.2 * scale, bottom - (32.5 - body_shift) * scale)
            joy_pt = (
                50.0 + sign * (21.5 + 1.8 * hop) * scale,
                bottom - (45.5 + 3.2 * hop - body_shift) * scale,
            )
            target = (
                _blend(_blend(rest[0], clasp_pt[0], clasp), joy_pt[0], joy_open),
                _blend(_blend(rest[1], clasp_pt[1], clasp), joy_pt[1], joy_open),
            )
            wrist = _safe_wrist(
                shoulder,
                (_blend(rest[0], target[0], arm_blend), _blend(rest[1], target[1], arm_blend)),
                scale=scale,
            )
            folded = clasp > 0.45 and joy_open < 0.35
            sleeves.sleeve(shoulder, wrist, sign, scale=scale, folded=folded)
            _draw_hand(hands, wrist, sign, scale=scale)
        actor.alpha_composite(sleeves.image())
        actor.alpha_composite(hands.image())

        # 显现前 440 ms 用与钟表同心的圆形星光光圈逐层揭开人偶剪影。
        if time < 1560:
            reveal = smooth((time - 1120) / 440)
            rad = 9.0 + 52.0 * reveal
            mask_stage = Stage(grid)
            mask_stage.oval("W", 50.0, 56.0, rad, rad * 1.05)
            actor = Image.composite(actor, Image.new("RGBA", actor.size), mask_stage.image().getchannel("A"))
            if reveal < 0.85:
                spark_r = min(38.0, rad * 0.96)
                for idx in range(4):
                    theta = idx * tau / 4 + reveal * 0.6
                    sx = min(94.0, max(6.0, 50.0 + spark_r * cos(theta)))
                    sy = _clamp_row(56.0 + spark_r * sin(theta), 4.0)
                    front.spark(sx, sy, 3.0 * (1.0 - reveal))

        picture.alpha_composite(actor)

    # 苏醒瞬间 1960 ms 迸发星光，随后齿轮与紫藤花环化作上浮金色微光与花瓣消散。
    wake_burst = _arc(time, 1940, 360)
    if wake_burst > 0.08:
        for idx in range(6):
            theta = idx * tau / 6 + time / 320
            r_b = 22.0 + 18.0 * smooth((time - 1940) / 360)
            sx = min(94.0, max(6.0, 50.0 + r_b * cos(theta)))
            sy = _clamp_row(50.0 + r_b * 0.85 * sin(theta), 4.0)
            if abs(sx - 50.0) > 16.0 or sy < 20.0:
                front.spark(sx, sy, 3.2 * wake_burst)

    if 2040 < time < 3220:
        mote_w = _window(time, 2040, 220, 2860, 340)
        if mote_w > 0.14:
            motes = (
                (14.0, 74.0, 0.0, True),
                (86.0, 72.0, 0.2, True),
                (20.0, 48.0, 0.4, False),
                (82.0, 44.0, 0.6, False),
                (10.0, 56.0, 0.8, True),
                (90.0, 54.0, 0.3, False),
                (18.0, 86.0, 0.5, False),
                (84.0, 84.0, 0.7, True),
            )
            active = motes if grid.size >= 40 else motes[:4]
            for idx, (bx, by, off, is_spark) in enumerate(active):
                p = ((time - 2040) / 1180.0 + off) % 1.0
                fade = mote_w * min(1.0, p * 4.0, (1.0 - p) * 4.0)
                if fade <= 0.18:
                    continue
                mx = min(94.0, max(6.0, bx + 4.0 * sin(tau * p + idx * 1.7)))
                my = _clamp_row(by - 38.0 * p, 4.0)
                if is_spark:
                    front.spark(mx, my, 2.7 * fade)
                else:
                    _petal(front, mx, my, tau * p + idx, 2.8 * fade, variant=2 if idx % 2 == 0 else 0)

    picture.alpha_composite(front.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _rotate_ccw(point, pivot, angle_deg):
    if abs(angle_deg) <= 1e-4:
        return point
    theta = angle_deg * pi / 180.0
    ca, sa = cos(theta), sin(theta)
    dx, dy = point[0] - pivot[0], point[1] - pivot[1]
    return pivot[0] + dx * ca + dy * sa, pivot[1] - dx * sa + dy * ca


def _parasol_point(origin, dx, dy, tilt):
    ca, sa = cos(tilt), sin(tilt)
    return origin[0] + dx * ca - dy * sa, origin[1] + dx * sa + dy * ca


def _parasol_under(stage, canopy_pt, open_w, tilt, scale=1.0):
    if open_w < 0.08:
        return
    px_size = stage.grid.size * scale
    if px_size < 22:
        return
    rx = (3.0 + 17.6 * open_w) * scale

    def pt(dx, dy):
        return _parasol_point(canopy_pt, dx, dy, tilt)

    under = [pt(rx * cos(pi * step / 12), (1.7 + 3.8 * sin(pi * step / 12)) * scale) for step in range(13)]
    under.extend(
        pt(rx * cos(pi * (12 - step) / 12), (1.7 - 1.2 * sin(pi * (12 - step) / 12)) * scale) for step in range(13)
    )
    stage.fill("#", *under)
    stage.fill(
        "U",
        *(pt(rx * 0.93 * cos(pi * step / 12), (1.7 + 3.0 * sin(pi * step / 12)) * scale) for step in range(13)),
        *(
            pt(rx * 0.93 * cos(pi * (12 - step) / 12), (1.7 - 0.9 * sin(pi * (12 - step) / 12)) * scale)
            for step in range(13)
        ),
    )
    for spoke in range(-2, 3):
        stage.line(
            "O", pt(0.0, 2.0 * scale), pt(rx * 0.78 * spoke / 2.2, 3.6 * scale), weight=max(0.8, 1.0 * open_w * scale)
        )


def _parasol_shaft_and_hook(stage, grip_pt, canopy_pt, open_w, tilt, show, scale=1.0):
    if show < 0.08:
        return
    px_size = stage.grid.size * scale
    # 伞顶中心、握持手腕与 J 形弯柄在任意缩放和倾角下保持共线，按旋转后浮点坐标绘制以避免伞杆断裂。
    top_end = _parasol_point(canopy_pt, 0.0, 1.8 * scale, tilt)
    hook_down = 8.2 * show * scale
    hook_base = _parasol_point(grip_pt, 0.0, hook_down, tilt)
    if px_size < 30:
        stage.line("O", top_end, grip_pt, hook_base, weight=1.0)
        if px_size >= 16:
            tip = _parasol_point(grip_pt, 3.6 * show * scale, hook_down + 2.4 * show * scale, tilt)
            stage.line("O", hook_base, tip, weight=1.0)
        return
    hook = (
        hook_base,
        _parasol_point(grip_pt, 0.5 * show * scale, hook_down + 2.9 * show * scale, tilt),
        _parasol_point(grip_pt, 2.8 * show * scale, hook_down + 4.1 * show * scale, tilt),
        _parasol_point(grip_pt, 4.9 * show * scale, hook_down + 2.5 * show * scale, tilt),
        _parasol_point(grip_pt, 4.5 * show * scale, hook_down + 0.5 * show * scale, tilt),
    )
    stage.line("#", top_end, grip_pt, hook_base, weight=max(1.4, 3.0 * show * scale))
    stage.line("O", top_end, grip_pt, hook_base, weight=max(1.0, 1.8 * show * scale))
    if px_size >= 45:
        hi_top = _parasol_point(canopy_pt, -0.35 * scale, 2.0 * scale, tilt)
        hi_bot = _parasol_point(grip_pt, -0.35 * scale, hook_down - 0.5 * scale, tilt)
        stage.line("G", hi_top, hi_bot, weight=max(0.8, 0.9 * show * scale))
    stage.line("#", *hook, weight=max(1.4, 3.0 * show * scale))
    stage.line("O", *hook, weight=max(1.0, 1.7 * show * scale))
    if px_size >= 45:
        stage.line("G", *hook[:4], weight=max(0.8, 0.95 * show * scale))


def _parasol_dome(stage, canopy_pt, open_w, spin, tilt, scale=1.0):
    if open_w < 0.08:
        return
    px_size = stage.grid.size * scale
    large = px_size >= 45
    far_boost = 1.0 + 0.24 * (1.0 - smooth((scale - 0.24) / 0.44))
    min_rx = (2.2 / stage.scale) if stage.grid.size < 40 and open_w > 0.4 else 0.0
    rx = max(min_rx, (3.0 + 17.6 * open_w) * scale * far_boost)
    ry = max(min_rx * 0.68, 11.4 * (0.45 + 0.55 * open_w) * scale * far_boost)

    def pt(dx, dy):
        return _parasol_point(canopy_pt, dx, dy, tilt)

    # 极远景或小分辨率保留清晰的粉紫白花边小伞轮廓与金顶宝珠。
    if px_size < 26:
        dome_sm = [
            pt((rx + 0.8 * scale) * cos(pi + pi * step / 8), 1.4 * scale + (ry + 0.8 * scale) * sin(pi + pi * step / 8))
            for step in range(9)
        ]
        stage.fill("#", *dome_sm)
        left_half = [pt(rx * cos(pi + pi * step / 4), 1.2 * scale + ry * sin(pi + pi * step / 4)) for step in range(5)]
        right_half = [
            pt(rx * cos(pi * 1.5 + pi * step / 4), 1.2 * scale + ry * sin(pi * 1.5 + pi * step / 4))
            for step in range(5)
        ]
        stage.fill("p", *left_half, pt(0.0, 1.2 * scale))
        stage.fill("V", pt(0.0, -ry), *right_half, pt(0.0, 1.2 * scale))
        stage.line("W", pt(-rx * 0.9, 1.4 * scale), pt(rx * 0.9, 1.4 * scale), weight=1.0)
        stage.line("G", pt(0.0, -ry - 1.5 * scale), pt(0.0, -ry), weight=1.0)
        return

    stage.line("#", pt(0.0, -ry - 3.4 * scale), pt(0.0, -ry + 0.9 * scale), weight=max(1.3, 2.4 * open_w * scale))
    stage.line("O", pt(0.0, -ry - 3.0 * scale), pt(0.0, -ry + 0.5 * scale), weight=max(1.0, 1.4 * open_w * scale))
    stage.oval("#", *pt(0.0, -ry - 3.4 * scale), max(0.7, 1.5 * open_w * scale), max(0.7, 1.5 * open_w * scale))
    stage.oval("G", *pt(0.0, -ry - 3.4 * scale), max(0.5, 0.95 * open_w * scale), max(0.5, 0.95 * open_w * scale))

    pad = 1.15 * scale
    dome_outer = [
        pt((rx + pad) * cos(pi + pi * step / 16), 1.9 * scale + (ry + pad) * sin(pi + pi * step / 16))
        for step in range(17)
    ]
    dome_outer.append(pt(rx + pad, 3.1 * scale))
    dome_outer.append(pt(-rx - pad, 3.1 * scale))
    stage.fill("#", *dome_outer)

    panel_count = 8
    step_angle = tau / panel_count
    panels = []
    for index in range(panel_count):
        a0 = (spin + index * step_angle) % tau
        a1 = a0 + step_angle
        mid = a0 + step_angle * 0.5
        if sin(mid) >= -0.25:
            x0 = -rx * cos(a0)
            x1 = -rx * cos(a1)
            if x1 < x0:
                x0, x1 = x1, x0
            panels.append((sin(mid), index, min(rx, max(-rx, x0)), min(rx, max(-rx, x1))))

    panels.sort(key=lambda item: item[0])
    for _, index, x0, x1 in panels:
        if x1 - x0 < 0.6 * scale:
            continue
        pink = index % 2 == 0
        base_k = "p" if pink else "V"
        light_k = "P" if pink else "v"
        shade_k = "r" if pink else "U"
        x_mid = (x0 + x1) * 0.5
        stage.fill(
            base_k,
            pt(0.0, -ry),
            pt(x0 * 0.52, -ry * 0.72),
            pt(x0, 1.7 * scale),
            pt(x_mid, 2.7 * scale),
            pt(x1, 1.7 * scale),
            pt(x1 * 0.52, -ry * 0.72),
        )
        stage.fill(
            light_k,
            pt(0.0, -ry),
            pt(_blend(x0, x_mid, 0.25) * 0.55, -ry * 0.68),
            pt(_blend(x0, x_mid, 0.25), 1.2 * scale),
            pt(x_mid, 2.0 * scale),
            pt(x_mid * 0.55, -ry * 0.68),
        )
        if large:
            stage.line(
                shade_k,
                pt(0.0, -ry),
                pt(x1 * 0.54, -ry * 0.70),
                pt(x1, 1.7 * scale),
                weight=max(0.9, 1.1 * open_w * scale),
            )

    lace_count = 8 if large else 5
    shift = (spin / tau) * (2.0 * rx / lace_count)
    for index in range(-1, lace_count + 1):
        lx = -rx + (index + 0.5) * (2.0 * rx / lace_count) + (shift % (2.0 * rx / lace_count)) - (rx / lace_count)
        if abs(lx) > rx * 0.94:
            continue
        arch_y = (1.8 + 1.1 * (1.0 - (lx / max(0.5, rx)) ** 2)) * scale
        rad_x = max(0.8 * scale, rx / lace_count * 0.95)
        stage.oval("#", *pt(lx, arch_y + 0.5 * scale), rad_x + 0.5 * scale, 2.0 * open_w * scale)
        stage.oval("W", *pt(lx, arch_y + 0.15 * scale), rad_x, 1.55 * open_w * scale)
        if large:
            stage.oval("h", *pt(lx, arch_y - 0.1 * scale), rad_x * 0.52, 0.9 * open_w * scale)

    stage.oval("#", *pt(0.0, -ry), max(0.8, 1.9 * open_w * scale), max(0.6, 1.25 * open_w * scale))
    stage.oval("O", *pt(0.0, -ry), max(0.6, 1.35 * open_w * scale), max(0.5, 0.9 * open_w * scale))
    stage.oval("G", *pt(0.0, -ry - 0.22 * scale), max(0.45, 0.85 * open_w * scale), max(0.35, 0.55 * open_w * scale))


def _parasol_rain(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0:
        return Image.new("RGBA", (grid.size, grid.size)), 0, (), (0, 0)
    if time >= ENTRANCE_RESTING_START_MS["parasol_rain"]:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    backdrop = Stage(grid)
    props = Stage(grid)
    large = grid.size >= 45

    # 斜落蓝青花雨从 40 ms 起洒满画布，3320 ms 后逐渐停止并放晴。
    rain_w = _window(time, -20, 120, 3160, 440)
    sun_w = _window(time, 3240, 280, 3660, 180)
    twirl_w = _window(time, 2480, 240, 3220, 260)
    parasol_show = _window(time, 20, 120, 3440, 360)
    open_w = _window(time, 20, 120, 3360, 420)
    spin = (time - 40) * tau / 1760.0

    # 分幕计算远景透视缩放、S 形乘风滑翔轨迹、动态风摆倾角与落地弹性压扁。
    in_air = time < 2240
    squash = 0.0
    if time < 520:
        p1 = smooth((time - 40) / 480.0)
        scale = 0.24 + 0.12 * p1
        center = 80.0 - 8.0 * p1
        bottom = 34.0 + 10.0 * p1
        body_angle = -17.0
        lift = pixel(grid.size * (0.045 + 0.025 * p1))
        wind_vel = -0.75
        air_w = 1.0
    elif time < 1480:
        p2 = smooth((time - 520) / 960.0)
        scale = 0.36 + 0.32 * p2
        center = 72.0 - 40.0 * p2
        bottom = 44.0 + 24.0 * p2
        bank_p = smooth((time - 600) / 840.0)
        body_angle = -17.0 + 32.0 * bank_p
        lift = pixel(grid.size * (0.070 + 0.032 * sin(pi * p2)))
        wind_vel = -1.0 + 1.2 * bank_p
        air_w = 1.0
    elif time < 2240:
        p3 = smooth((time - 1480) / 760.0)
        scale = 0.68 + 0.32 * p3
        center = 32.0 + 18.0 * p3
        bottom = 68.0 + 32.0 * (0.35 * ((time - 1480) / 760.0) + 0.65 * p3)
        q1 = smooth((time - 1480) / 440.0)
        q2 = smooth((time - 1920) / 320.0)
        body_angle = _blend(_blend(15.0, -8.0, q1), 0.0, q2)
        lift = pixel(grid.size * 0.072 * (1.0 - p3))
        wind_vel = 0.85 * (1.0 - p3)
        air_w = 1.0 - smooth((time - 1960) / 280.0)
    else:
        scale = 1.0
        center = 50.0
        bottom = 100.0
        lift = 0
        wind_vel = 0.0
        air_w = 0.0
        squash = 0.12 * _arc(time, 2240, 240) - 0.045 * _arc(time, 2480, 160)
        sway_ground = sin((time - 2480) * tau / 960.0) * twirl_w
        body_angle = 4.2 * sway_ground

    sway_ground = sin((time - 2480) * tau / 960.0) * twirl_w if not in_air else 0.0
    land_crouch = 0.28 * _arc(time, 2240, 220)
    bob = 0.20 * (1.0 - cos((time - 2480) * tau / 480.0)) * twirl_w + 0.24 * air_w
    body_shift = 3.8 * land_crouch - 2.0 * bob

    # 空中绕胸部中心枢轴随风摆动，避免头顶蝴蝶结触边裁切，落地后绕脚底枢轴轻摆。
    pivot_row = bottom - 46.0 * scale * (1.0 - smooth((time - 1960) / 280.0)) if in_air else bottom
    pivot = (center, pivot_row)
    sx = 1.0 + squash
    sy = 1.0 - squash * 0.88

    def body_pt(dx, dy_from_bottom):
        ux = center + dx * scale * sx
        uy = bottom - dy_from_bottom * scale * sy
        return _rotate_ccw((ux, uy), pivot, body_angle)

    base_tilt = _blend(0.16 + 0.04 * sway_ground, 0.12, smooth((time - 3360) / 440.0))
    parasol_tilt = base_tilt - body_angle * pi / 180.0
    # 远景滑翔时适度拉长伞杆，使小洋伞清晰悬于发顶上方，避免与粉色头发粘连。
    air_shaft_boost = 11.5 * air_w * (1.0 - smooth((scale - 0.28) / 0.50))
    shaft_len = (29.8 + air_shaft_boost) * scale * (0.45 + 0.55 * open_w) if open_w > 0.05 else 0.0
    min_shaft = (2.6 / backdrop.scale) if grid.size < 40 and open_w > 0.4 else 0.0
    shaft_len = max(min_shaft, shaft_len)

    # 先计算旋转后手臂与伞冠坐标，供背景雨丝避让伞下干区。
    arm_blend = _window(time, 20, 80, 3460, 340)
    left_shoulder = body_pt(-12.2, 38.0 - body_shift)
    right_shoulder = body_pt(12.2, 38.0 - body_shift)
    left_rest = body_pt(-19.0, 25.5 - body_shift)
    right_rest = body_pt(19.0, 25.5 - body_shift)

    left_target = body_pt(
        _blend(-20.2 + 1.4 * sway_ground, -21.8 - 1.5 * wind_vel, air_w),
        _blend(27.0, 33.0, air_w) - body_shift,
    )
    right_target = body_pt(
        _blend(21.6 + 0.6 * sway_ground, 20.4, air_w),
        _blend(48.2 + 0.5 * sin(spin * 2.0) * twirl_w, 51.4, air_w) - body_shift,
    )
    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], left_target[0], arm_blend), _blend(left_rest[1], left_target[1], arm_blend)),
        scale=scale,
        max_reach=17.0,
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], right_target[0], arm_blend), _blend(right_rest[1], right_target[1], arm_blend)),
        scale=scale,
        max_reach=17.0,
    )
    canopy_pt = _parasol_point(right_wrist, 0.0, -shaft_len, parasol_tilt)

    # 背景雨丝与滑翔风痕流线。
    if rain_w > 0.04:
        bg_drops = 11 if large else 6
        for index in range(bg_drops):
            fall = (time / 660.0 + index / bg_drops) % 1.0
            rx = min(94.0, max(5.0, 9.0 + ((index * 19.7 + 4.0) % 86.0) - 10.5 * fall))
            ry = _clamp_row(6.0 + 82.0 * fall, 4.0)
            if open_w > 0.45 and abs(rx - canopy_pt[0]) < 20.0 * open_w * scale and ry > canopy_pt[1] + 2.0 * scale:
                continue
            backdrop.line("g", (rx + 2.0, max(2.0, ry - 4.8)), (rx, ry), weight=max(1.0, 1.8 * rain_w))
            backdrop.line("u", (rx + 1.2, max(2.0, ry - 3.0)), (rx, ry), weight=max(0.8, 1.1 * rain_w))
        if large and 200 < time < 2040:
            wind_w = _window(time, 200, 220, 1760, 280)
            for idx, (dy, span) in enumerate(((-14.0, 14.0), (4.0, 18.0), (18.0, 12.0))):
                wx = min(95.0, max(6.0, center - wind_vel * 22.0 + idx * 4.0))
                wy = _clamp_row(bottom - 30.0 * scale + dy, 6.0)
                backdrop.line(
                    "w" if idx == 1 else "u",
                    (min(96.0, max(4.0, wx - wind_vel * span)), _clamp_row(wy - 4.0, 5.0)),
                    (wx, wy),
                    weight=max(0.9, 1.3 * wind_w),
                )

    picture = backdrop.image()

    kick = sin((time - 40) * tau / 920.0) * air_w
    pose_actor = replace(
        pose,
        gesture="parasol_rain",
        face=replace(
            pose.face,
            lean=_blend(pose.face.lean, 0.25 * wind_vel + 0.20 * sway_ground, max(air_w, twirl_w)),
            gaze=_blend(pose.face.gaze, -0.35 * air_w + 0.35 * sway_ground + 0.35 * sun_w, max(air_w, twirl_w, sun_w)),
            lift=_blend(pose.face.lift, 0.24 * air_w + 0.20 * bob + 0.24 * sun_w, max(air_w, twirl_w, sun_w)),
        ),
        crouch=land_crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.55 * air_w + 0.24 * bob,
        ribbon_lift=1.25 * air_w + 0.20 * bob,
        hair_swing=-1.05 * wind_vel - 0.58 * sway_ground,
        ribbon_swing=-0.92 * wind_vel - 0.50 * sway_ground,
        hem_swing=-0.82 * wind_vel + 0.56 * sway_ground,
        right_step=0.055 * air_w + 0.042 * kick,
        left_step=0.045 * air_w - 0.042 * kick,
        right_lift=0.044 * air_w + 0.025 * max(0.0, kick),
        left_lift=0.032 * air_w + 0.025 * max(0.0, -kick),
    )
    actor, overflow, soles = props.actor(
        paint,
        pose_actor,
        center=center,
        bottom=bottom,
        scale=scale,
        angle=0.0,
        squash=squash,
    )
    if abs(body_angle) > 0.25:
        actor = actor.rotate(
            body_angle,
            resample=Image.Resampling.NEAREST,
            center=props.point(*pivot),
            fillcolor=(0, 0, 0, 0),
        )
        if grid.ground + 1 < grid.size:
            actor.paste((0, 0, 0, 0), (0, grid.ground + 1, grid.size, grid.size))
    picture.alpha_composite(actor)

    # 前景层统一按共轴旋转坐标绘制双袖、伞内底影、完整伞杆与弯柄、双手及 8 瓣蕾丝伞冠。
    if grid.size * scale >= 12:
        props.sleeve(left_shoulder, left_wrist, -1, scale=scale, folded=False)
        props.sleeve(right_shoulder, right_wrist, 1, scale=scale, folded=False)
    else:
        props.line("P", left_shoulder, left_wrist, weight=1.0)
        props.line("P", right_shoulder, right_wrist, weight=1.0)

    if parasol_show > 0.08:
        _parasol_under(props, canopy_pt, open_w, parasol_tilt, scale=scale)
        _parasol_shaft_and_hook(props, right_wrist, canopy_pt, open_w, parasol_tilt, parasol_show, scale=scale)

    _draw_hand(props, left_wrist, -1, scale=scale)
    _draw_hand(props, right_wrist, 1, scale=scale)

    if parasol_show > 0.08:
        _parasol_dome(props, canopy_pt, open_w, spin, parasol_tilt, scale=scale)

    # 落地瞬间 2240 至 2640 ms 脚边飞溅晶莹水花。
    if 2240 <= time < 2660:
        sp_p = smooth((time - 2240) / 400.0)
        sp_fade = _window(time, 2240, 60, 2460, 180)
        if sp_fade > 0.18:
            for side in (-1, 1):
                for idx in range(2 if large else 1):
                    dx = 11.0 + (12.0 + idx * 7.0) * sp_p
                    dy = (9.0 + idx * 5.0) * sin(pi * sp_p)
                    wx = min(94.0, max(6.0, 50.0 + side * dx))
                    wy = _clamp_row(95.0 - dy, 3.0)
                    props.oval("g", wx, wy, 1.5 * sp_fade, 1.5 * sp_fade)
                    props.oval("u", wx, wy, 1.0 * sp_fade, 1.0 * sp_fade)
                    if large and sp_p < 0.7:
                        props.oval("W", wx, max(4.0, wy - 0.8), 0.7 * sp_fade, 0.7 * sp_fade)

    # 收伞消隐瞬间绘制一颗暖金星芒作为收尾效果。
    if 3580 < time < 3820:
        poof = _arc(time, 3580, 240)
        if poof > 0.1:
            props.spark(min(94.0, right_wrist[0] + 2.0), _clamp_row(right_wrist[1] - 4.0, 4.0), 4.6 * poof)

    # 前景雨丝、伞顶弹跳水花与旋舞樱花瓣。
    if rain_w > 0.05:
        fg_drops = 8 if large else 4
        for index in range(fg_drops):
            fall = (time / 600.0 + index / fg_drops + 0.17) % 1.0
            rx = min(94.0, max(5.0, 8.0 + ((index * 23.3 + 5.0) % 86.0) - 10.5 * fall))
            ry = _clamp_row(6.0 + 82.0 * fall, 4.0)
            if open_w > 0.45 and abs(rx - canopy_pt[0]) < 20.0 * open_w * scale and ry > canopy_pt[1] - 9.0 * scale:
                continue
            if abs(rx - center) < 18.0 * scale and bottom - 76.0 * scale < ry < bottom - 32.0 * scale:
                continue
            props.line("g", (rx + 2.0, max(2.0, ry - 4.5)), (rx, ry), weight=max(1.0, 1.9 * rain_w))
            props.line("u", (rx + 1.2, max(2.0, ry - 3.0)), (rx, ry), weight=max(0.9, 1.2 * rain_w))
            if large:
                props.line("w", (rx + 0.6, max(2.0, ry - 1.5)), (rx, ry))

        if open_w > 0.55 and grid.size * scale >= 34:
            for index, offset_x in enumerate((-9.0, 0.0, 9.0)):
                splash_p = ((time - 40) / 480.0 + index * 0.34) % 1.0
                if splash_p < 0.62:
                    t_s = splash_p / 0.62
                    ox = offset_x * scale
                    sx_p, sy_p = _parasol_point(
                        canopy_pt,
                        ox,
                        -11.0 * scale * (1.0 - (offset_x / 22.0) ** 2),
                        parasol_tilt,
                    )
                    if 4.0 <= sx_p <= 95.0 and 5.0 <= sy_p <= 88.0:
                        sy_arc = max(4.0, sy_p - 3.8 * scale * sin(pi * t_s))
                        spread = 2.6 * scale * t_s
                        rad = max(0.8, 1.2 * scale * (1.0 - t_s * 0.35))
                        props.oval("g", max(4.0, sx_p - spread), sy_arc, rad, rad)
                        props.oval("w", max(4.0, sx_p - spread), sy_arc, rad * 0.65, rad * 0.65)
                        props.oval("u", min(96.0, sx_p + spread), sy_arc, rad * 0.9, rad * 0.9)
                        if t_s < 0.65:
                            props.oval(
                                "W",
                                sx_p,
                                max(4.0, sy_arc - 1.2 * scale),
                                max(0.6, 0.85 * scale),
                                max(0.6, 0.85 * scale),
                            )

        petal_count = 7 if large else 3
        for index in range(petal_count):
            fall = (time / 1520.0 + index / petal_count) % 1.0
            alpha = rain_w * min(1.0, fall * 4.5, (1.0 - fall) * 4.5)
            if alpha <= 0.2:
                continue
            px = min(94.0, max(6.0, 92.0 - 82.0 * fall + 6.0 * sin(tau * fall * 1.4 + index)))
            py = _clamp_row(10.0 + 76.0 * fall + 3.5 * cos(tau * fall + index), 4.0)
            _petal(props, px, py, tau * fall + index, 2.8 * alpha, index % 3)

    if sun_w > 0.14:
        for col, row, ph, rad in (
            (13.0, 16.0, 0.0, 3.6),
            (86.0, 15.0, 1.3, 3.4),
            (16.0, 40.0, 2.5, 2.8),
            (87.0, 44.0, 3.8, 3.0),
            (28.0, 10.0, 4.9, 2.6),
        ):
            twinkle = sun_w * (0.5 + 0.5 * sin(time * tau / 460.0 + ph))
            if twinkle > 0.24:
                props.spark(col, _clamp_row(row - 2.0 * sin(time * tau / 920.0 + ph), 4.0), rad * twinkle)

    picture.alpha_composite(props.image())
    if grid.ground + 1 < grid.size:
        picture.paste((0, 0, 0, 0), (0, grid.ground + 1, grid.size, grid.size))
    return picture, overflow, () if lift or in_air else soles, (0, -lift)


ENTRANCE_STORIES = {
    "book_portal_in": _book_portal_in,
    "petal_drop_in": _petal_drop_in,
    "clockwork_in": _clockwork_in,
    "parasol_rain": _parasol_rain,
}

ENTRANCE_SCENE_SPECS = {
    "book_portal_in": {
        "duration": 3840,
        "commands": (
            (0, "gesture", "book_portal_in", 3760),
            (920, "express", "surprise", 440),
            (1360, "express", "laugh", 760),
            (2680, "express", "wink", 320),
        ),
        "entry": "empty",
        "exit": "front",
    },
    "petal_drop_in": {
        "duration": 4000,
        "commands": (
            (0, "gesture", "petal_drop_in", 3920),
            (1960, "express", "bloom", 560),
            (2520, "express", "laugh", 520),
            (3160, "express", "wink", 280),
        ),
        "entry": "empty",
        "exit": "front",
    },
    "clockwork_in": {
        "duration": 3680,
        "commands": (
            (0, "gesture", "clockwork_in", 3600),
            (1960, "express", "sparkle", 640),
            (2600, "express", "happy", 440),
            (3080, "blink"),
        ),
        "entry": "empty",
        "exit": "front",
    },
    "parasol_rain": {
        "duration": 4360,
        "commands": (
            (0, "gesture", "parasol_rain", 4280),
            (520, "express", "sparkle", 1560),
            (2280, "express", "happy", 1040),
            (3360, "express", "wink", 280),
        ),
        "entry": "empty",
        "exit": "front",
    },
}

ENTRANCE_STORY_MOMENTS = (
    ("book_portal_in", (560, 1080, 1640, 2320, 2840)),
    ("petal_drop_in", (480, 1040, 1600, 2400, 3240)),
    ("clockwork_in", (720, 1160, 1680, 2320, 2800)),
    ("parasol_rain", (280, 1080, 1800, 2360, 2960)),
)

ENTRANCE_CUSTOM_ARMS = frozenset(("book_portal_in", "petal_drop_in", "clockwork_in", "parasol_rain"))

ENTRANCE_CUSTOM_LEGS = frozenset(("book_portal_in", "petal_drop_in", "clockwork_in", "parasol_rain"))

ENTRANCE_RESTING_START_MS = {
    "book_portal_in": 3480,
    "petal_drop_in": 3680,
    "clockwork_in": 3320,
    "parasol_rain": 3840,
}

ENTRANCE_SCALING_END_MS = {
    "book_portal_in": 1960,
    "petal_drop_in": 0,
    "clockwork_in": 1920,
    "parasol_rain": 2240,
}
