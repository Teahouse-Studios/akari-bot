from collections.abc import Callable
from dataclasses import replace
from math import cos, hypot, pi, sin, tau

from PIL import Image

from pixel_actor.face import smooth
from pixel_actor.layout import pixel

from .arms import Stage
from .expressions_kinetic import (
    _PUDDLE_BOW_LARGE,
    _PUDDLE_BOW_MEDIUM,
    _PUDDLE_BOW_SMALL,
    _PUDDLE_LILAC_LARGE,
    _PUDDLE_LILAC_MEDIUM,
    _stamp_indexed,
    apply_liquid_melt,
)
from .ink import RGB, _A_LUT, _B_LUT, _G_LUT, _R_LUT
from .stories_entrances import _butterfly, _magic_circle_half, _portal_beam, _portal_grimoire


def _window(time, start, rise, end, fall):
    return smooth((time - start) / rise) - smooth((time - end) / fall)


def _arc(time, start, length):
    phase = (time - start) / length
    return max(0.0, 4.0 * phase * (1.0 - phase))


def _blend(base, target, amount):
    return base + (target - base) * amount


def _clamp(value, low, high):
    return min(high, max(low, value))


def _clamp_row(row, margin=2.0):
    return min(97.5 - margin, max(margin, row))


def _safe_wrist(shoulder, wrist, scale=1.0, max_reach=17.0):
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


def _rotate_ccw(point, pivot, angle_deg):
    if abs(angle_deg) <= 1e-4:
        return point
    theta = angle_deg * pi / 180.0
    ca, sa = cos(theta), sin(theta)
    dx, dy = point[0] - pivot[0], point[1] - pivot[1]
    return pivot[0] + dx * ca + dy * sa, pivot[1] - dx * sa + dy * ca


def _clip_ground(picture, grid):
    if grid.ground + 1 < grid.size:
        picture.paste((0, 0, 0, 0), (0, grid.ground + 1, grid.size, grid.size))


def _rgba_to_indexed(image: Image.Image) -> Image.Image:
    lut = {color: ord(key) for color, key in RGB.items()}
    reader = getattr(image, "get_flattened_data", None)
    pixels = reader() if reader is not None else image.getdata()
    data = bytes(lut.get(px[:3], 0) if px[3] else 0 for px in pixels)
    return Image.frombytes("L", image.size, data)


def _indexed_to_rgba(indexed: Image.Image) -> Image.Image:
    return Image.merge(
        "RGBA",
        (
            indexed.point(_R_LUT),
            indexed.point(_G_LUT),
            indexed.point(_B_LUT),
            indexed.point(_A_LUT),
        ),
    )


def _bubble_pt(cx, cy, rx, ry, theta, poke=0.0):
    # 戳破前在右侧泡泡壁生成轻微内凹形变，呈现指尖轻触弹性膜面的效果。
    dent = 0.0
    if poke > 0.01:
        diff = ((theta + 0.30 + pi) % tau) - pi
        dent = 0.13 * poke * max(0.0, cos(min(pi * 0.5, abs(diff) * 2.1)))
    rad = 1.0 - dent
    return (
        _clamp(cx + rx * rad * cos(theta), 2.5, 97.5),
        _clamp_row(cy + ry * rad * sin(theta), 2.8),
    )


def _soap_bubble_back(stage, cx, cy, rx, ry, time, poke=0.0):
    if rx < 4.0 or ry < 4.0:
        return
    px_r = rx * stage.scale
    if px_r < 5.0:
        return
    # 背景层仅在泡壁外环绘制淡虹彩折射薄晕，中心保持透明以避免遮挡人物。
    shift = time * tau / 4600.0
    arcs = (
        ("w", -2.65, -1.35, 0.90),
        ("h", -0.85, 0.45, 0.90),
        ("l", 0.75, 2.25, 0.90),
    )
    steps = 8 if stage.grid.size >= 48 else 5
    for key, start, end, ratio in arcs:
        pts = [
            _bubble_pt(cx, cy, rx * ratio, ry * ratio, start + (end - start) * i / steps + shift * 0.15, poke * 0.6)
            for i in range(steps + 1)
        ]
        stage.line(key, *pts, weight=max(1.0, min(2.2, rx * 0.05)))


def _soap_bubble_front(stage, cx, cy, rx, ry, time, poke=0.0):
    if rx < 2.0 or ry < 2.0:
        return
    px_r = rx * stage.scale
    large = stage.grid.size >= 48 and px_r >= 10.0
    mid = px_r >= 5.5
    steps = 36 if large else (22 if mid else 14)
    shift = time * tau / 3800.0
    # 沿泡泡外缘按象限交替绘制淡蓝、樱粉与丁香紫折射轮廓，兼顾深色与浅色背景辨识度。
    band_colors = (
        ("g", "u", "w"),
        ("x", "p", "h"),
        ("U", "V", "l"),
        ("g", "u", "w"),
        ("U", "V", "v"),
        ("x", "p", "P"),
    )
    ring = [_bubble_pt(cx, cy, rx, ry, tau * i / steps, poke) for i in range(steps + 1)]
    outer_w = max(1.2, min(2.8, rx * 0.058)) if large else 1.0
    main_w = max(1.0, min(2.1, rx * 0.044)) if mid else 1.0
    for i in range(steps):
        mid_theta = (tau * (i + 0.5) / steps - shift) % tau
        band = int(mid_theta / tau * len(band_colors)) % len(band_colors)
        edge_k, main_k, inner_k = band_colors[band]
        p0, p1 = ring[i], ring[i + 1]
        if large:
            stage.line(edge_k, p0, p1, weight=outer_w)
            stage.line(main_k, p0, p1, weight=main_w)
        else:
            stage.line(main_k if i % 2 == 0 else edge_k, p0, p1, weight=1.0)
        if large and i % 3 != 2:
            q0 = _bubble_pt(cx, cy, rx * 0.93, ry * 0.93, tau * i / steps, poke * 0.8)
            q1 = _bubble_pt(cx, cy, rx * 0.93, ry * 0.93, tau * (i + 1) / steps, poke * 0.8)
            stage.line(inner_k, q0, q1, weight=1.0)

    # 左上角高光弧贴近泡壁外侧以避开头顶蝴蝶结，右下角补充柔和反光弧。
    hi_steps = 8 if large else 5
    hi_outer = [_bubble_pt(cx, cy, rx * 0.85, ry * 0.85, -2.72 + 0.68 * i / hi_steps) for i in range(hi_steps + 1)]
    if large:
        stage.line("w", *hi_outer, weight=max(1.5, min(3.2, rx * 0.072)))
        stage.line("W", *hi_outer[1:-1], weight=max(1.1, min(2.3, rx * 0.050)))
        dot = _bubble_pt(cx, cy, rx * 0.84, ry * 0.84, -1.82)
        stage.oval("W", dot[0], dot[1], max(0.7, rx * 0.030), max(0.7, ry * 0.030))
    elif mid:
        stage.line("W", *hi_outer, weight=max(1.0, rx * 0.044))
    else:
        stage.line("W", hi_outer[1], hi_outer[-2], weight=1.0)

    if mid:
        bounce = [_bubble_pt(cx, cy, rx * 0.86, ry * 0.86, 0.36 + 0.66 * i / 5) for i in range(6)]
        stage.line("l" if large else "h", *bounce, weight=max(1.0, min(1.9, rx * 0.038)))
        if large:
            stage.line("W", *bounce[1:-1], weight=1.0)

    if poke > 0.10:
        poke_pt = _bubble_pt(cx, cy, rx, ry, -0.30, poke)
        stage.spark(poke_pt[0], poke_pt[1], (2.4 + 3.4 * poke) * min(1.0, rx / 34.0))
        if large and poke > 0.45:
            rip_r = 2.5 + 3.0 * poke
            rip = [
                (
                    _clamp(poke_pt[0] + rip_r * cos(tau * s / 10), 2.5, 97.5),
                    _clamp_row(poke_pt[1] + rip_r * sin(tau * s / 10), 2.0),
                )
                for s in range(11)
            ]
            stage.line("w", *rip, weight=1.0)


def _mini_bubble(stage, cx, cy, radius, variant=0):
    if radius < 0.7:
        return
    cx = _clamp(cx, 3.0, 97.0)
    cy = _clamp_row(cy, 2.5)
    px_r = radius * stage.scale
    rim_k, tint_k = (("u", "w"), ("V", "l"), ("p", "h"))[variant % 3]
    if px_r < 1.6:
        stage.line(rim_k, (cx, cy), (cx, cy), weight=1.0)
        if px_r >= 1.0:
            stage.line("W", (cx - 0.6, cy - 0.6), (cx - 0.6, cy - 0.6), weight=1.0)
        return
    steps = 12 if px_r >= 3.2 else 8
    ring = [
        (cx + radius * cos(tau * i / steps), _clamp_row(cy + radius * sin(tau * i / steps), 1.5))
        for i in range(steps + 1)
    ]
    stage.line(rim_k, *ring, weight=1.0)
    if px_r >= 2.6:
        stage.line(tint_k, *ring[: steps // 2 + 1], weight=1.0)
    hx = _clamp(cx - radius * 0.42, 2.0, 98.0)
    hy = _clamp_row(cy - radius * 0.42, 1.5)
    stage.line("W", (hx, hy), (hx + 0.4, hy), weight=1.0)


def _bubble_pop_burst(stage, cx, cy, base_r, progress, fade, time):
    if fade <= 0.06:
        return
    large = stage.grid.size >= 45
    # 破裂初期呈现断裂的虹彩泡膜弧段与爆散水环，随后四散为水光圆滴与樱粉星芒。
    if progress < 0.50:
        shard_w = fade * (1.0 - progress / 0.50)
        r_now = base_r * (0.94 + 0.24 * progress)
        shard_specs = (
            (-2.6, -1.9, "g", "u", "W"),
            (-1.3, -0.6, "x", "p", "h"),
            (-0.1, 0.5, "U", "V", "l"),
            (0.9, 1.5, "g", "u", "w"),
            (2.0, 2.6, "x", "p", "W"),
            (2.8, 3.3, "U", "V", "v"),
        )
        for a0, a1, edge_k, outer_k, inner_k in shard_specs:
            pts = [
                (
                    _clamp(cx + r_now * cos(a0 + (a1 - a0) * i / 4), 3.0, 97.0),
                    _clamp_row(cy + r_now * sin(a0 + (a1 - a0) * i / 4), 3.5),
                )
                for i in range(5)
            ]
            if large:
                stage.line(edge_k, *pts, weight=max(1.3, 2.8 * shard_w))
            stage.line(outer_k, *pts, weight=max(1.0, 2.0 * shard_w))
            if large:
                stage.line(inner_k, *pts[1:-1], weight=1.0)

    ray_count = 12 if large else 8
    for idx in range(ray_count):
        theta = idx * tau / ray_count + 0.18 + (0.14 if idx % 2 else -0.10)
        dist_r = base_r * (0.64 + 0.54 * smooth(progress)) + (idx % 3) * 3.6 * progress
        dx = _clamp(cx + dist_r * cos(theta), 4.0, 96.0)
        dy = _clamp_row(cy + dist_r * sin(theta) + 8.0 * progress * progress, 4.5)
        if idx % 2 == 0:
            rad = (2.4 - 1.0 * progress) * fade
            if rad >= 0.6:
                stage.oval("g" if large else "u", dx, dy, rad + 0.45, rad + 0.45)
                stage.oval("u" if idx % 4 == 0 else "p", dx, dy, rad, rad)
                if large and progress < 0.78:
                    stage.line("W", (dx - 0.4, dy - 0.5), (dx - 0.4, dy - 0.5), weight=1.0)
        else:
            star_r = (3.8 if idx % 3 == 1 else 2.9) * fade * (1.0 - 0.25 * progress)
            if star_r >= 0.75:
                if idx % 3 == 1:
                    stage.spark(dx, dy, star_r)
                else:
                    arm = star_r * 1.05
                    stage.line(
                        "r" if large else "p",
                        (_clamp(dx - arm, 3.0, 97.0), dy),
                        (_clamp(dx + arm, 3.0, 97.0), dy),
                        weight=1.5 if large else 1.1,
                    )
                    stage.line(
                        "r" if large else "p",
                        (dx, _clamp_row(dy - arm, 3.5)),
                        (dx, _clamp_row(dy + arm, 3.5)),
                        weight=1.5 if large else 1.1,
                    )
                    stage.line("W", (dx, dy), (dx, dy), weight=1.0)

    if progress < 0.86:
        for idx, (ox, oy, mr) in enumerate(
            ((-30.0, -24.0, 3.3), (31.0, -19.0, 2.9), (-34.0, 10.0, 2.5), (34.0, 16.0, 2.4))
        ):
            bx = _clamp(cx + ox * (0.76 + 0.36 * progress) + 2.0 * sin(time / 220.0 + idx), 5.0, 95.0)
            by = _clamp_row(cy + oy * (0.76 + 0.30 * progress) - 5.0 * progress, 5.5)
            _mini_bubble(stage, bx, by, mr * fade, variant=idx)


def _bubble_float_in(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0:
        return Image.new("RGBA", (grid.size, grid.size)), 0, (), (0, 0)
    if time >= PORTAL_RESTING_START_MS["bubble_float_in"]:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    backdrop = Stage(grid)
    front = Stage(grid)

    # 40 至 1880 ms 远景乘泡泡沿 S 形弧线飘近，1880 至 2560 ms 戳破落地缓冲，2560 ms 后拍裙站稳。
    in_bubble = time < 2060
    in_air = time < 2240
    squash = 0.0
    poke_w = 0.0

    if time < 1880:
        s = (time - 40) / 1840.0
        su = smooth(s)
        scale = 0.30 + 0.62 * su
        center = 50.0 + (-17.0 * cos(pi * s) + 17.5 * sin(pi * s)) * (1.0 - su)
        body_angle = 7.5 * sin(1.5 * pi * s - 0.45) * (1.0 - smooth((time - 1680) / 280.0))
        raw_bottom = 45.0 + 49.5 * (0.28 * s + 0.72 * su)
        min_bottom = 96.5 * scale + 5.2 + 2.5 * abs(body_angle) / 7.5
        bottom = min(100.0, max(raw_bottom, min_bottom))
        lift = pixel(grid.size * (0.068 + 0.018 * sin(pi * s)))
        air_w = 1.0
    elif time < 2060:
        p_poke = smooth((time - 1880) / 180.0)
        scale = 0.92
        center = 50.0
        bottom = 94.5
        body_angle = 2.0 * sin(pi * p_poke)
        lift = pixel(grid.size * (0.068 + 0.012 * sin(pi * p_poke)))
        air_w = 1.0
        poke_w = p_poke
    elif time < 2240:
        p_drop = smooth((time - 2060) / 180.0)
        scale = 0.92 + 0.08 * p_drop
        center = 50.0
        bottom = 94.5 + 5.5 * p_drop
        body_angle = 0.0
        lift = pixel(grid.size * (0.068 * (1.0 - p_drop) + 0.022 * sin(pi * p_drop)))
        air_w = 1.0 - p_drop
    else:
        scale = 1.0
        center = 50.0
        bottom = 100.0
        body_angle = 0.0
        lift = 0
        air_w = 0.0
        squash = 0.08 * _arc(time, 2240, 260)

    pat_w = _window(time, 2560, 180, 3260, 200)
    wink_w = _window(time, 3360, 140, 3620, 180)
    pat_osc = sin((time - 2560) * tau / 360.0) * pat_w
    land_crouch = 0.34 * _arc(time, 2240, 240)
    pop_startle = _arc(time, 2060, 220)
    bob = 0.22 * air_w + 0.20 * abs(pat_osc) + 0.28 * pop_startle
    body_shift = 3.8 * land_crouch - 2.0 * bob

    # 泡泡半径随透视缩放同步放大，并在靠近画布边界时留出完整轮廓边距。
    bubble_cx = center
    bubble_cy = bottom - 47.5 * scale
    wobble = sin(time * tau / 920.0)
    base_br = _blend(20.5, 45.2, _clamp((scale - 0.30) / 0.62, 0.0, 1.0))
    max_rx = min(bubble_cx - 3.5, 96.5 - bubble_cx)
    max_ry = min(bubble_cy - 4.2, 96.2 - bubble_cy)
    bubble_rx = min(max_rx, base_br * (1.0 + 0.028 * wobble + 0.03 * poke_w))
    bubble_ry = min(max_ry, base_br * (1.0 - 0.028 * wobble - 0.015 * poke_w))

    if in_bubble:
        _soap_bubble_back(backdrop, bubble_cx, bubble_cy, bubble_rx, bubble_ry, time, poke=poke_w)
        # 伴随轨迹在后方轻飘 3 颗迷你虹彩泡泡，增强远景飘落的空间纵深。
        mini_fade = _window(time, 40, 140, 1860, 200)
        if mini_fade > 0.12:
            for idx, (ox, oy, base_mr) in enumerate(((-26.0, -18.0, 3.8), (27.0, -14.0, 3.2), (-23.0, 17.0, 2.7))):
                drift = sin(time * tau / (1180.0 + idx * 240.0) + idx * 1.9)
                scale_m = 0.72 + 0.42 * scale
                mx = bubble_cx + ox * scale_m + 3.0 * drift
                my = bubble_cy + oy * scale_m - 2.6 * cos(time * tau / 1320.0 + idx)
                if (
                    5.0 <= mx <= 95.0
                    and 5.0 <= my <= 93.0
                    and hypot((mx - bubble_cx) / max(1.0, bubble_rx), (my - bubble_cy) / max(1.0, bubble_ry)) > 1.06
                ):
                    _mini_bubble(
                        backdrop if idx == 2 else front, mx, my, base_mr * mini_fade * (0.75 + 0.32 * scale), idx
                    )

    picture = backdrop.image()

    curious = _window(time, 120, 220, 1740, 180)
    look_sweep = sin((time - 160) * tau / 1280.0) * curious
    kick = sin((time - 40) * tau / 760.0) * air_w
    pose_actor = replace(
        pose,
        gesture="bubble_float_in",
        face=replace(
            pose.face,
            gaze=_blend(pose.face.gaze, 0.62 * look_sweep + 0.35 * poke_w, max(curious, poke_w)),
            lean=_blend(pose.face.lean, 0.28 * look_sweep - 0.24 * wink_w, max(curious, wink_w)),
            lift=_blend(
                pose.face.lift, 0.25 * air_w + 0.22 * pop_startle + 0.18 * pat_w, max(air_w, pop_startle, pat_w)
            ),
        ),
        crouch=land_crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.15 * air_w + 1.35 * pop_startle + 0.22 * pat_w,
        ribbon_lift=0.95 * air_w + 1.10 * pop_startle + 0.20 * pat_w,
        hair_swing=-0.52 * look_sweep - 0.48 * pat_osc,
        ribbon_swing=-0.46 * look_sweep - 0.40 * pat_osc,
        hem_swing=0.38 * look_sweep + 0.78 * pat_osc,
        right_step=-0.048 * air_w + 0.036 * kick,
        left_step=0.048 * air_w - 0.036 * kick,
        right_lift=0.036 * air_w + 0.022 * max(0.0, kick),
        left_lift=0.036 * air_w + 0.022 * max(0.0, -kick),
    )

    pivot = (center, bottom - 46.0 * scale)
    actor, overflow, soles = front.actor(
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
            center=front.point(*pivot),
            fillcolor=(0, 0, 0, 0),
        )
        _clip_ground(actor, grid)
    picture.alpha_composite(actor)

    # 双臂随身体缩放、弹性压扁与倾角共轴旋转，确保远景挥手与近景戳破泡泡自然衔接。
    sx = 1.0 + squash
    sy = 1.0 - squash * 0.88

    def body_pt(dx, dy_from_bottom):
        ux = center + dx * scale * sx
        uy = bottom - dy_from_bottom * scale * sy
        return _rotate_ccw((ux, uy), pivot, body_angle)

    arm_blend = _window(time, 40, 80, 3560, 260)
    wave_osc = sin((time - 120) * tau / 460.0) * curious
    drop_open = _window(time, 2040, 80, 2320, 200)
    sleeves = Stage(grid)
    hands = Stage(grid)

    for sign in (-1, 1):
        shoulder = body_pt(sign * 12.2, 38.0 - body_shift)
        rest = body_pt(sign * 19.0, 25.5 - body_shift)
        if sign > 0:
            float_pt = body_pt(25.8 + 2.2 * wave_osc, 46.5 + 1.6 * abs(wave_osc) - body_shift)
            poke_pt = body_pt(28.5, 45.5 - body_shift)
            open_pt = body_pt(26.5, 44.5 - body_shift)
            pat_pt = body_pt(19.6 + 2.2 * abs(pat_osc), 28.5 + 1.6 * pat_osc - body_shift)
            wink_pt = body_pt(25.2, 46.0 - body_shift)
        else:
            float_pt = body_pt(-21.2 - 1.2 * wave_osc, 32.5 - body_shift)
            poke_pt = body_pt(-14.5, 34.0 - body_shift)
            open_pt = body_pt(-26.5, 44.5 - body_shift)
            pat_pt = body_pt(-19.6 - 2.2 * abs(pat_osc), 28.5 - 1.6 * pat_osc - body_shift)
            wink_pt = body_pt(-18.2, 26.8 - body_shift)

        target = float_pt
        target = (_blend(target[0], poke_pt[0], poke_w), _blend(target[1], poke_pt[1], poke_w))
        target = (_blend(target[0], open_pt[0], drop_open), _blend(target[1], open_pt[1], drop_open))
        target = (_blend(target[0], pat_pt[0], pat_w), _blend(target[1], pat_pt[1], pat_w))
        target = (_blend(target[0], wink_pt[0], wink_w), _blend(target[1], wink_pt[1], wink_w))
        if not in_air and drop_open < 0.05 and pat_w < 0.05 and wink_w < 0.05:
            target = rest
        wrist = _safe_wrist(
            shoulder,
            (_blend(rest[0], target[0], arm_blend), _blend(rest[1], target[1], arm_blend)),
            scale=scale,
            max_reach=17.0,
        )
        if grid.size * scale >= 12:
            sleeves.sleeve(shoulder, wrist, sign, scale=scale, folded=sign < 0 and poke_w > 0.5)
        else:
            sleeves.line("P", shoulder, wrist, weight=1.0)
        _draw_hand(hands, wrist, sign, scale=scale)

    picture.alpha_composite(sleeves.image())
    picture.alpha_composite(hands.image())

    if in_bubble:
        _soap_bubble_front(front, bubble_cx, bubble_cy, bubble_rx, bubble_ry, time, poke=poke_w)
    elif 2060 <= time < 2680:
        pop_p = (time - 2060) / 620.0
        pop_fade = _window(time, 2060, 40, 2400, 260)
        _bubble_pop_burst(front, 50.0, 50.0, 44.0, pop_p, pop_fade, time)

    # 落地拍裙阶段点缀少量缓缓升散的樱粉与淡蓝星点，衔接泡泡破裂后的余韵。
    if 2520 <= time < 3580:
        after_w = _window(time, 2520, 140, 3260, 300)
        if after_w > 0.14:
            for idx, (col, row, phase) in enumerate(((16.0, 70.0, 0.0), (84.0, 68.0, 1.5), (82.0, 28.0, 3.0))):
                drift_p = ((time - 2520) / 1060.0 + idx * 0.25) % 1.0
                twinkle = after_w * min(1.0, drift_p * 4.0, (1.0 - drift_p) * 4.0)
                if twinkle > 0.2:
                    sx_p = _clamp(col + 2.5 * sin(tau * drift_p + phase), 4.0, 96.0)
                    sy_p = _clamp_row(row - 16.0 * drift_p, 4.0)
                    if idx == 2:
                        front.spark(sx_p, sy_p, 2.5 * twinkle)
                    else:
                        _mini_bubble(front, sx_p, sy_p, 2.1 * twinkle, variant=idx)

    picture.alpha_composite(front.image())
    _clip_ground(picture, grid)
    return picture, overflow, () if lift or in_air else soles, (0, -lift)


def _spinning_closed_grimoire(stage, cx, cy, scale, angle, glow):
    if scale < 0.08:
        return
    large = stage.grid.size >= 45
    ca, sa = cos(angle), sin(angle)
    hw = 8.4 * scale
    hh = 9.8 * scale

    def pt(lx, ly):
        return (
            _clamp(cx + lx * ca - ly * sa, 3.0, 97.0),
            _clamp_row(cy + lx * sa + ly * ca, 3.0),
        )

    pad = 1.2 * scale
    stage.fill("#", pt(-hw - pad, -hh - pad), pt(hw + pad, -hh - pad), pt(hw + pad, hh + pad), pt(-hw - pad, hh + pad))
    stage.fill("U", pt(-hw, -hh), pt(hw, -hh), pt(hw, hh), pt(-hw, hh))
    stage.fill(
        "V", pt(-hw * 0.56, -hh * 0.85), pt(hw * 0.84, -hh * 0.85), pt(hw * 0.84, hh * 0.85), pt(-hw * 0.56, hh * 0.85)
    )
    # 书脊采用琥珀金边并保留浅黄书页侧边，旋转缩小时仍保持清晰辨识度。
    stage.line("O", pt(-hw * 0.80, -hh * 0.86), pt(-hw * 0.80, hh * 0.86), weight=max(1.1, 2.4 * scale))
    stage.line("G", pt(-hw * 0.78, -hh * 0.62), pt(-hw * 0.78, hh * 0.62), weight=max(0.9, 1.3 * scale))
    stage.line("Y", pt(hw * 0.90, -hh * 0.78), pt(hw * 0.90, hh * 0.78), weight=max(1.0, 1.8 * scale))
    if large and scale > 0.30:
        for sy in (-1, 1):
            stage.line(
                "G",
                pt(hw * 0.36, sy * hh * 0.80),
                pt(hw * 0.78, sy * hh * 0.80),
                pt(hw * 0.78, sy * hh * 0.42),
                weight=max(0.9, 1.4 * scale),
            )
    star_r = max(1.1, 3.6 * scale)
    stage.line("O", pt(hw * 0.14 - star_r, 0.0), pt(hw * 0.14 + star_r, 0.0), weight=max(1.1, 2.2 * scale))
    stage.line("O", pt(hw * 0.14, -star_r), pt(hw * 0.14, star_r), weight=max(1.1, 2.2 * scale))
    stage.line(
        "G", pt(hw * 0.14 - star_r * 0.85, 0.0), pt(hw * 0.14 + star_r * 0.85, 0.0), weight=max(1.0, 1.5 * scale)
    )
    stage.line("G", pt(hw * 0.14, -star_r * 0.85), pt(hw * 0.14, star_r * 0.85), weight=max(1.0, 1.5 * scale))
    if glow > 0.20:
        stage.line("W", pt(hw * 0.14, 0.0), pt(hw * 0.14, 0.0), weight=max(1.0, 1.3 * scale))


def _vanish_cross_star(stage, cx, cy, progress, pink=False):
    # 消散星芒在进度区间内始终保持核心像素可见，避免极小画布在退场截止帧前提前变空。
    if progress < 0.0 or progress > 1.0:
        return
    pulse = sin(pi * min(1.0, progress * 1.15)) if progress < 0.45 else max(0.0, 1.0 - (progress - 0.45) / 0.55)
    strength = max(0.08, pulse)
    large = stage.grid.size >= 44
    span = (24.0 if large else 17.0) * strength
    diag = span * 0.48
    cx = _clamp(cx, 4.0, 96.0)
    cy = _clamp_row(cy, 4.0)

    if span >= 1.8:
        outer_k = "O" if not pink else "r"
        mid_k = "G" if not pink else "p"
        for dx, dy in ((span, 0.0), (0.0, span)):
            stage.line(
                outer_k,
                (_clamp(cx - dx, 2.5, 97.5), _clamp_row(cy - dy, 2.0)),
                (_clamp(cx + dx, 2.5, 97.5), _clamp_row(cy + dy, 2.0)),
                weight=max(1.2, 3.2 * strength),
            )
            stage.line(
                mid_k,
                (_clamp(cx - dx * 0.84, 2.5, 97.5), _clamp_row(cy - dy * 0.84, 2.0)),
                (_clamp(cx + dx * 0.84, 2.5, 97.5), _clamp_row(cy + dy * 0.84, 2.0)),
                weight=max(1.0, 1.9 * strength),
            )
            if large or strength > 0.45:
                stage.line(
                    "W",
                    (_clamp(cx - dx * 0.56, 2.5, 97.5), _clamp_row(cy - dy * 0.56, 2.0)),
                    (_clamp(cx + dx * 0.56, 2.5, 97.5), _clamp_row(cy + dy * 0.56, 2.0)),
                    weight=1.0,
                )
        diag_k = "G" if pink else "l"
        for sx, sy in ((-1, -1), (-1, 1)):
            stage.line(
                diag_k,
                (_clamp(cx + sx * diag, 2.5, 97.5), _clamp_row(cy + sy * diag, 2.0)),
                (_clamp(cx - sx * diag, 2.5, 97.5), _clamp_row(cy - sy * diag, 2.0)),
                weight=max(0.9, 1.5 * strength),
            )

    if strength > 0.22:
        orbit_r = 6.5 + 17.0 * smooth(progress)
        count = 6 if (large and pink) else 4
        for idx in range(count):
            theta = idx * tau / count + progress * 1.1 + (0.4 if pink else 0.0)
            mx = _clamp(cx + orbit_r * cos(theta), 3.0, 97.0)
            my = _clamp_row(cy + orbit_r * sin(theta), 3.0)
            if pink and idx % 2 == 1:
                stage.oval("r", mx, my, max(0.8, 1.6 * strength), max(0.8, 1.6 * strength))
                stage.oval("p", mx, my, max(0.5, 1.1 * strength), max(0.5, 1.1 * strength))
                stage.line("W", (mx, my), (mx, my), weight=1.0)
            else:
                stage.spark(mx, my, max(1.0, 2.8 * strength))

    stage.spark(cx, cy, max(1.0, 6.8 * strength))
    stage.line("W", (cx, cy), (cx, cy), weight=1.0)


def _book_portal_out(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)
    if time >= PORTAL_EMPTY_START_MS["book_portal_out"]:
        return Image.new("RGBA", (grid.size, grid.size)), 0, (), (0, 0)

    backdrop = Stage(grid)
    front = Stage(grid)

    # 魔法书在 40 至 780 ms 间先浮现于左侧脚边清晰展开，随后随小可跃起滑移至中央托起传送光门。
    book_enter = smooth((time - 40) / 300.0)
    book_center = smooth((time - 780) / 300.0)
    book_open = smooth((time - 160) / 380.0) * (1.0 - smooth((time - 1840) / 320.0))
    book_cx = _blend(27.5, 50.0, book_center)
    book_cy = _blend(82.5, 84.5, book_center) + 1.1 * sin(time * tau / 880.0) * book_enter
    close_swell = 1.0 + 0.24 * smooth((time - 1840) / 320.0) if time >= 1840 else 1.0
    book_scale = book_enter * _blend(0.76, 1.0, book_center) * close_swell
    burst = _arc(time, 1480, 560)
    ring_w = _window(time, 220, 340, 1780, 340)
    beam_w = _window(time, 640, 360, 1680, 340)
    spin = (time - 220) * tau / 1320.0 + 2.4 * smooth((time - 1360) / 520.0)
    ring_rx = (28.0 + 5.5 * burst) * ring_w
    ring_ry = (7.4 + 2.2 * burst) * ring_w
    ring_cx = _blend(48.0, 50.0, book_center)
    ring_y = book_cy - 6.6

    if time < 340:
        intro_glint = _arc(time, 40, 300)
        if intro_glint > 0.08:
            backdrop.spark(book_cx, book_cy, 6.6 * intro_glint)

    if ring_w > 0.08:
        _magic_circle_half(backdrop, ring_cx, ring_y, ring_rx, ring_ry, spin, ring_w, front=False)
    if beam_w > 0.08:
        beam_h = (58.0 + 12.0 * burst) * beam_w
        _portal_beam(backdrop, 50.0, 77.5, 16.5 * beam_w, beam_h, beam_w, burst, time)
    # 挥手与起跳阶段将魔法书绘于前景以避免被裙摆遮挡，腾空后由背景层绘制以配合跃入裁切。
    book_in_front = time < 1040
    if 40 <= time < 2160 and book_scale > 0.08 and not book_in_front:
        flip = ((time - 320) / 400.0) if 320 < time < 720 else 0.0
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

    if time < 1840:
        # 40 至 840 ms 微笑挥手告别，840 至 1840 ms 蓄力轻跃并透视缩小隐没入书页光门。
        prep = 0.54 * _arc(time, 820, 180)
        leap_arc = _arc(time, 960, 480)
        if time < PORTAL_SCALING_START_MS["book_portal_out"]:
            scale = 1.0
            bottom = 100.0
            lift = 0
            dive_p = 0.0
            body_angle = 0.0
        else:
            lin = (time - 960) / 880.0
            dive_p = 0.32 * lin + 0.68 * smooth(lin)
            scale = 1.0 - 0.64 * dive_p
            rise_p = smooth((time - 960) / 260.0)
            plunge_p = smooth((time - 1220) / 620.0)
            body_angle = 4.8 * leap_arc * (1.0 - smooth((time - 1180) / 260.0))
            raw_bottom = _blend(_blend(100.0, 86.0, rise_p), 116.0, plunge_p)
            min_safe_bottom = 96.5 * scale + 3.5 + 1.8 * abs(body_angle) / 5.0
            bottom = max(raw_bottom, min_safe_bottom) if time < 1300 else raw_bottom
            lift = pixel(grid.size * 0.092 * leap_arc) if time < 1440 else 0

        wave_w = _window(time, 40, 140, 720, 160)
        wave_osc = sin((time - 80) * tau / 340.0) * wave_w
        bob = 0.44 * leap_arc + 0.12 * wave_w
        body_shift = 3.8 * prep - 2.0 * bob
        in_dive = time >= 960
        pose_actor = replace(
            pose,
            gesture="book_portal_out",
            face=replace(
                pose.face,
                lean=_blend(pose.face.lean, -0.22 * wave_w + 0.16 * wave_osc, wave_w),
                lift=_blend(pose.face.lift, 0.24 * leap_arc + 0.12 * wave_w, max(leap_arc, wave_w)),
            ),
            crouch=prep,
            bob=bob,
            hair_lift=pose.hair_lift + 1.75 * leap_arc + 1.25 * dive_p,
            ribbon_lift=1.35 * leap_arc + 1.05 * dive_p,
            hair_swing=-0.42 * wave_osc - 0.55 * leap_arc,
            ribbon_swing=-0.36 * wave_osc - 0.48 * leap_arc,
            hem_swing=0.45 * wave_osc + 0.62 * leap_arc,
            right_step=-0.052 * leap_arc,
            left_step=0.052 * leap_arc,
            right_lift=0.046 * max(leap_arc, dive_p * 0.6),
            left_lift=0.036 * max(leap_arc, dive_p * 0.6),
        )
        pivot = (50.0, bottom - 46.0 * scale)
        actor, overflow, soles = front.actor(paint, pose_actor, center=50.0, bottom=bottom, scale=scale)
        if abs(body_angle) > 0.25:
            actor = actor.rotate(
                body_angle,
                resample=Image.Resampling.NEAREST,
                center=front.point(*pivot),
                fillcolor=(0, 0, 0, 0),
            )
            _clip_ground(actor, grid)

        sleeves = Stage(grid)
        hands = Stage(grid)
        arm_blend = _window(time, 40, 100, 1840, 100)
        leap_open = _window(time, 940, 160, 1300, 180)
        tuck_w = smooth((time - 1300) / 300.0) if time >= 1300 else 0.0
        for sign in (-1, 1):
            shoulder = _rotate_ccw(
                (50.0 + sign * 12.2 * scale, bottom - (38.0 - body_shift) * scale), pivot, body_angle
            )
            rest = _rotate_ccw((50.0 + sign * 19.0 * scale, bottom - (25.5 - body_shift) * scale), pivot, body_angle)
            if sign > 0:
                wave_pt = (
                    50.0 + (26.5 + 2.2 * wave_osc) * scale,
                    bottom - (46.5 + 1.6 * abs(wave_osc) - body_shift) * scale,
                )
            else:
                wave_pt = (50.0 - 18.8 * scale, bottom - (27.2 - body_shift) * scale)
            prep_pt = (50.0 + sign * 21.4 * scale, bottom - (25.0 - body_shift) * scale)
            leap_pt = (
                50.0 + sign * (24.0 + 1.5 * leap_arc) * scale,
                bottom - (47.5 + (2.8 if sign > 0 else 1.4) * leap_arc - body_shift) * scale,
            )
            tuck_pt = (50.0 + sign * 12.8 * scale, bottom - (34.0 - body_shift) * scale)

            raw = wave_pt
            raw = (_blend(raw[0], prep_pt[0], prep), _blend(raw[1], prep_pt[1], prep))
            raw = (_blend(raw[0], leap_pt[0], leap_open), _blend(raw[1], leap_pt[1], leap_open))
            raw = (_blend(raw[0], tuck_pt[0], tuck_w), _blend(raw[1], tuck_pt[1], tuck_w))
            target = _rotate_ccw(raw, pivot, body_angle)
            wrist = _safe_wrist(
                shoulder,
                (_blend(rest[0], target[0], arm_blend), _blend(rest[1], target[1], arm_blend)),
                scale=scale,
                max_reach=17.0,
            )
            if grid.size * scale >= 12:
                sleeves.sleeve(shoulder, wrist, sign, scale=scale, folded=tuck_w > 0.55)
            else:
                sleeves.line("P", shoulder, wrist, weight=1.0)
            _draw_hand(hands, wrist, sign, scale=scale)
        actor.alpha_composite(sleeves.image())
        actor.alpha_composite(hands.image())

        # 跃入书页阶段沿书页上沿平滑裁切小可下半身，呈现没入传送光门的遮挡关系。
        if time >= 1220:
            clip_stage = Stage(grid)
            close_clip = smooth((time - 1220) / 180.0)
            cut_y = _blend(100.0, 77.5, close_clip)
            clip_stage.fill("W", (0.0, 0.0), (100.0, 0.0), (100.0, cut_y), (0.0, cut_y))
            clip_mask = clip_stage.image().getchannel("A")
            actor = Image.composite(actor, Image.new("RGBA", actor.size), clip_mask)

        picture.alpha_composite(actor)
        if in_dive:
            soles = ()

    if book_in_front and book_scale > 0.08:
        flip = ((time - 320) / 400.0) if 320 < time < 720 else 0.0
        _portal_grimoire(
            front,
            book_cx,
            book_cy,
            book_open,
            book_scale,
            max(0.45 * ring_w, burst),
            time,
            flip=flip,
        )

    if ring_w > 0.08:
        _magic_circle_half(front, ring_cx, ring_y, ring_rx, ring_ry, spin, ring_w, front=True)

    # 没入书页瞬间激起金色星芒光环与门沿闪光。
    if burst > 0.08:
        shock_r = 14.0 + 24.0 * smooth((time - 1480) / 560.0)
        shock_pts = [
            (
                _clamp(50.0 + shock_r * cos(tau * step / 20), 2.5, 97.5),
                _clamp_row(76.5 + shock_r * 0.28 * sin(tau * step / 20), 2.0),
            )
            for step in range(21)
        ]
        front.line("G" if burst > 0.45 else "l", *shock_pts, weight=max(1.0, 2.3 * burst))
        if grid.size >= 45:
            front.line("W", (38.0, 76.5), (62.0, 76.5), weight=max(0.9, 1.6 * burst))
        spark_n = 6 if grid.size >= 40 else 4
        for idx in range(spark_n):
            theta = idx * tau / spark_n + time / 300.0
            r_s = 11.0 + 23.0 * smooth((time - 1480) / 560.0)
            sx = _clamp(50.0 + r_s * cos(theta), 3.5, 96.5)
            sy = _clamp_row(72.0 - 20.0 * burst + 10.0 * sin(theta), 4.0)
            front.spark(sx, sy, 3.0 * burst)

    # 合书瞬间迸出金星与轻舞紫蝶，随后魔法书旋转缩小化作金色十字星芒渐隐。
    if 2040 <= time < 2700:
        snap_p = _arc(time, 2040, 340)
        if snap_p > 0.08:
            front.spark(50.0, 78.0, 8.2 * snap_p)
        bf_w = _window(time, 2080, 120, 2480, 200)
        if bf_w > 0.14:
            bf_p = (time - 2080) / 580.0
            _butterfly(
                front,
                _clamp(58.0 + 20.0 * bf_p, 8.0, 92.0),
                _clamp_row(74.0 - 36.0 * bf_p, 6.0),
                time,
                0.92 * bf_w,
                sakura=False,
            )

    if 2160 <= time < 2740:
        rise_u = smooth((time - 2160) / 280.0)
        shrink_u = smooth((time - 2420) / 300.0)
        s_book = (1.0 + 0.12 * rise_u) * (1.0 - shrink_u)
        cy_book = _blend(84.5, 56.0, smooth((time - 2160) / 520.0))
        ang_book = 1.4 * tau * smooth((time - 2160) / 560.0)
        _spinning_closed_grimoire(front, 50.0, cy_book, s_book, ang_book, glow=0.45 + 0.55 * shrink_u)
        orbit_w = smooth((time - 2200) / 140.0) * s_book
        if orbit_w > 0.20:
            for idx in range(3):
                theta = ang_book + idx * tau / 3
                orbit = (12.0 * s_book + 5.0) * (0.55 + 0.45 * smooth((time - 2200) / 180.0))
                front.spark(
                    _clamp(50.0 + orbit * cos(theta), 4.0, 96.0),
                    _clamp_row(cy_book + orbit * 0.72 * sin(theta), 4.0),
                    2.3 * orbit_w,
                )

    if time >= 2620:
        star_p = _clamp((time - 2620) / 440.0, 0.0, 1.0)
        _vanish_cross_star(front, 50.0, 56.0, star_p, pink=False)

    picture.alpha_composite(front.image())
    _clip_ground(picture, grid)
    return picture, overflow, () if lift else soles, (0, -lift)


def _draw_sakura_drop_stage(stage, cx, cy, rx, ry, teardrop=0.0):
    if rx < 0.7 or ry < 0.7:
        return
    cx = _clamp(cx, 3.0, 97.0)
    cy = _clamp_row(cy, 2.5)
    px_r = rx * stage.scale
    if px_r < 1.8:
        stage.oval("x", cx, cy, rx + 0.4, ry + 0.4)
        stage.oval("p", cx, cy, rx, ry)
        stage.line("W", (cx - 0.3, cy - 0.4), (cx - 0.3, cy - 0.4), weight=1.0)
        return
    steps = 16 if stage.grid.size >= 45 else 10

    def drop_poly(sx_r, sy_r):
        pts = []
        for i in range(steps):
            theta = tau * i / steps
            ct, st = cos(theta), sin(theta)
            pinch = (1.0 - 0.42 * teardrop * max(0.0, -st)) if st < 0 else 1.0
            stretch = (1.0 + 0.34 * teardrop * max(0.0, -st)) if st < 0 else 1.0
            pts.append((_clamp(cx + sx_r * pinch * ct, 2.0, 98.0), _clamp_row(cy + sy_r * stretch * st, 1.5)))
        return pts

    pad = max(0.6, min(1.3, rx * 0.14))
    stage.fill("#", *drop_poly(rx + pad, ry + pad))
    stage.fill("x", *drop_poly(rx + pad * 0.45, ry + pad * 0.45))
    stage.fill("p", *drop_poly(rx, ry))
    stage.fill("P", *drop_poly(rx * 0.80, ry * 0.76))
    stage.oval("h", cx - rx * 0.16, cy - ry * 0.18, rx * 0.48, ry * 0.44)
    if px_r >= 3.5:
        stage.oval("l", cx + rx * 0.18, cy + ry * 0.28, rx * 0.34, ry * 0.24)
    stage.oval("W", cx - rx * 0.28, cy - ry * 0.28, max(0.5, rx * 0.22), max(0.5, ry * 0.20))


def _puddle_gather_indexed(grid, time) -> Image.Image:
    size = grid.size
    ground = grid.ground
    cx = grid.axis2 / 2.0
    out = Image.new("L", (size, size), 0)
    dst = out.load()

    phase = (time - 720) / 1120.0
    gather = smooth((time - 1720) / 760.0)
    rx_0 = max(4.0, size * 0.415)
    ry_0 = max(2.0, size * 0.088)
    rx = _blend(rx_0, max(2.2, size * 0.095), gather)
    ry = _blend(ry_0, max(2.5, size * 0.105), gather)
    cy = ground - ry + 0.35

    # 波纹自外向中心持续收拢，驱动樱粉液面与漂浮发饰平滑聚拢成一颗大水珠。
    in_cycle = ((time - 1720) / 560.0) % 1.0
    ripple_r1 = 0.88 - 0.76 * in_cycle
    ripple_r2 = 0.88 - 0.76 * ((in_cycle + 0.5) % 1.0)
    rip_show = 1.0 - smooth((gather - 0.65) / 0.35)
    lobe_amp = 0.045 * (1.0 - gather)

    y_min = max(0, int(cy - ry - 2))
    x_min = max(1, int(cx - rx - 3))
    x_max = min(size - 2, int(cx + rx + 3))
    puddle_mask: set[tuple[int, int]] = set()
    for row in range(y_min, ground + 1):
        ny = (row - cy) / max(1.0, ry)
        ny_eff = ny * (_blend(0.90, 0.96, gather) if ny > 0 else _blend(1.08, 1.02, gather))
        for col in range(x_min, x_max + 1):
            nx = (col - cx) / max(1.0, rx)
            end_fade = max(0.0, 1.0 - nx * nx)
            lobe = lobe_amp * sin(2.0 * pi * nx + phase * tau) * end_fade
            exp_x = _blend(2.15, 2.0, gather)
            dist_edge = (abs(nx) ** exp_x + abs(ny_eff) ** 2.0) ** _blend(0.48, 0.50, gather) - lobe
            if dist_edge <= 1.0:
                puddle_mask.add((col, row))

    # 两侧卫星小液滴在 1720 至 2020 ms 间滑回主液面合并。
    sat_mask: set[tuple[int, int]] = set()
    sat_pull = 1.0 - smooth((time - 1720) / 300.0)
    if sat_pull > 0.12 and size >= 44:
        sat_specs = (
            (-rx - size * 0.038 * sat_pull, 0.8, max(1.2, size * 0.028 * sat_pull), max(0.9, size * 0.017 * sat_pull)),
            (rx + size * 0.036 * sat_pull, 0.4, max(1.0, size * 0.024 * sat_pull), max(0.8, size * 0.015 * sat_pull)),
        )
        for ox, oy_off, drx, dry in sat_specs:
            scx = cx + ox
            scy = ground - dry - oy_off * (size / 100.0)
            for row in range(max(0, int(scy - dry - 1)), ground + 1):
                for col in range(max(1, int(scx - drx - 1)), min(size - 1, int(scx + drx + 2))):
                    if hypot((col - scx) / drx, (row - scy) / dry) <= 1.0:
                        sat_mask.add((col, row))

    all_water = puddle_mask | sat_mask
    tol = 0.075 if size >= 60 else (0.11 if size >= 38 else 0.16)
    for col, row in all_water:
        is_sat = (col, row) in sat_mask
        is_edge = any((col + dx, row + dy) not in all_water for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)))
        if is_sat:
            dst[col, row] = ord(
                "#" if is_edge and row >= ground - 1 else ("x" if is_edge else ("W" if row < ground - 1 else "P"))
            )
            continue
        nx = (col - cx) / max(1.0, rx)
        ny = (row - cy) / max(1.0, ry)
        radial = hypot(nx, ny * 0.92)
        on_rip1 = rip_show > 0.1 and abs(radial - ripple_r1) < tol and row < ground - 1
        on_rip2 = rip_show > 0.1 and abs(radial - ripple_r2) < tol * 0.85 and row < ground - 1 and size >= 52
        swirl = sin(nx * 3.6 + ny * 2.4 + phase * tau)

        if is_edge:
            key = "#" if (row >= ground - 1 or ny > 0.15 or size < 42) else "x"
        elif on_rip1 or on_rip2:
            key = "W" if ny < 0.25 else "h"
        elif radial < 0.42 and ny > -0.10 and swirl > 0.18:
            key = "l" if ny < 0.28 else "v"
        elif ny < -0.24:
            key = "h"
        elif ny < 0.42:
            key = "P"
        elif ny < 0.76:
            key = "p"
        else:
            key = "d" if abs(nx) > 0.48 else "p"
        if not is_edge and -0.66 <= nx <= -0.34 and -0.36 <= ny <= -0.06 and size >= 36:
            key = "W"
        dst[col, row] = ord(key)

    # 地面外圈绘制一道向心收缩的淡粉白水纹，强化液面聚拢时的流动感。
    if 0.15 < gather < 0.96 and size >= 36:
        ring_rx = _blend(rx_0 * 0.92, rx * 1.48, gather)
        ring_ry = max(1.2, size * 0.028 * (1.0 - 0.35 * gather))
        ring_cy = ground - ring_ry * 0.8
        for step in range(28):
            theta = tau * step / 28
            rc = int(round(cx + ring_rx * cos(theta)))
            rr = int(round(ring_cy + ring_ry * sin(theta)))
            if 1 <= rc < size - 1 and 0 <= rr <= ground and dst[rc, rr] == 0:
                if step % 3 != 0:
                    dst[rc, rr] = ord("W" if sin(theta) < 0 else "p")

    # 漂浮粉白条纹大蝴蝶结与丁香小花随液面向中心滑拢并逐级缩小融入水珠。
    bob = int(round(sin(tau * phase) * (1.2 if size >= 48 else 0.0) * (1.0 - gather)))
    if gather < 0.82:
        bow_drift = smooth(gather / 0.82)
        bow_x = int(cx - rx * 0.28 * (1.0 - bow_drift))
        bow_y = int(cy - ry * _blend(0.66, 0.42, bow_drift)) + bob
        if size >= 72:
            bow_pat = (
                _PUDDLE_BOW_LARGE if gather < 0.36 else (_PUDDLE_BOW_MEDIUM if gather < 0.62 else _PUDDLE_BOW_SMALL)
            )
        elif size >= 40:
            bow_pat = _PUDDLE_BOW_MEDIUM if gather < 0.50 else _PUDDLE_BOW_SMALL
        else:
            bow_pat = _PUDDLE_BOW_SMALL
        _stamp_indexed(dst, bow_x, bow_y, bow_pat, size, ground)
    if gather < 0.48 and size >= 48:
        lilac_drift = smooth(gather / 0.48)
        lilac_pat = _PUDDLE_LILAC_LARGE if (size >= 75 and gather < 0.26) else _PUDDLE_LILAC_MEDIUM
        lx = int(cx + rx * 0.14 * (1.0 - lilac_drift))
        ly = int(cy - ry * 0.18) - bob
        _stamp_indexed(dst, lx, ly, lilac_pat, size, ground)

    return out


def _puddle_melt_out(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)
    if time >= PORTAL_EMPTY_START_MS["puddle_melt_out"]:
        return Image.new("RGBA", (grid.size, grid.size)), 0, (), (0, 0)

    backdrop = Stage(grid)
    front = Stage(grid)

    if time < 1720:
        # 40 至 720 ms 温柔微笑挥别，720 至 1720 ms 逐层液化为樱粉液洼与漂浮粉白大蝴蝶结。
        wave_w = _window(time, 40, 140, 620, 220)
        wave_osc = sin((time - 60) * tau / 340.0) * wave_w
        melt = smooth((time - 720) / 960.0) if time >= 720 else 0.0
        accent_keep = 1.0 - smooth((melt - 0.20) / 0.35) if melt > 0.20 else 1.0
        sway = sin((time - 40) * tau / 960.0) * wave_w
        bob = 0.16 * wave_w
        body_shift = -2.0 * bob
        pose_actor = replace(
            pose,
            gesture="puddle_melt_out",
            face=replace(
                pose.face,
                lean=_blend(pose.face.lean, -0.22 * wave_w + 0.14 * wave_osc, wave_w),
                lift=_blend(pose.face.lift, 0.16 * wave_w, wave_w),
                accent_level=pose.face.accent_level * accent_keep,
            ),
            bob=bob,
            hair_swing=-0.36 * sway,
            ribbon_swing=-0.32 * sway,
            hem_swing=0.38 * sway,
        )
        actor, overflow, soles = front.actor(paint, pose_actor, center=50.0, bottom=100.0, scale=1.0)

        sleeves = Stage(grid)
        hands = Stage(grid)
        arm_blend = _window(time, 40, 100, 1660, 120)
        droop = smooth(melt / 0.55) if melt > 0.0 else 0.0
        for sign in (-1, 1):
            shoulder = (50.0 + sign * 12.2, 62.0 + body_shift)
            rest = (50.0 + sign * 19.0, 74.5 + body_shift)
            if sign > 0:
                wave_pt = (50.0 + 26.5 + 2.2 * wave_osc, 53.0 - 1.5 * abs(wave_osc) + body_shift)
            else:
                wave_pt = (50.0 - 18.8, 72.5 + body_shift)
            melt_pt = (50.0 + sign * 24.5, 70.5 + body_shift)
            target = (_blend(wave_pt[0], melt_pt[0], droop), _blend(wave_pt[1], melt_pt[1], droop))
            wrist = _safe_wrist(
                shoulder,
                (_blend(rest[0], target[0], arm_blend), _blend(rest[1], target[1], arm_blend)),
                scale=1.0,
                max_reach=17.0,
            )
            sleeves.sleeve(shoulder, wrist, sign, scale=1.0, folded=False)
            _draw_hand(hands, wrist, sign, scale=1.0)
        actor.alpha_composite(sleeves.image())
        actor.alpha_composite(hands.image())

        if melt > 0.001:
            phase = (time - 720) / 1120.0
            tilt_deg = 2.4 * sin(pi * min(1.0, melt * 1.4)) * (1.0 - melt)
            melted = apply_liquid_melt(_rgba_to_indexed(actor), grid, melt, phase, tilt_deg)
            picture = _indexed_to_rgba(melted)
            soles = () if melt > 0.10 else soles
        else:
            picture = actor

        # 挥手与液化初期身侧浮起几粒晶莹樱粉小液滴，呈现液化前兆。
        drop_env = _window(time, 120, 160, 1140, 260)
        if drop_env > 0.12:
            drop_specs = (
                (16.0, 68.0, 2.8, 0.0),
                (84.0, 62.0, 2.6, 0.30),
                (13.0, 42.0, 2.3, 0.62),
                (87.0, 77.0, 2.4, 0.16),
            )
            active = drop_specs if grid.size >= 40 else drop_specs[:2]
            for idx, (bx, by, rad, off) in enumerate(active):
                dp = ((time - 120) / 960.0 + off) % 1.0
                fade = drop_env * min(1.0, dp * 4.0, (1.0 - dp) * 4.0)
                if fade <= 0.18:
                    continue
                sink = 14.0 * smooth((time - 760) / 560.0) if time > 760 else 0.0
                dx = _clamp(bx + 2.4 * sin(tau * dp + idx * 1.7), 4.0, 96.0)
                dy = _clamp_row(by - 9.0 * sin(pi * dp) + sink, 4.0)
                _draw_sakura_drop_stage(front, dx, dy, rad * fade, rad * 1.18 * fade, teardrop=0.60)

        picture.alpha_composite(front.image())
        _clip_ground(picture, grid)
        return picture, overflow, soles, (0, 0)

    if time < 2480:
        # 1720 至 2480 ms 波纹向中心收拢，粉色液面连同蝴蝶结收缩聚集为晶莹樱粉大水珠。
        picture = _indexed_to_rgba(_puddle_gather_indexed(grid, time))
        if 2040 <= time < 2480:
            pull_u = smooth((time - 2040) / 420.0)
            bead_fade = _window(time, 2040, 80, 2380, 100)
            if bead_fade > 0.14 and grid.size >= 38:
                for side in (-1, 1):
                    bx = _clamp(50.0 + side * _blend(24.0, 9.0, pull_u), 4.0, 96.0)
                    by = _clamp_row(95.0 - 2.5 * sin(pi * pull_u), 2.5)
                    _draw_sakura_drop_stage(front, bx, by, 1.8 * bead_fade, 1.4 * bead_fade, teardrop=0.2)
            glint = _arc(time, 2180, 280)
            if glint > 0.10:
                front.spark(50.0, 81.5, 4.0 * glint)
            picture.alpha_composite(front.image())
        _clip_ground(picture, grid)
        return picture, 0, (), (0, 0)

    # 2480 至 2880 ms 樱粉大水珠轻压蓄力后向上轻跳，2840 至 3200 ms 化作金粉星芒消散。
    picture = backdrop.image()
    if time < 2880:
        if time < 2580:
            sq = _arc(time, 2480, 100)
            rx = 9.8 * (1.0 + 0.18 * sq)
            ry = 10.8 * (1.0 - 0.20 * sq)
            cy = 99.0 - ry
            teardrop = 0.22 * (1.0 - sq)
            if grid.size >= 40 and sq > 0.15:
                ring_r = 12.5 + 5.0 * sq
                pts = [
                    (
                        _clamp(50.0 + ring_r * cos(tau * s / 16), 3.0, 97.0),
                        _clamp_row(95.5 + 2.2 * sin(tau * s / 16), 1.5),
                    )
                    for s in range(17)
                ]
                front.line("p", *pts, weight=1.1)
        else:
            hop_p = smooth((time - 2580) / 280.0)
            stretch = sin(pi * hop_p)
            shrink = smooth((time - 2800) / 80.0)
            rx = (9.8 - 1.6 * stretch) * (1.0 - 0.55 * shrink)
            ry = (10.8 + 2.4 * stretch) * (1.0 - 0.55 * shrink)
            cy = _blend(88.2, 50.0, hop_p)
            teardrop = 0.72 * stretch
            # 水珠上跳时在下方呈现 2 粒迅速收小的尾随樱粉小露珠，并伴随轻盈星芒。
            if hop_p < 0.88:
                trail_fade = 1.0 - smooth((hop_p - 0.45) / 0.43)
                for ox, oy, tr in ((-5.0, 15.0, 2.4), (5.5, 20.5, 1.9)):
                    _draw_sakura_drop_stage(
                        front,
                        50.0 + ox * (1.0 - 0.3 * hop_p),
                        _clamp_row(cy + oy * (0.6 + 0.6 * hop_p), 3.0),
                        tr * trail_fade,
                        tr * 1.15 * trail_fade,
                        teardrop=0.45,
                    )
                if hop_p > 0.30:
                    front.spark(
                        _clamp(50.0 + 11.0 * sin(pi * hop_p), 5.0, 95.0), _clamp_row(cy - 6.0, 4.0), 2.4 * trail_fade
                    )
        _draw_sakura_drop_stage(front, 50.0, cy, rx, ry, teardrop=teardrop)

    if time >= 2820:
        star_p = _clamp((time - 2820) / 400.0, 0.0, 1.0)
        _vanish_cross_star(front, 50.0, 50.0, star_p, pink=True)

    picture.alpha_composite(front.image())
    _clip_ground(picture, grid)
    return picture, 0, (), (0, 0)


PORTAL_STORIES: dict[str, Callable] = {
    "bubble_float_in": _bubble_float_in,
    "book_portal_out": _book_portal_out,
    "puddle_melt_out": _puddle_melt_out,
}

PORTAL_SCENE_SPECS: dict[str, dict] = {
    "bubble_float_in": {
        "duration": 4280,
        "commands": (
            (0, "gesture", "bubble_float_in", 4200),
            (360, "express", "sparkle", 1640),
            (2040, "express", "surprise", 320),
            (2400, "express", "happy", 1000),
            (3440, "express", "wink", 280),
        ),
        "entry": "empty",
        "exit": "front",
    },
    "book_portal_out": {
        "duration": 3200,
        "commands": (
            (0, "gesture", "book_portal_out", 3200),
            (80, "express", "happy", 720),
            (800, "express", "wink", 320),
            (1120, "express", "laugh", 720),
        ),
        "entry": "front",
        "exit": "empty",
    },
    "puddle_melt_out": {
        "duration": 3360,
        "commands": (
            (0, "gesture", "puddle_melt_out", 3360),
            (40, "express", "happy", 720),
            (760, "express", "bloom", 680),
        ),
        "entry": "front",
        "exit": "empty",
    },
}

PORTAL_STORY_MOMENTS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("bubble_float_in", (480, 1280, 1960, 2120, 2880)),
    ("book_portal_out", (520, 1080, 1520, 2360, 2760)),
    ("puddle_melt_out", (400, 1160, 1680, 2720, 2920)),
)

PORTAL_CUSTOM_ARMS: frozenset[str] = frozenset(("bubble_float_in", "book_portal_out", "puddle_melt_out"))

PORTAL_CUSTOM_LEGS: frozenset[str] = frozenset(("bubble_float_in", "book_portal_out", "puddle_melt_out"))

PORTAL_SCALING_END_MS: dict[str, int] = {
    "bubble_float_in": 2240,
}

PORTAL_SCALING_START_MS: dict[str, int] = {
    "book_portal_out": 960,
}

PORTAL_RESTING_START_MS: dict[str, int] = {
    "bubble_float_in": 3840,
}

PORTAL_EMPTY_START_MS: dict[str, int] = {
    "book_portal_out": 3080,
    "puddle_melt_out": 3240,
}
