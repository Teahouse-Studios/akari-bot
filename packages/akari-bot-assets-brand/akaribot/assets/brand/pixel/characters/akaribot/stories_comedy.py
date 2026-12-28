from dataclasses import replace
from functools import partial
from math import cos, hypot, pi, sin, tau

from PIL import Image

from pixel_actor.face import smooth
from pixel_actor.layout import layout, pixel
from pixel_actor.model import Face

from .arms import Stage

# 侧前方视角默认抬头倾角为 2 度，与静态 45 度站姿保持一致。
_CHIN_UP_DEGREES = 2


def _window(time, start, rise, end, fall):
    return smooth((time - start) / rise) - smooth((time - end) / fall)


def _arc(time, start, length):
    phase = (time - start) / length
    return max(0.0, 4.0 * phase * (1.0 - phase))


def _blend(base, target, amount):
    return base + (target - base) * amount


def _clamp(value, low, high):
    return min(high, max(low, value))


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


def _rot_pt(cx, cy, dx, dy, angle, scale=1.0):
    ca, sa = cos(angle), sin(angle)
    return cx + scale * (dx * ca - dy * sa), cy + scale * (dx * sa + dy * ca)


def _safe_spark(stage, cx, cy, radius):
    if radius < 0.35:
        return
    margin = max(4.5, radius + 2.5)
    stage.spark(_clamp(cx, margin, 100.0 - margin), _clamp(cy, margin, 96.5 - margin), radius)


def _actor_mapper(grid, stage, soles, pose, center=50.0, bottom=100.0, scale=1.0, angle=0.0, squash=0.0):
    side = max(1, pixel(grid.size * scale))
    local = layout(max(25, min(100, side)))
    ratio = side / local.size
    ground_scaled = min(side - 1, pixel(local.ground * ratio))
    sx = _clamp(1.0 + squash, 0.70, 1.30) if abs(squash) > 1e-3 else 1.0
    sy = _clamp(1.0 - squash * 0.88, 0.70, 1.30) if abs(squash) > 1e-3 else 1.0
    if soles and pose.feet == 0:
        left_px = soles[0][0] - pixel(local.at(10, 22, 44) * ratio)
    elif soles and bottom == 100.0 and pose.right_lift == 0.0 and pose.left_lift == 0.0:
        profile = min(pose.feet, 8 - pose.feet)
        across = (-5.6, -4.8, -1.6, 4.8, 5.6)[profile]
        ref_col = pixel(local.axis2 / 2.0 + (across / 100.0 + pose.right_step) * local.size)
        left_px = soles[0][0] - pixel(ref_col * ratio)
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


def _ring_points(cx, cy, rx, ry, steps=20, clamp_y=97.0):
    return [
        (
            _clamp(cx + rx * cos(tau * step / steps), 3.0, 97.0),
            _clamp(cy + ry * sin(tau * step / steps), 3.0, clamp_y),
        )
        for step in range(steps + 1)
    ]


def _magic_circle(stage, cx, cy, rx, ry, phase, strength, outer="U", inner="G"):
    if strength < 0.08 or rx < 1.2 or ry < 0.6:
        return
    outer_pts = _ring_points(cx, cy, rx * strength, ry * strength, 20)
    inner_pts = _ring_points(cx, cy, rx * 0.70 * strength, ry * 0.68 * strength, 16)
    stage.line(outer, *outer_pts, weight=max(1.2, 2.6 * strength))
    stage.line("V" if outer == "U" else "v", *outer_pts, weight=max(0.8, 1.4 * strength))
    stage.line(inner, *inner_pts, weight=max(0.8, 1.3 * strength))
    count = 4 if stage.grid.size >= 40 else 2
    for index in range(count):
        theta = phase + index * tau / count
        sx = cx + rx * strength * cos(theta)
        sy = cy + ry * strength * sin(theta)
        _safe_spark(stage, sx, sy, (1.8 + 0.7 * sin(theta)) * strength)


def _petal_stroke(stage, cx, cy, tilt, strength, variant=0):
    if strength < 0.14:
        return
    x = _clamp(cx, 5.0, 95.0)
    y = _clamp(cy, 5.0, 94.0)
    ca, sa = cos(tilt), sin(tilt)
    outer, inner = (("U", "v"), ("x", "p"), ("R", "P"), ("U", "l"))[variant % 4]
    dx, dy = 1.9 * ca, 1.9 * sa
    stage.line(outer, (x - dx, y - dy), (x + dx, y + dy), weight=max(1.2, 2.5 * strength))
    stage.line(inner, (x - dx * 0.55, y - dy * 0.55), (x + dx * 0.55, y + dy * 0.55), weight=max(0.8, 1.1 * strength))


def _lilac_blossom(stage, cx, cy, radius, phase=0.0):
    if radius < 0.8:
        return
    large = stage.grid.size >= 42
    for index in range(5):
        angle = phase + index * tau / 5
        px = _clamp(cx + radius * 0.58 * cos(angle), 4.0, 96.0)
        py = _clamp(cy + radius * 0.58 * sin(angle), 4.0, 95.0)
        r_pet = max(0.8, radius * 0.46)
        stage.oval("#", px, py, r_pet + 0.65, r_pet + 0.65)
    for index in range(5):
        angle = phase + index * tau / 5
        px = _clamp(cx + radius * 0.58 * cos(angle), 4.0, 96.0)
        py = _clamp(cy + radius * 0.58 * sin(angle), 4.0, 95.0)
        r_pet = max(0.7, radius * 0.42)
        stage.oval("V" if index % 2 == 0 else "v", px, py, r_pet, r_pet)
        if large:
            stage.oval("l", px - 0.24 * radius, py - 0.24 * radius, r_pet * 0.50, r_pet * 0.50)
    stage.oval("O", cx, cy, max(0.75, radius * 0.36), max(0.75, radius * 0.36))
    stage.oval("G", cx, cy, max(0.55, radius * 0.26), max(0.55, radius * 0.26))
    if large:
        stage.oval("W", cx - 0.14 * radius, cy - 0.14 * radius, max(0.4, radius * 0.13), max(0.4, radius * 0.13))


_BOOK_PALETTES = (
    ("U", "V", "v", "G"),
    ("R", "r", "p", "G"),
    ("U", "g", "V", "Y"),
    ("U", "V", "l", "r"),
)


def _closed_grimoire(stage, cx, cy, width, height, tilt, variant=0, scale=1.0):
    if scale < 0.12:
        return
    large = stage.grid.size >= 42
    dark, mid, light, accent = _BOOK_PALETTES[variant % len(_BOOK_PALETTES)]
    hw = width * 0.5 * scale
    hh = height * 0.5 * scale

    def pt(dx, dy):
        x, y = _rot_pt(cx, cy, dx, dy, tilt)
        return _clamp(x, 3.0, 97.0), _clamp(y, 3.5, 97.0)

    pad = 1.05 * scale if large else 0.85 * scale
    stage.fill(
        "#",
        pt(-hw - pad, -hh - pad),
        pt(hw + pad, -hh - pad),
        pt(hw + pad, hh + pad),
        pt(-hw - pad, hh + pad),
    )
    stage.fill(dark, pt(-hw, -hh), pt(hw, -hh), pt(hw, hh), pt(-hw, hh))
    stage.fill(
        mid,
        pt(-hw + 0.6 * scale, -hh),
        pt(hw - 0.5 * scale, -hh),
        pt(hw - 0.5 * scale, -hh * 0.22),
        pt(-hw + 0.6 * scale, -hh * 0.22),
    )
    stage.fill(
        "Y",
        pt(-hw * 0.56, -hh * 0.28),
        pt(hw - 0.8 * scale, -hh * 0.28),
        pt(hw - 0.8 * scale, hh * 0.58),
        pt(-hw * 0.56, hh * 0.58),
    )
    stage.fill(
        "W",
        pt(-hw * 0.48, -hh * 0.12),
        pt(hw - 1.4 * scale, -hh * 0.12),
        pt(hw - 1.4 * scale, hh * 0.28),
        pt(-hw * 0.48, hh * 0.28),
    )
    stage.fill(dark, pt(-hw, -hh), pt(-hw * 0.54, -hh), pt(-hw * 0.54, hh), pt(-hw, hh))
    stage.line(
        light,
        pt(-hw + 0.9 * scale, -hh + 0.5 * scale),
        pt(hw - 1.0 * scale, -hh + 0.5 * scale),
        weight=max(0.8, 1.1 * scale),
    )
    stage.line("O", pt(-hw * 0.78, -hh + 0.4 * scale), pt(-hw * 0.78, hh - 0.4 * scale), weight=max(1.1, 1.8 * scale))
    stage.line("G", pt(-hw * 0.78, -hh * 0.35), pt(-hw * 0.78, hh * 0.35), weight=max(0.8, 1.1 * scale))
    clasp = pt(hw * 0.24, hh * 0.15)
    stage.oval("O", *clasp, max(0.75, 1.5 * scale), max(0.75, 1.5 * scale))
    stage.oval(accent, *clasp, max(0.5, 0.95 * scale), max(0.5, 0.95 * scale))
    if large:
        stage.line("O", pt(-hw * 0.42, hh * 0.12), pt(hw - 1.6 * scale, hh * 0.12), weight=0.8)
        stage.line(
            "G",
            pt(hw - 1.8 * scale, -hh + 0.6 * scale),
            pt(hw - 0.6 * scale, -hh + 0.6 * scale),
            weight=1.1 * scale,
        )
        stage.line(
            "G",
            pt(hw - 1.8 * scale, hh - 0.6 * scale),
            pt(hw - 0.6 * scale, hh - 0.6 * scale),
            weight=1.1 * scale,
        )


def _open_hat_grimoire(stage, cx, cy, tilt, scale, time):
    if scale < 0.12:
        return
    large = stage.grid.size >= 42

    def pt(dx, dy):
        x, y = _rot_pt(cx, cy, dx, dy, tilt, scale)
        return _clamp(x, 4.0, 96.0), _clamp(y, 3.0, 96.0)

    rib_sway = 1.8 * sin(time * tau / 540)
    stage.line("#", pt(13.0, 3.2), pt(14.5 + rib_sway, 11.8), weight=max(1.5, 3.2 * scale))
    stage.line("r", pt(13.0, 3.2), pt(14.3 + rib_sway, 11.1), weight=max(1.0, 1.7 * scale))
    if large:
        stage.line("p", pt(12.8, 3.6), pt(14.0 + rib_sway * 0.9, 9.8), weight=max(0.8, 1.0 * scale))

    for side in (-1, 1):
        stage.fill(
            "#",
            pt(0.0, -9.2),
            pt(side * 19.2, -0.4),
            pt(side * 17.8, 6.4),
            pt(0.0, -0.8),
        )
        stage.fill(
            "U",
            pt(0.0, -8.0),
            pt(side * 17.8, -0.2),
            pt(side * 16.6, 4.8),
            pt(0.0, -2.5),
        )
        stage.fill(
            "V",
            pt(side * 1.6, -6.7),
            pt(side * 16.0, -0.1),
            pt(side * 15.0, 3.0),
            pt(side * 1.6, -3.5),
        )
        stage.fill(
            "Y",
            pt(0.0, -2.8),
            pt(side * 15.6, 3.8),
            pt(side * 14.4, 5.8),
            pt(0.0, -0.4),
        )
        stage.line("W", pt(side * 1.4, -2.0), pt(side * 14.5, 4.4), weight=max(1.0, 1.6 * scale))
        if large:
            stage.line("v", pt(side * 2.8, -5.6), pt(side * 14.6, -0.3), weight=max(0.9, 1.2 * scale))
            stage.line(
                "G",
                pt(side * 13.0, -1.0),
                pt(side * 16.6, 0.4),
                pt(side * 15.8, 3.4),
                weight=max(1.0, 1.4 * scale),
            )
    stage.line("#", pt(0.0, -9.2), pt(0.0, -0.8), weight=max(1.6, 3.2 * scale))
    stage.line("O", pt(0.0, -8.2), pt(0.0, -1.8), weight=max(1.1, 2.2 * scale))
    stage.line("G", pt(0.0, -7.2), pt(0.0, -3.6), weight=max(0.8, 1.4 * scale))


def _book_avalanche(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4640:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 260, 4280, 360)
    portal_w = _window(time, 80, 220, 1340, 220)
    wobble_w = _window(time, 1280, 220, 2220, 120)
    tumble_u = smooth((time - 2200) / 320)
    bury = _window(time, 2300, 240, 3560, 260)
    shake = _window(time, 3400, 80, 3620, 80)
    hop = _arc(time, 3640, 540)
    land_dip = _arc(time, 4140, 240)
    poof_w = _window(time, 3620, 120, 4160, 220)
    shift_right = _window(time, 40, 320, 2180, 260)

    wobble_grow = 0.42 + 0.58 * smooth((time - 1280) / 860)
    tower_sway = sin((time - 1280) * tau / 500) * wobble_grow * wobble_w
    shake_osc = sin((time - 3400) * tau / 110) * shake

    actor_angle = -6.8 * tower_sway + 4.5 * shake_osc
    actor_squash = 0.08 * land_dip + 0.05 * _arc(time, 2420, 220)
    crouch = 0.24 * wobble_w + 0.30 * land_dip + 0.16 * _arc(time, 3540, 140)
    bob = 0.0
    body_shift = 3.8 * crouch
    lift = pixel(grid.size * 0.064 * hop)

    # 半埋阶段下沉角色并由前景书堆覆盖躯干，为头顶摊开的魔法书留出足够空间。
    actor_bottom = 100.0 + 20.0 * bury
    desired_center = 50.0 + 1.4 * shift_right - 5.8 * tower_sway + 2.4 * shake_osc

    look_stack = _window(time, 120, 220, 2240, 200)
    pose = replace(
        pose,
        gesture="book_avalanche",
        face=replace(
            pose.face,
            gaze=_blend(pose.face.gaze, -0.80 + 0.25 * tower_sway, look_stack),
            lean=_blend(pose.face.lean, -0.24 * tower_sway + 0.18 * shake_osc, max(wobble_w, shake)),
            lift=_blend(pose.face.lift, -0.22 * bury, mount),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.25 * hop + 0.16 * wobble_w,
        ribbon_lift=1.10 * hop + 0.12 * wobble_w,
        hair_swing=-0.65 * tower_sway - 0.55 * shake_osc,
        ribbon_swing=-0.52 * tower_sway,
        hem_swing=0.45 * tower_sway,
        right_step=-0.042 * hop,
        left_step=0.042 * hop,
        right_lift=0.040 * hop,
        left_lift=0.036 * hop,
    )

    backdrop = Stage(grid)
    if bury > 0.12:
        for bx, by, bw, bh, bt, bv in (
            (17.5, 74.0, 18.0, 8.4, -0.24, 2),
            (82.5, 75.0, 18.0, 8.4, 0.26, 0),
        ):
            _closed_grimoire(backdrop, bx, by + 6.0 * (1.0 - bury), bw, bh, bt, bv, scale=bury)

    picture = backdrop.image()
    actor, overflow, soles = backdrop.actor(
        paint,
        pose,
        center=desired_center,
        bottom=actor_bottom,
        angle=actor_angle,
        squash=actor_squash,
    )
    picture.alpha_composite(actor)

    apt, cx_stage = _actor_mapper(
        grid,
        backdrop,
        soles,
        pose,
        center=desired_center,
        bottom=actor_bottom,
        angle=actor_angle,
        squash=actor_squash,
    )

    props = Stage(grid)
    if portal_w > 0.06:
        _magic_circle(props, 16.5, 14.0, 12.5, 3.8, (time - 80) * tau / 960, portal_w)

    if time < 2600:
        stack_base_x = 16.5
        drop_specs = (
            (220, 91.5, 19.0, 9.4, 0.0, 0),
            (500, 81.4, 18.2, 9.2, 0.03, 1),
            (780, 71.2, 17.4, 9.0, -0.04, 2),
            (1060, 61.0, 16.8, 8.8, 0.07, 3),
        )
        for index, (start_t, rest_y, bw, bh, base_tilt, variant) in enumerate(drop_specs):
            if time < start_t:
                continue
            drop_u = _clamp((time - start_t) / 260.0, 0.0, 1.0)
            drop_s = smooth(drop_u)
            land_bounce = _arc(time, start_t + 240, 160)
            bx = _clamp(stack_base_x + (index + 1) * 2.2 * tower_sway + (1.4 if index == 3 else 0.0), 12.5, 86.0)
            by = _blend(15.5, rest_y, drop_s * drop_s) - 1.8 * land_bounce
            bt = base_tilt + (index + 1) * 0.060 * tower_sway
            bscale = 0.38 + 0.62 * smooth(min(1.0, drop_u * 2.2))
            if tumble_u > 0.0:
                bx = _blend(bx, 32.0 + index * 14.0, tumble_u)
                by = _blend(by, 83.0 - (index % 2) * 5.0, tumble_u) - (10.0 + 3.0 * index) * sin(pi * tumble_u)
                bt = bt + (0.65 if index % 2 == 0 else -0.58) * tumble_u
            _closed_grimoire(props, bx, by, bw, bh, bt, variant, scale=bscale)
            if 0.0 < drop_u < 0.45:
                _safe_spark(props, stack_base_x + (-5.0 if index % 2 else 5.0), 19.0, 2.6 * sin(pi * drop_u / 0.45))

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    reach_l = apt(27.5 - 3.5 * tower_sway, 58.0 - 2.5 * wobble_w + body_shift)
    reach_r = apt(74.0 + 2.2 * tower_sway, 55.5 + 2.5 * tower_sway + body_shift)
    bury_wave = sin(time * tau / 420) * bury
    buried_l = apt(29.0, 56.5 + 2.2 * bury_wave + body_shift)
    buried_r = apt(71.0, 56.5 - 2.2 * bury_wave + body_shift)
    hop_l = apt(27.5, 49.5 + body_shift)
    hop_r = apt(72.5, 49.5 + body_shift)

    raw_l, raw_r = left_rest, right_rest
    if time < 2360:
        w = _window(time, 120, 240, 2240, 120)
        raw_l = (_blend(raw_l[0], reach_l[0], w), _blend(raw_l[1], reach_l[1], w))
        raw_r = (_blend(raw_r[0], reach_r[0], w), _blend(raw_r[1], reach_r[1], w))
    elif time < 3640:
        raw_l = (_blend(raw_l[0], buried_l[0], bury), _blend(raw_l[1], buried_l[1], bury))
        raw_r = (_blend(raw_r[0], buried_r[0], bury), _blend(raw_r[1], buried_r[1], bury))
    else:
        cheer_w = _window(time, 3600, 140, 4180, 320)
        raw_l = (_blend(raw_l[0], hop_l[0], cheer_w), _blend(raw_l[1], hop_l[1], cheer_w))
        raw_r = (_blend(raw_r[0], hop_r[0], cheer_w), _blend(raw_r[1], hop_r[1], cheer_w))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )

    show_hands_over_pile = bury > 0.35 and time < 3640
    if not show_hands_over_pile:
        props.sleeve(left_shoulder, left_wrist, -1, folded=False)
        props.sleeve(right_shoulder, right_wrist, 1, folded=False)
        props.hand(left_wrist, -1)
        props.hand(right_wrist, 1)

    if bury > 0.08 or poof_w > 0.08:
        pile_scale = bury if time < 3640 else max(0.0, 1.0 - smooth((time - 3640) / 480))
        burst_out = smooth((time - 3640) / 440) if time >= 3640 else 0.0
        if pile_scale > 0.14:
            mound_specs = (
                (22.0, 90.0, 20.5, 9.2, -0.18, 0),
                (78.0, 90.0, 20.5, 9.2, 0.20, 1),
                (37.5, 83.5, 19.5, 8.8, 0.10, 2),
                (62.5, 84.0, 19.5, 8.8, -0.12, 3),
                (50.0, 91.5, 21.0, 9.0, 0.03, 0),
            )
            for idx, (mx, my, mw, mh, mt, mv) in enumerate(mound_specs):
                dir_x = -1.0 if mx < 50.0 else (1.0 if mx > 50.0 else (1.0 if idx % 2 else -1.0))
                px = mx + dir_x * 14.0 * burst_out
                py = my - 13.0 * burst_out + 5.0 * (1.0 - bury) * (1.0 - burst_out)
                _closed_grimoire(props, px, py, mw, mh, mt + dir_x * 0.50 * burst_out, mv, scale=pile_scale)

        if show_hands_over_pile:
            props.sleeve(left_shoulder, left_wrist, -1, folded=False)
            props.sleeve(right_shoulder, right_wrist, 1, folded=False)
            props.hand(left_wrist, -1)
            props.hand(right_wrist, 1)

        head_x, head_y = apt(50.0, 4.0 + body_shift)
        if time < 3640:
            hat_drop = smooth((time - 2340) / 260)
            hat_y = _blend(8.0, head_y - 4.8, hat_drop) + 0.8 * sin(time * tau / 360) * bury
            hat_tilt = 0.07 + 0.14 * shake_osc - actor_angle * pi / 180.0
            _open_hat_grimoire(props, head_x, hat_y, hat_tilt, min(1.0, hat_drop) * bury, time)
        elif pile_scale > 0.16:
            _open_hat_grimoire(
                props,
                head_x + 15.0 * burst_out,
                head_y - 10.0 * burst_out,
                0.35 * burst_out,
                pile_scale,
                time,
            )

    if 2520 < time < 3580:
        dizzy_w = _window(time, 2520, 160, 3420, 160)
        head_x, head_y = apt(50.0, 4.0 + body_shift)
        for index in range(3):
            theta = (time - 2520) * tau / 900 + index * tau / 3
            sx = head_x + 18.5 * cos(theta)
            sy = max(6.5, head_y - 11.0 + 3.0 * sin(theta))
            _safe_spark(props, sx, sy, 2.3 * dizzy_w)

    if 2220 < time < 2920:
        page_w = _window(time, 2220, 120, 2680, 240)
        for index in range(3):
            prog = (time - 2220) / 700.0
            px = _clamp(28.0 + 22.0 * index + 8.0 * sin(tau * prog + index), 8.0, 92.0)
            py = _clamp(42.0 - 20.0 * sin(pi * prog) + 14.0 * prog + index * 4.0, 8.0, 86.0)
            ptilt = 0.6 * sin(tau * prog * 1.5 + index)
            p1 = _rot_pt(px, py, -3.2, -1.8, ptilt)
            p2 = _rot_pt(px, py, 3.2, -1.5, ptilt)
            p3 = _rot_pt(px, py, 2.8, 2.0, ptilt)
            p4 = _rot_pt(px, py, -2.8, 1.8, ptilt)
            props.fill("#", p1, p2, p3, p4)
            props.fill(
                "W" if index % 2 == 0 else "Y",
                _rot_pt(px, py, -2.2, -1.0, ptilt),
                _rot_pt(px, py, 2.2, -0.8, ptilt),
                _rot_pt(px, py, 1.9, 1.1, ptilt),
                _rot_pt(px, py, -1.9, 1.0, ptilt),
            )
            if page_w > 0.35 and index == 1:
                _safe_spark(props, px + 5.0, py - 4.0, 2.3 * page_w)

    if poof_w > 0.08:
        for index in range(6):
            theta = index * tau / 6 + (time - 3620) * tau / 1800
            spread = 24.0 + 18.0 * smooth((time - 3620) / 520)
            sx = cx_stage + spread * cos(theta)
            sy = 58.0 + 24.0 * sin(theta) - 8.0 * hop
            _safe_spark(props, sx, sy, 3.8 * poof_w)

    picture.alpha_composite(props.image())
    return picture, overflow, () if (lift or bury > 0.02) else soles, (0, -lift)


def _turn_angles(time, schedule, delays=(0, 40, 80, 120)):
    layers = []
    for delay in delays:
        current = 0
        for start_t, target in schedule:
            if time >= start_t + delay:
                current = target
        layers.append(current)
    return tuple(layers)


def _shoulder_anchors(facing, body_shift):
    if facing == 7:
        return (
            (39.5, 63.0 + body_shift),
            (61.5, 63.0 + body_shift),
            (34.5, 75.0 + body_shift),
            (66.5, 75.0 + body_shift),
        )
    if facing == 6:
        return (
            (47.5, 63.5 + body_shift),
            (52.5, 63.5 + body_shift),
            (42.5, 74.5 + body_shift),
            (54.0, 75.5 + body_shift),
        )
    if facing == 1:
        return (
            (38.5, 63.0 + body_shift),
            (60.5, 63.0 + body_shift),
            (33.5, 75.0 + body_shift),
            (65.5, 75.0 + body_shift),
        )
    return (37.0, 62.0 + body_shift), (63.0, 62.0 + body_shift), (31.0, 75.0 + body_shift), (69.0, 75.0 + body_shift)


def _ornate_side_mirror(grid, cx, cy, show, time):
    frame = Stage(grid)
    mask = Stage(grid)
    rim = Stage(grid)
    if show < 0.08:
        return frame.image(), mask.image().getchannel("A"), rim.image()

    large = grid.size >= 42

    # 镜面采用左侧略高、右侧微收的斜角透视，并保留左外侧金框厚边以呈现立于左前方的立体感。
    def pt(dx, dy):
        persp = 1.0 - 0.0085 * dx
        x = cx + dx * show
        y = cy + dy * persp * show
        return _clamp(x, 3.0, 97.0), _clamp(y, 3.5, 96.5)

    def rect(hw, hh):
        return (pt(-hw, -hh), pt(hw, -hh), pt(hw, hh), pt(-hw, hh))

    frame.fill("#", pt(-15.6, -29.2), pt(-13.4, -29.8), pt(-13.4, 29.8), pt(-15.6, 29.2))
    frame.fill("O", pt(-14.8, -28.4), pt(-13.5, -28.9), pt(-13.5, 28.9), pt(-14.8, 28.4))
    frame.fill("U", pt(-14.4, -26.8), pt(-13.8, -27.2), pt(-13.8, 27.2), pt(-14.4, 26.8))

    for key, hw, hh in (
        ("#", 13.9, 29.8),
        ("O", 13.0, 28.8),
        ("Y", 12.1, 27.8),
        ("G", 11.1, 26.6),
        ("O", 10.4, 25.8),
        ("U", 9.9, 25.2),
    ):
        frame.fill(key, *rect(hw, hh))

    inside = rect(9.5, 24.4)
    mask.fill("W", *inside)
    frame.fill("V", *inside)
    frame.fill("v", pt(-9.5, 8.0), pt(9.5, -12.0), pt(9.5, 24.4), pt(-9.5, 24.4))
    frame.fill("l", pt(-9.5, 17.0), pt(9.5, -1.0), pt(9.5, 24.4), pt(-9.5, 24.4))

    drift = sin(time * tau / 2400) * 2.4
    for start, band_w, key in ((-3.4, 3.0, "l"), (2.4, 1.7, "L")):
        top_x = _clamp(start + drift * 0.45, -9.0, 9.0 - band_w)
        bot_x = _clamp(top_x - 6.4, -9.3, 9.0 - band_w)
        frame.fill(key, pt(top_x, -24.0), pt(top_x + band_w, -24.0), pt(bot_x + band_w, 24.0), pt(bot_x, 24.0))

    # 边框装饰独立绘制在顶层，使镜内倒影位于金框以内，探出的手臂则覆盖于边框之前。
    for side in (-1, 1):
        rim.line("#", pt(side * 11.8, -28.8), pt(side * 11.8, 28.8), weight=max(1.2, 2.7 * show))
        rim.line("O", pt(side * 11.6, -28.2), pt(side * 11.6, 28.2), weight=max(0.9, 1.7 * show))
        rim.line("G", pt(side * 11.2, -27.0), pt(side * 11.2, 27.0), weight=max(0.7, 1.0 * show))
    for end_y in (-27.2, 27.2):
        rim.line("#", pt(-13.5, end_y), pt(13.5, end_y), weight=max(1.2, 2.7 * show))
        rim.line("O", pt(-12.7, end_y), pt(12.7, end_y), weight=max(0.9, 1.7 * show))
        rim.line("G", pt(-11.8, end_y), pt(11.8, end_y), weight=max(0.7, 1.0 * show))

    if show > 0.30:
        for sx in (-1, 1):
            for sy in (-1, 1):
                stud = pt(sx * 11.6, sy * 27.0)
                rim.oval("#", *stud, max(0.9, 2.3 * show), max(0.9, 2.3 * show))
                rim.oval("O", *stud, max(0.7, 1.6 * show), max(0.7, 1.6 * show))
                rim.oval("G", *stud, max(0.45, 0.9 * show), max(0.45, 0.9 * show))
        crest = (pt(-6.8, -28.0), pt(-3.0, -31.8), pt(0.0, -33.2), pt(3.0, -31.8), pt(6.8, -28.0))
        rim.fill("#", *crest)
        rim.fill("O", pt(-5.4, -28.2), pt(-2.2, -31.0), pt(0.0, -32.0), pt(2.2, -31.0), pt(5.4, -28.2))
        rim.fill("G", pt(-3.5, -28.6), pt(0.0, -31.0), pt(3.5, -28.6))
        gem = pt(0.0, -29.8)
        rim.oval("U", *gem, max(0.8, 1.9 * show), max(0.7, 1.5 * show))
        rim.oval("v", *gem, max(0.5, 0.95 * show), max(0.5, 0.75 * show))
        if large and show > 0.62:
            vine = [
                pt(vx, vy) for vx, vy in ((-11.8, -20.0), (-13.1, -12.0), (-12.4, -4.0), (-11.3, 4.0), (-12.8, 12.0))
            ]
            rim.line("U", *vine, weight=2.0 * show)
            rim.line("v", *vine, weight=1.0 * show)
            rim.flower(*pt(-12.2, -12.0), 3.0 * show, "U")
            rim.flower(*pt(0.0, 27.8), 3.4 * show, "O")

    return frame.image(), mask.image().getchannel("A"), rim.image()


def _mirror_prank(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4640:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 320, 4240, 400)
    mirror_show = _window(time, 80, 380, 4120, 440)
    pat_w = _window(time, 520, 160, 880, 140)
    wave_sync = _window(time, 960, 140, 1340, 140)
    puzzle_w = _window(time, 1380, 180, 2000, 160)
    # 镜中身影比本体晚 400 ms 才停下挥手，构成慢半拍的喜剧反差。
    mirror_wave_lag = _window(time, 960, 160, 1740, 160)
    prank_reach = _window(time, 2080, 240, 3240, 240)
    touch_w = _window(time, 2700, 200, 3240, 200)
    farewell = _window(time, 3360, 200, 4080, 280)
    hop = _arc(time, 3440, 440)

    r_head, r_shoulder, r_skirt, r_feet = _turn_angles(
        time,
        (
            (120, 7),
            (440, 6),
            (920, 7),
            (4160, 0),
        ),
    )
    m_head, m_shoulder, m_skirt, m_feet = _turn_angles(
        time,
        (
            (120, 7),
            (440, 6),
            (920, 7),
            (1760, 0),
            (2160, 7),
        ),
    )

    # 镜面交互阶段轻微缩小主体比例并右移，为左侧斜角魔镜与中间递花区域留出完整空间。
    real_scale = 1.0 - 0.24 * mount
    crouch = 0.14 * puzzle_w + 0.16 * _arc(time, 3860, 180)
    bob = 0.0
    body_shift = 3.8 * crouch
    lift = pixel(grid.size * 0.042 * hop)

    surprise_lean = _window(time, 2080, 200, 2700, 220)
    actor_angle = 3.6 * puzzle_w - 3.6 * surprise_lean + 2.4 * touch_w + 1.8 * sin((time - 3360) * tau / 460) * farewell
    desired_center = 50.0 + 9.4 * mount - 1.2 * puzzle_w - 1.4 * touch_w - 0.8 * surprise_lean

    real_gaze = -0.55 if r_head == 7 else (0.0 if r_head == 6 else -0.75)
    real_pose = replace(
        pose,
        gesture="mirror_prank",
        head=r_head,
        shoulder=r_shoulder,
        skirt=r_skirt,
        feet=r_feet,
        face=replace(
            pose.face,
            gaze=_blend(pose.face.gaze, real_gaze, mount),
            lean=_blend(pose.face.lean, 0.24 * puzzle_w - 0.20 * surprise_lean, max(puzzle_w, surprise_lean)),
            lift=_blend(pose.face.lift, 0.0, mount),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.0 * hop,
        ribbon_lift=0.9 * hop,
        hair_swing=-0.45 * sin((time - 3360) * tau / 460) * farewell,
        ribbon_swing=-0.38 * sin((time - 3360) * tau / 460) * farewell,
        right_step=-0.032 * hop,
        left_step=0.032 * hop,
        right_lift=0.030 * hop,
        left_lift=0.026 * hop,
    )

    mx, my = 18.2, 52.5
    frame_img, inner_mask, rim_img = _ornate_side_mirror(grid, mx, my, mirror_show, time)
    picture = frame_img

    mirror_scale = _blend(0.54, 0.57, prank_reach)
    if mirror_show > 0.22:
        # 镜内倒影在水平翻转前采用与本体对称的朝向与表情，翻转后自然面向镜外本体。
        m_gaze = 0.0 if m_head == 6 else -0.55
        if time < 1760:
            m_face = Face(0.0, 0.0, 1.0, blush=0.68, smile=1.0, jaw=0.55, gaze=m_gaze)
        elif time < 2160:
            m_face = Face(0.0, 1.0, 1.0, blush=0.72, smile=1.0, gaze=-0.55, mouth_style="cat")
        elif time < 3320:
            m_face = Face(1.05, 1.05, blush=0.78, smile=1.0, jaw=0.42, gaze=m_gaze, mouth_style="cat")
        else:
            m_face = Face(0.0, 0.0, 1.0, blush=0.82, smile=1.0, jaw=0.75, gaze=m_gaze)

        m_pose = replace(
            pose,
            gesture="mirror_prank",
            head=m_head,
            shoulder=m_shoulder,
            skirt=m_skirt,
            feet=m_feet,
            face=m_face,
            crouch=0.0,
            bob=0.0,
            hair_lift=0.25 * farewell,
            ribbon_lift=0.20 * farewell,
            hair_swing=0.0,
            ribbon_swing=0.0,
            hem_swing=0.0,
            right_step=0.0,
            left_step=0.0,
            right_lift=0.0,
            left_lift=0.0,
        )
        m_stage = Stage(grid)
        m_actor, m_ovf, _ = m_stage.actor(paint, m_pose, center=50.0, bottom=100.0, scale=mirror_scale)
        overflow_mirror = m_ovf
        m_apt, _ = _actor_mapper(grid, m_stage, (), m_pose, center=50.0, bottom=100.0, scale=mirror_scale)

        ml_sh_l, mr_sh_l, ml_rest_l, mr_rest_l = _shoulder_anchors(m_shoulder, 0.0)
        ml_sh = m_apt(*ml_sh_l)
        mr_sh = m_apt(*mr_sh_l)
        ml_rest = m_apt(*ml_rest_l)
        mr_rest = m_apt(*mr_rest_l)

        m_pat_osc = sin((time - 520) * tau / 320) * pat_w
        ml_pat = m_apt(37.5, 69.0)
        mr_pat = m_apt(43.5, 48.0 + 1.6 * m_pat_osc)
        m_wave_osc = sin((time - 960) * tau / 300) * max(mirror_wave_lag, farewell)
        ml_wave = m_apt(26.5 + 3.0 * m_wave_osc, 50.5 - 1.4 * abs(m_wave_osc))
        m_cheeky_l = m_apt(37.0, 58.0)
        ml_poke = m_apt(23.0, 60.5)

        ml_raw, mr_raw = ml_rest, mr_rest
        if pat_w > 0.0:
            ml_raw = (_blend(ml_raw[0], ml_pat[0], pat_w), _blend(ml_raw[1], ml_pat[1], pat_w))
            mr_raw = (_blend(mr_raw[0], mr_pat[0], pat_w), _blend(mr_raw[1], mr_pat[1], pat_w))
        if mirror_wave_lag > 0.0:
            ml_raw = (_blend(ml_raw[0], ml_wave[0], mirror_wave_lag), _blend(ml_raw[1], ml_wave[1], mirror_wave_lag))
        cheeky_w = _window(time, 1740, 120, 2120, 120)
        if cheeky_w > 0.0:
            ml_raw = (_blend(ml_raw[0], m_cheeky_l[0], cheeky_w), _blend(ml_raw[1], m_cheeky_l[1], cheeky_w))
        if prank_reach > 0.0:
            ml_raw = (_blend(ml_raw[0], ml_poke[0], prank_reach), _blend(ml_raw[1], ml_poke[1], prank_reach))
        if farewell > 0.0:
            ml_raw = (_blend(ml_raw[0], ml_wave[0], farewell), _blend(ml_raw[1], ml_wave[1], farewell))

        ml_w = _safe_wrist(ml_sh, ml_raw, scale=mirror_scale)
        mr_w = _safe_wrist(mr_sh, mr_raw, scale=mirror_scale)

        m_composed = Image.new("RGBA", (grid.size, grid.size))
        if m_shoulder == 6:
            m_far = Stage(grid)
            m_far.sleeve(ml_sh, ml_w, -1, scale=mirror_scale)
            m_far.hand(ml_w, -1, scale=mirror_scale)
            m_composed.alpha_composite(m_far.image())
        m_composed.alpha_composite(m_actor)
        m_near = Stage(grid)
        if m_shoulder != 6:
            m_near.sleeve(ml_sh, ml_w, -1, scale=mirror_scale, folded=cheeky_w > 0.4)
            m_near.hand(ml_w, -1, scale=mirror_scale)
        m_near.sleeve(mr_sh, mr_w, 1, scale=mirror_scale, folded=pat_w > 0.3)
        m_near.hand(mr_w, 1, scale=mirror_scale)
        m_composed.alpha_composite(m_near.image())

        # 水平翻转倒影使镜内人物朝右回望，且头顶条纹蝴蝶结保持镜像对称。
        flipped = m_composed.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        placed = Image.new("RGBA", (grid.size, grid.size))
        shift_x = pixel((mx - 1.0 + 0.7 * prank_reach - 50.0) * m_stage.scale)
        shift_y = pixel((89.0 - 100.0) * m_stage.scale)
        placed.paste(flipped, (shift_x, shift_y))
        clipped = Image.composite(placed, Image.new("RGBA", placed.size), inner_mask)
        picture.alpha_composite(clipped)

        if grid.size >= 40:
            sheen = Stage(grid)
            sheen.line("L", (mx - 7.4, my - 18.0), (mx - 1.2, my - 23.2), weight=1.2)
            sheen.line("W", (mx - 6.4, my - 14.0), (mx + 1.8, my - 20.6), weight=1.0)
            sheen_clipped = Image.composite(sheen.image(), Image.new("RGBA", placed.size), inner_mask)
            picture.alpha_composite(sheen_clipped)
    else:
        overflow_mirror = 0

    picture.alpha_composite(rim_img)

    stage = Stage(grid)
    real_pitch = _blend(-_CHIN_UP_DEGREES, 2.5, touch_w)
    real_paint = partial(paint, pitch=real_pitch, head_lift=mount)
    actor, overflow, soles = stage.actor(
        real_paint,
        real_pose,
        center=desired_center,
        scale=real_scale,
        angle=actor_angle,
    )
    overflow = max(overflow, overflow_mirror)

    apt, _ = _actor_mapper(
        grid,
        stage,
        soles,
        real_pose,
        center=desired_center,
        scale=real_scale,
        angle=actor_angle,
    )

    l_sh_l, r_sh_l, l_rest_l, r_rest_l = _shoulder_anchors(r_shoulder, body_shift)
    left_shoulder = apt(*l_sh_l)
    right_shoulder = apt(*r_sh_l)
    left_rest = apt(*l_rest_l)
    right_rest = apt(*r_rest_l)

    poke_sh = (29.5, 66.4)
    poke_target = (29.5 + 7.4 * prank_reach, 66.2 - 2.6 * prank_reach)
    poke_w = _safe_wrist(poke_sh, poke_target, scale=mirror_scale)
    flower_x = poke_w[0] + 1.8 * prank_reach
    flower_y = poke_w[1] - 4.4 * prank_reach

    pat_osc = sin((time - 520) * tau / 320) * pat_w
    pat_l = apt(37.5, 69.0 + body_shift)
    pat_r = apt(43.5, 48.0 + 1.6 * pat_osc + body_shift)
    wave_osc = sin((time - 960) * tau / 300) * wave_sync
    wave_l = apt(29.0 + 2.4 * wave_osc, 50.5 - 1.4 * abs(wave_osc) + body_shift)
    puz_l = apt(35.0, 74.0 + body_shift)
    puz_r = apt(51.5, 57.5 + body_shift)
    surp_l = apt(30.5, 58.0 + body_shift)
    surp_r = apt(68.5, 58.0 + body_shift)
    touch_l = (flower_x + 2.6, flower_y + 4.4)
    touch_r = apt(55.5, 62.5 + body_shift)
    bye_osc = sin((time - 3360) * tau / 300) * farewell
    bye_l = apt(29.0 + 2.4 * bye_osc, 50.0 - 1.4 * abs(bye_osc) + body_shift)
    bye_r = apt(67.5, 71.5 + body_shift)

    raw_l, raw_r = left_rest, right_rest
    if pat_w > 0.0:
        raw_l = (_blend(raw_l[0], pat_l[0], pat_w), _blend(raw_l[1], pat_l[1], pat_w))
        raw_r = (_blend(raw_r[0], pat_r[0], pat_w), _blend(raw_r[1], pat_r[1], pat_w))
    if wave_sync > 0.0:
        raw_l = (_blend(raw_l[0], wave_l[0], wave_sync), _blend(raw_l[1], wave_l[1], wave_sync))
    if puzzle_w > 0.0:
        raw_l = (_blend(raw_l[0], puz_l[0], puzzle_w), _blend(raw_l[1], puz_l[1], puzzle_w))
        raw_r = (_blend(raw_r[0], puz_r[0], puzzle_w), _blend(raw_r[1], puz_r[1], puzzle_w))
    if surprise_lean > 0.0:
        raw_l = (_blend(raw_l[0], surp_l[0], surprise_lean), _blend(raw_l[1], surp_l[1], surprise_lean))
        raw_r = (_blend(raw_r[0], surp_r[0], surprise_lean), _blend(raw_r[1], surp_r[1], surprise_lean))
    if touch_w > 0.0:
        raw_l = (_blend(raw_l[0], touch_l[0], touch_w), _blend(raw_l[1], touch_l[1], touch_w))
        raw_r = (_blend(raw_r[0], touch_r[0], touch_w), _blend(raw_r[1], touch_r[1], touch_w))
    if farewell > 0.0:
        raw_l = (_blend(raw_l[0], bye_l[0], farewell), _blend(raw_l[1], bye_l[1], farewell))
        raw_r = (_blend(raw_r[0], bye_r[0], farewell), _blend(raw_r[1], bye_r[1], farewell))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
        scale=real_scale,
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
        scale=real_scale,
    )

    if r_shoulder == 6:
        far_stage = Stage(grid)
        far_stage.sleeve(left_shoulder, left_wrist, -1, scale=real_scale, folded=False)
        far_stage.hand(left_wrist, -1, scale=real_scale)
        picture.alpha_composite(far_stage.image())

    picture.alpha_composite(actor)

    props = Stage(grid)
    if r_shoulder != 6:
        props.sleeve(left_shoulder, left_wrist, -1, scale=real_scale, folded=False)
        props.hand(left_wrist, -1, scale=real_scale)
    props.sleeve(
        right_shoulder,
        right_wrist,
        1,
        scale=real_scale,
        folded=pat_w > 0.3 or puzzle_w > 0.4 or touch_w > 0.4,
    )
    props.hand(right_wrist, 1, scale=real_scale)

    if prank_reach > 0.10:
        portal_x, portal_y = 30.6, 66.0
        _magic_circle(props, portal_x, portal_y, 2.0, 5.2, time * tau / 760, prank_reach, outer="V", inner="G")
        props.sleeve(poke_sh, poke_w, 1, scale=mirror_scale)
        props.hand(poke_w, 1, scale=mirror_scale)
        props.line("U", poke_w, (flower_x, flower_y), weight=max(1.1, 1.9 * prank_reach))
        _lilac_blossom(props, flower_x, flower_y, 5.0 * prank_reach, time * tau / 2200)
        if touch_w > 0.25:
            _safe_spark(props, flower_x + 1.6, flower_y - 5.0, 3.8 * touch_w)
            _safe_spark(props, flower_x - 3.4, flower_y + 3.2, 2.5 * touch_w)

    if 80 < time < 520 or 4040 < time < 4560:
        glint = _arc(time, 80, 440) + _arc(time, 4040, 520)
        _safe_spark(props, mx, my, 8.5 * glint)
        for index in range(4):
            theta = index * tau / 4 + time / 420
            _safe_spark(props, mx + 13.0 * cos(theta), my + 18.0 * sin(theta), 2.8 * glint)

    if farewell > 0.08 or (4000 < time < 4520):
        petal_w = max(farewell, _arc(time, 4000, 520))
        for index in range(4):
            prog = ((time - 3320) / 1160 + index * 0.25) % 1.0
            fade = petal_w * sin(pi * prog)
            px = 14.0 + 26.0 * prog + 4.0 * sin(tau * prog + index)
            py = 18.0 + 54.0 * prog + 3.5 * cos(tau * prog + index)
            _petal_stroke(props, px, py, 0.7 * sin(tau * prog + index), fade, variant=index)

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _mirror_pond(stage, cx, cy, rx, ry, show, time, ripple, splash):
    if show < 0.08:
        return
    large = stage.grid.size >= 42
    r_x = rx * show
    r_y = ry * show
    stage.oval("#", cx, cy, r_x + 1.5 * show, r_y + 1.3 * show)
    stage.oval("O", cx, cy, r_x + 0.7 * show, r_y + 0.7 * show)
    stage.oval("G", cx, cy - 0.25 * show, r_x + 0.1 * show, r_y + 0.2 * show)
    stage.oval("U", cx, cy, r_x - 1.1 * show, r_y - 0.85 * show)
    stage.oval("g", cx, cy + 0.2 * show, r_x - 2.2 * show, r_y - 1.45 * show)
    stage.oval("u", cx - 0.6 * show, cy - 0.2 * show, (r_x - 4.0 * show) * 0.85, (r_y - 2.2 * show) * 0.78)
    wave_x = 2.4 * sin(time * tau / 1400) * show
    stage.oval("v", cx + wave_x, cy + 0.6 * show, max(1.0, r_x * 0.42), max(0.5, r_y * 0.30))
    stage.oval("w", cx - wave_x * 0.7, cy - 0.7 * show, max(1.0, r_x * 0.32), max(0.45, r_y * 0.22))

    if large:
        for sx, sy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ox = cx + sx * (r_x + 0.6 * show)
            oy = cy + sy * (r_y + 0.5 * show)
            stage.oval("#", ox, oy, 1.7 * show, 1.5 * show)
            stage.oval("G", ox, oy, 1.0 * show, 0.9 * show)

    if ripple > 0.06:
        ring = _ring_points(cx, cy, r_x * (0.28 + 0.54 * ripple), r_y * (0.28 + 0.54 * ripple), 18)
        stage.line("W" if ripple < 0.6 else "w", *ring, weight=max(0.8, 1.6 * (1.0 - 0.35 * ripple)))

    if splash > 0.08:
        ring2 = _ring_points(cx, cy, r_x * (0.35 + 0.65 * splash), r_y * (0.35 + 0.65 * splash), 18)
        stage.line("W", *ring2, weight=max(1.0, 2.0 * splash))
        for index in range(5):
            ang = -pi * (0.14 + 0.72 * index / 4)
            dist_r = (5.0 + 13.5 * splash) * show
            dx = cx + dist_r * cos(ang)
            dy = cy - 2.0 + dist_r * sin(ang)
            stage.oval(
                "u" if index % 2 else "w",
                _clamp(dx, 5.0, 95.0),
                _clamp(dy, 6.0, 93.0),
                1.4 * splash,
                1.6 * splash,
            )
            if large and index in (1, 3):
                _safe_spark(stage, dx, dy - 3.0, 2.6 * splash)


def _vine_fishing_rod(stage, butt, grip, tip, show, arch=9.5):
    if show < 0.08:
        return
    large = stage.grid.size >= 42
    ctrl = (
        (grip[0] + tip[0]) * 0.5 + 1.5,
        min(grip[1], tip[1]) - arch * show,
    )
    rod_pts = [butt]
    for step in range(9):
        u = step / 8.0
        inv = 1.0 - u
        rx = inv * inv * grip[0] + 2.0 * inv * u * ctrl[0] + u * u * tip[0]
        ry = inv * inv * grip[1] + 2.0 * inv * u * ctrl[1] + u * u * tip[1]
        rod_pts.append((_clamp(rx, 4.0, 96.0), _clamp(ry, 4.0, 95.0)))

    stage.line("#", *rod_pts, weight=max(1.8, 3.8 * show))
    stage.line("O", *rod_pts, weight=max(1.1, 2.2 * show))
    stage.line("G", *rod_pts[1:], weight=max(0.8, 1.1 * show))

    for index in (2, 4, 6, 7):
        px, py = rod_pts[index]
        nx, ny = rod_pts[index + 1]
        stage.line("U", (px - 1.4, py + 1.0), (nx + 1.2, ny - 1.0), weight=max(1.0, 1.8 * show))
        if large:
            stage.line("v", (px - 0.7, py + 0.5), (nx + 0.7, ny - 0.5), weight=1.0 * show)
    if show > 0.45:
        for index in (3, 6):
            fx, fy = rod_pts[index]
            stage.oval("#", fx, fy - 1.8, 1.8 * show, 1.8 * show)
            stage.oval("p" if index == 3 else "v", fx, fy - 1.8, 1.2 * show, 1.2 * show)
            if large:
                stage.oval("W", fx, fy - 1.8, 0.5 * show, 0.5 * show)


def _gear_sakura_treasure(stage, cx, cy, scale, angle, time):
    if scale < 0.10:
        return
    large = stage.grid.size >= 42
    r = 9.8 * scale
    count = 8 if large else 6
    half_base = 0.22 * tau / count
    half_tip = 0.14 * tau / count

    def tooth(idx, inner, outer, extra=0.0):
        theta = angle + tau * idx / count
        return (
            (
                _clamp(cx + inner * cos(theta - half_base - extra), 4.0, 96.0),
                _clamp(cy + inner * sin(theta - half_base - extra), 4.0, 95.0),
            ),
            (
                _clamp(cx + outer * cos(theta - half_tip - extra), 4.0, 96.0),
                _clamp(cy + outer * sin(theta - half_tip - extra), 4.0, 95.0),
            ),
            (
                _clamp(cx + outer * cos(theta + half_tip + extra), 4.0, 96.0),
                _clamp(cy + outer * sin(theta + half_tip + extra), 4.0, 95.0),
            ),
            (
                _clamp(cx + inner * cos(theta + half_base + extra), 4.0, 96.0),
                _clamp(cy + inner * sin(theta + half_base + extra), 4.0, 95.0),
            ),
        )

    for idx in range(count):
        stage.fill("#", *tooth(idx, r * 0.72, r * 1.25, 0.03))
    stage.oval("#", cx, cy, r * 0.98, r * 0.98)
    for idx in range(count):
        stage.fill("O", *tooth(idx, r * 0.75, r * 1.15))
    stage.oval("O", cx, cy, r * 0.88, r * 0.88)
    stage.oval("G", cx, cy, r * 0.72, r * 0.72)
    stage.oval("Y", cx - 0.6 * scale, cy - 0.6 * scale, r * 0.44, r * 0.44)
    stage.oval("#", cx, cy, r * 0.30, r * 0.30)
    stage.oval("U", cx, cy, r * 0.22, r * 0.22)

    fx, fy = cx + 5.2 * scale, cy - 4.2 * scale
    fr = 7.0 * scale
    if large:
        stage.line(
            "#",
            (cx - 6.0 * scale, cy + 5.4 * scale),
            (cx + 1.0 * scale, cy + 2.4 * scale),
            (fx, fy),
            weight=2.6 * scale,
        )
        stage.line(
            "U",
            (cx - 5.6 * scale, cy + 5.0 * scale),
            (cx + 1.0 * scale, cy + 2.2 * scale),
            (fx, fy),
            weight=1.6 * scale,
        )
        stage.fill(
            "#",
            (fx - 4.0 * scale, fy - 4.0 * scale),
            (fx - 7.8 * scale, fy - 6.8 * scale),
            (fx - 5.6 * scale, fy - 1.6 * scale),
        )
        stage.fill(
            "M",
            (fx - 4.0 * scale, fy - 3.8 * scale),
            (fx - 6.8 * scale, fy - 5.8 * scale),
            (fx - 5.2 * scale, fy - 2.2 * scale),
        )
    for idx in range(5):
        theta = idx * tau / 5 + 0.16 * sin(time * tau / 1400)
        px = _clamp(fx + fr * 0.56 * cos(theta), 4.0, 96.0)
        py = _clamp(fy + fr * 0.56 * sin(theta), 4.0, 95.0)
        stage.oval("#", px, py, fr * 0.46 + 0.65, fr * 0.46 + 0.65)
    for idx in range(5):
        theta = idx * tau / 5 + 0.16 * sin(time * tau / 1400)
        px = _clamp(fx + fr * 0.56 * cos(theta), 4.0, 96.0)
        py = _clamp(fy + fr * 0.56 * sin(theta), 4.0, 95.0)
        stage.oval("j", px, py, fr * 0.43, fr * 0.43)
        stage.oval("p", px - 0.14 * fr, py - 0.14 * fr, fr * 0.34, fr * 0.34)
        if large:
            stage.oval("W", px - 0.22 * fr, py - 0.22 * fr, fr * 0.16, fr * 0.16)
    stage.oval("O", fx, fy, fr * 0.30, fr * 0.30)
    stage.oval("G", fx, fy, fr * 0.22, fr * 0.22)
    stage.oval("W", fx - 0.1 * fr, fy - 0.1 * fr, max(0.45, fr * 0.11), max(0.45, fr * 0.11))


def _fishing_portal(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4760:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 280, 4400, 360)
    pond_show = _window(time, 120, 320, 3600, 440)
    rod_show = _window(time, 140, 280, 2220, 180)
    dip1 = _arc(time, 720, 300)
    dip2 = _arc(time, 1120, 320)
    dip = max(dip1, 1.25 * dip2)
    pull = _window(time, 1440, 320, 2120, 180)
    strain = sin((time - 1440) * tau / 220) * pull
    splash = _arc(time, 2180, 520)
    recoil = _arc(time, 2600, 280)
    hop = _arc(time, 2940, 480)
    showoff = _window(time, 2880, 280, 4080, 320)
    fish_stance = _window(time, 80, 240, 2400, 240)

    f_head, f_shoulder, f_skirt, f_feet = _turn_angles(
        time,
        (
            (80, 1),
            (2480, 0),
        ),
    )

    showoff_sway = sin((time - 2940) * tau / 860) * showoff
    actor_angle = -0.6 * dip + 8.8 * pull + 0.9 * strain + 2.8 * recoil + 0.6 * showoff_sway
    actor_squash = 0.04 * recoil
    crouch = (
        0.14 * fish_stance
        + 0.22 * dip
        + 0.24 * pull
        + 0.38 * recoil
        + 0.14 * hop
        + 0.20 * _arc(time, 3400, 180)
        + 0.08 * showoff
    )
    bob = 0.0
    body_shift = 3.8 * crouch
    lift = pixel(grid.size * 0.054 * hop)

    # 后仰拉竿时同步向右回中，避免 45 度朝右站姿下左侧双马尾触边裁切。
    desired_center = 50.0 + 8.4 * pull + 2.4 * recoil + 0.8 * showoff_sway
    watch_pond = _window(time, 120, 240, 2440, 220)
    pose = replace(
        pose,
        gesture="fishing_portal",
        head=f_head,
        shoulder=f_shoulder,
        skirt=f_skirt,
        feet=f_feet,
        face=replace(
            pose.face,
            gaze=_blend(pose.face.gaze, 0.58 if f_head == 1 else 0.72, watch_pond),
            down=_blend(pose.face.down, 0.45 * (1.0 - 0.65 * pull), watch_pond),
            lean=_blend(
                pose.face.lean,
                -0.22 * pull + 0.16 * showoff_sway,
                max(pull, showoff),
            ),
            lift=_blend(pose.face.lift, 0.0, mount),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.1 * hop + 0.28 * pull,
        ribbon_lift=1.0 * hop + 0.22 * pull,
        hair_swing=0.48 * pull - 0.45 * showoff_sway,
        ribbon_swing=0.40 * pull,
        hem_swing=0.36 * pull,
        right_step=-0.036 * hop,
        left_step=0.036 * hop,
        right_lift=0.032 * hop,
        left_lift=0.030 * hop,
    )

    stage = Stage(grid)
    fish_pitch = _blend(-_CHIN_UP_DEGREES, 6.0, watch_pond * (1.0 - 0.85 * pull))
    actor_paint = partial(paint, pitch=fish_pitch, head_lift=0.0 if f_head == 1 else 1.0)
    actor, overflow, soles = stage.actor(
        actor_paint,
        pose,
        center=desired_center,
        angle=actor_angle,
        squash=actor_squash,
    )
    picture = actor

    # 魔镜水泊绘制在人物之后的前景地面层，使水泊、浮漂、水花与前景钓竿保持一致的空间前后关系。
    pond_x, pond_y = 73.5, 91.2
    pond_fg = Stage(grid)
    ripple = max(dip1, dip2, 0.7 * pull * (0.5 + 0.5 * sin(time * tau / 360)))
    _mirror_pond(pond_fg, pond_x, pond_y, 18.2, 5.2, pond_show, time, ripple, splash)
    if 120 < time < 420 or 3620 < time < 4040:
        pond_glint = _arc(time, 120, 300) + _arc(time, 3620, 420)
        _safe_spark(pond_fg, pond_x, pond_y - 1.5, 3.6 * pond_glint)
    picture.alpha_composite(pond_fg.image())

    apt, cx_stage = _actor_mapper(
        grid,
        stage,
        soles,
        pose,
        center=desired_center,
        angle=actor_angle,
        squash=actor_squash,
    )
    props = Stage(grid)

    l_sh_l, r_sh_l, l_rest_l, r_rest_l = _shoulder_anchors(f_shoulder, body_shift)
    left_shoulder = apt(*l_sh_l)
    right_shoulder = apt(*r_sh_l)
    left_rest = apt(*l_rest_l)
    right_rest = apt(*r_rest_l)

    fish_l = apt(52.0 - 2.6 * pull, 67.5 - 1.5 * pull + body_shift)
    fish_r = apt(67.0 - 2.4 * pull, 60.5 - 3.5 * pull + body_shift)
    catch_l = apt(41.5, 64.5 - 3.0 * showoff + body_shift)
    catch_r = apt(58.5, 64.5 - 3.0 * showoff + body_shift)

    fish_arm_w = _window(time, 120, 260, 2380, 220)
    hold_arm_w = _window(time, 2500, 220, 4160, 320)
    raw_l, raw_r = left_rest, right_rest
    if fish_arm_w > 0.0:
        raw_l = (_blend(raw_l[0], fish_l[0], fish_arm_w), _blend(raw_l[1], fish_l[1], fish_arm_w))
        raw_r = (_blend(raw_r[0], fish_r[0], fish_arm_w), _blend(raw_r[1], fish_r[1], fish_arm_w))
    if hold_arm_w > 0.0:
        raw_l = (_blend(raw_l[0], catch_l[0], hold_arm_w), _blend(raw_l[1], catch_l[1], hold_arm_w))
        raw_r = (_blend(raw_r[0], catch_r[0], hold_arm_w), _blend(raw_r[1], catch_r[1], hold_arm_w))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )

    # 先绘制远侧右臂与前景钓竿及钓线，再绘制近侧左臂与双手，确保握竿遮挡层次连贯。
    props.sleeve(right_shoulder, right_wrist, 1, folded=hold_arm_w > 0.3)

    if rod_show > 0.08:
        rod_tip = (
            _clamp(82.5 - 7.5 * pull + 2.0 * dip + 1.5 * strain, 65.0, 92.0),
            _clamp(28.5 + 13.5 * dip - 10.0 * pull + 1.8 * strain, 11.5, 56.0),
        )
        _vine_fishing_rod(props, left_wrist, right_wrist, rod_tip, rod_show, arch=9.5 + 4.5 * pull)
        if time < 2280:
            bob_x = pond_x + 1.4 * sin(time * tau / 620)
            bob_y = pond_y - 0.5 + 2.6 * dip + 1.4 * pull
            line_mid = (
                (rod_tip[0] + bob_x) * 0.5 - 2.0 * (1.0 - pull),
                (rod_tip[1] + bob_y) * 0.5 + 3.6 * (1.0 - pull),
            )
            # 鱼线由深蓝与浅青叠绘，在浅色与深色背景上均保持清晰轮廓。
            props.line("g", rod_tip, line_mid, (bob_x, bob_y), weight=1.4)
            if grid.size >= 45:
                props.line("w", rod_tip, line_mid, (bob_x, bob_y), weight=0.7)
            entry_ring = _ring_points(bob_x, bob_y + 0.5, 3.8 * rod_show, 1.3 * rod_show, 12)
            props.line("w", *entry_ring, weight=max(0.8, 1.1 * rod_show))
            props.oval("#", bob_x, bob_y - 1.5, 2.7 * rod_show, 2.9 * rod_show)
            props.oval("j", bob_x, bob_y - 2.3, 1.9 * rod_show, 1.6 * rod_show)
            props.oval("W", bob_x, bob_y - 0.7, 1.8 * rod_show, 1.4 * rod_show)

    props.sleeve(left_shoulder, left_wrist, -1, folded=True)

    if 2200 <= time < 4440:
        launch_u = _clamp((time - 2200) / 440.0, 0.0, 1.0)
        launch_s = smooth(launch_u)
        tr_fade = 1.0 - smooth((time - 4080) / 340)
        target_tx, target_ty = (left_wrist[0] + right_wrist[0]) * 0.5, (left_wrist[1] + right_wrist[1]) * 0.5 - 3.8
        tx = _blend(pond_x, target_tx, launch_s)
        ty = _blend(pond_y - 2.0, target_ty, launch_s) - 42.0 * sin(pi * launch_u)
        t_scale = (0.48 + 0.52 * smooth(min(1.0, launch_u * 1.8))) * tr_fade
        t_angle = (time - 2200) * tau / 2600 + 2.2 * (1.0 - launch_s)
        _gear_sakura_treasure(props, tx, ty, t_scale, t_angle, time)
        if 0.05 < launch_u < 0.95:
            _safe_spark(props, tx + 6.0, ty + 7.0, 3.2 * sin(pi * launch_u))
            _petal_stroke(props, tx - 5.0, ty + 6.0, launch_u * 4.0, sin(pi * launch_u), variant=1)
        if time > 4120:
            poof = _arc(time, 4120, 320)
            _safe_spark(props, target_tx, target_ty, 5.2 * poof)

    props.hand(left_wrist, -1)
    props.hand(right_wrist, 1)

    if showoff > 0.10:
        for sx, sy, ph in ((15.0, 26.0, 0.0), (85.0, 24.0, 1.5), (17.0, 52.0, 2.9), (83.0, 50.0, 4.2)):
            twinkle = showoff * (0.48 + 0.52 * sin(time * tau / 480 + ph))
            if twinkle > 0.25:
                _safe_spark(props, sx, sy - 2.4 * sin(time * tau / 980 + ph), 2.8 * twinkle)
        for index in range(3):
            prog = ((time - 2880) / 1320 + index / 3) % 1.0
            _petal_stroke(
                props,
                cx_stage + (-26.0 if index % 2 == 0 else 26.0) + 4.0 * sin(tau * prog + index),
                18.0 + 52.0 * prog,
                0.8 * cos(tau * prog + index),
                showoff * sin(pi * prog),
                variant=1 if index != 2 else 0,
            )

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _mini_grimoire_side(stage, cx, cy, show, glow, time):
    if show < 0.10:
        return
    large = stage.grid.size >= 42
    spread = 9.5 * show
    arch = 2.0 * show
    bob = 1.1 * sin(time * tau / 760) * show
    top = cy - 3.2 * show + bob
    bot = cy + 3.8 * show + bob
    for side in (-1, 1):
        end = cx + side * spread
        stage.fill(
            "#",
            (cx, top - 0.9),
            (end + side * 0.9, top - arch - 0.9),
            (end + side * 0.9, bot - arch + 0.9),
            (cx, bot + 0.9),
        )
        stage.fill("U", (cx, top), (end, top - arch), (end, bot - arch), (cx, bot))
        stage.fill(
            "V",
            (cx + side * 1.4 * show, top + 0.4),
            (end - side * 0.9, top - arch + 0.4),
            (end - side * 0.9, bot - arch - 0.7),
            (cx + side * 1.4 * show, bot - 0.7),
        )
        stage.fill(
            "Y",
            (cx, top),
            (cx + side * spread * 0.52, top - arch - 1.5 * show),
            (end - side * 1.4 * show, top - arch - 1.1 * show),
            (end - side * 1.4 * show, top),
        )
        stage.line(
            "W",
            (cx, top - 0.3),
            (cx + side * spread * 0.52, top - arch - 1.4 * show),
            weight=max(0.8, 1.1 * show),
        )
    stage.line("G", (cx, top), (cx, bot), weight=max(0.9, 1.5 * show))
    if glow > 0.15 and large:
        _safe_spark(stage, cx, top - 3.8 * show, 2.4 * glow)


def _pudding_tower(stage, cx, cy, scale, tilt, jiggle, squash=0.0, bitten=False):
    if scale < 0.12:
        return
    large = stage.grid.size >= 40
    sx = _clamp(1.0 + squash, 0.78, 1.32)
    sy = _clamp(1.0 - squash * 0.80, 0.72, 1.25)

    def pt(dx, dy, shear=0.0):
        lx = (dx + shear * jiggle) * sx
        ly = dy * sy
        x, y = _rot_pt(cx, cy, lx, ly, tilt, scale)
        return _clamp(x, 4.0, 96.0), _clamp(y, 3.0, 95.0)

    stage.fill("#", pt(-11.4, -0.6), pt(11.4, -0.6), pt(8.8, 2.6), pt(-8.8, 2.6))
    stage.fill("U", pt(-10.2, -0.2), pt(10.2, -0.2), pt(7.8, 1.8), pt(-7.8, 1.8))
    stage.fill("L", pt(-9.6, -0.4), pt(9.6, -0.4), pt(8.0, 0.9), pt(-8.0, 0.9))

    # 布丁主体上层按水平剪切系数偏移，模拟弹性晃动。
    stage.fill(
        "#",
        pt(-9.0, -0.5, 0.0),
        pt(9.0, -0.5, 0.0),
        pt(6.8, -10.8, 2.6),
        pt(-6.8, -10.8, 2.6),
    )
    stage.fill("G", pt(-7.7, -0.7, 0.0), pt(7.7, -0.7, 0.0), pt(5.6, -9.6, 2.3), pt(-5.6, -9.6, 2.3))
    stage.fill("Y", pt(-6.7, -1.0, 0.0), pt(0.5, -1.0, 0.0), pt(-0.2, -9.2, 2.2), pt(-5.0, -9.2, 2.2))
    stage.fill("O", pt(3.3, -0.7, 0.0), pt(7.7, -0.7, 0.0), pt(5.6, -9.6, 2.3), pt(2.5, -9.6, 2.3))

    stage.fill("O", pt(-6.6, -6.6, 1.5), pt(6.6, -6.6, 1.5), pt(5.6, -10.6, 2.5), pt(-5.6, -10.6, 2.5))
    for ox, oy in ((-4.3, -6.0), (-1.2, -5.4), (1.8, -5.9), (4.5, -6.3)):
        stage.oval("O", *pt(ox, oy, 1.4), max(0.8, 1.8 * scale * sx), max(0.7, 1.5 * scale * sy))
    if large:
        stage.line("G", pt(-4.3, -8.8, 2.1), pt(2.5, -8.8, 2.1), weight=max(0.8, 1.1 * scale))

    for ox in (-3.3, 0.0, 3.3):
        stage.oval("#", *pt(ox, -11.0, 2.7), max(1.0, 2.5 * scale * sx), max(0.9, 2.0 * scale * sy))
    for ox in (-3.3, 0.0, 3.3):
        stage.oval("v", *pt(ox, -10.7, 2.7), max(0.8, 1.9 * scale * sx), max(0.7, 1.5 * scale * sy))
        stage.oval("W", *pt(ox, -11.2, 2.7), max(0.8, 1.9 * scale * sx), max(0.7, 1.6 * scale * sy))

    if large:
        stage.fill("M", pt(1.6, -12.4, 3.0), pt(5.0, -13.6, 3.2), pt(5.2, -11.8, 2.9), pt(2.3, -11.4, 2.8))
        stage.fill("M", pt(-1.6, -12.4, 3.0), pt(-4.8, -13.4, 3.2), pt(-5.0, -11.8, 2.9), pt(-2.3, -11.4, 2.8))
        stage.line("C", pt(2.3, -12.4, 3.0), pt(4.3, -12.8, 3.1), weight=0.9 * scale)

    berry_pt = pt(0.0, -13.9, 3.3)
    stage.oval("#", *berry_pt, max(1.1, 2.8 * scale * sx), max(1.0, 2.7 * scale * sy))
    stage.oval("i", *berry_pt, max(0.9, 2.2 * scale * sx), max(0.8, 2.2 * scale * sy))
    stage.oval("j", *pt(-0.3, -14.2, 3.3), max(0.7, 1.7 * scale * sx), max(0.7, 1.7 * scale * sy))
    stage.oval("W", *pt(-0.8, -14.7, 3.3), max(0.4, 0.7 * scale * sx), max(0.4, 0.7 * scale * sy))

    if bitten:
        bite = pt(4.8, -6.0, 1.3)
        stage.oval("Y", *bite, max(0.8, 1.7 * scale), max(0.8, 1.7 * scale))
        stage.oval("#", *pt(5.6, -6.0, 1.3), max(0.5, 0.95 * scale), max(0.5, 0.95 * scale))


def _snack_summon(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4480:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 260, 4120, 360)
    sneak_w = _window(time, 80, 240, 1280, 200)
    zoom_w = _window(time, 540, 360, 2940, 360)
    overhead_w = _window(time, 840, 160, 1220, 160)
    impact = _arc(time, 1260, 240)
    balance_w = _window(time, 1440, 200, 2940, 180)
    catch_u = smooth((time - 3000) / 380)
    taste_w = _window(time, 3400, 200, 4040, 240)

    # 顶布丁平衡阶段轻微缩小主体比例，使布丁在全部尺寸下均完整位于头顶空间内。
    actor_scale = 1.0 - 0.22 * zoom_w
    bal_phase = (time - 1440) * tau / 920
    bal_sway = sin(bal_phase) * balance_w
    taste_sway = sin((time - 3400) * tau / 680) * taste_w

    actor_angle = 5.0 * bal_sway + 2.2 * taste_sway
    actor_squash = 0.10 * impact
    crouch = 0.42 * zoom_w + 0.28 * impact + 0.20 * _arc(time, 3320, 180) + 0.10 * taste_w
    bob = 0.0
    body_shift = 3.8 * crouch
    desired_center = 50.0 + 1.8 * sneak_w * (1.0 - zoom_w) + 1.8 * taste_sway

    sneak_gaze = 0.65 * sin((time - 120) * tau / 620) * sneak_w
    catch_watch = _arc(time, 2980, 420)
    pose = replace(
        pose,
        gesture="snack_summon",
        face=replace(
            pose.face,
            gaze=_blend(
                pose.face.gaze, sneak_gaze + 0.45 * bal_sway + 0.80 * catch_watch, max(sneak_w, balance_w, catch_watch)
            ),
            lean=_blend(pose.face.lean, 0.20 * bal_sway + 0.18 * taste_sway, max(balance_w, taste_w)),
            lift=_blend(pose.face.lift, -0.35 * impact, mount),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 0.45 * _arc(time, 3560, 360),
        ribbon_lift=0.38 * _arc(time, 3560, 360),
        hair_swing=-0.52 * bal_sway - 0.42 * taste_sway,
        ribbon_swing=-0.42 * bal_sway - 0.35 * taste_sway,
        hem_swing=0.38 * bal_sway,
    )

    backdrop = Stage(grid)
    if sneak_w > 0.08:
        _magic_circle(backdrop, 17.5, 50.0, 10.5, 3.4, time * tau / 860, sneak_w * (1.0 - 0.6 * overhead_w))
    if overhead_w > 0.08:
        _magic_circle(backdrop, 50.0, 11.8, 15.5, 3.6, time * tau / 720, overhead_w)

    picture = backdrop.image()
    actor, overflow, soles = backdrop.actor(
        paint,
        pose,
        center=desired_center,
        scale=actor_scale,
        angle=actor_angle,
        squash=actor_squash,
    )
    picture.alpha_composite(actor)

    apt, _ = _actor_mapper(
        grid,
        backdrop,
        soles,
        pose,
        center=desired_center,
        scale=actor_scale,
        angle=actor_angle,
        squash=actor_squash,
    )
    props = Stage(grid)

    if sneak_w > 0.08:
        _mini_grimoire_side(props, 17.5, 63.0, sneak_w, 0.6 * sneak_w, time)

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    cast_l = apt(24.0, 58.5 + body_shift)
    cast_r = apt(57.5, 61.5 + body_shift)
    bal_l = apt(21.0, 60.5 - 3.5 * bal_sway + body_shift)
    bal_r = apt(79.0, 60.5 + 3.5 * bal_sway + body_shift)
    catch_side_l = apt(43.0, 63.0 + body_shift)
    catch_side_r = apt(75.0, 54.0 + body_shift)
    hold_l = apt(42.0, 63.0 - 2.0 * taste_w + body_shift)
    hold_r = apt(58.0, 63.0 - 2.0 * taste_w + body_shift)

    raw_l, raw_r = left_rest, right_rest
    if time < 1360:
        w = _window(time, 80, 220, 1200, 160)
        raw_l = (_blend(raw_l[0], cast_l[0], w), _blend(raw_l[1], cast_l[1], w))
        raw_r = (_blend(raw_r[0], cast_r[0], w), _blend(raw_r[1], cast_r[1], w))
    elif time < 2980:
        w = _window(time, 1280, 160, 2860, 160)
        raw_l = (_blend(raw_l[0], bal_l[0], w), _blend(raw_l[1], bal_l[1], w))
        raw_r = (_blend(raw_r[0], bal_r[0], w), _blend(raw_r[1], bal_r[1], w))
    elif time < 3400:
        w = _arc(time, 2960, 440)
        raw_l = (_blend(hold_l[0], catch_side_l[0], w), _blend(hold_l[1], catch_side_l[1], w))
        raw_r = (_blend(hold_r[0], catch_side_r[0], w), _blend(hold_r[1], catch_side_r[1], w))
    else:
        w = _window(time, 3360, 160, 4080, 260)
        raw_l = (_blend(raw_l[0], hold_l[0], w), _blend(raw_l[1], hold_l[1], w))
        raw_r = (_blend(raw_r[0], hold_r[0], w), _blend(raw_r[1], hold_r[1], w))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
        scale=actor_scale,
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
        scale=actor_scale,
    )
    props.sleeve(left_shoulder, left_wrist, -1, scale=actor_scale, folded=time >= 3360)
    props.sleeve(right_shoulder, right_wrist, 1, scale=actor_scale, folded=time < 1360 or time >= 3360)

    if 940 <= time < 4280:
        pud_fade = 1.0 - smooth((time - 4040) / 240)
        crown_x, crown_y = apt(50.0, 8.2 + body_shift)
        if time < 1280:
            drop_u = smooth((time - 940) / 340)
            pud_x = 50.0
            pud_y = _blend(18.5, crown_y, drop_u * drop_u)
            pud_scale = (0.32 + 0.68 * smooth(min(1.0, drop_u * 2.0))) * 1.06
            pud_tilt = 0.0
            pud_jig = 0.0
            pud_sq = -0.08 * sin(pi * drop_u)
        elif time < 3000:
            pud_x, pud_y = crown_x, crown_y
            pud_scale = 1.08
            pud_tilt = -actor_angle * pi / 180.0 * 0.72 + 0.14 * sin(bal_phase - 0.85) * balance_w
            pud_jig = 1.35 * sin(bal_phase - 0.85) * balance_w + 0.45 * sin(time * tau / 240) * max(impact, balance_w)
            pud_sq = 0.25 * impact - 0.06 * _arc(time, 1460, 180)
        else:
            # 接住布丁时沿角色右侧外弧落入掌心，避免遮挡面部五官。
            hand_cx = (left_wrist[0] + right_wrist[0]) * 0.5
            hand_cy = (left_wrist[1] + right_wrist[1]) * 0.5 + 1.2
            pud_x = _blend(crown_x, hand_cx, catch_u) + 27.0 * sin(pi * catch_u)
            pud_y = _blend(crown_y, hand_cy, catch_u) + 4.0 * sin(pi * catch_u)
            pud_scale = _blend(1.08, 0.94, catch_u) * pud_fade
            pud_tilt = 0.18 * sin(pi * catch_u) + 0.06 * taste_sway
            pud_jig = 0.65 * sin(time * tau / 260) * (1.0 - catch_u)
            pud_sq = 0.10 * _arc(time, 3320, 180)
        _pudding_tower(props, pud_x, pud_y, pud_scale, pud_tilt, pud_jig, pud_sq, bitten=time >= 3640)
        if balance_w > 0.35 and grid.size >= 40:
            for side in (-1, 1):
                wx = _clamp(pud_x + side * 13.5, 5.0, 95.0)
                wy = _clamp(pud_y - 8.5 + 1.5 * sin(time * tau / 240 + side), 6.0, 88.0)
                props.line("l", (wx, wy - 2.0), (wx + side * 1.4, wy), (wx, wy + 2.0), weight=1.1)
        if impact > 0.15:
            for side in (-1, 1):
                _safe_spark(props, crown_x + side * (13.0 + 5.0 * impact), crown_y - 4.0, 3.0 * impact)
        if time > 4040:
            poof = _arc(time, 4040, 260)
            _safe_spark(props, 50.0, 62.0, 5.0 * poof)

    props.hand(left_wrist, -1, scale=actor_scale)
    props.hand(right_wrist, 1, scale=actor_scale)

    if taste_w > 0.10:
        for sx, sy, ph in ((18.0, 30.0, 0.0), (82.0, 28.0, 1.4), (22.0, 54.0, 2.8), (78.0, 52.0, 4.1)):
            twinkle = taste_w * (0.45 + 0.55 * sin(time * tau / 460 + ph))
            if twinkle > 0.25:
                _safe_spark(props, sx, sy - 2.5 * sin(time * tau / 920 + ph), 2.7 * twinkle)

    picture.alpha_composite(props.image())
    return picture, overflow, soles, (0, 0)


def _vintage_magnifier(stage, cx, cy, radius, handle_angle, show, *, eye_zoom=0.0, eye_gaze=0.0, eye_sparkle=0.0):
    if show < 0.10:
        return (cx, cy)
    large = stage.grid.size >= 40
    r = radius * show
    ca, sa = cos(handle_angle), sin(handle_angle)

    def hpt(dist_r, perp=0.0):
        return (
            _clamp(cx + dist_r * ca - perp * sa, 4.0, 96.0),
            _clamp(cy + dist_r * sa + perp * ca, 4.0, 96.0),
        )

    h_start = hpt(r + 0.4 * show)
    h_end = hpt(r + 12.2 * show)
    grip_pt = hpt(r + 6.0 * show)
    collar = hpt(r + 1.6 * show)

    stage.line("#", h_start, h_end, weight=max(2.1, 4.9 * show))
    stage.line("U", h_start, h_end, weight=max(1.4, 3.3 * show))
    stage.line("V", h_start, hpt(r + 10.6 * show), weight=max(0.9, 1.9 * show))
    if large:
        stage.line("v", hpt(r + 2.2 * show, -0.5 * show), hpt(r + 9.8 * show, -0.5 * show), weight=0.9 * show)
    stage.oval("#", *collar, max(0.9, 2.1 * show), max(0.9, 2.1 * show))
    stage.oval("O", *collar, max(0.6, 1.4 * show), max(0.6, 1.4 * show))
    stage.oval("G", *collar, max(0.45, 0.8 * show), max(0.45, 0.8 * show))
    stage.oval("#", *h_end, max(0.9, 2.1 * show), max(0.9, 2.1 * show))
    stage.oval("O", *h_end, max(0.6, 1.4 * show), max(0.6, 1.4 * show))
    stage.oval("G", *h_end, max(0.45, 0.8 * show), max(0.45, 0.8 * show))

    stage.oval("#", cx, cy, r + 1.25 * show, r + 1.25 * show)
    stage.oval("O", cx, cy, r + 0.35 * show, r + 0.35 * show)
    stage.oval("G", cx - 0.25 * show, cy - 0.25 * show, r - 0.45 * show, r - 0.45 * show)

    r_in = max(1.4, r - 1.65 * show)
    if eye_zoom < 0.18:
        stage.oval("u", cx, cy, r_in, r_in)
        stage.oval("w", cx - 0.4 * show, cy - 0.4 * show, r_in * 0.84, r_in * 0.84)
        stage.line(
            "W",
            (cx - r_in * 0.48, cy - r_in * 0.15),
            (cx - r_in * 0.10, cy - r_in * 0.54),
            weight=max(0.9, 1.6 * show),
        )
        if large:
            stage.line(
                "W",
                (cx - r_in * 0.22, cy + r_in * 0.32),
                (cx + r_in * 0.34, cy - r_in * 0.24),
                weight=0.9 * show,
            )
    else:
        # 镜片内呈现符合小可粉紫渐变瞳色的放大特写大眼，边缘保留淡青玻璃反光。
        stage.oval("u", cx, cy, r_in, r_in)
        stage.oval("f", cx, cy, r_in * 0.90, r_in * 0.90)
        stage.oval("W", cx, cy + 0.5 * show, r_in * 0.84, r_in * 0.64)
        gx = eye_gaze * r_in * 0.18
        ix, iy = cx + gx, cy + 0.45 * show
        ir_x, ir_y = r_in * 0.58, r_in * 0.66
        stage.oval("#", ix, iy, ir_x + 0.45 * show, ir_y + 0.45 * show)
        stage.oval("m", ix, iy, ir_x, ir_y)
        stage.oval("i", ix, iy + 0.1 * show, ir_x * 0.88, ir_y * 0.86)
        stage.oval("j", ix, iy + ir_y * 0.22, ir_x * 0.78, ir_y * 0.62)
        stage.oval("k", ix, iy + ir_y * 0.38, ir_x * 0.64, ir_y * 0.40)
        if large:
            stage.oval("p", ix, iy + ir_y * 0.50, ir_x * 0.48, ir_y * 0.24)
            stage.oval("h", ix, iy + ir_y * 0.56, ir_x * 0.30, ir_y * 0.14)
            stage.oval("v", ix + ir_x * 0.24, iy + ir_y * 0.26, ir_x * 0.18, ir_y * 0.15)
        stage.oval("i", ix, iy - ir_y * 0.08, ir_x * 0.30, ir_y * 0.28)
        stage.oval("m", ix, iy - ir_y * 0.12, ir_x * 0.18, ir_y * 0.16)
        lash = (
            (cx - r_in * 0.78, cy - r_in * 0.12),
            (cx - r_in * 0.48, cy - r_in * 0.58),
            (cx, cy - r_in * 0.72),
            (cx + r_in * 0.48, cy - r_in * 0.58),
            (cx + r_in * 0.78, cy - r_in * 0.12),
        )
        stage.line("#", *lash, weight=max(1.4, 2.5 * show))
        stage.oval("W", ix - ir_x * 0.36, iy - ir_y * 0.32, max(0.65, ir_x * 0.32), max(0.65, ir_y * 0.28))
        if large:
            stage.oval("W", ix + ir_x * 0.34, iy + ir_y * 0.28, max(0.5, ir_x * 0.16), max(0.5, ir_y * 0.16))
            if eye_sparkle > 0.25:
                _safe_spark(stage, ix + ir_x * 0.16, iy - ir_y * 0.14, 1.5 * eye_sparkle)
            stage.line(
                "w",
                (cx + r_in * 0.38, cy - r_in * 0.64),
                (cx + r_in * 0.70, cy - r_in * 0.26),
                weight=0.95 * show,
            )

    if large:
        stage.oval("W", cx - r * 0.58, cy - r * 0.58, max(0.45, 0.75 * show), max(0.45, 0.75 * show))
    return grip_pt


def _magnifier_hunt(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4360:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    mount = _window(time, 40, 260, 4040, 320)
    pat_w = _window(time, 60, 140, 340, 140)
    mag_show = _window(time, 320, 240, 3960, 280)
    search_w = _window(time, 600, 220, 1740, 180)
    zoom_w = _window(time, 1840, 240, 2940, 200)
    clue_w = _window(time, 2900, 200, 3840, 220)
    eureka_w = _window(time, 3060, 180, 3860, 240)
    hop = _arc(time, 3220, 440)
    land_dip = _arc(time, 3640, 200)

    scan_osc = sin((time - 600) * tau / 1160) * search_w
    eureka_sway = sin((time - 3220) * tau / 540) * eureka_w
    actor_angle = -3.8 * scan_osc - 3.0 * zoom_w + 0.8 * eureka_sway
    desired_center = 50.0 - 2.8 * scan_osc - 1.8 * zoom_w + 1.0 * eureka_sway
    actor_squash = 0.0
    crouch = 0.52 * search_w + 0.18 * zoom_w + 0.14 * hop + 0.26 * land_dip + 0.08 * eureka_w
    bob = 0.0
    body_shift = 3.8 * crouch
    lift = pixel(grid.size * 0.048 * hop)

    zoom_gaze = sin((time - 1960) * tau / 620) * zoom_w
    pose = replace(
        pose,
        gesture="magnifier_hunt",
        face=replace(
            pose.face,
            down=_blend(pose.face.down, 0.78 * search_w + 0.45 * eureka_w, max(search_w, eureka_w)),
            gaze=_blend(pose.face.gaze, 0.78 * scan_osc + 0.80 * eureka_w, max(search_w, eureka_w)),
            lean=_blend(pose.face.lean, 0.20 * scan_osc - 0.18 * zoom_w, max(search_w, zoom_w)),
            lift=_blend(pose.face.lift, 0.0, mount),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.05 * hop,
        ribbon_lift=0.95 * hop,
        hair_swing=-0.48 * scan_osc,
        ribbon_swing=-0.40 * scan_osc,
        right_step=-0.036 * hop,
        left_step=0.036 * hop,
        right_lift=0.032 * hop,
        left_lift=0.028 * hop,
    )

    stage = Stage(grid)
    picture, overflow, soles = stage.actor(
        paint,
        pose,
        center=desired_center,
        angle=actor_angle,
        squash=actor_squash,
    )
    apt, cx_stage = _actor_mapper(
        grid,
        stage,
        soles,
        pose,
        center=desired_center,
        angle=actor_angle,
        squash=actor_squash,
    )
    props = Stage(grid)

    if clue_w > 0.08:
        clue_x, clue_y = 82.0, 88.5
        pulse = 0.76 + 0.24 * sin(time * tau / 360)
        halo = _ring_points(clue_x, clue_y + 2.0, 9.6 * clue_w * pulse, 3.0 * clue_w * pulse, 16)
        props.line("O", *halo, weight=max(1.1, 2.0 * clue_w))
        props.line("G", *halo, weight=max(0.8, 1.1 * clue_w))
        props.fill(
            "#",
            (clue_x, clue_y - 5.2 * clue_w),
            (clue_x + 4.4 * clue_w, clue_y),
            (clue_x, clue_y + 3.4 * clue_w),
            (clue_x - 4.4 * clue_w, clue_y),
        )
        props.fill(
            "O",
            (clue_x, clue_y - 4.1 * clue_w),
            (clue_x + 3.3 * clue_w, clue_y),
            (clue_x, clue_y + 2.5 * clue_w),
            (clue_x - 3.3 * clue_w, clue_y),
        )
        props.fill(
            "G",
            (clue_x, clue_y - 3.0 * clue_w),
            (clue_x + 2.2 * clue_w, clue_y),
            (clue_x, clue_y + 1.6 * clue_w),
            (clue_x - 2.2 * clue_w, clue_y),
        )
        props.oval("W", clue_x, clue_y - 0.5 * clue_w, max(0.55, 1.2 * clue_w), max(0.55, 1.2 * clue_w))
        _safe_spark(props, clue_x, clue_y - 7.5, 5.0 * clue_w * pulse)

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    # 镜片在特写阶段按角色眼部锚点定位，使放大镜中心在全部画布尺寸下均对齐右眼。
    eye_local_x = 50.0 + ((grid.eye + (grid.eye_width - 1) * 0.5) - grid.axis2 * 0.5) / stage.scale
    eye_local_y = ((grid.eye_top + grid.eye_bottom) * 0.5) / stage.scale + body_shift - pose.face.lift * 1.8
    eye_pt = apt(eye_local_x + pose.face.lean * 2.1, eye_local_y)

    pouch_pt = apt(40.5 if grid.size >= 32 else 36.5, 73.5 + 0.5 * body_shift)
    search_lens = (
        _clamp(cx_stage - 5.0 + 14.0 * scan_osc, 16.0, 78.0),
        _clamp(81.5 + 1.8 * cos((time - 600) * tau / 580), 72.0, 85.0),
    )
    eureka_lens = (59.5, 74.5 - 2.0 * hop)

    lens_x, lens_y = pouch_pt[0] - 4.0, pouch_pt[1] - 4.0
    lens_r = 7.5
    handle_ang = 2.45
    if search_w > 0.0:
        lens_x = _blend(lens_x, search_lens[0], search_w)
        lens_y = _blend(lens_y, search_lens[1], search_w)
        handle_ang = _blend(handle_ang, -2.15 + 0.45 * scan_osc, search_w)
    if zoom_w > 0.0:
        lens_x = _blend(lens_x, eye_pt[0], zoom_w)
        lens_y = _blend(lens_y, eye_pt[1], zoom_w)
        lens_r = _blend(lens_r, 10.6, zoom_w)
        handle_ang = _blend(handle_ang, 2.28, zoom_w)
    if eureka_w > 0.0:
        lens_x = _blend(lens_x, eureka_lens[0], eureka_w)
        lens_y = _blend(lens_y, eureka_lens[1], eureka_w)
        lens_r = _blend(lens_r, 7.6, eureka_w)
        handle_ang = _blend(handle_ang, 2.52, eureka_w)

    grip_est = (
        lens_x + (lens_r + 6.0) * mag_show * cos(handle_ang),
        lens_y + (lens_r + 6.0) * mag_show * sin(handle_ang),
    )

    think_r = apt(58.5, 60.5 + body_shift)
    hip_r = apt(67.5, 70.5 + body_shift)
    cheer_r = apt(73.5, 51.5 - 2.0 * hop + body_shift)

    raw_l, raw_r = left_rest, right_rest
    if pat_w > 0.0:
        raw_l = (_blend(raw_l[0], pouch_pt[0], pat_w), _blend(raw_l[1], pouch_pt[1], pat_w))
    if mag_show > 0.0:
        raw_l = (_blend(raw_l[0], grip_est[0], mag_show), _blend(raw_l[1], grip_est[1], mag_show))
    if search_w > 0.0:
        raw_r = (_blend(raw_r[0], hip_r[0], search_w), _blend(raw_r[1], hip_r[1], search_w))
    if zoom_w > 0.0:
        raw_r = (_blend(raw_r[0], think_r[0], zoom_w), _blend(raw_r[1], think_r[1], zoom_w))
    if eureka_w > 0.0:
        raw_r = (_blend(raw_r[0], cheer_r[0], eureka_w), _blend(raw_r[1], cheer_r[1], eureka_w))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )
    props.sleeve(left_shoulder, left_wrist, -1, folded=left_wrist[0] > left_shoulder[0] - 1.5)
    props.sleeve(right_shoulder, right_wrist, 1, folded=zoom_w > 0.35)

    if mag_show > 0.10:
        # 握持阶段按安全手腕位置反推镜片中心，确保手柄与手掌严密衔接并控制在臂长上限以内。
        if zoom_w > 0.45:
            draw_cx, draw_cy = lens_x, lens_y
        else:
            draw_cx = _clamp(left_wrist[0] - (lens_r + 6.0) * mag_show * cos(handle_ang), 12.0, 86.0)
            draw_cy = _clamp(left_wrist[1] - (lens_r + 6.0) * mag_show * sin(handle_ang), 14.0, 85.0)
            if zoom_w > 0.0:
                blend_z = smooth(zoom_w / 0.45)
                draw_cx = _blend(draw_cx, lens_x, blend_z)
                draw_cy = _blend(draw_cy, lens_y, blend_z)
        eye_z = smooth((zoom_w - 0.32) / 0.36)
        actual_grip = _vintage_magnifier(
            props,
            draw_cx,
            draw_cy,
            lens_r,
            handle_ang,
            mag_show,
            eye_zoom=eye_z,
            eye_gaze=zoom_gaze,
            eye_sparkle=max(0.25 * eye_z, clue_w),
        )
        hand_l = _safe_wrist(left_shoulder, actual_grip)
    else:
        hand_l = left_wrist

    props.hand(hand_l, -1)
    props.hand(right_wrist, 1)

    if 120 < time < 380 or 3960 < time < 4260:
        snap = _arc(time, 120, 260) + _arc(time, 3960, 300)
        _safe_spark(props, pouch_pt[0], pouch_pt[1], 3.8 * snap)

    if eureka_w > 0.12:
        for sx, sy, ph in ((18.0, 24.0, 0.0), (84.0, 26.0, 1.6), (86.0, 56.0, 3.0)):
            twinkle = eureka_w * (0.5 + 0.5 * sin(time * tau / 440 + ph))
            if twinkle > 0.25:
                _safe_spark(props, sx, sy - 2.4 * sin(time * tau / 900 + ph), 2.8 * twinkle)

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


COMEDY_STORIES = {
    "book_avalanche": _book_avalanche,
    "mirror_prank": _mirror_prank,
    "fishing_portal": _fishing_portal,
    "snack_summon": _snack_summon,
    "magnifier_hunt": _magnifier_hunt,
}

COMEDY_SCENE_SPECS = {
    "book_avalanche": {
        "duration": 4880,
        "commands": (
            (0, "gesture", "book_avalanche", 4800),
            (240, "express", "surprise", 960),
            (1240, "express", "panic", 1200),
            (2480, "express", "dizzy", 1040),
            (3600, "express", "laugh", 680),
            (4280, "express", "happy", 280),
            (4560, "blink"),
        ),
    },
    "mirror_prank": {
        "duration": 4880,
        "commands": (
            (0, "gesture", "mirror_prank", 4800),
            (520, "express", "happy", 760),
            (1360, "express", "puzzled", 680),
            (2080, "express", "surprise", 680),
            (2800, "express", "sparkle", 680),
            (3520, "express", "laugh", 760),
            (4480, "blink"),
        ),
    },
    "fishing_portal": {
        "duration": 5000,
        "commands": (
            (0, "gesture", "fishing_portal", 4920),
            (280, "express", "think", 680),
            (960, "express", "surprise", 520),
            (1520, "express", "flustered", 880),
            (2440, "express", "sparkle", 840),
            (3320, "express", "proud", 840),
            (4200, "express", "happy", 320),
            (4640, "blink"),
        ),
    },
    "snack_summon": {
        "duration": 4720,
        "commands": (
            (0, "gesture", "snack_summon", 4640),
            (160, "express", "wink", 680),
            (920, "express", "surprise", 560),
            (1520, "express", "flustered", 1520),
            (3120, "express", "sparkle", 360),
            (3480, "express", "proud", 720),
            (4240, "blink"),
        ),
    },
    "magnifier_hunt": {
        "duration": 4600,
        "commands": (
            (0, "gesture", "magnifier_hunt", 4520),
            (520, "express", "think", 1360),
            (1920, "express", "puzzled", 1120),
            (3080, "express", "sparkle", 840),
            (3920, "express", "happy", 320),
            (4280, "blink"),
        ),
    },
}

COMEDY_STORY_MOMENTS = (
    ("book_avalanche", (960, 1920, 2960, 3800, 4360)),
    ("mirror_prank", (880, 1680, 2480, 3040, 3800)),
    ("fishing_portal", (880, 1880, 2440, 3240, 4040)),
    ("snack_summon", (640, 1320, 2200, 3200, 3800)),
    ("magnifier_hunt", (1000, 1640, 2520, 3400, 4080)),
)

COMEDY_CUSTOM_ARMS = frozenset(COMEDY_STORIES)
COMEDY_CUSTOM_LEGS = frozenset(COMEDY_STORIES)
COMEDY_ALLOW_SCALING = frozenset(("mirror_prank", "snack_summon"))
COMEDY_RESTING_START_MS = {
    "book_avalanche": 4640,
    "mirror_prank": 4640,
    "fishing_portal": 4760,
    "snack_summon": 4480,
    "magnifier_hunt": 4360,
}
