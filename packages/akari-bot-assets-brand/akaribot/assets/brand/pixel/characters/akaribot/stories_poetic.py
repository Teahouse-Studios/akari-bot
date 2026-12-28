from dataclasses import replace
from math import cos, hypot, pi, sin, tau

from draw import COLORS
from pixel_actor.face import smooth
from pixel_actor.layout import layout, pixel

from .arms import Stage

_OUTLINE_RGBA = (*COLORS["#"], 255)


def _window(time, start, rise, end, fall):
    return smooth((time - start) / rise) - smooth((time - end) / fall)


def _arc(time, start, length):
    phase = (time - start) / length
    return max(0.0, 4.0 * phase * (1.0 - phase))


def _blend(base, target, amount):
    return base + (target - base) * amount


def _clamp(value, low, high):
    return min(high, max(low, value))


def _safe_wrist(shoulder, wrist, max_reach=17.0):
    dx, dy = wrist[0] - shoulder[0], wrist[1] - shoulder[1]
    span = hypot(dx, dy)
    if span < 2.0:
        return shoulder[0], shoulder[1] + 2.0
    if span > max_reach:
        ratio = max_reach / span
        return shoulder[0] + dx * ratio, shoulder[1] + dy * ratio
    return wrist


def _rot_pt(cx, cy, dx, dy, angle, scale=1.0):
    ca, sa = cos(angle), sin(angle)
    return cx + scale * (dx * ca - dy * sa), cy + scale * (dx * sa + dy * ca)


def _actor_mapper(grid, stage, soles, pose, center=50.0, bottom=100.0, scale=1.0, angle=0.0, squash=0.0):
    side = max(1, pixel(grid.size * scale))
    local = layout(max(25, min(100, side)))
    ratio = side / local.size
    ground_scaled = min(side - 1, pixel(local.ground * ratio))
    sx = _clamp(1.0 + squash, 0.70, 1.30) if abs(squash) > 1e-3 else 1.0
    sy = _clamp(1.0 - squash * 0.88, 0.70, 1.30) if abs(squash) > 1e-3 else 1.0
    if soles and bottom == 100.0:
        left_px = soles[0][0] - pixel(local.at(10, 22, 44) * ratio)
    else:
        left_px = pixel(stage.axis + (center - 50.0) * stage.scale - (side - 1) / 2.0)
    cx_stage = 50.0 + (left_px + (side - 1) / 2.0 - stage.axis) / stage.scale
    level = pixel(bottom * stage.scale)
    top_px = level - ground_scaled
    rad = angle * pi / 180.0
    ca, sa = cos(rad), sin(rad)
    if side > grid.size:
        body = (pose.crouch * 0.038 - pose.bob * 0.02) * local.size
        drop = max(
            -local.crown,
            pixel(body - pose.inhale * min(1, local.size * 0.02) - pose.face.lift * local.size * 0.018),
        )
        crown_dy = ((local.crown + drop) * ratio - ground_scaled) * sy
        box_top = max(
            0.0,
            ground_scaled + min(-dx * sa + crown_dy * ca for dx in (-20.0 * ratio * sx, 0.0, 14.0 * ratio * sx)),
        )
        if top_px + box_top < 0:
            top_px = -box_top
    gy_stage = (top_px + ground_scaled) / stage.scale
    eff_scale = ground_scaled / (100.0 * stage.scale)

    def pt(lx, ly):
        dx = (lx - 50.0) * eff_scale * sx
        dy = (ly - 100.0) * eff_scale * sy
        return cx_stage + dx * ca + dy * sa, gy_stage - dx * sa + dy * ca

    return pt, cx_stage


def _clip_below_ground(image, grid):
    if grid.ground + 1 < grid.size:
        image.paste((0, 0, 0, 0), (0, grid.ground + 1, grid.size, grid.size))


def _ellipse_ring(cx, cy, rx, ry, steps=20):
    return [(cx + rx * cos(tau * i / steps), cy + ry * sin(tau * i / steps)) for i in range(steps)]


def _petal(stage, cx, cy, angle, scale, variant=0):
    if scale < 0.14:
        return
    ca, sa = cos(angle), sin(angle)
    dx, dy = 2.2 * scale * ca, 2.2 * scale * sa
    nx, ny = -1.2 * scale * sa, 1.2 * scale * ca
    outer, inner, shine = ("x", "p", "h") if variant == 0 else ("U", "v", "l") if variant == 1 else ("r", "P", "W")
    p0 = (_clamp(cx - dx, 3.0, 97.0), _clamp(cy - dy, 3.0, 94.0))
    p1 = (_clamp(cx + nx, 3.0, 97.0), _clamp(cy + ny, 3.0, 94.0))
    p2 = (_clamp(cx + dx, 3.0, 97.0), _clamp(cy + dy, 3.0, 94.0))
    p3 = (_clamp(cx - nx, 3.0, 97.0), _clamp(cy - ny, 3.0, 94.0))
    stage.fill(outer, p0, p1, p2, p3)
    if stage.grid.size >= 36:
        stage.line(inner, p0, p2, weight=max(0.9, 1.4 * scale))
    if stage.grid.size >= 52:
        stage.line(shine, (_clamp(cx - dx * 0.4, 3.0, 97.0), _clamp(cy - dy * 0.4, 3.0, 94.0)), p2)


def _mini_gear(stage, cx, cy, radius, angle, show):
    if show < 0.1:
        return
    r = radius * show
    if r * stage.scale < 1.1:
        return
    count = 6
    for index in range(count):
        theta = angle + index * tau / count
        p0 = (_clamp(cx + r * 0.65 * cos(theta), 3.0, 97.0), _clamp(cy + r * 0.65 * sin(theta), 3.0, 96.5))
        p1 = (_clamp(cx + r * 1.18 * cos(theta), 3.0, 97.0), _clamp(cy + r * 1.18 * sin(theta), 3.0, 96.5))
        stage.line("#", p0, p1, weight=max(1.2, r * 0.38))
        stage.line("O", p0, p1, weight=max(0.8, r * 0.20))
    stage.oval("#", cx, cy, r * 0.90, r * 0.90)
    stage.oval("O", cx, cy, r * 0.74, r * 0.74)
    stage.oval("G", cx, cy, r * 0.54, r * 0.54)
    stage.oval("U", cx, cy, r * 0.24, r * 0.24)


def _music_note(stage, cx, cy, scale, gold=False):
    if scale < 0.15:
        return
    cx = _clamp(cx, 5.0, 95.0)
    cy = _clamp(cy, 7.0, 90.0)
    edge = "#"
    main = "O" if gold else "U"
    hi = "G" if gold else "v"
    glint = "W" if gold else "l"
    r = 2.15 * scale
    stem_h = 6.2 * scale
    if stage.grid.size < 36:
        stage.oval(edge, cx, cy, max(0.85, r), max(0.75, r * 0.85))
        stage.oval(hi, cx, cy, max(0.55, r * 0.65), max(0.5, r * 0.6))
        stage.line(main, (cx + r * 0.7, cy), (cx + r * 0.7, max(4.0, cy - stem_h)), weight=1.0)
        stage.line(hi, (cx + r * 0.7, max(4.0, cy - stem_h)), (min(96.0, cx + r * 2.2), max(4.0, cy - stem_h + 1.5)))
        return
    sx = min(94.5, cx + r * 0.85)
    top_y = max(4.5, cy - stem_h)
    flag_x = min(96.5, sx + 3.0 * scale)
    stage.line(edge, (sx, cy), (sx, top_y), (flag_x, top_y + 1.9 * scale), weight=max(2.0, 3.0 * scale))
    stage.line(main, (sx, cy), (sx, top_y), (flag_x, top_y + 1.9 * scale), weight=max(1.1, 1.6 * scale))
    stage.line(hi, (sx, top_y), (flag_x, top_y + 1.9 * scale), weight=max(0.9, 1.1 * scale))
    stage.oval(edge, cx, cy, r * 1.25, r * 1.05)
    stage.oval(main, cx, cy, r * 0.92, r * 0.76)
    stage.oval(hi, cx - 0.28 * scale, cy - 0.22 * scale, r * 0.64, r * 0.50)
    if stage.grid.size >= 52:
        stage.oval(glint, cx - 0.45 * scale, cy - 0.35 * scale, max(0.45, 0.34 * scale), max(0.45, 0.32 * scale))


def _music_box_base(stage, show, spin_phase, key_theta):
    if show < 0.08:
        return
    large = stage.grid.size >= 45
    cx = 50.0
    # 底座高度严格约束在地面线以内，确保 25 到 100 像素画布下的底边始终位于可视区域内。
    top_y = _blend(97.5, 83.2, show)
    bot_y = 96.3
    rx_top = 27.5 * show
    ry_top = 4.3 * show
    rx_bot = 31.2 * show
    ry_bot = 3.0 * show

    if show > 0.25:
        kx = cx + rx_bot * 0.88
        ky = top_y + (bot_y - top_y) * 0.44
        key_s = show * 0.78
        foreshort = max(0.20, abs(cos(key_theta)))
        shaft_end = min(94.5, kx + 9.0 * key_s)
        stage.line("#", (kx - 1.5, ky), (shaft_end, ky), weight=max(1.8, 3.6 * key_s))
        stage.line("O", (kx - 1.0, ky), (shaft_end, ky), weight=max(1.1, 2.2 * key_s))
        stage.line("G", (kx - 0.5, ky - 0.4), (shaft_end, ky - 0.4), weight=max(0.8, 1.0 * key_s))
        for side in (-1, 1):
            loop_y = _clamp(ky + side * 3.7 * foreshort * key_s, 72.0, 95.6)
            loop_x = min(94.4, shaft_end + 1.6 * key_s)
            stage.oval("#", loop_x, loop_y, max(1.2, 2.8 * key_s), max(0.9, 2.2 * foreshort * key_s))
            stage.oval("O", loop_x, loop_y, max(0.8, 2.0 * key_s), max(0.6, 1.5 * foreshort * key_s))
            stage.oval("G", loop_x, loop_y, max(0.5, 1.2 * key_s), max(0.4, 0.9 * foreshort * key_s))

    base_out = _ellipse_ring(cx, bot_y, rx_bot + 1.1, ry_bot + 0.9, 20)
    stage.fill("#", *base_out)
    body_poly = (
        (cx - rx_top - 1.1, top_y),
        (cx + rx_top + 1.1, top_y),
        (cx + rx_bot + 1.1, bot_y),
        (cx - rx_bot - 1.1, bot_y),
    )
    stage.fill("#", *body_poly)
    stage.fill("O", *_ellipse_ring(cx, bot_y, rx_bot, ry_bot, 20))
    stage.fill("G", *_ellipse_ring(cx, bot_y - 0.3, rx_bot * 0.92, ry_bot * 0.72, 18))

    stage.fill(
        "U",
        (cx - rx_top, top_y),
        (cx + rx_top, top_y),
        (cx + rx_bot * 0.96, bot_y - 0.8),
        (cx - rx_bot * 0.96, bot_y - 0.8),
    )
    stage.fill(
        "V",
        (cx - rx_top * 0.86, top_y + 0.6),
        (cx + rx_top * 0.66, top_y + 0.6),
        (cx + rx_bot * 0.68, bot_y - 1.4),
        (cx - rx_bot * 0.84, bot_y - 1.4),
    )
    stage.fill(
        "v",
        (cx - rx_top * 0.72, top_y + 1.2),
        (cx - rx_top * 0.12, top_y + 1.2),
        (cx - rx_bot * 0.14, bot_y - 1.8),
        (cx - rx_bot * 0.68, bot_y - 1.8),
    )

    if large and show > 0.45:
        mid_y = top_y + (bot_y - top_y) * 0.56
        for idx in range(-2, 3):
            fx = cx + idx * 10.2 * show
            if abs(fx - cx) > rx_top * 0.88:
                continue
            stage.fill(
                "O",
                (fx, mid_y - 2.3 * show),
                (fx + 2.3 * show, mid_y),
                (fx, mid_y + 2.3 * show),
                (fx - 2.3 * show, mid_y),
            )
            stage.fill(
                "G",
                (fx, mid_y - 1.3 * show),
                (fx + 1.3 * show, mid_y),
                (fx, mid_y + 1.3 * show),
                (fx - 1.3 * show, mid_y),
            )
        _mini_gear(stage, cx - 15.5 * show, mid_y, 3.7, -spin_phase * 2.2, show)
        _mini_gear(stage, cx + 15.5 * show, mid_y, 3.7, spin_phase * 2.2, show)
    elif show > 0.45:
        mid_y = top_y + (bot_y - top_y) * 0.56
        stage.line("G", (cx - rx_top * 0.7, mid_y), (cx + rx_top * 0.7, mid_y), weight=1.1)

    stage.fill("#", *_ellipse_ring(cx, top_y, rx_top + 1.1, ry_top + 0.9, 20))
    stage.fill("O", *_ellipse_ring(cx, top_y, rx_top, ry_top, 20))
    stage.fill("G", *_ellipse_ring(cx, top_y - 0.2, rx_top * 0.92, ry_top * 0.84, 20))
    stage.fill("U", *_ellipse_ring(cx, top_y, rx_top * 0.82, ry_top * 0.74, 18))
    stage.fill("v", *_ellipse_ring(cx, top_y - 0.1, rx_top * 0.68, ry_top * 0.58, 16))
    for spoke in range(4):
        ang = spin_phase + spoke * pi / 2.0
        px = cx + rx_top * 0.76 * cos(ang)
        py = top_y + ry_top * 0.66 * sin(ang)
        stage.line("G", (cx, top_y), (px, py), weight=max(0.8, 1.1 * show))
    stage.oval("l", cx, top_y, rx_top * 0.28, ry_top * 0.25)


def _music_box(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4720:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 480, 4200, 480)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    base_rise = _window(time, 80, 520, 4120, 520)
    ballet_open = _window(time, 560, 280, 1140, 180)
    spin_w = _window(time, 1280, 120, 3260, 120)
    curtsy_w = _window(time, 3440, 260, 4040, 240)
    flourish_w = _window(time, 3280, 160, 3560, 160)

    # 随底座发条按圆舞曲节拍顺时针依次切换完整八向，并在正面起势与谢幕阶段保留自定义舞臂。
    spin_slots = (
        (1320, 1),
        (1600, 2),
        (1880, 3),
        (2160, 4),
        (2480, 5),
        (2760, 6),
        (3040, 7),
        (3320, 0),
    )
    direction = 0
    for start_t, dir_idx in spin_slots:
        if time >= start_t:
            direction = dir_idx

    waltz_pulse = 0.5 + 0.5 * sin((time - 1320) * tau / 560.0) if 1280 <= time <= 3360 else 0.0
    waltz_sway = sin((time - 1320) * tau / 1120.0) * spin_w
    spin_progress = _clamp((time - 1320) / 2000.0, 0.0, 1.0)
    turntable_phase = tau * (0.18 * smooth((time - 480) / 840.0) + 1.0 * spin_progress + 0.14 * curtsy_w)
    key_theta = pi * (0.4 * base_rise + 3.2 * spin_progress + 0.5 * curtsy_w)

    actor_scale = _blend(1.0, 0.82, base_rise)
    actor_bottom = _blend(100.0, 84.6, base_rise) - 1.1 * waltz_pulse * spin_w
    curtsy_tilt = 4.2 * curtsy_w
    actor_angle = -3.6 * ballet_open + 3.2 * waltz_sway + curtsy_tilt if direction == 0 else 2.8 * waltz_sway
    crouch = 0.62 * curtsy_w + 0.16 * _arc(time, 120, 280) + 0.14 * _arc(time, 4240, 280)
    bob = 0.28 * ballet_open + 0.34 * waltz_pulse * spin_w + 0.20 * flourish_w
    body_shift = 3.8 * crouch - 2.0 * bob

    step_wave = sin((time - 1320) * tau / 560.0) * spin_w
    pose_actor = replace(
        pose,
        gesture="music_box",
        head=direction,
        shoulder=direction,
        skirt=direction,
        feet=direction,
        face=replace(
            pose.face,
            lean=_blend(
                pose.face.lean,
                -0.28 * ballet_open + 0.34 * curtsy_w,
                max(ballet_open, curtsy_w) if direction == 0 else 0.0,
            ),
            down=_blend(pose.face.down, 0.40 * curtsy_w, curtsy_w if direction == 0 else 0.0),
            lift=_blend(
                pose.face.lift,
                0.24 * ballet_open + 0.22 * waltz_pulse * spin_w,
                max(ballet_open, spin_w),
            ),
            gaze=0.0 if direction != 0 else pose.face.gaze,
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 0.48 * waltz_pulse * spin_w + 0.24 * ballet_open,
        ribbon_lift=0.58 * waltz_pulse * spin_w + 0.30 * ballet_open,
        hair_swing=-0.72 * spin_w - 0.35 * curtsy_w,
        ribbon_swing=-0.82 * spin_w - 0.30 * curtsy_w,
        hem_swing=0.75 * spin_w + 0.48 * curtsy_w,
        right_step=-0.032 * ballet_open + 0.024 * step_wave - 0.036 * curtsy_w,
        left_step=0.024 * ballet_open - 0.024 * step_wave + 0.036 * curtsy_w,
        right_lift=0.028 * ballet_open + 0.022 * max(0.0, step_wave),
        left_lift=0.018 * waltz_pulse * spin_w + 0.022 * max(0.0, -step_wave),
    )

    backdrop = Stage(grid)
    _music_box_base(backdrop, base_rise, turntable_phase, key_theta)

    spiral_show = _window(time, 520, 340, 4080, 440)
    spiral_items = []
    if spiral_show > 0.08:
        count = 8 if grid.size >= 45 else 5
        for idx in range(count):
            prog = ((time - 520) / 1760.0 + idx / count) % 1.0
            fade = spiral_show * min(1.0, prog * 5.0, (1.0 - prog) * 4.5)
            if fade <= 0.16:
                continue
            theta = tau * (prog * 1.45) + idx * (tau / count) + spin_progress * 1.8
            rad_x = 34.0 + 8.5 * sin(pi * prog)
            sx = _clamp(50.0 + rad_x * cos(theta), 6.0, 94.0)
            sy = _clamp(80.0 - 69.0 * prog, 7.0, 84.0)
            front = sin(theta) >= 0.0
            spiral_items.append((front, idx, sx, sy, prog, fade))

    for front, idx, sx, sy, prog, fade in spiral_items:
        if front:
            continue
        if idx % 2 == 0:
            _music_note(backdrop, sx, sy, (0.85 + 0.25 * fade) * fade, gold=(idx % 4 == 0))
        else:
            _petal(backdrop, sx, sy, tau * prog + idx, 1.50 * fade, idx % 3)

    picture = backdrop.image()
    props = Stage(grid)
    actor, overflow, soles = props.actor(
        paint,
        pose_actor,
        center=50.0,
        bottom=actor_bottom,
        scale=actor_scale,
        angle=actor_angle,
    )
    picture.alpha_composite(actor)

    if direction == 0:
        apt, _ = _actor_mapper(grid, props, soles, pose_actor, 50.0, actor_bottom, actor_scale, actor_angle)
        left_shoulder = apt(37.0, 62.0 + body_shift)
        right_shoulder = apt(63.0, 62.0 + body_shift)
        left_rest = apt(31.0, 75.0 + body_shift)
        right_rest = apt(69.0, 75.0 + body_shift)

        ballet_l = apt(26.5, 49.5 + body_shift)
        ballet_r = apt(75.5, 58.0 + body_shift)
        flourish_l = apt(27.0, 54.5 + body_shift)
        flourish_r = apt(73.0, 54.5 + body_shift)
        curtsy_l = apt(25.5, 70.5 + body_shift)
        curtsy_r = apt(74.5, 70.5 + body_shift)

        raw_l, raw_r = left_rest, right_rest
        if ballet_open > 0.0:
            raw_l = (_blend(raw_l[0], ballet_l[0], ballet_open), _blend(raw_l[1], ballet_l[1], ballet_open))
            raw_r = (_blend(raw_r[0], ballet_r[0], ballet_open), _blend(raw_r[1], ballet_r[1], ballet_open))
        if flourish_w > 0.0:
            raw_l = (_blend(raw_l[0], flourish_l[0], flourish_w), _blend(raw_l[1], flourish_l[1], flourish_w))
            raw_r = (_blend(raw_r[0], flourish_r[0], flourish_w), _blend(raw_r[1], flourish_r[1], flourish_w))
        if curtsy_w > 0.0:
            raw_l = (_blend(raw_l[0], curtsy_l[0], curtsy_w), _blend(raw_l[1], curtsy_l[1], curtsy_w))
            raw_r = (_blend(raw_r[0], curtsy_r[0], curtsy_w), _blend(raw_r[1], curtsy_r[1], curtsy_w))

        max_reach = 17.0 * actor_scale
        left_wrist = _safe_wrist(
            left_shoulder,
            (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
            max_reach=max_reach,
        )
        right_wrist = _safe_wrist(
            right_shoulder,
            (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
            max_reach=max_reach,
        )
        props.sleeve(left_shoulder, left_wrist, -1, scale=actor_scale, folded=False)
        props.sleeve(right_shoulder, right_wrist, 1, scale=actor_scale, folded=False)
        props.hand(left_wrist, -1, scale=actor_scale)
        props.hand(right_wrist, 1, scale=actor_scale)

    for front, idx, sx, sy, prog, fade in spiral_items:
        if not front:
            continue
        if abs(sx - 50.0) < 21.0 and 15.0 < sy < 62.0:
            continue
        if idx % 2 == 0:
            _music_note(props, sx, sy, (0.90 + 0.25 * fade) * fade, gold=(idx % 4 == 0))
        else:
            _petal(props, sx, sy, tau * prog + idx, 1.55 * fade, idx % 3)

    if time < 720 or time > 4080:
        shimmer = _arc(time, 80, 620) + _arc(time, 4120, 560)
        if shimmer > 0.14:
            for sx, sy, rad in ((22.0, 84.0, 3.6), (78.0, 84.0, 3.6), (50.0, 90.0, 4.2)):
                props.spark(sx, sy, rad * shimmer)

    if spiral_show > 0.2:
        for sx, sy, ph in ((11.0, 20.0, 0.0), (89.0, 18.0, 1.8), (13.0, 54.0, 3.2), (87.0, 52.0, 4.6)):
            twinkle = spiral_show * (0.45 + 0.55 * sin(time * tau / 540.0 + ph))
            if twinkle > 0.34:
                props.spark(sx, sy - 2.0 * sin(time * tau / 1080.0 + ph), 2.5 * twinkle)

    picture.alpha_composite(props.image())
    _clip_below_ground(picture, grid)
    return picture, overflow, (), (0, 0)


def _starlight_lantern_prop(stage, cx, cy, scale, tilt, glow, time):
    if scale < 0.12:
        return
    large = stage.grid.size * scale >= 34.0
    flicker = 0.85 + 0.15 * sin(time * tau / 240.0)

    def pt(dx, dy):
        x, y = _rot_pt(cx, cy, dx, dy, tilt, scale)
        return _clamp(x, 3.0, 97.0), _clamp(y, 3.0, 94.0)

    if glow > 0.25 and scale >= 0.36:
        halo_r = (10.2 + 2.2 * flicker) * scale * glow
        for idx in range(4):
            ang = idx * pi / 2.0 + pi / 4.0 + time * tau / 4200.0
            tip = pt(halo_r * cos(ang), halo_r * sin(ang))
            stage.line("G", pt(0.0, 0.0), tip, weight=max(0.8, 1.3 * scale * glow))

    if stage.grid.size * scale < 15.0:
        stage.oval("#", cx, cy, max(1.4, 5.4 * scale), max(1.6, 6.4 * scale))
        stage.oval("p", cx, cy - 1.0 * scale, max(1.0, 3.8 * scale), max(1.0, 3.4 * scale))
        stage.oval("G", cx, cy + 0.5 * scale, max(0.9, 3.3 * scale), max(1.0, 3.8 * scale))
        stage.oval("W", cx, cy + 0.2 * scale, max(0.55, 1.7 * scale), max(0.6, 1.9 * scale))
        return

    # 折纸天灯外轮廓由顶部圆弧与下收灯口构成，暖金灯芯搭配樱粉折面形成温暖星芒。
    outer = (
        pt(0.0, -10.4),
        pt(6.6, -8.6),
        pt(9.6, -3.2),
        pt(8.6, 3.6),
        pt(5.5, 8.2),
        pt(-5.5, 8.2),
        pt(-8.6, 3.6),
        pt(-9.6, -3.2),
        pt(-6.6, -8.6),
    )
    stage.fill("#", *outer)

    body = (
        pt(0.0, -9.2),
        pt(5.6, -7.6),
        pt(8.3, -2.8),
        pt(7.5, 3.2),
        pt(4.6, 7.2),
        pt(-4.6, 7.2),
        pt(-7.5, 3.2),
        pt(-8.3, -2.8),
        pt(-5.6, -7.6),
    )
    stage.fill("p", *body)

    cap_band = (
        pt(0.0, -9.2),
        pt(5.6, -7.6),
        pt(8.0, -3.2),
        pt(4.5, -4.8),
        pt(0.0, -5.5),
        pt(-4.5, -4.8),
        pt(-8.0, -3.2),
        pt(-5.6, -7.6),
    )
    stage.fill("r", *cap_band)

    warm_mid = (
        pt(0.0, -5.2),
        pt(4.6, -4.4),
        pt(7.0, -1.0),
        pt(6.3, 3.4),
        pt(4.0, 6.7),
        pt(-4.0, 6.7),
        pt(-6.3, 3.4),
        pt(-7.0, -1.0),
        pt(-4.6, -4.4),
    )
    stage.fill("O" if glow < 0.35 else "Y", *warm_mid)

    center_panel = (
        pt(0.0, -5.0),
        pt(3.8, -4.0),
        pt(4.6, 1.5),
        pt(3.0, 6.5),
        pt(-3.0, 6.5),
        pt(-4.6, 1.5),
        pt(-3.8, -4.0),
    )
    stage.fill("G" if glow > 0.25 else "Y", *center_panel)

    if glow > 0.20:
        core_r = (3.0 + 0.6 * flicker) * scale * glow
        stage.oval("W", *pt(0.0, 2.2), max(0.75, core_r), max(0.85, core_r * 1.15))

    if large:
        for side in (-1, 1):
            rib = (pt(side * 2.4, -8.2), pt(side * 4.7, -1.5), pt(side * 3.0, 7.0))
            stage.line("x", *rib, weight=max(0.8, 1.0 * scale))
        stage.line("P", pt(-5.2, -6.5), pt(0.0, -7.8), pt(5.2, -6.5), weight=max(0.8, 1.2 * scale))
        stage.oval("G", *pt(0.0, -9.4), max(0.7, 1.5 * scale), max(0.6, 1.1 * scale))

    stage.line("#", pt(-5.2, 8.0), pt(5.2, 8.0), weight=max(1.5, 2.6 * scale))
    stage.line("O", pt(-4.6, 8.0), pt(4.6, 8.0), weight=max(1.0, 1.6 * scale))
    if glow > 0.30:
        stage.oval("G", *pt(0.0, 7.1), max(0.6, 1.8 * scale * glow), max(0.5, 1.1 * scale * glow))
        stage.oval("W", *pt(0.0, 6.7), max(0.4, 0.9 * scale * glow), max(0.4, 0.7 * scale * glow))

    sway = 1.6 * sin(time * tau / 760.0)
    for side in (-1, 1):
        t0 = pt(side * 3.1, 8.6)
        t1 = pt(side * 3.4 + sway * 0.6, 12.0)
        stage.line("U", t0, t1, weight=max(0.9, 1.5 * scale))
        if large:
            stage.line("v", t0, t1, weight=max(0.7, 0.8 * scale))
            stage.oval("G", *t1, max(0.5, 0.9 * scale), max(0.5, 0.9 * scale))


def _lantern_path(u, launch_x, launch_y):
    u = _clamp(u, 0.0, 1.0)
    s = smooth(u)
    # 沿右上方留白区按 S 形上升气流轨迹飘升，升空全程避让人物面部与发顶。
    x = _blend(launch_x, 83.5, s) + 10.5 * sin(tau * u) * (1.0 - 0.35 * s)
    y = _blend(launch_y, 12.0, s) - 2.2 * sin(pi * u)
    return _clamp(x, 62.0, 88.5), _clamp(y, 10.0, 52.0)


def _starlight_lantern(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4640:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 440, 4120, 480)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    hold_w = _window(time, 120, 320, 1480, 200)
    ignite = smooth((time - 460) / 480.0)
    prep_dip = _arc(time, 1080, 460)
    tiptoe = _window(time, 1480, 280, 2040, 260)
    release_hop = _arc(time, 1540, 560)
    watch_w = _window(time, 2040, 260, 3860, 320)
    wave_w = _window(time, 2640, 240, 4040, 320)

    shift_left = _window(time, 1480, 380, 3900, 480)
    desired_center = 50.0 - 6.0 * shift_left

    # 踮脚起势的抬升高度主要由位移偏移呈现，避免帧内头顶蝴蝶结触及画布上沿。
    crouch = 0.14 * hold_w + 0.44 * prep_dip + 0.18 * _arc(time, 2100, 220)
    bob = 0.0
    body_shift = 3.8 * crouch
    lift = pixel(grid.size * (0.048 * tiptoe + 0.024 * release_hop))
    actor_squash = 0.045 * prep_dip
    actor_angle = 1.8 * sin((time - 2480) * tau / 1360.0) * watch_w

    flight_u = _clamp((time - 1840) / 1880.0, 0.0, 1.0)
    launch_x = min(74.0, desired_center + 23.0)
    launch_y = 43.0
    lx_est, _ = _lantern_path(flight_u, launch_x, launch_y) if time >= 1840 else (launch_x, launch_y)
    target_gaze = _clamp((lx_est - desired_center) / 30.0, 0.20, 0.95)

    pose_actor = replace(
        pose,
        gesture="starlight_lantern",
        face=replace(
            pose.face,
            down=_blend(pose.face.down, 0.52, hold_w * (1.0 - tiptoe)),
            gaze=_blend(pose.face.gaze, 0.55 * tiptoe + target_gaze * watch_w, max(tiptoe, watch_w)),
            lean=_blend(pose.face.lean, 0.16 * watch_w, watch_w),
            lift=_blend(
                pose.face.lift,
                0.0 * tiptoe + 0.14 * watch_w,
                max(tiptoe, watch_w),
            ),
        ),
        crouch=crouch,
        bob=bob,
        inhale=pose.inhale * (1.0 - tiptoe),
        hair_lift=pose.hair_lift + 0.65 * tiptoe + 0.28 * release_hop,
        ribbon_lift=0.62 * tiptoe + 0.26 * release_hop,
        hair_swing=-0.38 * sin((time - 2480) * tau / 1360.0) * watch_w,
        ribbon_swing=-0.34 * sin((time - 2480) * tau / 1360.0) * watch_w,
        hem_swing=0.30 * sin((time - 2480) * tau / 1360.0) * watch_w,
        right_step=-0.018 * tiptoe,
        left_step=0.018 * tiptoe,
        right_lift=0.030 * tiptoe,
        left_lift=0.030 * tiptoe,
    )

    props = Stage(grid)
    picture, overflow, soles = props.actor(
        paint,
        pose_actor,
        center=desired_center,
        angle=actor_angle,
        squash=actor_squash,
    )
    apt, cx_stage = _actor_mapper(grid, props, soles, pose_actor, desired_center, 100.0, 1.0, actor_angle, actor_squash)

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    cup_y = 71.0 + 2.8 * prep_dip + body_shift
    cup_l = apt(43.5, cup_y)
    cup_r = apt(56.5, cup_y)
    raise_l = apt(40.5, 59.5 + body_shift)
    raise_r = apt(74.5, 50.5 + body_shift)
    wave_osc = sin((time - 2640) * tau / 460.0) * wave_w
    bye_l = apt(35.5, 69.5 + body_shift)
    bye_r = apt(71.5 + 2.6 * wave_osc, 51.0 - 1.5 * abs(wave_osc) + body_shift)

    raw_l, raw_r = left_rest, right_rest
    if hold_w > 0.0:
        raw_l = (_blend(raw_l[0], cup_l[0], hold_w), _blend(raw_l[1], cup_l[1], hold_w))
        raw_r = (_blend(raw_r[0], cup_r[0], hold_w), _blend(raw_r[1], cup_r[1], hold_w))
    if tiptoe > 0.0:
        raw_l = (_blend(raw_l[0], raise_l[0], tiptoe), _blend(raw_l[1], raise_l[1], tiptoe))
        raw_r = (_blend(raw_r[0], raise_r[0], tiptoe), _blend(raw_r[1], raise_r[1], tiptoe))
    if wave_w > 0.0:
        raw_l = (_blend(raw_l[0], bye_l[0], wave_w), _blend(raw_l[1], bye_l[1], wave_w))
        raw_r = (_blend(raw_r[0], bye_r[0], wave_w), _blend(raw_r[1], bye_r[1], wave_w))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )

    folded_cup = hold_w > 0.35 and tiptoe < 0.4
    props.sleeve(left_shoulder, left_wrist, -1, folded=folded_cup)
    props.sleeve(right_shoulder, right_wrist, 1, folded=folded_cup)

    actual_launch_x = min(74.0, cx_stage + 24.5)
    if time < 1840:
        lift_prog = smooth((time - 1440) / 400.0)
        hold_x = (left_wrist[0] + right_wrist[0]) * 0.5
        hold_y = min(left_wrist[1], right_wrist[1]) - 3.6
        lantern_x = _blend(hold_x, actual_launch_x, lift_prog)
        lantern_y = _blend(hold_y, launch_y, lift_prog)
        l_scale = smooth((time - 120) / 360.0)
        l_tilt = 0.06 * sin(time * tau / 900.0) + 0.08 * lift_prog
        _starlight_lantern_prop(props, lantern_x, lantern_y, l_scale, l_tilt, ignite, time)
        props.hand(left_wrist, -1)
        props.hand(right_wrist, 1)
        if 460 < time < 1040:
            ign_burst = _arc(time, 460, 580)
            props.spark(lantern_x, lantern_y, 5.2 * ign_burst)
    else:
        props.hand(left_wrist, -1)
        props.hand(right_wrist, 1)
        lx, ly = _lantern_path(flight_u, actual_launch_x, launch_y)
        l_scale = _blend(1.0, 0.30, smooth(flight_u))
        l_tilt = 0.16 * cos(tau * flight_u)
        if 1840 <= time < 3880:
            fade_end = 1.0 - smooth((time - 3560) / 280.0)
            trail_n = 9 if grid.size >= 45 else 5
            for idx in range(1, trail_n + 1):
                tu = flight_u - idx * 0.052
                if tu <= 0.0:
                    continue
                t_fade = (1.0 - idx / (trail_n + 1)) * fade_end
                if t_fade <= 0.14:
                    continue
                tx, ty = _lantern_path(tu, actual_launch_x, launch_y)
                swirl_x = _clamp(tx + 1.4 * sin(idx * 1.7 + time * tau / 720.0), 6.0, 94.0)
                swirl_y = _clamp(ty + 1.1 * cos(idx * 1.3 + time * tau / 680.0), 6.0, 88.0)
                if idx % 2 == 1:
                    props.spark(swirl_x, swirl_y, 1.9 * t_fade)
                else:
                    props.oval("G" if idx % 4 == 0 else "l", swirl_x, swirl_y, 0.9 * t_fade, 0.9 * t_fade)
            if fade_end > 0.08:
                _starlight_lantern_prop(props, lx, ly, l_scale * fade_end, l_tilt, 1.0, time)

        if 1820 < time < 2240:
            rel_burst = _arc(time, 1820, 420)
            props.spark(actual_launch_x, launch_y, 4.4 * rel_burst)

        if 3520 < time < 4280:
            star_pop = _window(time, 3520, 200, 3960, 320)
            twinkle = 0.65 + 0.35 * sin(time * tau / 320.0)
            sx_end, sy_end = _lantern_path(1.0, actual_launch_x, launch_y)
            props.spark(sx_end, sy_end, (4.8 + 1.4 * twinkle) * star_pop)

    dust_w = _window(time, 2320, 420, 4120, 440)
    if dust_w > 0.10:
        mote_n = 8 if grid.size >= 45 else 4
        for idx in range(mote_n):
            fall = ((time - 2320) / 1720.0 + idx / mote_n) % 1.0
            alpha = dust_w * min(1.0, fall * 4.5, (1.0 - fall) * 4.5)
            if alpha <= 0.18:
                continue
            mx = _clamp(10.0 + (idx * 11.7) % 80.0 + 4.0 * sin(tau * fall + idx), 6.0, 94.0)
            my = _clamp(10.0 + 74.0 * fall, 7.0, 88.0)
            if abs(mx - cx_stage) < 18.0 and 22.0 < my < 62.0:
                continue
            if idx % 2 == 0:
                props.spark(mx, my, 2.0 * alpha)
            else:
                props.oval("G" if idx % 4 == 1 else "v", mx, my, 1.05 * alpha, 1.05 * alpha)

    picture.alpha_composite(props.image())
    _clip_below_ground(picture, grid)
    return picture, overflow, () if lift else soles, (0, -lift)


def _poetic_butterfly(stage, cx, cy, age, scale=1.0, tilt=0.0, perch=0.0):
    if scale < 0.10:
        return
    large = stage.grid.size >= 45
    flap = 0.38 + 0.24 * sin(tau * age / 540.0) if perch > 0.5 else 0.48 + 0.52 * abs(sin(tau * age / 240.0))
    span = scale * (3.0 + 4.8 * flap)
    ca, sa = cos(tilt), sin(tilt)

    def pt(dx, dy):
        return _clamp(cx + dx * ca - dy * sa, 4.0, 96.0), _clamp(cy + dx * sa + dy * ca, 4.0, 92.0)

    for side in (-1, 1):
        w = side * span
        stage.fill(
            "#",
            pt(0.0, -0.4 * scale),
            pt(w * 0.45, -5.0 * scale),
            pt(w * 1.06, -4.4 * scale),
            pt(w * 1.08, -1.0 * scale),
            pt(w * 0.68, 0.9 * scale),
            pt(0.0, 0.7 * scale),
        )
        stage.fill(
            "#",
            pt(0.0, 0.5 * scale),
            pt(w * 0.88, 0.9 * scale),
            pt(w * 0.78, 3.6 * scale),
            pt(w * 0.32, 4.0 * scale),
            pt(0.0, 2.0 * scale),
        )
        stage.fill(
            "U",
            pt(side * 0.4 * scale, -0.2 * scale),
            pt(w * 0.48, -4.1 * scale),
            pt(w * 0.94, -3.5 * scale),
            pt(w * 0.95, -1.1 * scale),
            pt(w * 0.58, 0.6 * scale),
        )
        stage.fill(
            "v",
            pt(side * 0.7 * scale, -0.3 * scale),
            pt(w * 0.48, -3.1 * scale),
            pt(w * 0.76, -2.6 * scale),
            pt(w * 0.72, -1.0 * scale),
        )
        stage.fill(
            "j" if large else "p",
            pt(side * 0.4 * scale, 0.8 * scale),
            pt(w * 0.75, 1.0 * scale),
            pt(w * 0.65, 2.9 * scale),
            pt(w * 0.30, 3.2 * scale),
        )
        stage.fill(
            "p",
            pt(side * 0.6 * scale, 1.0 * scale),
            pt(w * 0.58, 1.2 * scale),
            pt(w * 0.50, 2.2 * scale),
            pt(w * 0.28, 2.4 * scale),
        )
        if large:
            stage.line(
                "G",
                pt(w * 0.48, -3.9 * scale),
                pt(w * 0.92, -3.3 * scale),
                weight=max(0.9, 1.2 * scale),
            )
            stage.oval("W", *pt(w * 0.56, -2.0 * scale), max(0.5, 0.85 * scale), max(0.5, 0.85 * scale))
            stage.oval("G", *pt(w * 0.44, 1.9 * scale), max(0.45, 0.68 * scale), max(0.45, 0.68 * scale))
    stage.line("#", pt(0.0, -1.9 * scale), pt(0.0, 2.5 * scale), weight=max(1.2, 2.0 * scale))
    stage.line("G", pt(0.0, -0.9 * scale), pt(0.0, 1.0 * scale), weight=max(0.8, 1.0 * scale))


def _sprout_vine(stage, sign, progress, time):
    if progress < 0.08:
        return
    base_x = 50.0 + sign * 41.0
    sway = 2.0 * sin(time * tau / 980.0 + sign)
    pts = []
    for step in range(9):
        u = step / 8.0
        if u > progress:
            break
        px = _clamp(base_x - sign * (4.2 * u + 3.4 * sin(pi * u * 1.45)) + sway * u, 5.0, 95.0)
        py = _clamp(94.0 - 54.0 * u, 24.0, 94.0)
        pts.append((px, py))
    if len(pts) < 2:
        return
    stage.line("#", *pts, weight=max(2.0, 3.8 * progress))
    stage.line("U", *pts, weight=max(1.3, 2.4 * progress))
    if stage.grid.size >= 45:
        stage.line("v", *pts, weight=max(0.8, 1.1 * progress))
    for idx in (2, 4, 6):
        if idx < len(pts):
            lx, ly = pts[idx]
            leaf_x = _clamp(lx - sign * 4.2 * progress, 4.0, 96.0)
            leaf_y = _clamp(ly - 2.6 * progress, 6.0, 93.0)
            stage.line("#", (lx, ly), (leaf_x, leaf_y), weight=max(1.5, 2.6 * progress))
            stage.line("M", (lx, ly), (leaf_x, leaf_y), weight=max(1.0, 1.5 * progress))
            if stage.grid.size >= 45:
                stage.line("C", (lx, ly), (leaf_x, leaf_y), weight=0.8 * progress)
    if len(pts) >= 4:
        tx, ty = pts[-1]
        stage.oval("#", tx, ty, 3.1 * progress, 3.1 * progress)
        stage.oval("p" if sign < 0 else "v", tx, ty, 2.3 * progress, 2.3 * progress)
        stage.oval("G", tx, ty, 1.1 * progress, 1.1 * progress)


def _flower_crown_prop(stage, cx, cy, rx, ry, tilt, progress, glow=0.0, head_mode=False):
    if progress < 0.08:
        return
    large = stage.grid.size >= 45
    ca, sa = cos(tilt), sin(tilt)

    def pt(dx, dy):
        return _clamp(cx + dx * ca - dy * sa, 4.0, 96.0), _clamp(cy + dx * sa + dy * ca, 5.5, 93.0)

    # 头顶佩戴时将花环前半弧贴合发顶并留出粉白蝴蝶结空间，确保五官与蝴蝶结均清晰可见。
    start_ang = -0.18 * pi if head_mode else -pi
    end_ang = 1.18 * pi if head_mode else pi
    steps = 18
    arc_end = _blend(start_ang, end_ang, progress)
    band = [
        pt(
            rx * cos(start_ang + (arc_end - start_ang) * i / steps),
            ry * sin(start_ang + (arc_end - start_ang) * i / steps),
        )
        for i in range(steps + 1)
    ]
    stage.line("#", *band, weight=max(2.0, 3.9))
    stage.line("U", *band, weight=max(1.3, 2.5))
    stage.line("M", *band[::2], weight=max(1.0, 1.5))
    if large:
        stage.line("v", *band, weight=1.0)

    blossoms = (
        (-0.08 * pi, "v", "l", 3.1),
        (0.18 * pi, "p", "h", 3.6),
        (0.44 * pi, "v", "l", 3.3),
        (0.70 * pi, "p", "h", 3.7),
        (0.96 * pi, "v", "l", 3.1),
    )
    for idx, (ang, main_c, hi_c, rad) in enumerate(blossoms):
        threshold = idx / len(blossoms)
        bloom = smooth((progress - threshold * 0.72) / 0.28)
        if bloom <= 0.08:
            continue
        bx, by = pt(rx * cos(ang), ry * sin(ang))
        r = rad * bloom * (0.86 if not large else 1.0)
        if large:
            lx, ly = pt((rx + 3.0) * cos(ang), (ry + 2.4) * sin(ang))
            stage.line("M", (bx, by), (lx, ly), weight=1.7 * bloom)
            stage.line("C", (bx, by), (lx, ly), weight=0.9 * bloom)
        stage.oval("#", bx, by, r * 1.14, r * 1.06)
        stage.oval(main_c, bx, by, r * 0.86, r * 0.80)
        stage.oval(hi_c, bx - 0.35 * r, by - 0.30 * r, r * 0.48, r * 0.45)
        stage.oval("G" if main_c == "p" else "W", bx, by, max(0.55, r * 0.38), max(0.55, r * 0.38))

    if head_mode and progress > 0.75:
        drop_x, drop_y = pt(rx * 0.98, ry * 0.28)
        for step in range(3):
            wy = _clamp(drop_y + 2.7 * step, 4.0, 90.0)
            wx = _clamp(drop_x + 1.2 * sin(step * 1.3), 4.0, 96.0)
            wr = (2.2 - 0.38 * step) * progress
            stage.oval("#", wx, wy, wr * 1.15, wr * 1.2)
            stage.oval("V" if step % 2 == 0 else "v", wx, wy, wr * 0.82, wr * 0.88)
            if large and step == 0:
                stage.oval("L", wx - 0.3, wy - 0.3, 0.55, 0.55)

    if glow > 0.22:
        gx, gy = pt(0.0, ry * 0.45)
        stage.spark(gx, gy, 4.0 * glow)


def _flower_crown(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4520:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 400, 4040, 440)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    vine_w = _window(time, 80, 420, 1440, 360)
    weave_w = _window(time, 360, 260, 1580, 180)
    weave_prog = smooth((time - 360) / 1160.0)
    lift_w = _window(time, 1580, 220, 2240, 220)
    place_t = smooth((time - 1620) / 560.0)
    wear_w = _window(time, 2240, 200, 3840, 220)
    dissolve_t = smooth((time - 3840) / 520.0)

    joy_hop = _arc(time, 2440, 480)
    crouch = 0.22 * weave_w + 0.16 * _arc(time, 2900, 200) + 0.12 * wear_w
    bob = 0.08 * lift_w + 0.10 * joy_hop
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = pixel(grid.size * 0.048 * joy_hop)

    showcase_tilt = 3.8 * sin((time - 2360) * tau / 1360.0) * wear_w
    actor_angle = showcase_tilt

    bf_enter = _window(time, 2520, 200, 3960, 220)
    bf_perch = _window(time, 2920, 180, 3600, 180)

    pose_actor = replace(
        pose,
        gesture="flower_crown",
        face=replace(
            pose.face,
            down=_blend(pose.face.down, 0.62, weave_w),
            lean=_blend(pose.face.lean, 0.20 * sin((time - 2360) * tau / 1360.0) * wear_w, wear_w),
            gaze=_blend(pose.face.gaze, 0.55 * bf_enter, bf_enter),
            lift=_blend(pose.face.lift, 0.08 * lift_w + 0.06 * wear_w, max(lift_w, wear_w)),
        ),
        crouch=crouch,
        bob=bob,
        inhale=pose.inhale * (1.0 - wear_w),
        hair_lift=pose.hair_lift + 0.95 * joy_hop + 0.18 * lift_w,
        ribbon_lift=0.85 * joy_hop + 0.16 * lift_w,
        hair_swing=-0.52 * sin((time - 2360) * tau / 1360.0) * wear_w,
        ribbon_swing=-0.46 * sin((time - 2360) * tau / 1360.0) * wear_w,
        hem_swing=0.45 * sin((time - 2360) * tau / 1360.0) * wear_w,
        right_step=-0.032 * joy_hop,
        left_step=0.032 * joy_hop,
        right_lift=0.032 * joy_hop,
        left_lift=0.028 * joy_hop,
    )

    backdrop = Stage(grid)
    if vine_w > 0.08:
        _sprout_vine(backdrop, -1, vine_w, time)
        _sprout_vine(backdrop, 1, vine_w, time)
    picture = backdrop.image()

    props = Stage(grid)
    actor, overflow, soles = props.actor(paint, pose_actor, angle=actor_angle)
    picture.alpha_composite(actor)
    apt, _ = _actor_mapper(grid, props, soles, pose_actor, 50.0, 100.0, 1.0, actor_angle)

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    weave_osc_x = 2.0 * sin((time - 360) * tau / 380.0) * weave_w
    weave_osc_y = 1.6 * cos((time - 360) * tau / 380.0) * weave_w
    weave_l = apt(41.5 + weave_osc_x, 66.5 + weave_osc_y + body_shift)
    weave_r = apt(58.5 - weave_osc_x, 66.5 - weave_osc_y + body_shift)
    lift_l = apt(28.5, 49.5 + body_shift)
    lift_r = apt(71.5, 49.5 + body_shift)
    show_l = apt(31.5, 60.0 + body_shift)
    show_r = apt(68.5, 58.0 + body_shift)

    raw_l, raw_r = left_rest, right_rest
    if weave_w > 0.0:
        raw_l = (_blend(raw_l[0], weave_l[0], weave_w), _blend(raw_l[1], weave_l[1], weave_w))
        raw_r = (_blend(raw_r[0], weave_r[0], weave_w), _blend(raw_r[1], weave_r[1], weave_w))
    if lift_w > 0.0:
        raw_l = (_blend(raw_l[0], lift_l[0], lift_w), _blend(raw_l[1], lift_l[1], lift_w))
        raw_r = (_blend(raw_r[0], lift_r[0], lift_w), _blend(raw_r[1], lift_r[1], lift_w))
    if wear_w > 0.0:
        raw_l = (_blend(raw_l[0], show_l[0], wear_w), _blend(raw_l[1], show_l[1], wear_w))
        raw_r = (_blend(raw_r[0], show_r[0], wear_w), _blend(raw_r[1], show_r[1], wear_w))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )

    folded = weave_w > 0.35 and lift_w < 0.35
    props.sleeve(left_shoulder, left_wrist, -1, folded=folded)
    props.sleeve(right_shoulder, right_wrist, 1, folded=folded)

    # 编织阶段花环悬于胸前双手之间，随后沿弧线轻放至发顶并与粉白蝴蝶结错位共存。
    head_crown_pt = apt(54.5 + pose_actor.face.lean * 2.1, 16.0 + body_shift - pose_actor.face.lift * 1.8)
    chest_crown_pt = apt(50.0, 66.0 + body_shift)
    crown_fade = 1.0 - smooth((time - 3840) / 280.0)
    if 360 <= time < 4140 and crown_fade > 0.06:
        if time < 1620:
            cx, cy = chest_crown_pt
            rx, ry = 12.2, 5.0
            tilt = 0.08 * sin((time - 360) * tau / 620.0)
            head_mode = False
        elif time < 2200:
            # 抬升阶段快速越过面部，在发顶上方略作悬停后再轻柔落位。
            fast_t = smooth(min(1.0, place_t * 1.45))
            hover_y = -2.2 * sin(pi * place_t)
            cx = _blend(chest_crown_pt[0], head_crown_pt[0], fast_t)
            cy = _blend(chest_crown_pt[1], head_crown_pt[1], fast_t) + hover_y
            rx = _blend(12.2, 17.6, fast_t)
            ry = _blend(5.0, 5.2, fast_t)
            tilt = _blend(0.0, 0.19, fast_t)
            head_mode = fast_t > 0.55
        else:
            cx, cy = head_crown_pt
            rx, ry = 17.6 * crown_fade, 5.2 * crown_fade
            tilt = 0.19 - actor_angle * pi / 180.0
            head_mode = True
        glow = _arc(time, 1400, 380) + 0.7 * _arc(time, 2000, 380)
        _flower_crown_prop(props, cx, cy, rx, ry, tilt, weave_prog * crown_fade, glow=glow, head_mode=head_mode)

    props.hand(left_wrist, -1)
    props.hand(right_wrist, 1)

    if 400 < time < 1560:
        for idx in range(4):
            fp = ((time - 400) / 720.0 + idx / 4.0) % 1.0
            side = -1 if idx % 2 == 0 else 1
            px = _blend(50.0 + side * 38.0, 50.0, smooth(fp))
            py = _blend(38.0 + idx * 7.0, 66.0 + body_shift, smooth(fp)) - 4.0 * sin(pi * fp)
            _petal(props, px, py, tau * fp + idx, 1.35 * weave_w * sin(pi * fp), idx % 2)

    if bf_enter > 0.08:
        perch_x, perch_y = apt(73.0 + pose_actor.face.lean * 2.1, 11.5 + body_shift - pose_actor.face.lift * 1.8)
        if time < 2920:
            u = _clamp((time - 2520) / 400.0, 0.0, 1.0)
            s = smooth(u)
            bx = _blend(91.0, perch_x, s) + 3.5 * sin(pi * u)
            by = _blend(9.0, perch_y, s) - 3.0 * sin(pi * u)
            btilt = -0.25 * (1.0 - s)
        elif time < 3620:
            bx = perch_x
            by = perch_y + 0.45 * sin((time - 2920) * tau / 820.0)
            btilt = 0.12 - actor_angle * pi / 180.0
        else:
            u = _clamp((time - 3620) / 420.0, 0.0, 1.0)
            s = smooth(u)
            bx = _blend(perch_x, 91.0, s)
            by = _blend(perch_y, 7.5, s) - 3.0 * sin(pi * u)
            btilt = 0.28
        _poetic_butterfly(props, bx, by, time, scale=1.04 * bf_enter, tilt=btilt, perch=bf_perch)
        if bf_perch > 0.35:
            tw = bf_perch * (0.5 + 0.5 * sin(time * tau / 460.0))
            if tw > 0.28:
                props.spark(_clamp(perch_x + 9.0, 8.0, 93.0), _clamp(perch_y - 5.0, 6.0, 86.0), 2.5 * tw)

    if dissolve_t > 0.02 and time < 4480:
        rain_fade = _window(time, 3840, 100, 4240, 240)
        count = 14 if grid.size >= 45 else 8
        for idx in range(count):
            prog = _clamp((time - 3840 - (idx % 4) * 35) / 560.0, 0.0, 1.0)
            if prog <= 0.02 or prog >= 0.98:
                continue
            ang = idx * tau / count
            sx = _clamp(50.0 + (22.0 + 25.0 * prog) * cos(ang), 5.0, 95.0)
            sy = _clamp(16.0 + 62.0 * (prog**1.15) + 8.0 * sin(ang), 6.0, 89.0)
            a = rain_fade * sin(pi * prog)
            if idx % 3 == 0:
                props.spark(sx, sy, 2.8 * a)
            else:
                _petal(props, sx, sy, ang + prog * 3.0, 1.65 * a, idx % 3)

    picture.alpha_composite(props.image())
    _clip_below_ground(picture, grid)
    return picture, overflow, () if lift else soles, (0, -lift)


def _dandelion_prop(stage, base_pt, head_pt, show, puff_remain, time):
    if show < 0.08:
        return
    large = stage.grid.size >= 45
    bx, by = base_pt
    hx, hy = head_pt
    mid_x = (bx + hx) * 0.5 + 2.4 * show
    mid_y = (by + hy) * 0.5 + 1.4 * show

    stage.line("#", (bx, by), (mid_x, mid_y), (hx, hy), weight=max(1.8, 3.3 * show))
    stage.line("M", (bx, by), (mid_x, mid_y), (hx, hy), weight=max(1.1, 2.1 * show))
    if large:
        stage.line("C", (bx - 0.3, by), (mid_x - 0.3, mid_y), (hx - 0.3, hy), weight=0.9 * show)
        for side in (-1, 1):
            leaf_tip = (_clamp(mid_x + side * 4.8 * show, 4.0, 96.0), _clamp(mid_y + 3.4 * show, 6.0, 92.0))
            stage.line("#", (mid_x, mid_y + 2.0), leaf_tip, weight=2.1 * show)
            stage.line("M", (mid_x, mid_y + 2.0), leaf_tip, weight=1.3 * show)
            stage.line("C", (mid_x, mid_y + 1.8), leaf_tip, weight=0.8 * show)

    # 花托始终保持翠绿质感，便于在绒毛散尽后保留清脆完整的花茎轮廓。
    stage.oval("#", hx, hy + 1.2 * show, max(1.0, 2.8 * show), max(0.8, 1.9 * show))
    stage.oval("M", hx, hy + 1.1 * show, max(0.7, 2.0 * show), max(0.6, 1.4 * show))
    stage.oval("C", hx - 0.3 * show, hy + 0.9 * show, max(0.4, 1.0 * show), max(0.4, 0.7 * show))

    if puff_remain <= 0.06:
        return
    r = (10.6 if large else 8.4) * show * (0.42 + 0.58 * puff_remain)
    bob = 0.45 * sin(time * tau / 720.0)
    cx, cy = _clamp(hx, 11.0, 89.0), _clamp(hy - r * 0.58 + bob, 11.0, 86.0)
    # 淡紫与梅红柔边衬托纯白绒球，确保浅色背景与深色背景下绒球轮廓均分明。
    stage.oval("#", cx, cy, r * 1.07, r * 1.04)
    stage.oval("v", cx, cy, r * 0.97, r * 0.94)
    stage.oval("l", cx, cy - 0.2 * show, r * 0.89, r * 0.85)
    stage.oval("h", cx - 0.5 * show, cy - 0.4 * show, r * 0.79, r * 0.75)
    stage.oval("W", cx - 0.8 * show, cy - 0.7 * show, r * 0.66, r * 0.62)
    tuft_n = 10 if large else 6
    for idx in range(tuft_n):
        ang = idx * tau / tuft_n + 0.25
        tx = _clamp(cx + r * 0.95 * cos(ang), 4.0, 96.0)
        ty = _clamp(cy + r * 0.92 * sin(ang), 4.0, 92.0)
        stage.oval("#", tx, ty, max(0.85, 1.85 * show * puff_remain), max(0.85, 1.85 * show * puff_remain))
        stage.oval(
            "W" if idx % 2 == 0 else "h",
            tx,
            ty,
            max(0.55, 1.25 * show * puff_remain),
            max(0.55, 1.25 * show * puff_remain),
        )
    stage.oval("M", hx, hy + 0.8 * show, max(0.7, 1.9 * show), max(0.6, 1.3 * show))
    stage.oval("C", hx, hy + 0.6 * show, max(0.4, 0.95 * show), max(0.4, 0.65 * show))


def _dandelion_seed(stage, x, y, tilt, scale, alpha):
    if alpha < 0.16 or scale < 0.18:
        return
    x = _clamp(x, 4.0, 96.0)
    y = _clamp(y, 4.0, 92.0)
    s = scale * (0.72 + 0.28 * alpha)
    ca, sa = cos(tilt), sin(tilt)

    def pt(dx, dy):
        return _clamp(x + dx * s * ca - dy * s * sa, 3.0, 97.0), _clamp(y + dx * s * sa + dy * s * ca, 3.0, 93.0)

    if stage.grid.size < 38:
        stage.oval("#", *pt(0.0, -0.6), max(0.75, 1.6 * s), max(0.75, 1.4 * s))
        stage.oval("W", *pt(0.0, -0.7), max(0.5, 1.05 * s), max(0.5, 0.95 * s))
        stage.line("O", pt(0.0, 0.4), pt(0.0, 2.0 * s), weight=1.0)
        return
    stage.line("#", pt(0.0, 3.0), pt(0.0, -1.2), weight=max(1.3, 1.9 * s))
    stage.line("v", pt(0.0, 2.6), pt(0.0, -1.0), weight=max(0.8, 1.0 * s))
    stage.oval("#", *pt(0.0, 2.9), max(0.6, 1.0 * s), max(0.6, 1.1 * s))
    stage.oval("O", *pt(0.0, 2.9), max(0.45, 0.7 * s), max(0.45, 0.75 * s))
    for side in (-1, 0, 1):
        tip = pt(side * 2.6, -3.1 + abs(side) * 0.6)
        stage.line("#", pt(0.0, -1.0), tip, weight=max(1.3, 2.1 * s))
        stage.line("W", pt(0.0, -1.0), tip, weight=max(0.85, 1.2 * s))
    stage.oval("W", *pt(0.0, -2.1), max(0.6, 1.2 * s), max(0.55, 0.95 * s))
    if stage.grid.size >= 48 and alpha > 0.40:
        stage.oval("G", *pt(2.0, 3.0), max(0.45, 0.72 * s), max(0.45, 0.72 * s))


# 每项依次为延迟、相位、目标横坐标、目标纵坐标、尺寸系数与速度系数，确保散开后覆盖全画布。
_SEED_SPECS = (
    (0.00, 0.15, 9.0, 20.0, 1.02, 1.04),
    (0.02, 0.40, 18.0, 10.0, 0.96, 1.12),
    (0.04, 0.25, 31.0, 14.0, 1.04, 1.02),
    (0.06, 0.52, 48.0, 9.5, 0.96, 1.10),
    (0.07, 0.18, 69.0, 11.5, 1.02, 1.16),
    (0.09, 0.62, 85.0, 14.5, 0.98, 1.18),
    (0.11, 0.34, 92.0, 28.0, 0.96, 1.14),
    (0.03, 0.48, 11.0, 36.0, 0.94, 0.98),
    (0.08, 0.72, 23.0, 25.0, 1.00, 1.06),
    (0.10, 0.30, 82.0, 25.0, 0.98, 1.15),
    (0.13, 0.58, 91.0, 44.0, 0.94, 1.12),
    (0.15, 0.42, 76.0, 9.0, 0.92, 1.14),
    (0.06, 0.65, 15.0, 52.0, 0.90, 0.98),
    (0.12, 0.20, 87.0, 58.0, 0.92, 1.10),
    (0.16, 0.50, 59.0, 8.5, 0.90, 1.12),
    (0.19, 0.76, 38.0, 9.5, 0.88, 1.04),
)


def _dandelion_wish(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4440:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 420, 3960, 440)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    stem_show = _window(time, 120, 340, 3040, 400)
    inhale_w = _window(time, 920, 360, 1520, 180)
    blow_w = _window(time, 1640, 180, 2320, 240)
    watch_w = _window(time, 2480, 300, 3920, 360)

    # 深吸气时微后仰并拉近花茎，吹气时前倾配圆唇呼风，顺势将蒲公英吹散至全画布。
    actor_angle = -4.0 * inhale_w + 5.2 * blow_w + 1.6 * sin((time - 2480) * tau / 1360.0) * watch_w
    shift_right = _window(time, 820, 340, 3260, 360)
    desired_center = 50.0 + 5.0 * shift_right - 1.2 * inhale_w
    crouch = 0.26 * inhale_w + 0.18 * blow_w + 0.14 * _arc(time, 1560, 220)
    bob = 0.0
    body_shift = 3.8 * crouch

    face = pose.face
    mouth_style = "whistle" if blow_w > 0.32 and not face.mouth_style else face.mouth_style
    jaw = face.jaw * (1.0 - 0.7 * blow_w) if blow_w > 0.32 and not face.mouth_style else face.jaw
    pose_actor = replace(
        pose,
        gesture="dandelion_wish",
        face=replace(
            face,
            mouth_style=mouth_style,
            jaw=jaw,
            blush=max(face.blush, 0.58 * inhale_w + 0.42 * blow_w),
            gaze=_blend(
                face.gaze,
                -0.72 * max(stem_show * (1.0 - watch_w), blow_w)
                + (-0.45 + 1.15 * smooth((time - 2480) / 1160.0)) * watch_w,
                max(stem_show * (1.0 - watch_w), blow_w, watch_w),
            ),
            lean=_blend(face.lean, 0.14 * inhale_w - 0.22 * blow_w + 0.16 * watch_w, max(inhale_w, blow_w, watch_w)),
            lift=_blend(face.lift, 0.0 * inhale_w + 0.10 * watch_w, max(inhale_w, watch_w)),
        ),
        crouch=crouch,
        bob=bob,
        inhale=pose.inhale * (1.0 - inhale_w),
        hair_lift=pose.hair_lift + 0.32 * inhale_w + 0.34 * blow_w,
        ribbon_lift=0.28 * inhale_w + 0.30 * blow_w,
        hair_swing=0.28 * inhale_w - 0.55 * blow_w - 0.24 * watch_w,
        ribbon_swing=0.24 * inhale_w - 0.48 * blow_w,
        hem_swing=-0.18 * inhale_w + 0.38 * blow_w,
    )

    props = Stage(grid)
    picture, overflow, soles = props.actor(paint, pose_actor, center=desired_center, angle=actor_angle)
    apt, cx_stage = _actor_mapper(grid, props, soles, pose_actor, desired_center, 100.0, 1.0, actor_angle)

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    hold_l = apt(31.5 + 3.2 * inhale_w - 1.5 * blow_w, 65.5 - 2.4 * inhale_w + 1.0 * blow_w + body_shift)
    hold_r = apt(47.5 + 1.8 * inhale_w, 69.0 - 1.5 * inhale_w + body_shift)
    watch_l = apt(37.5, 69.0 + body_shift)
    watch_r = apt(63.0, 68.5 + body_shift)

    raw_l, raw_r = left_rest, right_rest
    hold_mix = max(stem_show, blow_w)
    if hold_mix > 0.0:
        raw_l = (_blend(raw_l[0], hold_l[0], hold_mix), _blend(raw_l[1], hold_l[1], hold_mix))
        raw_r = (_blend(raw_r[0], hold_r[0], hold_mix), _blend(raw_r[1], hold_r[1], hold_mix))
    if watch_w > 0.0:
        raw_l = (_blend(raw_l[0], watch_l[0], watch_w), _blend(raw_l[1], watch_l[1], watch_w))
        raw_r = (_blend(raw_r[0], watch_r[0], watch_w), _blend(raw_r[1], watch_r[1], watch_w))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )
    props.sleeve(left_shoulder, left_wrist, -1, folded=hold_mix > 0.35 and watch_w < 0.5)
    props.sleeve(right_shoulder, right_wrist, 1, folded=hold_mix > 0.35 and watch_w < 0.5)

    puff_remain = 1.0 - smooth((time - 1780) / 420.0)
    head_x = left_wrist[0] - 13.5 + 3.2 * inhale_w - 2.0 * blow_w
    head_y = left_wrist[1] - 14.5 - 1.2 * inhale_w + 1.2 * blow_w
    base_pt = (left_wrist[0] + 4.0, left_wrist[1] + 5.2)
    head_pt = (_clamp(head_x, 16.0, 86.0), _clamp(head_y, 18.0, 76.0))
    if stem_show > 0.08:
        _dandelion_prop(props, base_pt, head_pt, stem_show, puff_remain, time)

    props.hand(left_wrist, -1)
    props.hand(right_wrist, 1)

    if 1680 < time < 2400:
        gust = _window(time, 1680, 140, 2120, 260)
        mouth_pt = apt(43.5, 51.5 + body_shift)
        for idx in range(3):
            prog = ((time - 1680) / 420.0 + idx * 0.32) % 1.0
            dy = (idx - 1) * 4.0
            p0 = (_clamp(mouth_pt[0] - 2.0 - 9.0 * prog, 6.0, 95.0), _clamp(mouth_pt[1] + dy * 0.4, 10.0, 86.0))
            p1 = (_clamp(p0[0] - 10.5, 5.0, 95.0), _clamp(p0[1] + dy - 2.4 * sin(pi * prog), 10.0, 86.0))
            p2 = (_clamp(p1[0] - 9.0, 4.0, 95.0), _clamp(p1[1] - 4.2 * prog, 8.0, 86.0))
            props.line("u" if idx % 2 == 0 else "w", p0, p1, p2, weight=max(1.1, 2.0 * gust * sin(pi * prog)))
            if grid.size >= 45:
                props.line("W", p0, p1, weight=max(0.8, 1.1 * gust * sin(pi * prog)))

    if time >= 1780:
        seed_count = len(_SEED_SPECS) if grid.size >= 45 else 9
        origin_x, origin_y = head_pt[0], head_pt[1] - 5.0
        for idx in range(seed_count):
            delay, wave_p, target_x, target_y, size_k, speed_k = _SEED_SPECS[idx]
            seed_t = (time - 1780 - delay * 420.0) / (2220.0 / speed_k)
            if seed_t <= 0.0 or seed_t >= 1.0:
                continue
            s = smooth(seed_t)
            # 先向左前方蓬松散开，再随上升微风跃过头顶铺满全画布。
            left_bias = 1.0 if target_x < 45.0 else 0.25
            arc_x = -11.0 * left_bias * sin(pi * min(1.0, seed_t * 1.5)) * (1.0 - s)
            arc_y = -(9.5 + 7.5 * (1.0 - left_bias)) * sin(pi * seed_t)
            sx = _clamp(_blend(origin_x, target_x, s) + arc_x + 3.2 * sin(tau * seed_t * 1.4 + wave_p * tau), 5.0, 95.0)
            sy = _clamp(_blend(origin_y, target_y, s) + arc_y + 3.4 * cos(tau * seed_t * 1.2 + wave_p * tau), 5.0, 88.0)
            if abs(sx - cx_stage) < 17.0 and 24.0 < sy < 56.0:
                continue
            alpha = min(1.0, seed_t * 6.0, (1.0 - seed_t) * 3.6)
            seed_scale = size_k * _blend(1.05, 0.60, s)
            tilt = 0.42 * cos(tau * seed_t * 1.3 + wave_p * tau) + 0.22
            _dandelion_seed(props, sx, sy, tilt, seed_scale, alpha)
            if idx % 3 == 0 and alpha > 0.35:
                props.spark(_clamp(sx + 3.0, 6.0, 94.0), _clamp(sy + 2.4, 6.0, 90.0), 2.1 * alpha)

    if 3080 < time < 3440:
        poof = _arc(time, 3080, 360)
        props.spark(head_pt[0], head_pt[1], 3.4 * poof)

    picture.alpha_composite(props.image())
    _clip_below_ground(picture, grid)
    return picture, overflow, soles, (0, 0)


def _sheet_head_bow(stage, apt, shift_x=0.0, shift_y=0.0, scale=0.88):
    large = stage.grid.size >= 45
    if stage.grid.size < 36:
        bx, by = apt(28.0 + shift_x, 17.5 + shift_y)
        col, row = stage.point(_clamp(bx, 6.0, 94.0), _clamp(by, 5.5, 90.0))
        pattern = ("..xx.", ".pWpx", "xRrpx", "pWpx.", ".xx..")
        stage.ink.stamp(max(1, col - 2), max(1, row - 2), pattern)
        return

    def pt(lx, ly):
        x, y = apt(28.5 + (lx - 28.5) * scale + shift_x, 20.5 + (ly - 16.0) * scale + shift_y)
        return _clamp(x, 5.5, 94.5), _clamp(y, 5.5, 94.0)

    # 重绘角色头顶标志性的粉白斜条纹大蝴蝶结，使其牢固别在纯白幽灵布外侧。
    stage.fill(
        "#",
        pt(27.0, 12.0),
        pt(30.0, 5.0),
        pt(35.0, 4.0),
        pt(43.0, 9.0),
        pt(42.0, 14.0),
        pt(35.0, 17.5),
        pt(29.0, 18.0),
        pt(27.5, 23.0),
        pt(22.5, 27.5),
        pt(17.0, 24.0),
        pt(15.5, 19.5),
        pt(20.0, 14.5),
    )
    stage.fill(
        "p",
        pt(28.0, 12.2),
        pt(30.8, 6.2),
        pt(34.8, 5.4),
        pt(41.5, 9.8),
        pt(40.5, 13.4),
        pt(34.5, 16.2),
        pt(28.5, 16.8),
        pt(26.8, 22.0),
        pt(22.5, 26.0),
        pt(18.0, 23.2),
        pt(17.0, 19.8),
        pt(21.0, 15.2),
    )
    stage.fill("P", pt(30.5, 11.5), pt(31.5, 6.8), pt(34.6, 6.0), pt(37.5, 8.2))
    stage.fill("P", pt(17.5, 20.0), pt(21.2, 15.6), pt(25.2, 14.8), pt(20.2, 21.8))
    stage.fill("r", pt(29.5, 14.5), pt(35.5, 12.5), pt(40.2, 11.8), pt(38.0, 14.8), pt(31.5, 16.2))
    stage.fill("r", pt(26.5, 17.0), pt(22.5, 21.2), pt(21.2, 24.8), pt(24.8, 24.0), pt(27.2, 19.8))
    stage.line("W", pt(30.2, 12.5), pt(34.5, 6.5), weight=max(1.0, 1.8 * scale))
    stage.line("W", pt(31.2, 14.2), pt(39.8, 9.6), weight=max(1.0, 1.8 * scale))
    stage.line("W", pt(18.0, 20.4), pt(25.8, 15.6), weight=max(1.0, 1.8 * scale))
    stage.line("W", pt(21.2, 24.4), pt(26.8, 17.6), weight=max(1.0, 1.7 * scale))
    if large:
        stage.line("R", pt(33.5, 15.6), pt(40.5, 13.0), weight=1.0)
        stage.line("R", pt(26.0, 22.4), pt(22.5, 26.0), weight=1.0)

    stage.oval("#", *pt(28.5, 15.2), max(1.4, 3.4 * scale), max(1.4, 3.2 * scale))
    stage.oval("p", *pt(28.5, 15.2), max(1.0, 2.5 * scale), max(1.0, 2.3 * scale))
    stage.oval("W", *pt(27.8, 14.5), max(0.5, 1.1 * scale), max(0.5, 1.0 * scale))


def _draw_ghost_sheet_drape(stage, apt, cover, arm_wave, trip_w, time):
    if cover < 0.05:
        return
    large = stage.grid.size >= 45
    billow = 1.0 + 0.12 * sin(pi * cover)
    top_anchor = _blend(5.2, 8.6, cover)
    vert_scale = _blend(0.32, 1.0, cover)
    hem_y = _clamp(_blend(34.0, 88.5, cover), 16.0, 91.5)

    def sp(lx, ly):
        # 飘落阶段保留上方圆润顶弧并随下落平滑舒展裙摆，避免顶部出现平直裁切边。
        mapped_y = top_anchor + (ly - 6.5) * vert_scale
        x, y = apt(50.0 + (lx - 50.0) * billow, mapped_y)
        return _clamp(x, 5.0, 95.0), _clamp(y, 4.5, 96.0)

    # 宽阔圆润的布篷包裹双马尾与高举双臂，下方仅留出标志性圆弧蕾丝花边与鞋尖。
    left_tent_y = 53.0 - 4.4 * arm_wave + 2.6 * trip_w
    right_tent_y = 53.0 + 4.4 * arm_wave - 3.0 * trip_w
    left_tent_x = 13.5 - 1.8 * abs(arm_wave)
    right_tent_x = 86.5 + 1.8 * abs(arm_wave)

    scallops = 6 if large else 4
    hem_left = 13.5 + 2.8 * trip_w
    hem_right = 86.5 + 2.8 * trip_w
    hem_pts = []
    for idx in range(scallops * 4 + 1):
        u = idx / (scallops * 4.0)
        hx = _blend(hem_right, hem_left, u)
        wave = 2.4 * sin(time * tau / 640.0 + u * tau * 1.5)
        scallop_dip = 4.4 * abs(sin(pi * u * scallops))
        hy = _clamp(hem_y + scallop_dip + wave * 0.4, 14.0, 95.4)
        hem_pts.append(sp(hx, hy))

    top_pts = [
        sp(18.0, 32.0),
        sp(22.0, 17.0),
        sp(33.0, 9.0),
        sp(50.0, 6.5),
        sp(67.0, 9.0),
        sp(78.0, 17.0),
        sp(82.0, 32.0),
        sp(right_tent_x, right_tent_y - 4.0),
        sp(right_tent_x + 1.0, right_tent_y + 3.5),
        sp(85.0, 68.0),
        *hem_pts,
        sp(15.0, 68.0),
        sp(left_tent_x - 1.0, left_tent_y + 3.5),
        sp(left_tent_x, left_tent_y - 4.0),
    ]
    stage.fill("#", *top_pts)

    inner_hem = []
    for idx in range(scallops * 4 + 1):
        u = idx / (scallops * 4.0)
        hx = _blend(hem_right - 1.5, hem_left + 1.5, u)
        wave = 2.4 * sin(time * tau / 640.0 + u * tau * 1.5)
        scallop_dip = 3.8 * abs(sin(pi * u * scallops))
        hy = _clamp(hem_y - 1.1 + scallop_dip + wave * 0.4, 14.0, 94.0)
        inner_hem.append(sp(hx, hy))

    inner_pts = [
        sp(19.5, 32.0),
        sp(23.5, 18.2),
        sp(34.0, 10.4),
        sp(50.0, 8.0),
        sp(66.0, 10.4),
        sp(76.5, 18.2),
        sp(80.5, 32.0),
        sp(right_tent_x - 1.5, right_tent_y - 3.2),
        sp(right_tent_x - 0.6, right_tent_y + 2.8),
        sp(83.5, 67.5),
        *inner_hem,
        sp(16.5, 67.5),
        sp(left_tent_x + 0.6, left_tent_y + 2.8),
        sp(left_tent_x + 1.5, left_tent_y - 3.2),
    ]
    stage.fill("W", *inner_pts)

    for side in (-1, 1):
        sx0 = 50.0 + side * 26.0
        sx1 = 50.0 + side * 34.5
        stage.fill(
            "L",
            sp(sx0, 22.0),
            sp(sx1, 35.0),
            sp(50.0 + side * 32.5, hem_y - 2.0),
            sp(50.0 + side * 23.0, hem_y - 2.5),
        )
        if large:
            fold_x = 50.0 + side * 15.0
            stage.line("l", sp(fold_x, 56.0), sp(fold_x + side * 3.8, hem_y - 2.5), weight=2.2)
            stage.line("L", sp(fold_x - side * 2.2, 58.0), sp(fold_x + side * 1.5, hem_y - 3.0), weight=1.6)

    if large:
        lace_y = _clamp(hem_y - 2.6, 14.0, 90.0)
        stage.line("v", sp(hem_left + 3.0, lace_y), sp(hem_right - 3.0, lace_y), weight=1.4)
        for idx in range(scallops):
            u = (idx + 0.5) / scallops
            ex = _blend(hem_left + 3.0, hem_right - 3.0, u)
            stage.oval("l", *sp(ex, lace_y + 2.6), 1.6, 1.3)
            stage.oval("P" if idx % 2 == 0 else "v", *sp(ex, lace_y - 1.3), 1.15, 0.95)
    else:
        lace_y = _clamp(hem_y - 2.0, 14.0, 91.5)
        stage.line("l", sp(hem_left + 2.5, lace_y), sp(hem_right - 2.5, lace_y), weight=1.0)


def _draw_tossed_sheet(stage, toss_t, time):
    fade = 1.0 - smooth((toss_t - 0.58) / 0.42)
    if fade <= 0.08:
        return
    # 抛起阶段白布化作轻盈飘卷的波浪蕾丝帕飞向右上高空并渐隐，迅速露出大笑的面庞。
    cx = _blend(57.0, 80.0, smooth(toss_t))
    cy = _blend(24.0, 14.5, smooth(min(1.0, toss_t * 1.35))) - 1.8 * sin(pi * toss_t)
    w = _blend(27.0, 12.5, smooth(toss_t)) * fade
    h = _blend(11.5, 6.0, smooth(toss_t)) * fade
    tilt = -0.30 * smooth(toss_t) + 0.14 * sin(time * tau / 360.0)
    ca, sa = cos(tilt), sin(tilt)

    def pt(dx, dy):
        return _clamp(cx + dx * ca - dy * sa, 6.0, 94.0), _clamp(cy + dx * sa + dy * ca, 5.5, 88.0)

    flutter = 2.8 * sin(time * tau / 280.0)
    poly = (
        pt(-w, -h * 0.25 + flutter),
        pt(-w * 0.45, -h * 0.95),
        pt(w * 0.35, -h * 0.85 - flutter * 0.6),
        pt(w, -h * 0.10),
        pt(w * 0.72, h * 0.88 + flutter * 0.5),
        pt(0.0, h * 0.55 - flutter * 0.5),
        pt(-w * 0.75, h * 0.92),
    )
    stage.fill("#", *poly)
    inner = (
        pt(-w * 0.88, -h * 0.18 + flutter * 0.8),
        pt(-w * 0.40, -h * 0.78),
        pt(w * 0.32, -h * 0.70 - flutter * 0.5),
        pt(w * 0.88, -h * 0.06),
        pt(w * 0.64, h * 0.72 + flutter * 0.4),
        pt(0.0, h * 0.42 - flutter * 0.4),
        pt(-w * 0.65, h * 0.76),
    )
    stage.fill("W", *inner)
    stage.line("l", pt(-w * 0.55, h * 0.45), pt(0.0, h * 0.20), pt(w * 0.55, h * 0.45), weight=max(0.9, 1.6 * fade))
    stage.line("v", pt(-w * 0.35, -h * 0.15), pt(w * 0.30, -h * 0.10), weight=max(0.8, 1.1 * fade))


def _punch_eye_holes(sheet_img, grid, stage, apt, pose_actor):
    size = grid.size
    body = (pose_actor.crouch * 0.038 - pose_actor.bob * 0.02) * size
    drop = max(
        -grid.crown,
        pixel(body - pose_actor.inhale * min(1, size * 0.02) - pose_actor.face.lift * size * 0.018),
    )
    shift = pixel(pose_actor.face.lean * size * 0.021)

    eye_y_px = (grid.eye_top + grid.eye_bottom) * 0.5 + drop
    left_x_px = grid.eye + (grid.eye_width - 1) * 0.5 + shift
    right_x_px = size - grid.eye - grid.eye_width + (grid.eye_width - 1) * 0.5 + shift

    eye_y_100 = eye_y_px / stage.scale
    left_x_100 = 50.0 + (left_x_px - stage.axis) / stage.scale
    right_x_100 = 50.0 + (right_x_px - stage.axis) / stage.scale

    rx_px = max(1.15, grid.eye_width * 0.58)
    ry_px = max(1.15, (grid.eye_bottom - grid.eye_top + 1) * 0.58)
    rim_extra = 1.25 if size >= 44 else (0.95 if size >= 32 else 0.0)

    px_data = sheet_img.load()
    for lx, ly in ((left_x_100, eye_y_100), (right_x_100, eye_y_100)):
        sx, sy = apt(lx, ly)
        ecx, ecy = stage.point(sx, sy)
        x0 = max(0, int(ecx - rx_px - rim_extra - 1))
        x1 = min(size - 1, int(ecx + rx_px + rim_extra + 1))
        y0 = max(0, int(ecy - ry_px - rim_extra - 1))
        y1 = min(grid.ground, int(ecy + ry_px + rim_extra + 1))
        for py in range(y0, y1 + 1):
            for px in range(x0, x1 + 1):
                if px_data[px, py][3] == 0:
                    continue
                d = hypot((px - ecx) / rx_px, (py - ecy) / ry_px)
                if d <= 1.0:
                    px_data[px, py] = (0, 0, 0, 0)
                elif (
                    rim_extra > 0.0 and hypot((px - ecx) / (rx_px + rim_extra), (py - ecy) / (ry_px + rim_extra)) <= 1.0
                ):
                    px_data[px, py] = _OUTLINE_RGBA


def _ghost_sheet(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4440:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 360, 3960, 440)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    drop_t = smooth((time - 120) / 580.0)
    sway_w = _window(time, 720, 200, 2240, 180)
    trip_w = _window(time, 2260, 140, 2740, 160)
    toss_t = smooth((time - 2860) / 780.0)
    laugh_w = _window(time, 3040, 220, 4040, 280)

    ghost_osc = sin((time - 760) * tau / 760.0) * sway_w
    trip_lurch = 11.2 * _arc(time, 2280, 400) - 4.4 * _arc(time, 2640, 240)
    laugh_sway = 2.8 * sin((time - 3120) * tau / 540.0) * laugh_w
    actor_angle = 7.2 * ghost_osc + trip_lurch + laugh_sway

    toss_hop = _arc(time, 2900, 500)
    crouch = 0.16 * sway_w + 0.24 * _arc(time, 2320, 320) + 0.20 * _arc(time, 3400, 220)
    bob = 0.06 * toss_hop
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = pixel(grid.size * (0.016 * abs(ghost_osc) + 0.052 * toss_hop))
    actor_squash = 0.065 * _arc(time, 2340, 320)
    desired_center = 50.0 + 2.2 * ghost_osc + 2.0 * _arc(time, 2280, 420)
    # 盖布摇晃与绊倒期间收敛角色外围表情饰件，避免大幅倾身时将边角特效甩出画布边缘。
    disguise_w = _window(time, 680, 120, 2820, 120)

    pose_actor = replace(
        pose,
        gesture="ghost_sheet",
        face=replace(
            pose.face,
            accent_level=pose.face.accent_level * (1.0 - disguise_w),
            gaze=_blend(pose.face.gaze, 0.72 * ghost_osc, sway_w),
            lean=_blend(pose.face.lean, 0.24 * ghost_osc + 0.22 * laugh_sway / 3.0, max(sway_w, laugh_w)),
            lift=_blend(
                pose.face.lift,
                0.08 * _window(time, 120, 200, 540, 160) + 0.08 * toss_hop,
                max(_window(time, 120, 200, 540, 160), toss_hop, disguise_w),
            ),
        ),
        crouch=crouch,
        bob=bob,
        inhale=pose.inhale * (1.0 - disguise_w),
        hair_lift=pose.hair_lift + 1.15 * toss_hop + 0.22 * trip_w,
        ribbon_lift=1.05 * toss_hop + 0.18 * trip_w,
        hair_swing=-0.55 * ghost_osc - 0.50 * laugh_w,
        ribbon_swing=-0.50 * ghost_osc,
        hem_swing=0.52 * ghost_osc,
        right_step=-0.036 * toss_hop + 0.030 * trip_w,
        left_step=0.036 * toss_hop - 0.024 * trip_w,
        right_lift=0.036 * toss_hop + 0.024 * _arc(time, 2300, 320),
        left_lift=0.032 * toss_hop,
    )

    props = Stage(grid)
    picture, overflow, soles = props.actor(
        paint,
        pose_actor,
        center=desired_center,
        angle=actor_angle,
        squash=actor_squash,
    )
    apt, _ = _actor_mapper(grid, props, soles, pose_actor, desired_center, 100.0, 1.0, actor_angle, actor_squash)

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    boo_l = apt(29.0, 55.5 - 3.0 * ghost_osc + body_shift)
    boo_r = apt(71.0, 55.5 + 3.0 * ghost_osc + body_shift)
    toss_l = apt(29.5, 48.0 + body_shift)
    toss_r = apt(70.5, 48.0 + body_shift)
    giggle_l = apt(36.0, 63.0 + body_shift)
    giggle_r = apt(64.0, 63.0 + body_shift)

    raw_l, raw_r = left_rest, right_rest
    under_sheet = max(sway_w, trip_w)
    if under_sheet > 0.0:
        raw_l = (_blend(raw_l[0], boo_l[0], under_sheet), _blend(raw_l[1], boo_l[1], under_sheet))
        raw_r = (_blend(raw_r[0], boo_r[0], under_sheet), _blend(raw_r[1], boo_r[1], under_sheet))
    if toss_hop > 0.0:
        raw_l = (_blend(raw_l[0], toss_l[0], toss_hop), _blend(raw_l[1], toss_l[1], toss_hop))
        raw_r = (_blend(raw_r[0], toss_r[0], toss_hop), _blend(raw_r[1], toss_r[1], toss_hop))
    if laugh_w > 0.0 and toss_hop < 0.65:
        lw = laugh_w * (1.0 - toss_hop)
        raw_l = (_blend(raw_l[0], giggle_l[0], lw), _blend(raw_l[1], giggle_l[1], lw))
        raw_r = (_blend(raw_r[0], giggle_r[0], lw), _blend(raw_r[1], giggle_r[1], lw))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )

    arms_stage = Stage(grid)
    arms_stage.sleeve(left_shoulder, left_wrist, -1, folded=laugh_w > 0.45 and toss_hop < 0.35)
    arms_stage.sleeve(right_shoulder, right_wrist, 1, folded=laugh_w > 0.45 and toss_hop < 0.35)
    arms_stage.hand(left_wrist, -1)
    arms_stage.hand(right_wrist, 1)
    picture.alpha_composite(arms_stage.image())

    if 120 < time < 2880:
        sheet_stage = Stage(grid)
        _draw_ghost_sheet_drape(sheet_stage, apt, drop_t, ghost_osc, trip_w, time)
        sheet_img = sheet_stage.image()
        if drop_t > 0.78:
            _punch_eye_holes(sheet_img, grid, sheet_stage, apt, pose_actor)
        picture.alpha_composite(sheet_img)

        # 盖布期间将标志性粉白条纹大蝴蝶结绘制于白布头顶外侧，保持强烈角色辨识度。
        if drop_t > 0.80:
            bow_stage = Stage(grid)
            _sheet_head_bow(
                bow_stage,
                apt,
                shift_x=pose_actor.face.lean * 2.1,
                shift_y=body_shift - pose_actor.face.lift * 1.8,
            )
            picture.alpha_composite(bow_stage.image())
    elif 2880 <= time < 3660:
        toss_stage = Stage(grid)
        _draw_tossed_sheet(toss_stage, toss_t, time)
        picture.alpha_composite(toss_stage.image())

    if sway_w > 0.18:
        for side in (-1, 1):
            wisp_p = ((time - 760) / 860.0 + (0.0 if side < 0 else 0.5)) % 1.0
            fade = sway_w * sin(pi * wisp_p)
            if fade <= 0.22:
                continue
            wx = _clamp(50.0 + side * (36.5 + 3.0 * sin(tau * wisp_p)), 8.0, 92.0)
            wy = _clamp(52.0 - 22.0 * wisp_p, 9.0, 84.0)
            props.oval("#", wx, wy, 2.2 * fade, 2.0 * fade)
            props.oval("l", wx, wy, 1.5 * fade, 1.4 * fade)
            props.oval("W", wx - 0.3, wy - 0.3, 0.8 * fade, 0.8 * fade)

    if trip_w > 0.20:
        props.spark(_clamp(desired_center + 32.0, 9.0, 91.0), 20.0, 3.2 * trip_w)
        if grid.size >= 40:
            sx, sy = _clamp(desired_center - 30.0, 9.0, 91.0), 25.0
            props.oval("g", sx, sy, 1.6 * trip_w, 2.1 * trip_w)
            props.oval("u", sx, sy, 1.0 * trip_w, 1.4 * trip_w)
            props.oval("W", sx - 0.3, sy - 0.4, 0.5 * trip_w, 0.6 * trip_w)

    if 3280 < time < 3940:
        poof = _arc(time, 3280, 660)
        for idx in range(6):
            ang = idx * tau / 6.0 + time / 420.0
            sx = _clamp(78.0 + (10.0 + 13.0 * smooth((time - 3280) / 600.0)) * cos(ang), 6.0, 94.0)
            sy = _clamp(14.0 + 9.0 * sin(ang), 6.0, 58.0)
            props.spark(sx, sy, 2.9 * poof)

    picture.alpha_composite(props.image())
    _clip_below_ground(picture, grid)
    return picture, overflow, () if lift else soles, (0, -lift)


POETIC_STORIES = {
    "music_box": _music_box,
    "starlight_lantern": _starlight_lantern,
    "flower_crown": _flower_crown,
    "dandelion_wish": _dandelion_wish,
    "ghost_sheet": _ghost_sheet,
}

POETIC_SCENE_SPECS = {
    "music_box": {
        "duration": 4960,
        "commands": (
            (0, "gesture", "music_box", 4880),
            (480, "express", "hum", 840),
            (1320, "express", "happy", 1000),
            (2360, "express", "sparkle", 1040),
            (3440, "express", "bloom", 800),
            (4320, "express", "happy", 320),
            (4520, "blink"),
        ),
    },
    "starlight_lantern": {
        "duration": 4880,
        "commands": (
            (0, "gesture", "starlight_lantern", 4800),
            (360, "express", "sparkle", 640),
            (1280, "express", "happy", 1240),
            (2560, "express", "bloom", 1280),
            (3880, "express", "happy", 480),
            (4400, "blink"),
        ),
    },
    "flower_crown": {
        "duration": 4760,
        "commands": (
            (0, "gesture", "flower_crown", 4680),
            (440, "express", "think", 1040),
            (1520, "express", "sparkle", 640),
            (2400, "express", "happy", 1120),
            (3680, "express", "bloom", 520),
            (4240, "blink"),
        ),
    },
    "dandelion_wish": {
        "duration": 4680,
        "commands": (
            (0, "gesture", "dandelion_wish", 4600),
            (240, "express", "sparkle", 520),
            (2520, "express", "happy", 1080),
            (3680, "express", "bloom", 520),
            (4240, "blink"),
        ),
    },
    "ghost_sheet": {
        "duration": 4680,
        "commands": (
            (0, "gesture", "ghost_sheet", 4600),
            (200, "express", "surprise", 520),
            (760, "express", "eager", 1480),
            (2280, "express", "panic", 640),
            (2960, "express", "laugh", 880),
            (3880, "express", "wink", 320),
            (4240, "blink"),
        ),
    },
}

POETIC_STORY_MOMENTS = (
    ("music_box", (880, 1720, 2320, 3080, 3880)),
    ("starlight_lantern", (840, 1720, 2360, 3120, 3840)),
    ("flower_crown", (1080, 1960, 2600, 3240, 4040)),
    ("dandelion_wish", (680, 1360, 1920, 2680, 3560)),
    ("ghost_sheet", (480, 1480, 2520, 3200, 3880)),
)

POETIC_CUSTOM_ARMS = frozenset(POETIC_STORIES)
POETIC_CUSTOM_LEGS = frozenset(POETIC_STORIES)
POETIC_RESTING_START_MS = {
    "music_box": 4720,
    "starlight_lantern": 4640,
    "flower_crown": 4520,
    "dandelion_wish": 4440,
    "ghost_sheet": 4440,
}
POETIC_ALLOW_SCALING = frozenset(("music_box",))
