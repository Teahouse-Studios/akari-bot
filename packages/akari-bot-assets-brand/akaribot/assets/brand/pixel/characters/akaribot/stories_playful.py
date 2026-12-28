from dataclasses import replace
from functools import partial
from math import atan2, cos, hypot, pi, sin, tau

from pixel_actor.face import smooth
from pixel_actor.layout import layout, pixel

from .arms import Stage


def _window(time, start, rise, end, fall):
    return smooth((time - start) / rise) - smooth((time - end) / fall)


def _arc(time, start, length):
    phase = (time - start) / length
    return max(0.0, 4.0 * phase * (1.0 - phase))


def _blend(base, target, amount):
    return base + (target - base) * amount


def _clamp(value, low, high):
    return min(high, max(low, value))


def _safe_wrist(shoulder, wrist, max_reach=17.2):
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


def _actor_center(grid, soles, scale):
    actor_left = soles[0][0] - grid.at(10, 22, 44) if soles else 0
    return 50.0 + actor_left / scale


def _actor_mapper(grid, stage, soles, pose, center=50.0, scale=1.0, angle=0.0, squash=0.0):
    side = max(1, pixel(grid.size * scale))
    local = layout(max(25, min(100, side)))
    ratio = side / local.size
    ground_scaled = min(side - 1, pixel(local.ground * ratio))
    sx = _clamp(1.0 + squash, 0.70, 1.30) if abs(squash) > 1e-3 else 1.0
    sy = _clamp(1.0 - squash * 0.88, 0.70, 1.30) if abs(squash) > 1e-3 else 1.0
    if soles:
        left_px = soles[0][0] - pixel(local.at(10, 22, 44) * ratio)
    else:
        left_px = pixel(stage.axis + (center - 50.0) * stage.scale - (side - 1) / 2.0)
    cx_stage = 50.0 + (left_px + (side - 1) / 2.0 - stage.axis) / stage.scale
    level = pixel(100.0 * stage.scale)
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


def _hero_butterfly(stage, cx, cy, age, scale=1.0, tilt=0.0, perch=0.0):
    if scale < 0.08:
        return
    large = stage.grid.size >= 45
    if perch > 0.0:
        flap_open = _blend(
            0.62 + 0.38 * sin(tau * age / 240),
            0.34 + 0.18 * sin(tau * age / 620),
            perch,
        )
    else:
        flap_open = 0.50 + 0.50 * abs(sin(tau * age / 250))
    span = scale * (3.2 + 5.6 * flap_open)
    ca, sa = cos(tilt), sin(tilt)

    def pt(dx, dy):
        return _clamp(cx + dx * ca - dy * sa, 4.0, 96.0), _clamp(cy + dx * sa + dy * ca, 4.0, 94.0)

    for side in (-1, 1):
        w = side * span
        upper = (
            pt(0.0, -0.5 * scale),
            pt(w * 0.42, -5.8 * scale),
            pt(w * 1.06, -5.2 * scale),
            pt(w * 1.14, -1.4 * scale),
            pt(w * 0.72, 0.9 * scale),
            pt(0.0, 0.7 * scale),
        )
        lower = (
            pt(0.0, 0.5 * scale),
            pt(w * 0.92, 0.9 * scale),
            pt(w * 0.84, 4.1 * scale),
            pt(w * 0.36, 4.8 * scale),
            pt(0.0, 2.2 * scale),
        )
        stage.fill("#", *upper)
        stage.fill("#", *lower)
        stage.fill(
            "U",
            pt(side * 0.5 * scale, -0.3 * scale),
            pt(w * 0.45, -4.9 * scale),
            pt(w * 0.94, -4.3 * scale),
            pt(w * 0.98, -1.4 * scale),
            pt(w * 0.62, 0.6 * scale),
        )
        stage.fill(
            "v",
            pt(side * 0.9 * scale, -0.4 * scale),
            pt(w * 0.48, -3.7 * scale),
            pt(w * 0.80, -3.3 * scale),
            pt(w * 0.78, -1.4 * scale),
            pt(w * 0.48, 0.2 * scale),
        )
        stage.fill(
            "j" if large else "p",
            pt(side * 0.5 * scale, 0.8 * scale),
            pt(w * 0.78, 1.1 * scale),
            pt(w * 0.70, 3.3 * scale),
            pt(w * 0.34, 3.8 * scale),
        )
        stage.fill(
            "p",
            pt(side * 0.8 * scale, 1.1 * scale),
            pt(w * 0.62, 1.3 * scale),
            pt(w * 0.56, 2.6 * scale),
            pt(w * 0.30, 2.9 * scale),
        )
        if large:
            stage.line(
                "G",
                pt(w * 0.48, -4.7 * scale),
                pt(w * 0.95, -4.1 * scale),
                pt(w * 0.96, -1.7 * scale),
                weight=max(1.0, 1.3 * scale),
            )
            stage.oval("W", *pt(w * 0.60, -2.5 * scale), max(0.55, 1.0 * scale), max(0.55, 1.0 * scale))
            stage.oval("G", *pt(w * 0.48, 2.2 * scale), max(0.45, 0.75 * scale), max(0.45, 0.75 * scale))
            stage.line(
                "#",
                pt(0.0, -1.6 * scale),
                pt(side * 1.8 * scale, -4.1 * scale),
                weight=max(0.9, 1.1 * scale),
            )
            stage.oval("G", *pt(side * 1.9 * scale, -4.3 * scale), max(0.45, 0.65 * scale), max(0.45, 0.65 * scale))
        else:
            stage.line("G", pt(w * 0.52, -3.5 * scale), pt(w * 0.88, -3.0 * scale), weight=1.0)
            stage.oval("W", *pt(w * 0.52, -2.0 * scale), 0.7 * scale, 0.7 * scale)
    stage.line("#", pt(0.0, -2.1 * scale), pt(0.0, 2.8 * scale), weight=max(1.4, 2.3 * scale))
    stage.line("G", pt(0.0, -1.2 * scale), pt(0.0, 1.2 * scale), weight=max(0.8, 1.1 * scale))
    stage.line("W", pt(0.0, -0.8 * scale), pt(0.0, 0.0), weight=max(0.7, 0.9 * scale))


def _pouch_back(stage, cx, cy, scale, tilt, open_w, bring, strap_shift):
    if scale < 0.08:
        return
    large = stage.grid.size >= 45
    small_grid = stage.grid.size < 32

    def pt(dx, dy):
        return _rot_pt(cx, cy, dx, dy, tilt, scale)

    anchor_r = (56.0 if small_grid else 57.2, (67.5 if small_grid else 68.5) + strap_shift)
    ring_r = pt(8.8, -3.6) if bring < 0.35 else pt(9.8, -4.1)
    sag = 1.6 * bring
    mid_r = ((anchor_r[0] + ring_r[0]) * 0.5, (anchor_r[1] + ring_r[1]) * 0.5 + sag)
    strap_weight = 2.6 + 0.6 * bring
    if bring > 0.35:
        stage.line("#", anchor_r, mid_r, ring_r, weight=max(1.5, strap_weight + 1.0))
    stage.line("U", anchor_r, mid_r, ring_r, weight=max(1.3, strap_weight))
    stage.line("v", anchor_r, mid_r, ring_r, weight=max(0.9, 1.5 + 0.4 * bring))
    if large:
        top_a = (anchor_r[0], anchor_r[1] - 0.6)
        top_m = (mid_r[0], mid_r[1] - 0.6)
        top_r = (ring_r[0], ring_r[1] - 0.6)
        stage.line("l", top_a, top_m, top_r, weight=max(0.8, 0.95))

    if bring > 0.18:
        anchor_l = (36.5, 69.5 + strap_shift)
        ring_l = pt(-9.8, -4.1)
        left_w = smooth((bring - 0.18) / 0.45)
        if bring > 0.45:
            stage.line("#", anchor_l, ring_l, weight=max(1.4, (2.6 + 0.8 * left_w) * left_w))
        stage.line("U", anchor_l, ring_l, weight=max(1.1, 2.2 * left_w))
        if large:
            stage.line("l", (anchor_l[0], anchor_l[1] - 0.5), (ring_l[0], ring_l[1] - 0.5), weight=0.9)

    if open_w > 0.06:
        flap_h = 9.0 * open_w
        flap_out = (
            pt(-10.4, -5.0),
            pt(-9.2, -5.0 - flap_h * 0.72),
            pt(-3.8, -5.0 - flap_h),
            pt(3.8, -5.0 - flap_h),
            pt(9.2, -5.0 - flap_h * 0.72),
            pt(10.4, -5.0),
        )
        stage.fill("#", *flap_out)
        stage.fill(
            "V",
            pt(-9.2, -5.0),
            pt(-8.0, -5.0 - flap_h * 0.65),
            pt(-3.2, -5.0 - flap_h * 0.88),
            pt(3.2, -5.0 - flap_h * 0.88),
            pt(8.0, -5.0 - flap_h * 0.65),
            pt(9.2, -5.0),
        )
        stage.fill(
            "l",
            pt(-7.4, -5.0),
            pt(-6.2, -5.0 - flap_h * 0.55),
            pt(0.0, -5.0 - flap_h * 0.76),
            pt(6.2, -5.0 - flap_h * 0.55),
            pt(7.4, -5.0),
        )
        clasp_y = -5.0 - flap_h * 0.80
        stage.fill(
            "O",
            pt(0.0, clasp_y - 2.2),
            pt(2.4, clasp_y),
            pt(0.0, clasp_y + 2.2),
            pt(-2.4, clasp_y),
        )
        stage.fill(
            "G",
            pt(0.0, clasp_y - 1.4),
            pt(1.5, clasp_y),
            pt(0.0, clasp_y + 1.4),
            pt(-1.5, clasp_y),
        )
        stage.fill("#", pt(-10.6, -5.4), pt(10.6, -5.4), pt(10.0, 0.5), pt(-10.0, 0.5))
        stage.fill("U", pt(-9.0, -4.5), pt(9.0, -4.5), pt(8.6, 0.0), pt(-8.6, 0.0))


def _pouch_front(stage, cx, cy, scale, tilt, open_w, glow=0.0, y_stretch=1.0):
    if scale < 0.08:
        return
    large = stage.grid.size >= 45
    edge = "U" if scale < 0.62 else "#"

    def pt(dx, dy):
        return _rot_pt(cx, cy, dx, dy * y_stretch, tilt, scale)

    body_outer = (
        pt(-10.8, -5.2),
        pt(10.8, -5.2),
        pt(11.8, 5.0),
        pt(8.2, 9.2),
        pt(-8.2, 9.2),
        pt(-11.8, 5.0),
    )
    stage.fill(edge, *body_outer)
    stage.fill(
        "U",
        pt(-9.7, -4.3),
        pt(9.7, -4.3),
        pt(10.6, 4.5),
        pt(7.3, 8.1),
        pt(-7.3, 8.1),
        pt(-10.6, 4.5),
    )
    stage.fill(
        "V",
        pt(-8.8, -3.5),
        pt(8.8, -3.5),
        pt(9.5, 4.0),
        pt(6.4, 7.1),
        pt(-6.4, 7.1),
        pt(-9.5, 4.0),
    )
    stage.fill(
        "v",
        pt(-8.1, -3.2),
        pt(6.5, -3.2),
        pt(7.4, 3.6),
        pt(4.6, 6.2),
        pt(-5.8, 6.2),
        pt(-8.5, 3.4),
    )
    stage.fill(
        "l",
        pt(-7.2, -2.8),
        pt(1.2, -2.8),
        pt(0.2, 3.5),
        pt(-5.2, 5.3),
        pt(-7.6, 2.7),
    )
    stage.line("L", pt(-8.8, -4.0), pt(8.8, -4.0), weight=max(1.0, 1.6 * scale))
    if glow > 0.12 and open_w > 0.2:
        stage.line("G", pt(-7.4, -4.5), pt(7.4, -4.5), weight=max(1.1, 2.0 * scale * glow))
        if large:
            stage.line("W", pt(-4.5, -4.7), pt(4.5, -4.7), weight=max(0.8, 1.1 * scale * glow))

    if scale >= 0.62:
        for side in (-1, 1):
            ring = pt(side * 10.2, -4.1)
            stage.oval("#", *ring, max(0.9, 1.9 * scale), max(0.9, 1.9 * scale))
            stage.oval("O", *ring, max(0.6, 1.2 * scale), max(0.6, 1.2 * scale))
            if large:
                stage.oval("G", *ring, max(0.4, 0.7 * scale), max(0.4, 0.7 * scale))

    closed_w = 1.0 - open_w
    if closed_w > 0.12:
        drop = 5.2 * closed_w
        flap_poly = (
            pt(-10.4, -4.8),
            pt(10.4, -4.8),
            pt(9.2, -1.6 + drop),
            pt(0.0, 1.0 + drop),
            pt(-9.2, -1.6 + drop),
        )
        stage.fill(edge, *flap_poly)
        stage.fill(
            "v",
            pt(-9.2, -4.1),
            pt(9.2, -4.1),
            pt(8.0, -1.8 + drop * 0.88),
            pt(0.0, 0.4 + drop * 0.88),
            pt(-8.0, -1.8 + drop * 0.88),
        )
        stage.fill(
            "l",
            pt(-8.0, -3.6),
            pt(3.8, -3.6),
            pt(2.0, -1.2 + drop * 0.72),
            pt(-6.8, -1.8 + drop * 0.72),
        )
        stage.line(
            "L",
            pt(-8.2, -1.8 + drop * 0.85),
            pt(0.0, 0.3 + drop * 0.85),
            pt(8.2, -1.8 + drop * 0.85),
            weight=max(0.9, 1.3 * scale),
        )
        cy_clasp = -0.1 + drop * 0.86
        stage.fill(
            edge,
            pt(0.0, cy_clasp - 3.8),
            pt(4.0, cy_clasp),
            pt(0.0, cy_clasp + 3.8),
            pt(-4.0, cy_clasp),
        )
        stage.fill(
            "O" if scale >= 0.62 else "W",
            pt(0.0, cy_clasp - 3.0),
            pt(3.1, cy_clasp),
            pt(0.0, cy_clasp + 3.0),
            pt(-3.1, cy_clasp),
        )
        stage.fill(
            "G" if scale >= 0.62 else "Y",
            pt(0.0, cy_clasp - 2.1),
            pt(2.1, cy_clasp),
            pt(0.0, cy_clasp + 2.1),
            pt(-2.1, cy_clasp),
        )
        stage.oval("W", *pt(-0.3, cy_clasp - 0.3), max(0.5, 0.85 * scale), max(0.5, 0.85 * scale))
    else:
        stage.fill(
            "#",
            pt(0.0, 0.2),
            pt(2.8, 2.8),
            pt(0.0, 5.4),
            pt(-2.8, 2.8),
        )
        stage.fill(
            "O",
            pt(0.0, 0.9),
            pt(2.1, 2.8),
            pt(0.0, 4.7),
            pt(-2.1, 2.8),
        )
        stage.fill(
            "G",
            pt(0.0, 1.5),
            pt(1.3, 2.8),
            pt(0.0, 4.1),
            pt(-1.3, 2.8),
        )


def _crystal_flower(stage, cx, cy, scale, phase):
    if scale < 0.08:
        return
    large = stage.grid.size >= 45
    pulse = 1.0 + 0.08 * sin(phase)
    s = scale * pulse

    for index in range(4):
        angle = phase * 0.22 + index * tau / 4 + pi / 4
        ray_len = 11.2 * s
        tip = (_clamp(cx + ray_len * cos(angle), 5.0, 95.0), _clamp(cy + ray_len * sin(angle), 6.0, 91.0))
        stage.line("O", (cx, cy), tip, weight=max(1.3, 2.4 * s))
        stage.line("G", (cx, cy), tip, weight=max(0.9, 1.3 * s))
        if large:
            mid = (cx + ray_len * 0.62 * cos(angle), cy + ray_len * 0.62 * sin(angle))
            stage.line("W", (cx, cy), mid, weight=max(0.8, 0.9 * s))

    for index in range(6):
        angle = index * tau / 6 + 0.12 * sin(phase * 0.7)
        ca, sa = cos(angle), sin(angle)
        nx, ny = -sa, ca
        outer_r = 8.4 * s
        mid_r = 4.2 * s
        half_w = 3.1 * s
        stage.fill(
            "#",
            (cx, cy),
            (cx + mid_r * ca - (half_w + 0.95 * s) * nx, cy + mid_r * sa - (half_w + 0.95 * s) * ny),
            (cx + (outer_r + 1.2 * s) * ca, cy + (outer_r + 1.2 * s) * sa),
            (cx + mid_r * ca + (half_w + 0.95 * s) * nx, cy + mid_r * sa + (half_w + 0.95 * s) * ny),
        )
        key = "j" if index % 2 == 0 else "p"
        stage.fill(
            key,
            (cx, cy),
            (cx + mid_r * ca - half_w * nx, cy + mid_r * sa - half_w * ny),
            (cx + outer_r * ca, cy + outer_r * sa),
            (cx + mid_r * ca + half_w * nx, cy + mid_r * sa + half_w * ny),
        )
        if large:
            stage.line(
                "p" if index % 2 == 0 else "W",
                (cx + 1.8 * s * ca, cy + 1.8 * s * sa),
                (cx + (outer_r - 1.2 * s) * ca, cy + (outer_r - 1.2 * s) * sa),
                weight=max(0.9, 1.3 * s),
            )

    stage.oval("#", cx, cy, 3.6 * s, 3.6 * s)
    stage.oval("O", cx, cy, 3.0 * s, 3.0 * s)
    stage.oval("G", cx, cy, 2.3 * s, 2.3 * s)
    stage.oval("W", cx - 0.3 * s, cy - 0.3 * s, max(0.65, 1.2 * s), max(0.65, 1.2 * s))


def _bag_rummage(grid, pose, paint):
    time = pose.gesture_ms
    if time == 0 or time >= 4360:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    bring = _window(time, 40, 480, 3680, 640)
    arm_w = _window(time, 40, 380, 3840, 480)
    flap = _window(time, 460, 260, 3400, 280)
    rummage = _window(time, 720, 180, 1820, 180)
    pop_in = _window(time, 1980, 150, 2580, 220)
    reveal = _window(time, 2360, 260, 3260, 280)
    hop = _arc(time, 2560, 560) + 0.48 * _arc(time, 3140, 320)
    dip = 0.24 * _arc(time, 2360, 200) + 0.28 * _arc(time, 3080, 180)
    rummage_bob = 0.14 * sin((time - 720) * tau / 360) * rummage
    crouch = 0.28 * rummage + rummage_bob + dip
    bob = 0.52 * hop
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = pixel(grid.size * 0.052 * hop)

    look_down = _window(time, 640, 240, 1840, 240)
    rummage_gaze = 0.42 * sin((time - 720) * tau / 680) * rummage
    bf_watch = _window(time, 1980, 160, 2480, 200)
    sway = 0.22 * sin((time - 2480) * tau / 960) * reveal

    pose = replace(
        pose,
        gesture="bag_rummage",
        face=replace(
            pose.face,
            down=_blend(pose.face.down, 0.80, look_down),
            gaze=_blend(pose.face.gaze, rummage_gaze + 0.72 * bf_watch, max(rummage, bf_watch)),
            lean=_blend(pose.face.lean, 0.28 * sin((time - 720) * tau / 680) * rummage + sway, max(rummage, reveal)),
            lift=_blend(pose.face.lift, 0.36 * reveal + 0.34 * hop, max(reveal, hop)),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.15 * hop + 0.18 * rummage,
        ribbon_lift=1.0 * hop + 0.14 * rummage,
        hair_swing=-0.55 * sway - 0.35 * rummage_gaze,
        ribbon_swing=-0.45 * sway,
        hem_swing=0.42 * sway,
        right_step=-0.036 * hop,
        left_step=0.036 * hop,
        right_lift=0.036 * hop,
        left_lift=0.030 * hop,
    )

    props = Stage(grid)
    # 动画全程隐藏静态腰包，使画面始终仅呈现唯一一只可移动小包。
    painter = partial(paint, hide_bag=True)
    picture, overflow, soles = props.actor(painter, pose)

    origin_x = 35.5 if grid.size < 32 else 41.2
    origin_y = 71.2 if grid.size < 32 else 74.4
    strap_shift = 0.75 * body_shift
    bag_x = _blend(origin_x, 50.0, bring) + 0.8 * sin((time - 720) * tau / 360) * rummage
    bag_y = (
        _blend(origin_y, 75.5, bring) + 3.4 * reveal + 0.65 * body_shift + 0.7 * cos((time - 720) * tau / 360) * rummage
    )
    bag_scale = _blend(0.54, 1.0, bring)
    bag_tilt = _blend(-0.14, 0.0, bring) + 0.11 * sin((time - 720) * tau / 360) * rummage
    bag_y_stretch = 1.0 + 0.16 * (1.0 - bring)

    _pouch_back(props, bag_x, bag_y, bag_scale, bag_tilt, flap, bring, strap_shift)

    left_shoulder = (37.0, 62.5 + body_shift)
    right_shoulder = (63.0, 62.5 + body_shift)
    left_rest = (30.5, 74.0 + body_shift)
    right_rest = (69.5, 74.0 + body_shift)

    rummage_l = (bag_x - 3.6 + 1.2 * sin((time - 720) * tau / 340), bag_y - 2.8 + 2.0 * cos((time - 720) * tau / 340))
    rummage_r = (
        bag_x + 3.6 + 1.2 * sin((time - 720) * tau / 340 + pi),
        bag_y - 2.8 + 2.0 * cos((time - 720) * tau / 340 + pi),
    )
    clasp_l = (bag_x - 5.2 * bag_scale, bag_y - 2.6 * bag_scale)
    clasp_r = (bag_x + 5.2 * bag_scale, bag_y - 2.6 * bag_scale)
    surprise_l = (34.0, 61.5 + body_shift)
    surprise_r = (66.0, 61.5 + body_shift)
    crystal_y = _blend(bag_y - 3.5, 60.5 + 0.42 * body_shift - 2.0 * hop, reveal)
    hold_l = (42.5, crystal_y + 4.8)
    hold_r = (57.5, crystal_y + 4.8)

    raw_l = clasp_l
    raw_r = clasp_r
    if rummage > 0.0:
        raw_l = (_blend(raw_l[0], rummage_l[0], rummage), _blend(raw_l[1], rummage_l[1], rummage))
        raw_r = (_blend(raw_r[0], rummage_r[0], rummage), _blend(raw_r[1], rummage_r[1], rummage))
    if pop_in > 0.0 and reveal < 0.7:
        pop_only = pop_in * (1.0 - reveal)
        raw_l = (_blend(raw_l[0], surprise_l[0], pop_only), _blend(raw_l[1], surprise_l[1], pop_only))
        raw_r = (_blend(raw_r[0], surprise_r[0], pop_only), _blend(raw_r[1], surprise_r[1], pop_only))
    if reveal > 0.0:
        raw_l = (_blend(raw_l[0], hold_l[0], reveal), _blend(raw_l[1], hold_l[1], reveal))
        raw_r = (_blend(raw_r[0], hold_r[0], reveal), _blend(raw_r[1], hold_r[1], reveal))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], arm_w), _blend(left_rest[1], raw_l[1], arm_w)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], arm_w), _blend(right_rest[1], raw_r[1], arm_w)),
    )

    hands_inside = rummage > 0.35 and reveal < 0.25
    if hands_inside:
        props.sleeve(left_shoulder, left_wrist, -1, folded=True)
        props.sleeve(right_shoulder, right_wrist, 1, folded=True)
        props.hand(left_wrist, -1)
        props.hand(right_wrist, 1)

    _pouch_front(
        props,
        bag_x,
        bag_y,
        bag_scale,
        bag_tilt,
        flap,
        glow=max(0.55 * rummage, reveal),
        y_stretch=bag_y_stretch,
    )

    if not hands_inside:
        props.sleeve(left_shoulder, left_wrist, -1, folded=left_wrist[0] > left_shoulder[0] - 1.5)
        props.sleeve(right_shoulder, right_wrist, 1, folded=right_wrist[0] < right_shoulder[0] + 1.5)
        if reveal > 0.08:
            _crystal_flower(props, 50.0, crystal_y, 0.96 * reveal, (time - 2360) * tau / 920)
        props.hand(left_wrist, -1)
        props.hand(right_wrist, 1)
    elif reveal > 0.08:
        _crystal_flower(props, 50.0, crystal_y, 0.96 * reveal, (time - 2360) * tau / 920)

    if 840 < time < 1960:
        for index in range(3):
            prog = ((time - 840) / 640 + index / 3) % 1.0
            fade = rummage * sin(pi * prog)
            if fade > 0.2:
                sx = bag_x + (-7.0 + 7.0 * index) + 2.2 * sin(tau * prog + index)
                sy = bag_y - 7.0 - 12.5 * prog
                props.spark(_clamp(sx, 8.0, 92.0), _clamp(sy, 10.0, 88.0), 2.7 * fade)

    if 1960 < time < 3120:
        flight = (time - 1960) / 1160
        bf_fade = _window(time, 1960, 120, 2860, 260)
        if bf_fade > 0.1:
            burst = smooth(min(1.0, flight / 0.22))
            drift = max(0.0, (flight - 0.22) / 0.78)
            bx = _blend(50.0, 86.5, burst) + 2.8 * sin(tau * drift)
            by = _blend(bag_y - 6.0, 23.0, burst) - 10.0 * smooth(drift) + 2.4 * cos(tau * drift * 1.5)
            _hero_butterfly(props, bx, by, time, scale=(0.82 + 0.22 * sin(pi * flight)) * bf_fade, tilt=0.24)
            if grid.size >= 40 and flight < 0.85:
                props.spark(_clamp(bx - 7.0, 8.0, 92.0), _clamp(by + 5.0, 8.0, 88.0), 2.4 * bf_fade)
        if time < 2340:
            poof = _arc(time, 1960, 380)
            props.spark(bag_x + 4.0, bag_y - 7.0, 5.0 * poof)

    if reveal > 0.08:
        for sx, sy, ph in ((14.0, 24.0, 0.0), (86.0, 22.0, 1.4), (16.0, 48.0, 2.7), (84.0, 46.0, 4.0)):
            twinkle = reveal * (0.45 + 0.55 * sin(time * tau / 500 + ph))
            if twinkle > 0.25:
                props.spark(sx, sy - 2.6 * sin(time * tau / 1040 + ph), (2.6 + 0.8 * hop) * twinkle)

    if 3620 < time < 3920:
        snap = _arc(time, 3620, 300)
        props.spark(bag_x, bag_y + 1.5, 4.0 * snap)

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _butterfly_play(grid, pose, paint):
    time = pose.gesture_ms
    mount = _window(time, 80, 440, 4040, 520)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    enter = _window(time, 120, 240, 1080, 160)
    perch = _window(time, 1120, 220, 2260, 180)
    macro = _window(time, 1040, 320, 2060, 300)
    chase = _window(time, 2380, 200, 3600, 200)
    farewell = _window(time, 3680, 200, 4120, 320)

    hop1 = _arc(time, 2520, 520)
    hop2 = _arc(time, 3120, 500)
    hop = hop1 + 0.88 * hop2
    dip_pre = _arc(time, 2380, 180)
    dip_mid = _arc(time, 3000, 180)
    dip_end = _arc(time, 3600, 260)
    dip = 0.22 * dip_pre + 0.30 * dip_mid + 0.32 * dip_end
    crouch = 0.20 * perch + dip
    bob = 0.0
    lift = pixel(grid.size * 0.056 * hop)

    nose_ly = ((grid.eye_top + grid.eye_bottom) * 0.5 + grid.at(0.4, 0.8, 1.4)) / (grid.ground / 100.0)

    def raw_bf_pos(moment):
        if moment < 1120:
            u = _clamp((moment - 120) / 1000, 0.0, 1.0)
            if u < 0.65:
                t = u / 0.65
                x = 12.0 + 6.5 * sin(pi * t)
                y = 14.0 + 34.0 * smooth(t)
                return x, y, 0.24 * cos(pi * t)
            t = (u - 0.65) / 0.35
            s = smooth(t)
            x = _blend(12.0, 50.0, s)
            y = _blend(48.0, nose_ly, s) - 5.5 * sin(pi * t)
            return x, y, 0.18 * (1.0 - s)
        if moment < 2400:
            breathe = 0.45 * sin((moment - 1120) * tau / 960)
            return 50.0, nose_ly + 0.4 * 3.8 * crouch + breathe, 0.05 * sin((moment - 1120) * tau / 1120)
        if moment < 3680:
            u = (moment - 2400) / 1280
            if u < 0.26:
                t = smooth(u / 0.26)
                return _blend(50.0, 10.5, t), _blend(nose_ly, 44.0, t) - 7.0 * sin(pi * u / 0.26), -0.30
            if u < 0.56:
                t = (u - 0.26) / 0.30
                s = smooth(t)
                return _blend(10.5, 91.0, s), 44.0 - 22.0 * sin(pi * t) - 26.0 * s, 0.28
            if u < 0.80:
                t = (u - 0.56) / 0.24
                theta = pi * t
                return 91.0 - 2.5 * sin(theta), 18.0 + 12.0 * sin(theta), -0.22 * cos(theta)
            t = smooth((u - 0.80) / 0.20)
            return _blend(91.0, 86.0, t), _blend(18.0, 16.0, t), 0.24
        u = _clamp((moment - 3680) / 640, 0.0, 1.0)
        s = smooth(u)
        x = 84.0 + 8.0 * s
        y = 16.5 - 6.5 * s - 2.0 * sin(pi * u)
        return x, y, -0.32

    raw_bx, raw_by, btilt = raw_bf_pos(time)
    bf_show = _window(time, 120, 220, 4040, 320)
    track = _window(time, 160, 240, 4120, 360)
    target_gaze = _clamp((raw_bx - 50.0) / 30.0, -0.95, 0.95)
    chase_sway = 0.36 * sin((time - 2400) * tau / 640) * chase

    actor_scale = 1.0 + 0.085 * macro
    chase_bias = _clamp((50.0 - raw_bx) / 34.0, -1.0, 1.0)
    chase_tilt_w = _window(time, 2440, 200, 3620, 260)
    actor_angle = 4.0 * macro + 10.0 * chase_bias * chase_tilt_w
    actor_squash = 0.08 * max(dip_pre, dip_mid, dip_end) - 0.06 * min(1.0, hop)
    crouch = crouch + 10.5 * max(0.0, -actor_squash)
    body_shift = 3.8 * crouch - 2.0 * bob

    pose = replace(
        pose,
        gesture="butterfly_play",
        face=replace(
            pose.face,
            gaze=_blend(pose.face.gaze, target_gaze, track),
            lean=_blend(
                pose.face.lean,
                -0.14 * perch + 0.24 * target_gaze * max(enter, chase, farewell),
                track,
            ),
            lift=_blend(
                pose.face.lift,
                -0.12 * perch + 0.14 * chase + 0.22 * farewell,
                max(perch, chase, farewell),
            ),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.2 * hop + 0.16 * chase,
        ribbon_lift=1.05 * hop,
        hair_swing=-0.72 * chase_sway,
        ribbon_swing=-0.58 * chase_sway,
        hem_swing=0.58 * chase_sway,
        right_step=-0.042 * hop1 + 0.032 * hop2,
        left_step=-0.024 * hop1 + 0.045 * hop2,
        right_lift=0.040 * hop1 + 0.022 * hop2,
        left_lift=0.020 * hop1 + 0.042 * hop2,
    )

    props = Stage(grid)
    picture, overflow, soles = props.actor(
        paint,
        pose,
        scale=actor_scale,
        angle=actor_angle,
        squash=actor_squash,
    )
    apt, _ = _actor_mapper(grid, props, soles, pose, 50.0, actor_scale, actor_angle, actor_squash)

    # 鼻尖位置坐标必须跟随放大与微倾后的面部位置同步偏移，避免停驻蝴蝶飘离。
    face_lean_dx = pose.face.lean * 2.1
    face_drop_dy = body_shift - pose.face.lift * 1.8
    nose_x, nose_y = apt(50.0 + face_lean_dx, nose_ly + face_drop_dy)

    def bf_pos(moment):
        x, y, tilt = raw_bf_pos(moment)
        if moment < 1120:
            u = _clamp((moment - 120) / 1000, 0.0, 1.0)
            if u >= 0.65:
                t = (u - 0.65) / 0.35
                s = smooth(t)
                x = _blend(12.0, nose_x, s)
                y = _blend(48.0, nose_y, s) - 5.5 * sin(pi * t)
            return x, y, tilt
        if moment < 2400:
            breathe = 0.45 * sin((moment - 1120) * tau / 960)
            return nose_x, nose_y + breathe, tilt - actor_angle * pi / 180.0
        if moment < 2732:
            t = smooth((moment - 2400) / 332.0)
            return _blend(nose_x, 10.5, t), _blend(nose_y, 44.0, t) - 7.0 * sin(pi * (moment - 2400) / 332.0), tilt
        return x, y, tilt

    bx, by, btilt = bf_pos(time)

    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    curious_l = apt(32.5, 62.5 + body_shift)
    curious_r = apt(67.5, 63.5 + body_shift)
    tremor = 0.55 * sin(time * tau / 220) * perch
    cup_l = apt(43.0 + tremor, 62.0 + body_shift)
    cup_r = apt(57.0 - tremor, 62.0 + body_shift)

    chase_dir = _clamp((bx - 50.0) / 30.0, -1.0, 1.0)
    chase_l = apt(29.0 - 2.5 * max(0.0, -chase_dir), 53.5 - 4.5 * max(0.0, -chase_dir) + body_shift)
    chase_r = apt(71.0 + 2.5 * max(0.0, chase_dir), 52.0 - 5.0 * max(0.0, chase_dir) + body_shift)

    wave_osc = sin((time - 3680) * tau / 360) * farewell
    bye_l = apt(32.5, 72.5 + body_shift)
    bye_r = apt(72.5 + 3.2 * wave_osc, 51.5 - 1.8 * abs(wave_osc) + body_shift)

    raw_l = left_rest
    raw_r = right_rest
    if enter > 0.0:
        raw_l = (_blend(raw_l[0], curious_l[0], enter), _blend(raw_l[1], curious_l[1], enter))
        raw_r = (_blend(raw_r[0], curious_r[0], enter), _blend(raw_r[1], curious_r[1], enter))
    if perch > 0.0:
        raw_l = (_blend(raw_l[0], cup_l[0], perch), _blend(raw_l[1], cup_l[1], perch))
        raw_r = (_blend(raw_r[0], cup_r[0], perch), _blend(raw_r[1], cup_r[1], perch))
    if chase > 0.0:
        raw_l = (_blend(raw_l[0], chase_l[0], chase), _blend(raw_l[1], chase_l[1], chase))
        raw_r = (_blend(raw_r[0], chase_r[0], chase), _blend(raw_r[1], chase_r[1], chase))
    if farewell > 0.0:
        raw_l = (_blend(raw_l[0], bye_l[0], farewell), _blend(raw_l[1], bye_l[1], farewell))
        raw_r = (_blend(raw_r[0], bye_r[0], farewell), _blend(raw_r[1], bye_r[1], farewell))

    max_reach = 17.2 * actor_scale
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
    props.sleeve(left_shoulder, left_wrist, -1, scale=actor_scale, folded=perch > 0.4)
    props.sleeve(right_shoulder, right_wrist, 1, scale=actor_scale, folded=perch > 0.4)
    props.hand(left_wrist, -1, scale=actor_scale)
    props.hand(right_wrist, 1, scale=actor_scale)

    if bf_show > 0.08:
        if perch < 0.75:
            trail_count = 6 if grid.size >= 45 else 3
            for step in range(1, trail_count + 1):
                past = time - step * 75
                if past < 140:
                    continue
                tx, ty, _ = bf_pos(past)
                strength = bf_show * (1.0 - step / (trail_count + 1)) * (1.0 - perch)
                if strength > 0.16:
                    if step % 2 == 1:
                        props.spark(_clamp(tx, 8.0, 92.0), _clamp(ty, 8.0, 88.0), 2.1 * strength)
                    else:
                        props.oval("G", _clamp(tx, 7.0, 93.0), _clamp(ty, 7.0, 88.0), 1.1 * strength, 1.1 * strength)
        bf_scale = (0.80 * actor_scale if perch > 0.5 else 1.08) * bf_show
        _hero_butterfly(props, bx, by, time, scale=bf_scale, tilt=btilt, perch=perch)

    if perch > 0.35:
        for side in (-1, 1):
            twinkle = perch * (0.5 + 0.5 * sin(time * tau / 620 + side * 1.5))
            if twinkle > 0.32:
                props.spark(
                    _clamp(nose_x + side * 14.5 * actor_scale, 8.0, 92.0),
                    _clamp(nose_y - 13.0 - 2.0 * twinkle, 8.0, 86.0),
                    2.3 * twinkle,
                )

    if chase > 0.08:
        for index in range(4):
            side = -1 if index % 2 == 0 else 1
            fall = ((time - 2400) / 1400 + index * 0.25) % 1.0
            alpha = chase * min(1.0, fall * 4.5, (1.0 - fall) * 4.5)
            if alpha <= 0.2:
                continue
            px = _clamp(50.0 + side * (35.0 + 6.0 * sin(tau * fall + index)), 8.0, 92.0)
            py = _clamp(12.0 + 72.0 * fall, 8.0, 88.0)
            tilt = 1.4 * cos(tau * fall + index)
            outer, inner = ("x", "p") if index % 2 == 0 else ("U", "v")
            props.line(outer, (px - 1.7, py + tilt), (px + 1.7, py - tilt), weight=2.4 * alpha)
            props.line(inner, (px - 1.0, py + tilt * 0.6), (px + 1.0, py - tilt * 0.6))
        for col, row, ph in ((12.0, 36.0, 0.2), (88.0, 48.0, 1.8)):
            twinkle = chase * (0.5 + 0.5 * sin(time * tau / 480 + ph))
            if twinkle > 0.3:
                props.spark(col, row, 2.8 * twinkle)

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _mini_gear(stage, cx, cy, radius, angle, show):
    if show < 0.1:
        return
    r = radius * show
    if r * stage.scale < 1.2:
        return
    count = 6
    for index in range(count):
        theta = angle + index * tau / count
        p0 = (cx + r * 0.68 * cos(theta), cy + r * 0.68 * sin(theta))
        p1 = (cx + r * 1.18 * cos(theta), cy + r * 1.18 * sin(theta))
        stage.line("#", p0, p1, weight=max(1.4, r * 0.36))
        stage.line("O", p0, p1, weight=max(0.9, r * 0.20))
    stage.oval("#", cx, cy, r * 0.92, r * 0.92)
    stage.oval("O", cx, cy, r * 0.78, r * 0.78)
    stage.oval("G", cx, cy, r * 0.58, r * 0.58)
    stage.oval("U", cx, cy, r * 0.28, r * 0.28)


def _side_windup_key(stage, attach_x, cy, theta, show, glow=0.0, body_angle=0.0):
    if show < 0.08:
        return
    large = stage.grid.size >= 45
    foreshort = cos(theta)
    edge_sign = 1.0 if sin(theta) >= 0 else -1.0
    height_scale = max(0.14, abs(foreshort))
    extrude_y = 2.4 * sin(theta) * show
    # 发条轴随人物躯干同步倾转，避免歪倒与回正期间发条和背部脱节。
    rad = -body_angle * pi / 180.0
    ca, sa = cos(rad), sin(rad)

    def pt(dx, dy, depth=0.0):
        lx = dx * show
        ly = dy * height_scale * show + depth * extrude_y
        return (
            _clamp(attach_x + lx * ca - ly * sa, 5.0, 92.5),
            _clamp(cy + lx * sa + ly * ca, 8.0, 91.0),
        )

    shaft_end = 17.5
    stage.line("#", pt(-6.0, 0.0), pt(shaft_end, 0.0), weight=max(2.2, 6.2 * show))
    stage.line("O", pt(-5.5, 0.0), pt(shaft_end, 0.0), weight=max(1.5, 4.2 * show))
    stage.line("G", pt(-5.0, -0.7), pt(shaft_end, -0.7), weight=max(1.0, 1.9 * show))
    if large:
        collar_x = 8.0
        stage.line("#", pt(collar_x, -4.4), pt(collar_x, 4.4), weight=max(1.4, 2.8 * show))
        stage.line("G", pt(collar_x, -3.4), pt(collar_x, 3.4), weight=max(0.9, 1.4 * show))

    bow_loop = (
        (15.5, 2.6),
        (19.0, 8.5),
        (25.0, 15.6),
        (31.2, 18.2),
        (34.2, 13.6),
        (33.8, 6.6),
        (29.4, 2.4),
        (21.5, 1.8),
    )

    for side in (-1, 1):
        back_ring = [pt(dx, side * dy, depth=1.0) for dx, dy in bow_loop]
        front_ring = [pt(dx, side * dy, depth=0.0) for dx, dy in bow_loop]
        back_closed = [*back_ring, back_ring[0]]
        front_closed = [*front_ring, front_ring[0]]

        if abs(sin(theta)) > 0.16:
            stage.line("#", *back_closed, weight=max(2.0, 5.0 * show))
            stage.line("O", *back_closed, weight=max(1.3, 3.0 * show))

        stage.line("#", *front_closed, weight=max(2.3, 6.0 * show))
        stage.line("O", *front_closed, weight=max(1.6, 4.1 * show))
        stage.line("G", *front_closed, weight=max(1.0, 2.2 * show))
        if large:
            gleam = [pt(dx, side * dy * 0.94 - 0.5) for dx, dy in bow_loop[1:5]]
            stage.line("W" if glow > 0.35 else "Y", *gleam, weight=max(0.9, 1.3 * show))
            inner = [
                pt(22.0, side * 6.0),
                pt(27.0, side * 11.2),
                pt(30.8, side * 9.3),
                pt(28.5, side * 5.0),
            ]
            stage.line("O", *inner, weight=max(0.9, 1.5 * show))
            stage.line("G", *inner, weight=max(0.7, 0.9 * show))

    hub = pt(17.5, 0.0)
    stage.oval("#", *hub, max(1.4, 3.4 * show), max(1.4, 3.4 * show))
    stage.oval("O", *hub, max(1.0, 2.5 * show), max(1.0, 2.5 * show))
    stage.oval("G", *hub, max(0.7, 1.7 * show), max(0.7, 1.7 * show))
    if large:
        stage.oval("W", hub[0] - 0.5 * show, hub[1] - 0.5 * show, max(0.45, 0.8 * show), max(0.45, 0.8 * show))

    if abs(sin(theta)) > 0.32:
        motion = abs(sin(theta))
        for side in (-1, 1):
            arc_pts = [
                pt(30.0 + 3.6 * sin(pi * step / 4), side * (5.0 + 16.0 * step / 4) * edge_sign / height_scale)
                for step in range(5)
            ]
            stage.line("G", *arc_pts, weight=max(1.0, 1.7 * show * motion))
            if large:
                stage.line("W", *arc_pts[1:4], weight=max(0.8, 0.95 * show))


def _windup_reboot(grid, pose, paint):
    time = pose.gesture_ms
    mount = _window(time, 80, 360, 4280, 480)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    drain = smooth((time - 80) / 1080)
    stutter_q = int(drain * 5.0) / 5.0 if time < 1160 else 1.0
    stutter_w = _blend(drain, stutter_q, 0.62) if time < 1360 else 1.0

    t1 = smooth((time - 1440) / 300)
    t2 = smooth((time - 1980) / 300)
    t3 = smooth((time - 2520) / 300)
    recovery = (t1 + t2 + t3) / 3.0
    key_theta = pi * (t1 + t2 + t3)

    click1 = _arc(time, 1700, 220)
    click2 = _arc(time, 2240, 220)
    click3 = _arc(time, 2780, 240)
    click_pulse = max(click1, click2, click3)

    key_show = _window(time, 1280, 240, 3000, 260)
    shift_w = _window(time, 880, 440, 3000, 320)
    dissolve = _arc(time, 3040, 460)
    prep = _arc(time, 2920, 220)
    leap1 = _arc(time, 3120, 680)
    leap2 = _arc(time, 3880, 360)
    hop = leap1 + 0.52 * leap2
    land1 = _arc(time, 3760, 180)
    land2 = _arc(time, 4220, 240)
    land = 0.34 * land1 + 0.40 * land2
    celebrate = _window(time, 3060, 180, 4120, 320)

    # 断电卡顿逐级歪倒至 -17°，随后按 3 段棘轮节拍分步回正并带微过冲回弹。
    base_tilt = -17.0 * stutter_w + 6.0 * t1 + 6.0 * t2 + 5.0 * t3
    overshoot = 1.9 * click1 + 1.7 * click2 + 2.1 * click3
    stutter_tick = 1.6 * sin(time * tau / 420) * (1.0 - 0.5 * drain) if time < 1160 else 0.0
    joy_tilt = 3.2 * sin((time - 3120) * tau / 620) * celebrate
    actor_angle = (base_tilt + overshoot + stutter_tick) * (1.0 - celebrate) + joy_tilt

    # 蓄力下压与腾空拉长构成弹性跃起，重启庆祝阶段伴随轻微画面放大。
    deflate_sq = 0.07 * stutter_w * (1.0 - recovery) * (1.0 - celebrate)
    takeoff_stretch = _arc(time, 3100, 260)
    actor_squash = deflate_sq + 0.14 * prep - 0.09 * takeoff_stretch + 0.09 * land1 - 0.035 * leap2 + 0.06 * land2
    actor_scale = 1.0 + 0.07 * leap1 + 0.025 * leap2

    slump = _window(time, 80, 420, 2860, 260) * (1.0 - 0.92 * recovery) * stutter_w
    wobble = 0.18 * sin(time * tau / 460) * (1.0 - 0.5 * drain) if time < 1160 else 0.0
    slump_lean = (0.35 * slump + wobble) * (1.0 - celebrate)

    crouch = max(0.0, 0.44 * slump - 0.12 * click_pulse) + 0.34 * prep + land + 10.5 * max(0.0, -actor_squash)
    bob = 0.18 * click_pulse
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = pixel(grid.size * (0.072 * leap1 + 0.036 * leap2))
    joy_sway = 0.34 * sin((time - 3120) * tau / 620) * celebrate

    face = pose.face
    if time >= 3080 and face.accent == "revive" and face.eye_style in ("dull", "tight"):
        face = replace(
            face,
            right=1.14,
            left=1.14,
            brow=0.45,
            blush=max(face.blush, 0.72),
            smile=1.0,
            jaw=max(face.jaw, 0.85),
            eye_style="spark",
        )
    if 1040 <= time <= 1480:
        stall_w = _window(time, 1000, 140, 1380, 140)
        face = replace(
            face,
            right=face.right * (1.0 - 0.58 * stall_w),
            left=face.left * (1.0 - 0.58 * stall_w),
            down=max(face.down, 0.65 * stall_w),
            smile=_blend(face.smile, -0.15, stall_w),
        )

    pose = replace(
        pose,
        gesture="windup_reboot",
        face=replace(
            face,
            lean=_blend(face.lean, slump_lean + joy_sway, max(mount * (1.0 - celebrate), celebrate)),
            lift=_blend(face.lift, -0.42 * slump + 0.08 * hop + 0.24 * click_pulse, max(slump, hop, click_pulse)),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.45 * leap1 + 0.75 * leap2 + 0.24 * click_pulse,
        ribbon_lift=1.30 * leap1 + 0.65 * leap2 + 0.20 * click_pulse,
        hair_swing=-0.85 * joy_sway - 0.35 * slump_lean,
        ribbon_swing=-0.75 * joy_sway,
        hem_swing=0.72 * joy_sway,
        right_step=-0.048 * leap1 + 0.028 * leap2,
        left_step=0.048 * leap1 - 0.028 * leap2,
        right_lift=0.046 * leap1 + 0.024 * leap2,
        left_lift=0.042 * leap1 + 0.026 * leap2,
    )

    desired_center = 50.0 - 17.5 * shift_w
    backdrop = Stage(grid)
    actor, overflow, soles = backdrop.actor(
        paint,
        pose,
        center=desired_center,
        scale=actor_scale,
        angle=actor_angle,
        squash=actor_squash,
    )
    apt, _ = _actor_mapper(grid, backdrop, soles, pose, desired_center, actor_scale, actor_angle, actor_squash)
    parallax = 0.28 * lift / backdrop.scale

    key_attach_x, key_attach_y = apt(66.5, 58.0 + 0.4 * body_shift)
    if key_show > 0.06:
        _mini_gear(backdrop, 14.0, 24.0 + parallax, 6.0, -key_theta * 0.75, key_show)
        _side_windup_key(
            backdrop,
            key_attach_x,
            key_attach_y + parallax,
            key_theta,
            key_show,
            glow=max(click_pulse, dissolve),
            body_angle=actor_angle,
        )

    if dissolve > 0.08:
        ring_r = 18.0 + 24.0 * smooth((time - 3040) / 460)
        ring_pts = [
            (
                _clamp(50.0 + ring_r * cos(tau * step / 24), 6.0, 94.0),
                _clamp(52.0 + ring_r * 0.76 * sin(tau * step / 24), 7.0, 89.0),
            )
            for step in range(25)
        ]
        backdrop.line("O", *ring_pts, weight=max(1.5, 3.0 * dissolve))
        backdrop.line("G" if dissolve > 0.45 else "Y", *ring_pts, weight=max(1.0, 1.8 * dissolve))
        if grid.size >= 45:
            backdrop.line("W", *ring_pts[::2], weight=max(0.8, 1.1 * dissolve))

    picture = backdrop.image()
    picture.alpha_composite(actor)

    props = Stage(grid)
    left_shoulder = apt(37.0, 62.0 + body_shift)
    right_shoulder = apt(63.0, 62.0 + body_shift)
    left_rest = apt(31.0, 75.0 + body_shift)
    right_rest = apt(69.0, 75.0 + body_shift)

    shiver = 0.85 * sin(time * tau / 180) * _window(time, 200, 180, 1080, 120)
    limp_l = apt(33.5 + shiver, 76.0 + body_shift)
    limp_r = apt(66.5 - shiver, 76.0 + body_shift)
    wind_l = apt(32.5 - 2.2 * click_pulse, 73.5 - 5.0 * recovery - 2.5 * click_pulse + body_shift)
    wind_r = apt(67.5 + 2.2 * click_pulse, 73.5 - 5.0 * recovery - 2.5 * click_pulse + body_shift)
    cheer_l = apt(27.5 - 1.5 * leap1, 49.0 - 2.0 * leap1 + body_shift)
    cheer_r = apt(72.5 + 1.5 * leap1, 49.0 - 2.0 * leap1 + body_shift)

    if time < 1360:
        w = _window(time, 80, 320, 1360, 1)
        raw_l = (_blend(left_rest[0], limp_l[0], w), _blend(left_rest[1], limp_l[1], w))
        raw_r = (_blend(right_rest[0], limp_r[0], w), _blend(right_rest[1], limp_r[1], w))
    elif time < 3060:
        blend_w = smooth((time - 1360) / 280)
        raw_l = (_blend(limp_l[0], wind_l[0], blend_w), _blend(limp_l[1], wind_l[1], blend_w))
        raw_r = (_blend(limp_r[0], wind_r[0], blend_w), _blend(limp_r[1], wind_r[1], blend_w))
    else:
        raw_l = (_blend(left_rest[0], cheer_l[0], celebrate), _blend(left_rest[1], cheer_l[1], celebrate))
        raw_r = (_blend(right_rest[0], cheer_r[0], celebrate), _blend(right_rest[1], cheer_r[1], celebrate))

    max_reach = 17.2 * actor_scale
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

    if 240 < time < 1380:
        zap_w = _window(time, 240, 160, 1220, 160)
        for index, (zx, zy) in enumerate(((12.0, 52.0), (88.0, 48.0), (14.0, 32.0), (85.0, 68.0))):
            cycle = ((time - 240) / 340 + index * 0.25) % 1.0
            if cycle < 0.62 and zap_w > 0.2:
                col = "u" if index % 2 == 0 else "U"
                props.line(
                    col,
                    (zx - 2.6, zy - 2.2),
                    (zx + 0.8, zy - 0.2),
                    (zx - 1.4, zy + 2.2),
                    (zx + 2.4, zy + 3.6),
                    weight=2.1,
                )
                if grid.size >= 45:
                    props.line("w" if index % 2 == 0 else "l", (zx - 1.0, zy - 1.0), (zx + 0.6, zy + 0.8), weight=1.0)

    if click_pulse > 0.12:
        key_rad = -actor_angle * pi / 180.0
        key_cx = _clamp(key_attach_x + 26.0 * cos(key_rad), 12.0, 88.0)
        key_cy = _clamp(key_attach_y + 26.0 * sin(key_rad), 14.0, 84.0)
        for dx, dy, rad in ((-6.0, -20.0, 3.4), (5.0, 19.0, 3.0), (7.0, -4.0, 2.6)):
            sx = _clamp(key_cx + dx * (0.8 + 0.35 * click_pulse), 8.0, 91.0)
            sy = _clamp(key_cy + dy * (0.8 + 0.35 * click_pulse), 9.0, 88.0)
            props.spark(sx, sy, rad * click_pulse)

    if celebrate > 0.08:
        for index in range(6):
            angle = index * tau / 6 + (time - 3060) * tau / 2400
            spread = 34.0 + 9.0 * leap1
            sx = _clamp(50.0 + spread * cos(angle), 8.0, 92.0)
            sy = _clamp(42.0 + 27.0 * sin(angle), 9.0, 86.0)
            if abs(sx - 50.0) > 22.0 or sy < 19.0:
                twinkle = celebrate * (0.55 + 0.45 * sin(time * tau / 440 + index * 1.3))
                if twinkle > 0.28:
                    props.spark(sx, sy, (2.8 + 1.4 * dissolve) * twinkle)

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _origami_sheet(stage, cx, cy, fold1, fold2, show):
    if show < 0.08:
        return
    large = stage.grid.size >= 45
    hw = 9.8 * show * (1.0 - 0.18 * fold2)
    hh = 7.2 * show * (1.0 - 0.10 * fold2)
    corner_in = 7.8 * show * fold1
    wing_in = 3.4 * show * fold2
    tip_up = 2.8 * show * fold1 + 1.8 * show * fold2

    poly = (
        (cx, cy - hh - tip_up),
        (cx + hw - corner_in, cy - hh),
        (cx + hw - wing_in, cy + hh),
        (cx, cy + hh - 1.9 * show * fold2),
        (cx - hw + wing_in, cy + hh),
        (cx - hw + corner_in, cy - hh),
    )
    pad_poly = (
        (cx, cy - hh - tip_up - 1.1 * show),
        (cx + hw - corner_in + 1.0 * show, cy - hh - 0.8 * show),
        (cx + hw - wing_in + 1.1 * show, cy + hh + 1.0 * show),
        (cx, cy + hh - 1.9 * show * fold2 + 1.0 * show),
        (cx - hw + wing_in - 1.1 * show, cy + hh + 1.0 * show),
        (cx - hw + corner_in - 1.0 * show, cy - hh - 0.8 * show),
    )
    stage.fill("#", *pad_poly)
    stage.fill("W", *poly)
    stage.fill(
        "L",
        (cx, cy - hh - tip_up),
        (cx + hw - corner_in, cy - hh),
        (cx + hw - wing_in, cy + hh),
        (cx, cy + hh - 1.9 * show * fold2),
    )
    if fold1 > 0.15:
        stage.line("U", (cx, cy - hh - tip_up), (cx, cy + hh - 1.9 * show * fold2), weight=max(1.0, 1.5 * show))
        stage.line("v", (cx, cy - hh - tip_up), (cx - hw * 0.55, cy + hh * 0.7), weight=max(0.8, 1.1 * show))
    if large:
        stage.line(
            "G",
            (cx - hw * 0.65 + corner_in * 0.5, cy - hh * 0.4),
            (cx + hw * 0.65 - corner_in * 0.5, cy - hh * 0.4),
            weight=max(0.8, 1.1 * show),
        )
    if fold2 > 0.5:
        stage.oval("G", cx, cy - hh - tip_up + 1.3 * show, max(0.6, 1.3 * show), max(0.6, 1.3 * show))


def _paper_plane_prop(stage, cx, cy, angle, scale):
    if scale < 0.08:
        return
    large = stage.grid.size >= 45

    def pt(dx, dy):
        x, y = _rot_pt(cx, cy, dx, dy, angle, scale)
        return _clamp(x, 4.0, 96.0), _clamp(y, 4.0, 94.0)

    stage.fill(
        "#",
        pt(9.8, 0.0),
        pt(-7.8, -6.6),
        pt(-4.8, -0.2),
        pt(-7.2, 5.6),
    )
    stage.fill("W", pt(8.5, 0.0), pt(-6.4, -5.3), pt(-3.4, -0.4))
    stage.fill("l", pt(8.5, 0.0), pt(-3.4, -0.4), pt(-5.9, 4.2))
    stage.fill("V", pt(5.6, 0.3), pt(-3.6, 0.4), pt(-5.2, 3.0))
    stage.line("U", pt(7.6, 0.0), pt(-4.4, 0.0), weight=max(1.0, 1.3 * scale))
    if large:
        stage.line("G", pt(8.3, 0.0), pt(3.2, -1.9), weight=max(0.9, 1.2 * scale))
        stage.line("W", pt(8.3, 0.0), pt(5.0, -0.5), weight=1.0)


def _plane_loop_point(u):
    u = _clamp(u, 0.0, 1.0)
    if u < 0.22:
        t = u / 0.22
        s = smooth(t)
        x = _blend(22.0, 74.0, s)
        y = _blend(35.0, 14.0, s) - 9.0 * sin(pi * t)
        return x, y
    if u < 0.78:
        t = (u - 0.22) / 0.56
        theta = tau * t
        center_x = 79.0
        center_y = 24.5
        x = center_x + 11.5 * cos(theta + 1.95)
        y = center_y - 11.5 * sin(theta + 1.95)
        return x, y
    t = (u - 0.78) / 0.22
    x = 75.5 + 16.5 * t
    y = 14.5 - 5.5 * smooth(t)
    return x, y


def _paper_plane(grid, pose, paint):
    time = pose.gesture_ms
    mount = _window(time, 80, 440, 3880, 480)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)

    fold_w = _window(time, 160, 280, 1140, 180)
    fold1 = smooth((time - 500) / 340)
    fold2 = smooth((time - 840) / 320)
    aim = _window(time, 1200, 280, 2120, 160)
    throw_w = _window(time, 2120, 140, 2560, 240)
    watch = _window(time, 2320, 200, 3560, 240)
    farewell = _window(time, 3560, 180, 3960, 320)

    hop = _arc(time, 2180, 440)
    dip = 0.24 * _arc(time, 2020, 180) + 0.26 * _arc(time, 2600, 180)
    crouch = 0.22 * fold_w + 0.14 * aim + dip
    bob = 0.48 * hop
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = pixel(grid.size * 0.044 * hop)

    flight_u = _clamp((time - 2300) / 1360, 0.0, 1.0)
    if 2300 <= time <= 3680:
        px, py = _plane_loop_point(flight_u)
        px_next, py_next = _plane_loop_point(min(1.0, flight_u + 0.02))
        px_prev, py_prev = _plane_loop_point(max(0.0, flight_u - 0.02))
        plane_angle = atan2(py_next - py_prev, px_next - px_prev)
        watch_gaze = _clamp((px - 44.0) / 32.0, -0.75, 0.95)
    else:
        px, py, plane_angle, watch_gaze = 22.0, 35.0, -0.55, 0.65

    pose = replace(
        pose,
        gesture="paper_plane",
        face=replace(
            pose.face,
            down=_blend(pose.face.down, 0.68, fold_w),
            gaze=_blend(
                pose.face.gaze,
                0.55 * aim + watch_gaze * watch + 0.65 * farewell,
                max(aim, watch, farewell),
            ),
            lean=_blend(
                pose.face.lean,
                -0.34 * aim + 0.28 * throw_w + 0.22 * watch_gaze * watch,
                max(aim, throw_w, watch),
            ),
            lift=_blend(
                pose.face.lift,
                0.38 * watch + 0.32 * hop + 0.20 * farewell,
                max(watch, hop, farewell),
            ),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.05 * hop,
        ribbon_lift=0.95 * hop,
        hair_swing=-0.65 * throw_w + 0.35 * aim,
        ribbon_swing=-0.55 * throw_w,
        hem_swing=0.52 * throw_w,
        right_step=-0.036 * hop,
        left_step=0.042 * hop,
        right_lift=0.032 * hop,
        left_lift=0.036 * hop,
    )

    desired_center = 50.0 + 3.5 * aim - 8.0 * _window(time, 2140, 260, 3560, 340)
    props = Stage(grid)
    picture, overflow, soles = props.actor(paint, pose, center=desired_center)
    center = _actor_center(grid, soles, props.scale)

    left_shoulder = (center - 13.0, 62.0 + body_shift)
    right_shoulder = (center + 13.0, 62.0 + body_shift)
    left_rest = (center - 19.0, 75.0 + body_shift)
    right_rest = (center + 19.0, 75.0 + body_shift)

    crease = 1.6 * sin((time - 480) * tau / 320) * fold_w
    fold_l = (center - 7.5 + crease, 71.0 + body_shift)
    fold_r = (center + 7.5 - crease, 71.0 + body_shift)
    aim_l = (center - 25.0, 51.0 + body_shift)
    aim_r = (center + 21.5, 59.0 + body_shift)
    throw_prog = smooth((time - 2120) / 200)
    throw_l = (_blend(center - 25.0, center - 16.0, throw_prog), _blend(51.0, 45.5, throw_prog) + body_shift)
    throw_r = (center + 22.0, 62.5 + body_shift)
    watch_l = (center - 16.5, 62.0 + body_shift)
    watch_r = (center + 19.5, 57.5 + body_shift)
    wave_osc = sin((time - 3560) * tau / 360) * farewell
    bye_l = (center - 18.0, 73.0 + body_shift)
    bye_r = (center + 22.5 + 3.0 * wave_osc, 51.5 - 1.6 * abs(wave_osc) + body_shift)

    raw_l, raw_r = left_rest, right_rest
    if fold_w > 0.0:
        raw_l = (_blend(raw_l[0], fold_l[0], fold_w), _blend(raw_l[1], fold_l[1], fold_w))
        raw_r = (_blend(raw_r[0], fold_r[0], fold_w), _blend(raw_r[1], fold_r[1], fold_w))
    if aim > 0.0:
        raw_l = (_blend(raw_l[0], aim_l[0], aim), _blend(raw_l[1], aim_l[1], aim))
        raw_r = (_blend(raw_r[0], aim_r[0], aim), _blend(raw_r[1], aim_r[1], aim))
    if throw_w > 0.0:
        raw_l = (_blend(raw_l[0], throw_l[0], throw_w), _blend(raw_l[1], throw_l[1], throw_w))
        raw_r = (_blend(raw_r[0], throw_r[0], throw_w), _blend(raw_r[1], throw_r[1], throw_w))
    if watch > 0.0 and throw_w < 0.85:
        w = watch * (1.0 - throw_w)
        raw_l = (_blend(raw_l[0], watch_l[0], w), _blend(raw_l[1], watch_l[1], w))
        raw_r = (_blend(raw_r[0], watch_r[0], w), _blend(raw_r[1], watch_r[1], w))
    if farewell > 0.0:
        raw_l = (_blend(raw_l[0], bye_l[0], farewell), _blend(raw_l[1], bye_l[1], farewell))
        raw_r = (_blend(raw_r[0], bye_r[0], farewell), _blend(raw_r[1], bye_r[1], farewell))

    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], raw_l[0], mount), _blend(left_rest[1], raw_l[1], mount)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], raw_r[0], mount), _blend(right_rest[1], raw_r[1], mount)),
    )
    props.sleeve(left_shoulder, left_wrist, -1, folded=fold_w > 0.4)
    props.sleeve(right_shoulder, right_wrist, 1, folded=fold_w > 0.4)

    conjure = _window(time, 120, 220, 620, 220)
    if conjure > 0.1:
        ring = [
            (center + 15.0 * conjure * cos(tau * step / 16), 76.5 + 3.6 * conjure * sin(tau * step / 16))
            for step in range(17)
        ]
        props.line("U", *ring, weight=max(1.1, 2.5 * conjure))
        props.line("G", *ring[::2], weight=max(0.8, 1.2 * conjure))
        for side in (-1, 1):
            props.spark(_clamp(center + side * 16.0, 8.0, 92.0), 66.0, 2.6 * conjure)

    if 240 < time < 1260:
        sheet_show = _window(time, 240, 240, 1140, 120)
        _origami_sheet(props, center, 71.0 + 0.5 * body_shift, fold1, fold2, sheet_show)
        if 1080 < time < 1260:
            props.spark(center, 62.0 + 0.5 * body_shift, 3.6 * _arc(time, 1080, 180))

    props.hand(left_wrist, -1)
    props.hand(right_wrist, 1)

    if 1200 <= time < 2300:
        hold_scale = smooth((time - 1180) / 140)
        aim_angle = _blend(-0.34, -0.62, smooth((time - 2120) / 180))
        _paper_plane_prop(
            props, left_wrist[0] - 2.0 * aim + 1.0 * throw_prog, left_wrist[1] - 3.6, aim_angle, 0.98 * hold_scale
        )
        if 1680 < time < 2140:
            glint = _arc(time, 1680, 460)
            props.spark(_clamp(left_wrist[0] + 6.5, 8.0, 92.0), _clamp(left_wrist[1] - 5.5, 8.0, 88.0), 3.6 * glint)

    if 2300 <= time < 3680:
        plane_fade = 1.0 - smooth((time - 3440) / 240)
        trail_steps = 16 if grid.size >= 45 else 9
        for index in range(1, trail_steps + 1):
            tu = flight_u - index * 0.036
            if tu <= 0.0:
                continue
            age_fade = (1.0 - index / (trail_steps + 1)) * plane_fade
            if age_fade <= 0.14:
                continue
            tx, ty = _plane_loop_point(tu)
            if index % 3 == 0:
                props.spark(_clamp(tx, 7.0, 93.0), _clamp(ty, 7.0, 88.0), 2.3 * age_fade)
            elif index % 2 == 1:
                tx2, ty2 = _plane_loop_point(max(0.0, tu - 0.018))
                props.line(
                    "U" if index % 4 == 1 else "v",
                    (_clamp(tx, 6.0, 94.0), _clamp(ty, 6.0, 90.0)),
                    (_clamp(tx2, 6.0, 94.0), _clamp(ty2, 6.0, 90.0)),
                    weight=max(1.0, 2.0 * age_fade),
                )
        if plane_fade > 0.08:
            _paper_plane_prop(props, px, py, plane_angle, (1.0 - 0.20 * max(0.0, flight_u - 0.72)) * plane_fade)
        if time > 3460:
            pop = _arc(time, 3460, 220)
            props.spark(89.0, 10.5, 3.4 * pop)

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


PLAYFUL_STORIES = {
    "bag_rummage": _bag_rummage,
    "butterfly_play": _butterfly_play,
    "windup_reboot": _windup_reboot,
    "paper_plane": _paper_plane,
}

PLAYFUL_SCENE_SPECS = {
    "bag_rummage": {
        "duration": 4600,
        "commands": (
            (0, "gesture", "bag_rummage", 4520),
            (640, "express", "think", 1320),
            (1960, "express", "surprise", 560),
            (2520, "express", "sparkle", 1040),
            (3560, "express", "happy", 560),
            (4160, "blink"),
        ),
    },
    "butterfly_play": {
        "duration": 4800,
        "commands": (
            (0, "gesture", "butterfly_play", 4720),
            (360, "express", "sparkle", 800),
            (1160, "express", "surprise", 1200),
            (2360, "express", "laugh", 1320),
            (3680, "express", "happy", 640),
            (4320, "blink"),
        ),
    },
    "windup_reboot": {
        "duration": 5000,
        "commands": (
            (0, "gesture", "windup_reboot", 4920),
            (200, "express", "sleepy", 560),
            (760, "express", "glitch", 1640),
            (2400, "express", "surprise", 440),
            (2840, "express", "revive", 1280),
            (4120, "express", "happy", 440),
            (4520, "blink"),
        ),
    },
    "paper_plane": {
        "duration": 4600,
        "commands": (
            (0, "gesture", "paper_plane", 4520),
            (240, "express", "think", 1040),
            (1320, "express", "wink", 720),
            (2080, "express", "sparkle", 1360),
            (3480, "express", "happy", 640),
            (4160, "blink"),
        ),
    },
}

PLAYFUL_STORY_MOMENTS = (
    ("bag_rummage", (640, 1360, 2240, 2840, 3840)),
    ("butterfly_play", (600, 1760, 2720, 3200, 4040)),
    ("windup_reboot", (1200, 1800, 2320, 3440, 4040)),
    ("paper_plane", (680, 1800, 2400, 2960, 3760)),
)

PLAYFUL_CUSTOM_ARMS = frozenset(PLAYFUL_STORIES)
PLAYFUL_CUSTOM_LEGS = frozenset(("bag_rummage", "butterfly_play", "windup_reboot", "paper_plane"))
PLAYFUL_RESTING_START_MS = {
    "bag_rummage": 4360,
    "butterfly_play": 4560,
    "windup_reboot": 4760,
    "paper_plane": 4360,
}
