from dataclasses import replace
from functools import partial
from math import cos, hypot, pi, sin, tau

from PIL import Image

from pixel_actor.face import smooth
from pixel_actor.layout import layout, pixel

from .arms import Stage
from .stories_comedy import COMEDY_STORIES
from .stories_entrances import ENTRANCE_STORIES
from .stories_playful import PLAYFUL_STORIES
from .stories_poetic import POETIC_STORIES
from .stories_portals import PORTAL_STORIES
from .views import CHIN_UP_DEGREES


def _window(time, start, rise, end, fall):
    return smooth((time - start) / rise) - smooth((time - end) / fall)


def _arc(time, start, length):
    phase = (time - start) / length
    return max(0, 4 * phase * (1 - phase))


def _butterfly(stage, column, row, age, scale=1):
    width = scale * (2.8 + 2.3 * sin(tau * age / 280))
    for side in (-1, 1):
        tip = column + side * width
        stage.fill("U", (column, row), (tip, row - 4 * scale), (tip, row + scale), (column, row + 2 * scale))
        stage.line("v", (column, row), (tip, row - 3 * scale), weight=2 * scale)
        stage.line("p", (column, row + scale), (tip, row + 1.5 * scale), weight=2 * scale)
    stage.line("W", (column, row - scale), (column, row + scale))


def _blossom(stage, column, row, radius, phase):
    for key, inset in (("m", 0), ("r", 0.9), ("p", 1.6)):
        if inset and radius * stage.scale < 3:
            continue
        for index in range(5):
            angle = tau * index / 5 + phase
            across = column + radius * 0.57 * sin(angle)
            level = row - radius * 0.57 * cos(angle)
            half = max(0.6, radius * 0.44 - inset)
            stage.oval(key, across, level, half, half)
            if key == "p":
                stage.oval("h", across - radius * 0.09, level - radius * 0.13, half * 0.6, half * 0.44)
    stage.oval("O", column, row, radius * 0.44, radius * 0.44)
    stage.oval("G", column, row, radius * 0.36, radius * 0.36)
    if radius * stage.scale >= 5:
        for sign in (-1, 1):
            across = column + sign * radius * 0.17
            stage.line("#", (across, row - 1.5), (across, row))
        stage.line("m", (column - 1, row + 1), (column, row + 2), (column + 1, row + 1))


def _plant(stage, time, show):
    if show < 0.15:
        return
    growth = smooth((time - 1960) / 880)
    bloom = smooth((time - 2480) / 480)
    bounce = _arc(time, 2720, 480)
    sway = sin((time - 1520) * tau / 1440)
    center = 86 + 8 * (1 - show)
    small = 1 - smooth((stage.grid.size - 25) / 20)
    top = 100 - show * (22 + (31 + 11 * small) * growth + 4 * bounce)
    flower = center + 1.5 * sway * growth
    root = 100 - 12 * show
    stem = ((center, root), (center - 2, root - 5 * show), (center + 1, (root + top) / 2), (flower, top))
    stage.line("U", *stem, weight=4 * show)
    stage.line("v", *stem, weight=1.7)
    for sign in (-1, 1):
        level = root - show * (4 + (10 + sign * 4) * growth)
        width = sign * show * (7 + 5 * growth)
        tip = center + width, level - abs(width) * 0.85
        stage.fill(
            "U",
            (center, level),
            (center + width * 0.4, tip[1]),
            tip,
            (tip[0] - sign, level - 2),
            (center + width * 0.6, level + 1),
        )
        stage.line("v", (center, level), (tip[0] - sign * 3, tip[1] + 2), weight=2)
    if growth:
        radius = show * (3 * growth + (8.5 - 2 * small) * bloom + 1.5 * bounce)
        _blossom(stage, flower, top, radius, sway * 0.22)
    if 2900 < time < 4160:
        flight = (time - 2900) / 1260
        _butterfly(
            stage, flower - 4 - 20 * flight, top - 10 - (29 - 11 * small) * flight + 3 * sin(4 * pi * flight), time
        )
        for sign in (-1, 1):
            stage.spark(center + sign * 10, top - 18 * flight - 5, 2.6 + 1.6 * sign * sin(flight * tau * 2))

    def pot(across, down):
        return center + across * show, 100 + down * show

    stage.fill("#", pot(-11, -14), pot(11, -14), pot(8, 0), pot(-8, 0))
    stage.fill("O", pot(-9, -13), pot(9, -13), pot(7, -1), pot(-7, -1))
    stage.fill("Y", pot(-8, -10), pot(5, -10), pot(4, -3), pot(-6, -3))
    stage.line("#", pot(-11, -13), pot(11, -13), weight=6 * show)
    stage.line("r", pot(-10, -13), pot(10, -13), weight=4 * show)
    stage.line("h", pot(-9, -14), pot(7, -14))
    if show > 0.7:
        stage.flower(*pot(0, -6), 3.2)


def _watering_can(stage, time, grip, tilt, bounce):
    angle = 0.55 * tilt - 0.10
    center = 56 - 10 * (1 - grip) + 2 * tilt
    level = 76 - 2 * grip - bounce

    def point(across, down):
        return (
            center + grip * (across * cos(angle) - down * sin(angle)),
            level + grip * (across * sin(angle) + down * cos(angle)),
        )

    support = point(8, 4.5)
    stage.sleeve((59, 65 - bounce), support, 1, folded=True)
    handle = [point(-8, 5), point(-15, 2), point(-17, -1), point(-14, -5), point(-7, -5)]
    for key, width in (("#", 5), ("V", 3), ("l", 1)):
        stage.line(key, *handle, weight=width * grip)
    spout = (point(6, 4), point(12, -2), point(16, -16))
    for key, width in (("#", 7), ("V", 5), ("l", 2)):
        stage.line(key, *spout, weight=width * grip)
    for key, width in (("#", 6), ("G", 4)):
        stage.line(key, point(12, -19), point(20, -13), weight=width * grip)
    stage.fill("#", point(-10, -8), point(10, -8), point(10, 7), point(6, 10), point(-7, 10), point(-10, 7))
    stage.fill("U", point(-9, -7), point(9, -7), point(9, 6), point(6, 9), point(-6, 9), point(-9, 6))
    stage.fill("V", point(-8, -6), point(6, -6), point(6, 5), point(3, 7), point(-6, 7), point(-8, 5))
    stage.line("l", point(-6, -4), point(-6, 4), weight=2 * grip)
    stage.line("#", point(-11, -8), point(11, -8), weight=4 * grip)
    stage.line("v", point(-10, -8), point(10, -8), weight=2 * grip)
    if grip > 0.55:
        stage.flower(*point(0, 1), 4.5, "U")
    stage.hand(support, 1)
    wrist = point(-15, 2)
    stage.sleeve((35, 63 - bounce), wrist, -1, folded=True)
    stage.hand(wrist, -1)
    for index in range(6):
        progress = (time - 1200 - index * 80) % 480 / 480
        if not 1200 <= time - progress * 480 < 2100:
            continue
        side = (-1, 1)[index % 2]
        across, down = point(17 + side, -17 + side)
        across += (86 + side * 5 - across) * progress + 3 * sin(pi * progress)
        down += (85 - down) * progress**2 - 5 * sin(pi * progress)
        stage.oval("g", across, down, 1.5, 1.9)
        stage.oval("u", across, down, 1, 1.4)
        if stage.grid.size >= 45:
            stage.line("w", (across, down - 1), (across, down - 1))


def _water(grid, pose, paint):
    time = pose.gesture_ms
    move = _window(time, 0, 640, 4080, 640)
    grip = _window(time, 360, 400, 3880, 480)
    tilt = _window(time, 840, 520, 2420, 520)
    look = _window(time, 600, 480, 2180, 620)
    nod = _window(time, 760, 560, 2300, 600)
    upright = _window(time, 200, 240, 640, 240) + _window(time, 2760, 240, 4240, 240)
    steps = grid.at(1, 3, 6)
    pitch = 9 * pixel(nod * steps) / steps - pixel(CHIN_UP_DEGREES * upright)
    lift = _window(time, 200, 200, 4280, 200) - _window(time, 2810, 250, 3860, 250)
    hop = _arc(time, 3000, 480) + 0.55 * _arc(time, 3520, 360)
    dip = _arc(time, 2800, 200) + 0.6 * _arc(time, 3440, 160) + 0.5 * _arc(time, 3880, 240)
    angle = int(240 <= time < 4480)
    pose = replace(
        pose,
        head=angle,
        shoulder=angle,
        skirt=angle,
        feet=angle,
        gesture="water" if grip else "",
        face=replace(pose.face, gaze=0 if grid.size < 35 else move * 0.45 + 0.15 * look, down=look, lean=0),
        hair_lift=hop,
        ribbon_lift=hop,
        crouch=tilt * 0.55 + dip - 0.32 * nod,
        bob=hop,
        right_step=-0.055 * hop,
        right_lift=0.05 * hop,
        left_lift=0.024 * hop,
        hair_swing=-0.22 * nod,
    )
    props = Stage(grid)
    travel = grid.at(0, 1, 4) * move
    painter = partial(paint, pitch=pitch, head_lift=lift, left_margin=-pixel(-travel))
    picture, overflow, soles = props.actor(painter, pose, center=50 - travel / props.scale)
    _plant(props, time, _window(time, 160, 480, 3960, 520))
    if grip:
        separation = grid.at(1, 2, 3) / props.scale * (0.38 + 0.62 * tilt)
        _watering_can(props, time, grip, tilt, 3 * (hop - dip) - separation)
    picture.alpha_composite(props.image())
    return picture, overflow, soles, (0, 0)


def _glass(grid, amount, time, lift):
    frame = Stage(grid)
    mask = Stage(grid)
    angle = 0.19 * amount

    def point(across, down):
        return (
            50 + amount * (across * cos(angle) + down * sin(angle)),
            46 + lift + amount * (down * cos(angle) - across * sin(angle)),
        )

    def rim(width, height):
        return [point(across * width, down * height) for across, down in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

    if not amount:
        return frame.image(), mask.image().getchannel("A")
    for key, width, height in (
        ("#", 38, 39),
        ("O", 37, 38),
        ("Y", 36, 37),
        ("G", 33, 34),
        ("O", 32, 33),
        ("U", 31, 32),
    ):
        frame.fill(key, *rim(width, height))
    inside = rim(30, 31)
    mask.fill("W", *inside)
    frame.fill("V", *inside)
    frame.fill("v", point(-30, 10), point(30, -16), point(30, 31), point(-30, 31))
    frame.fill("l", point(-30, 22), point(30, 0), point(30, 31), point(-30, 31))
    drift = sin(time * tau / 2800) * 7
    for start, width, key in ((-8, 8, "l"), (3, 2, "L"), (21, 5, "L")):
        top = start + drift * 0.5
        base = top - 18
        frame.fill(key, point(top, -31), point(top + width, -31), point(base + width, 31), point(max(-30, base), 31))
    if amount > 0.25:
        for sign in (-1, 1):
            for other in (-1, 1):
                curl = [
                    point(sign * across, other * row)
                    for across, row in ((16, 36), (26, 38), (34, 37), (36, 31), (34, 25), (35, 15))
                ]
                frame.line("O", *curl, weight=3 * amount)
                frame.line("f", *curl, weight=1.6 * amount)
                frame.oval("O", *point(sign * 34, other * 35), 3.5 * amount, 3.5 * amount)
                frame.oval("G", *point(sign * 34, other * 35), 2.5 * amount, 2.5 * amount)
            crest = [point(sign * across, -level) for across, level in ((0, 37), (8, 41), (12, 41), (18, 37), (24, 36))]
            frame.line("O", *crest, weight=5 * amount)
            frame.line("Y", *crest, weight=3 * amount)
            frame.line("W", *crest)
            if amount > 0.65:
                vine = [
                    point(sign * across, level * sign)
                    for across, level in (
                        (37, -25),
                        (41, -18),
                        (40, -12),
                        (35, -6),
                        (33, 2),
                        (36, 10),
                        (42, 13),
                        (44, 9),
                        (42, 6),
                    )
                ]
                frame.line("U", *vine, weight=3)
                frame.line("v", *vine, weight=1.5)
                frame.flower(*point(36 * sign, 10 * sign), 4.6, "U")
                frame.flower(*point(0, sign * 37), 6, "O")
    return frame.image(), mask.image().getchannel("A")


def _mirror_glint(light, age):
    if not 0 < age < 480:
        return
    glow = _arc(age, 0, 480)
    light.spark(50, 46, 12 * glow)
    radius = 34 * smooth(age / 480)
    if radius * light.scale < 4:
        return
    for index in range(4):
        angle = index * tau / 4 + age / 420
        light.spark(50 + radius * cos(angle), 46 + radius * sin(angle), 3 * glow)


def stage_transition(grid, pose, image):
    progress = smooth(pose.gesture_ms / 360)
    light = Stage(grid)
    edge = pixel(grid.size * progress)
    start, end = (0, edge) if pose.gesture == "vanish" else (edge, grid.size)
    image.paste((0, 0, 0, 0), (start, 0, end, grid.size))
    if 0 < edge < grid.size:
        light.ink.line("Y", (edge, grid.crown), (edge, grid.ground))
        for index in range(5):
            phase = index * 1.8 + progress * tau
            light.spark(progress * 100 + 4 * sin(phase), 10 + index * 20 + 4 * cos(phase), 3 + 2 * sin(phase))
        image.alpha_composite(light.image())


def _mirror_in(grid, pose, paint):
    time = pose.gesture_ms
    light = Stage(grid)
    leap = _arc(time, 400, 720)
    lift = pixel(grid.size * 0.075 * leap)
    picture, _ = _glass(grid, _window(time, 0, 640, 1360, 560), time, lift / light.scale)
    overflow, soles = 0, ()
    if time < 1120:
        retreat = smooth((time - 400) / 760)
        direction = min(4, max(0, (time - 120) // 100))
        turn = replace(
            pose,
            head=direction,
            shoulder=direction,
            skirt=direction,
            feet=direction,
            gesture="",
            crouch=_arc(time, 200, 240),
            hair_lift=leap,
            ribbon_lift=leap,
        )
        actor, overflow, soles = light.actor(paint, turn, bottom=100 - 49 * retreat, scale=1 - 0.94 * retreat)
        picture.alpha_composite(actor)
    if 840 < time < 1480:
        glow = _arc(time, 840, 640)
        light.spark(50, 48, 14 * glow)
        for index in range(6):
            angle = index * tau / 6 + time / 420
            light.spark(50 + 21 * glow * cos(angle), 48 + 21 * glow * sin(angle), 3 * glow)
    _mirror_glint(light, 2000 - time)
    picture.alpha_composite(light.image())
    return picture, overflow, () if leap else soles, (0, -lift)


def _mirror_out(grid, pose, paint):
    time = pose.gesture_ms - 640
    light = Stage(grid)
    leap = _arc(time, 1000, 960)
    lift = pixel(grid.size * 0.075 * leap)
    picture, opening = _glass(grid, _window(time, -560, 560, 2040, 960), time, lift / light.scale)
    if time <= 80:
        _mirror_glint(light, pose.gesture_ms)
        picture.alpha_composite(light.image())
        return picture, 0, (), (0, 0)
    peek = smooth((time - 80) / 520)
    dip = _window(time, 680, 240, 920, 160)
    step = smooth((time - 1000) / 480)
    spread = _window(time, 960, 400, 1800, 920)
    reach = smooth((time - 280) / 320) if time < 1160 else 0
    scale = 0.68 + 0.32 * step
    bottom = 152 - 43 * peek + 4 * dip - 9 * step - 18 * _arc(time, 1000, 480) * (1 - step)
    center = 50 - 3 * leap * (1 - step)
    pose = replace(
        pose,
        gesture="mirror_out" if reach or spread else "",
        gesture_weight=0 if reach else spread,
        hair_lift=1.9 * leap,
        hair_swing=1.3 * leap,
        ribbon_lift=leap,
        ribbon_swing=leap,
        hem_swing=-leap,
        crouch=_arc(time, 1960, 320),
        right_step=-0.11 * leap,
        right_lift=0.046 * leap,
        left_step=0.035 * leap,
        left_lift=0.018 * leap,
    )
    actor, overflow, soles = light.actor(paint, pose, center, bottom, scale)
    if reach:
        grip = smooth((time - 1000) / 160)
        sleeves = Stage(grid)
        for sign in (-1, 1):
            anchor = center + sign * 12 * scale, bottom - (37 + 2 * spread) * scale
            column = 50 + sign * 15
            rail = 79 - (column - 50) * 0.19 + lift / light.scale + (1 - reach) * 4
            flying = (
                center + sign * scale * (18 + 8 * spread),
                bottom - scale * (25 + (21 if sign < 0 else 15) * spread),
            )
            wrist = (column + grip * (flying[0] - column), rail + grip * (flying[1] - rail))
            if time >= 1000:
                sleeves.sleeve(anchor, wrist, sign, scale)
            light.hand(wrist, sign, scale)
        actor.alpha_composite(sleeves.image())
    if time < 1280:
        if time >= 1000:
            edge = grid.waist + pixel((grid.size - grid.waist) * smooth((time - 1080) / 200))
            opening.paste(255, (0, 0, grid.size, edge))
        actor = Image.composite(actor, Image.new("RGBA", actor.size), opening)
    picture.alpha_composite(actor)
    if 1040 < time < 2760:
        flight = (time - 1040) / 1720
        for sign in (-1, 1):
            _butterfly(
                light,
                50 + sign * (23 + 18 * sin(pi * flight)),
                74 - 62 * flight + sign * 5 * sin(tau * flight),
                time + sign * 40,
            )
            for index in range(3):
                level = (flight * 1.5 + index / 3) % 1
                light.spark(50 + sign * (31 + 13 * level), 86 - 77 * level, 3.5 * sin(pi * level))
    picture.alpha_composite(light.image())
    return picture, overflow, () if leap else soles, (0, -lift)


def _wisteria(stage, column, level, sign, time, length):
    wave = sin(time * tau / 920 + sign) * 2.5
    tip = column + wave
    stage.line("U", (column, level), (tip, level + length), weight=2)
    count = 5 if stage.grid.size >= 45 else 3
    for index in reversed(range(count)):
        part = index / count
        center = column + wave * part
        row = level + length * part
        radius = 3.5 - part * 2
        for side in (-1, 1):
            across = center + side * radius * 0.65
            stage.oval("U", across, row, radius, radius + 1)
            stage.oval("V" if (index + side) % 2 else "v", across, row - 0.6, radius * 0.8, radius)
            if stage.grid.size >= 45:
                stage.line("L", (across - 0.6, row - 1.3), (across, row - 1))
    stage.oval("l", tip, level + length, 1.2, 1.8)


def _vine(stage, sign, anchor, end, reach):
    column, height = end
    top = anchor[1] + (height - anchor[1]) * (1 - reach)
    vine = [(anchor[0] + (column - anchor[0]) * part / 8, top + (height - top) * part / 8) for part in range(9)]
    for key, width in (("#", 4), ("U", 3), ("v", 1)):
        if key == "v" and stage.grid.size < 45:
            continue
        stage.line(key, *vine, weight=width)
    if reach < 0.45:
        return
    for index, (across, row) in enumerate(vine[1:-1]):
        stage.line("V", (across - 1.8, row + 1), (across + 1.8, row - 1), weight=2)
        if index in (1, 5):
            width = sign * 5 * reach
            stage.fill(
                "U",
                (across, row),
                (across + width / 2, row - 5),
                (across + width * 1.5, row - 6),
                (across + width, row - 1),
            )
            stage.line("v", (across, row), (across + width, row - 4), weight=1.5)
    stage.flower(column, height - 2, 4.6, "U")


def _swing(grid, pose, paint):
    time = pose.gesture_ms
    mount = _window(time, 0, 640, 4080, 640)
    reach = _window(time, 160, 480, 4080, 480)
    power = _window(time, 320, 640, 3720, 680)
    phase = (time - 520) * tau / 1840
    sway = sin(phase) * power
    speed = cos(phase) * power
    kick = sin(phase - 0.5) * power
    # 秋千经过最低点时距离最近保持原尺寸，荡向左右两侧高点时对称微缩并同步抬升，避免顶部裁切。
    depth_scale = 1.0 - 0.065 * sway**2
    swing_angle = (3.6 + 2.4 * smooth((grid.size - 25) / 14)) * sway
    desired_center = 50.0 + 42.0 * sin(swing_angle * pi / 180.0) * depth_scale
    shift = pixel(grid.size * 0.115 * sway)
    lift = pixel(grid.size * (0.055 * mount + 0.065 * sway**2))
    pose = replace(
        pose,
        gesture="swing" if reach else "",
        face=replace(pose.face, gaze=speed, lean=-0.6 * speed),
        crouch=0.6 * reach,
        hair_swing=-speed,
        hair_lift=0.8 * abs(kick),
        ribbon_swing=-speed,
        ribbon_lift=abs(kick),
        hem_swing=kick,
        right_step=kick * 0.07 - 0.038 * reach,
        left_step=kick * 0.07 + 0.038 * reach,
        right_lift=0.018 * reach + 0.045 * max(0, kick),
        left_lift=0.018 * reach + 0.045 * max(0, -kick),
    )
    seat_layer = Stage(grid)
    actor, overflow, soles = seat_layer.actor(
        paint,
        pose,
        center=desired_center,
        scale=depth_scale,
        angle=swing_angle,
    )
    if not reach:
        return actor, overflow, soles, (0, -lift)

    side = max(1, pixel(grid.size * depth_scale))
    local = layout(max(25, min(100, side)))
    ratio = side / local.size
    ground_scaled = min(side - 1, pixel(local.ground * ratio))
    if soles:
        left_px = soles[0][0] - pixel(local.at(10, 22, 44) * ratio)
    else:
        left_px = pixel(seat_layer.axis + (desired_center - 50.0) * seat_layer.scale - (side - 1) / 2.0)
    cx_stage = 50.0 + (left_px + (side - 1) / 2.0 - seat_layer.axis) / seat_layer.scale
    level_px = pixel(100.0 * seat_layer.scale)
    top_px = level_px - ground_scaled
    rad = swing_angle * pi / 180.0
    ca, sa = cos(rad), sin(rad)
    if side > grid.size:
        body = (pose.crouch * 0.038 - pose.bob * 0.02) * local.size
        drop = max(
            -local.crown,
            pixel(body - pose.inhale * min(1, local.size * 0.02) - pose.face.lift * local.size * 0.018),
        )
        crown_dy = (local.crown + drop) * ratio - ground_scaled
        box_top = max(
            0.0,
            ground_scaled + min(-dx * sa + crown_dy * ca for dx in (-20.0 * ratio, 0.0, 14.0 * ratio)),
        )
        if top_px + box_top < 0:
            top_px = -box_top
    gy_stage = (top_px + ground_scaled) / seat_layer.scale
    eff_scale = ground_scaled / (100.0 * seat_layer.scale)

    def place(across, level, clamp_y=95.5):
        dx = across * eff_scale
        dy = (level - 100.0) * eff_scale
        return (
            min(96.0, max(4.0, cx_stage + dx * ca + dy * sa)),
            min(clamp_y, max(4.0, gy_stage - dx * sa + dy * ca)),
        )

    seat = 85.0
    for key, width, offset in (("#", 7, 0), ("O", 5, 0), ("Y", 3, -1), ("G", 1, 1)):
        seat_layer.line(
            key,
            place(-32.0, seat + offset),
            place(32.0, seat + offset),
            weight=width * reach * depth_scale,
        )
    rider = seat_layer.image()
    rider.alpha_composite(actor)

    ropes = Stage(grid)
    sleeves = Stage(grid)
    flowers = Stage(grid)
    for sign in (-1, 1):
        anchor = 50.0 + sign * 32.0 - shift / ropes.scale
        top = lift / ropes.scale
        end = place(sign * 25.0, seat)
        _vine(ropes, sign, (anchor, top), end, reach)
        start = place(sign * 13.0, 63.0 + 2.0 * reach, clamp_y=96.0)
        rest = place(sign * 19.0, 75.0, clamp_y=96.0)
        _, level = place(sign * 25.0, 63.0, clamp_y=96.0)
        grip = anchor + (end[0] - anchor) * (level - top) / max(1.0, end[1] - top)
        raw_wrist = (rest[0] + reach * (grip - rest[0]), rest[1] + reach * (level - rest[1]))
        wrist = _safe_wrist(start, raw_wrist, max_reach=17.2 * depth_scale)
        sleeves.sleeve(start, wrist, sign, scale=depth_scale)
        sleeves.hand(wrist, sign, scale=depth_scale)
        top += 2.0 - (1.0 - reach) * 28.0
        flowers.line(
            "U",
            (anchor + 6 * sign, top + 1),
            (anchor + 5 * sign, top + 4),
            (anchor, top + 2),
            (anchor - 7 * sign, top - 1),
            weight=4,
        )
        flowers.line(
            "v",
            (anchor + 6 * sign, top),
            (anchor + 5 * sign, top + 3),
            (anchor, top + 1),
            (anchor - 7 * sign, top - 2),
            weight=2,
        )
        _wisteria(flowers, anchor + sign * 2, top + 7, sign, time, 16 - 3 * sign)
        _wisteria(flowers, anchor - sign * 5, top + 5, sign, time + 220, 10)
        flowers.flower(anchor, top + 2, 4, "U")
        if reach > 0.9:
            for index in range(3):
                fall = (time / 1960 + index / 3 + sign * 0.18) % 1
                across = anchor + sign * (4 + 5 * sin(tau * fall + index)) - speed * 3
                level = min(94.0, 18 + 76 * fall)
                flowers.line("U", (across - 1, level + 1), (across + 1, level - 1), weight=2)
                flowers.line("v" if index % 2 else "p", (across - 1, level), (across + 1, level - 1))
    rider.alpha_composite(ropes.image())
    rider.alpha_composite(sleeves.image())
    rider.alpha_composite(flowers.image())
    return rider, overflow, (), (shift, -lift)


def _blend(base, target, amount):
    return base + (target - base) * amount


def _grimoire(stage, row, mount, glow, time):
    if mount < 0.08:
        return
    spread = 15.5 * mount
    top = row - 4.4 * mount
    bottom = row + 5.6 * mount
    arch = 2.6 * mount
    depth = 2.6 * mount
    ribbon = 50 - spread * 0.36 + 0.8 * sin(time * tau / 1200)
    stage.line("#", (ribbon, bottom - 1), (ribbon, bottom + 3.0 * mount), weight=3.4 * mount)
    stage.line("r", (ribbon, bottom - 1), (ribbon, bottom + 2.6 * mount), weight=1.8 * mount)
    if stage.grid.size >= 48:
        stage.line("p", (ribbon, bottom - 0.5), (ribbon, bottom + 2.2 * mount))
    for side in (-1, 1):
        end = 50 + side * spread
        outer_top = top - arch
        outer_base = bottom - arch
        stage.fill(
            "#",
            (50, top - 1),
            (end + side * 1.1, outer_top - 1),
            (end + side * 1.1, outer_base + 1),
            (50, bottom + 1.2),
        )
        stage.fill("U", (50, top), (end, outer_top), (end, outer_base), (50, bottom))
        inset = 50 + side * 2.2 * mount
        lip = end - side * 1.1
        stage.fill("V", (inset, top + 0.5), (lip, outer_top + 0.5), (lip, outer_base - 1), (inset, bottom - 1))
        outer = 50 + side * (spread - depth)
        crest = (50 + side * spread * 0.52, top - arch - depth)
        corner = (outer, top - arch - depth * 0.85)
        stage.line(
            "#",
            (50, top - 1),
            (crest[0], crest[1] - 0.8),
            (corner[0], corner[1] - 0.8),
            (outer, top),
            weight=2 * mount,
        )
        stage.fill("Y", (50, top), crest, corner, (outer, top))
        stage.line("W", (50, top - 0.4), crest, corner, weight=1.5 * mount)
        if glow > 0.15:
            stage.line("G" if glow > 0.55 else "l", (50, top - 0.6), crest, weight=2 * glow)
        if stage.grid.size >= 48 and mount > 0.55:
            stage.line("v", (inset, top + 0.6), (lip, outer_top + 0.6))
            stage.line("l", (inset, top + 1.2), (inset, bottom - 1.6))
            mark = end - side * depth
            stage.line("Y", (mark, outer_top + depth), (lip, outer_top + 0.8), (mark, outer_top + 0.8))
            stage.line("G", (mark, outer_base - depth), (lip, outer_base - 0.8), (mark, outer_base - 0.8))
    stage.line("U", (50, top), (50, bottom), weight=3 * mount)
    stage.line("G", (50, top + depth), (50, top + depth), weight=2.4 * mount)
    stage.line("G", (50, bottom - depth), (50, bottom - depth), weight=2.4 * mount)
    if stage.grid.size >= 45 and mount > 0.55:
        badge_x = 50 + spread * 0.52
        badge_y = (top + bottom - arch) / 2
        stage.line("G", (badge_x - 2, badge_y), (badge_x + 2, badge_y), weight=1.5)
        stage.line("G", (badge_x, badge_y - 2), (badge_x, badge_y + 2), weight=1.5)
        stage.line("W", (badge_x, badge_y), (badge_x, badge_y))


def _portal_ring(stage, center, row, width, height, phase, strength):
    if strength < 0.08 or width < 1 or height < 0.8:
        return
    outer = [(center + width * cos(tau * step / 20), row + height * sin(tau * step / 20)) for step in range(21)]
    inner = [
        (center + width * 0.72 * cos(tau * step / 16), row + height * 0.68 * sin(tau * step / 16)) for step in range(17)
    ]
    stage.line("U", *outer, weight=3.0 * strength)
    stage.line("V", *outer, weight=1.8 * strength)
    stage.line("G", *inner, weight=1.4 * strength)
    if stage.grid.size >= 45:
        for offset in (0, pi):
            arc = [
                (
                    center + width * 0.86 * cos(phase + offset + step * 0.25),
                    row + height * 0.84 * sin(phase + offset + step * 0.25),
                )
                for step in range(4)
            ]
            stage.line("l", *arc, weight=1.2 * strength)
    count = 4 if stage.grid.size >= 38 else 2
    for index in range(count):
        angle = phase + index * tau / count
        across = center + width * cos(angle)
        level = row + height * sin(angle)
        depth_scale = 0.78 + 0.22 * sin(angle)
        stage.spark(across, level, (2.2 + 1.1 * depth_scale) * strength)


def _summon(grid, pose, paint):
    time = pose.gesture_ms
    mount = _window(time, 80, 560, 4000, 560)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)
    focus = _window(time, 600, 320, 1880, 200)
    cast = _window(time, 640, 320, 3680, 320)
    burst = _arc(time, 1920, 680)
    admire = _window(time, 2400, 320, 3760, 280)
    hop = _arc(time, 2000, 560) + 0.65 * _arc(time, 3080, 440)
    dip = 0.35 * _arc(time, 2520, 200) + 0.25 * _arc(time, 3480, 200)
    crouch = 0.28 * focus + dip
    bob = 0.55 * hop
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = pixel(grid.size * 0.045 * hop)
    sway = sin((time - 2480) * tau / 1800) * admire
    pose = replace(
        pose,
        gesture="summon",
        face=replace(
            pose.face,
            down=_blend(pose.face.down, 0.65, focus),
            gaze=_blend(pose.face.gaze, 0.55 * cos((time - 2480) * tau / 2400), admire),
            lift=_blend(pose.face.lift, 0.35 * admire + 0.3 * hop, max(admire, hop)),
            lean=_blend(pose.face.lean, 0.22 * sway, admire),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.1 * hop,
        ribbon_lift=hop,
        hair_swing=-0.45 * sway,
        ribbon_swing=-0.35 * sway,
    )
    props = Stage(grid)
    picture, overflow, soles = props.actor(paint, pose)
    book_row = 74.0 - 2.5 * mount - 3.0 * burst + body_shift
    _grimoire(props, book_row, mount, max(0.35 * cast, burst), time)
    for sign in (-1, 1):
        shoulder = (50 + sign * 13, 63 + body_shift)
        rest = (50 + sign * 19, 75 + body_shift)
        hold = (50 + sign * 14.5, book_row + 1.4)
        wrist = (rest[0] + mount * (hold[0] - rest[0]), rest[1] + mount * (hold[1] - rest[1]))
        props.sleeve(shoulder, wrist, sign, folded=True)
        props.hand(wrist, sign)
    spin = (time - 640) * tau / 1480 + 1.8 * smooth((time - 1360) / 640)
    pulse = 1 + 0.14 * burst + 0.05 * sin(time * tau / 720)
    ring_row = book_row - 9.0
    _portal_ring(props, 50, ring_row, 16.5 * cast * pulse, 5.2 * cast * pulse, spin, cast)
    if 880 < time < 2040:
        for index in range(3):
            progress = ((time - 880) / 760 + index / 3) % 1
            side = (-1, 0, 1)[index]
            props.spark(50 + side * 6.5 + 1.5 * sin(tau * progress), ring_row - 14 * progress, 2.2 * sin(pi * progress))
    if 1920 < time < 4040:
        emerge = smooth((time - 1960) / 560)
        fly = smooth((time - 2040) / 600)
        orbit = smooth((time - 2560) / 360)
        fade = 1 - smooth((time - 3680) / 360)
        fx = 50 + 33 * emerge + 2.0 * sin((time - 2520) * tau / 1360) * emerge
        fy = 62 - 43 * emerge - 5 * _arc(time, 1960, 640) + 2.0 * cos((time - 2520) * tau / 1120) * emerge
        bx = 50 - 32 * fly + 6 * sin((time - 2560) * tau / 1760) * orbit
        by = 60 - 41 * fly - 4 * _arc(time, 2040, 600) - 4.5 * cos((time - 2560) * tau / 1120) * orbit
        if burst > 0.05:
            shock = 16 + 15 * smooth((time - 1920) / 680)
            wave = [
                (50 + shock * cos(tau * step / 20), ring_row + shock * 0.34 * sin(tau * step / 20))
                for step in range(21)
            ]
            props.line("l", *wave, weight=2.0 * burst)
            for end in ((fx, fy), (bx, by)):
                props.line("l", (50, ring_row), end, weight=2.4 * burst)
                props.line("G", (50, ring_row), end, weight=1.2 * burst)
            props.spark(50, ring_row, 8.5 * burst)
        if emerge > 0 and fade > 0.05:
            halo = 10.6 if grid.size < 36 else 7.8
            props.spark(fx, fy, (halo + 1.4 * sin(time * tau / 480)) * emerge * fade)
            props.flower(fx, fy, (1.8 + 5.2 * emerge) * fade, "#")
        if fly > 0 and fade > 0.05:
            _butterfly(props, bx, by, time, (0.62 + 0.68 * fly) * fade)
        if 2400 < time < 3960:
            for index, (col, row) in enumerate(((12, 42), (88, 42), (76, 36))):
                twinkle = fade * (0.45 + 0.55 * sin(time * tau / 640 + index * 2.1))
                if twinkle > 0.28:
                    props.spark(col, row - 3 * sin(time * tau / 1280 + index), 2.6 * twinkle)
        if 3680 < time < 4040:
            poof = _arc(time, 3680, 360)
            props.spark(fx, fy, 4.4 * poof)
            props.spark(bx, by, 3.8 * poof)
    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _safe_wrist(shoulder, wrist, max_reach=17.4):
    dx, dy = wrist[0] - shoulder[0], wrist[1] - shoulder[1]
    span = hypot(dx, dy)
    if span < 2.0:
        return shoulder[0], shoulder[1] + 2.0
    if span > max_reach:
        ratio = max_reach / span
        return shoulder[0] + dx * ratio, shoulder[1] + dy * ratio
    return wrist


def _teacup(stage, row, grip, tilt=0.0, center=50.0):
    if grip < 0.08:
        return
    pitch = min(1.0, max(0.0, tilt))

    def point(across, down):
        return center + grip * across, row + grip * down

    def ring(cx, cy, rx, ry, steps=16):
        return [point(cx + rx * cos(tau * step / steps), cy + ry * sin(tau * step / steps)) for step in range(steps)]

    # 正面饮茶时杯口保持水平居中，通过杯身纵向缩短与微露杯底表现茶杯向嘴边倾斜的透视效果。
    width = 7.4
    top = -4.3
    bottom = 5.1 - 1.7 * pitch
    mid_y = bottom - 1.8 * (1.0 - 0.35 * pitch)
    base_half = width * (0.52 + 0.06 * pitch)
    handle = (
        point(width - 0.5, top + 2.0 - 0.2 * pitch),
        point(width + 3.4 - 0.5 * pitch, top + 2.3 - 0.3 * pitch),
        point(width + 3.0 - 0.5 * pitch, bottom - 1.8),
        point(width - 1.0, bottom - 1.3),
    )
    stage.line("#", *handle, weight=3.6 * grip)
    stage.line("v", *handle, weight=1.6 * grip)
    stage.fill(
        "#",
        point(-width - 1.0, top - 0.6),
        point(width + 1.0, top - 0.6),
        point(width * 0.85 + 1.0, mid_y),
        point(base_half + 1.0, bottom + 1.0),
        point(-base_half - 1.0, bottom + 1.0),
        point(-width * 0.85 - 1.0, mid_y),
    )
    stage.fill(
        "v",
        point(-width, top),
        point(width, top),
        point(width * 0.82, mid_y),
        point(base_half, bottom),
        point(-base_half, bottom),
        point(-width * 0.82, mid_y),
    )
    stage.fill(
        "l",
        point(-width * 0.86, top + 0.6),
        point(width * 0.25, top + 0.6),
        point(width * 0.12, bottom - 0.7),
        point(-width * 0.72, mid_y),
    )
    stage.fill(
        "W",
        point(-width * 0.78, top + 1.0),
        point(-width * 0.22, top + 1.0),
        point(-width * 0.3, bottom - 1.2),
        point(-width * 0.64, mid_y - 0.2),
    )
    stage.fill(
        "V",
        point(width * 0.35, top + 0.8),
        point(width * 0.9, top + 0.8),
        point(width * 0.78, mid_y),
        point(width * 0.38, bottom - 0.4),
    )
    if pitch > 0.25:
        base_ry = 0.75 * pitch
        stage.fill("V", *ring(0, bottom - 0.25, base_half * 0.95, base_ry))
        stage.line(
            "U", point(-base_half * 0.92, bottom + 0.15), point(base_half * 0.92, bottom + 0.15), weight=1.6 * grip
        )
    else:
        stage.line("U", point(-base_half, bottom), point(base_half, bottom), weight=1.8 * grip)
    rim_ry = 1.9 - 1.35 * pitch
    stage.fill("O", *ring(0, top, width, rim_ry))
    stage.fill("G", *ring(0, top, width * 0.88, max(0.45, rim_ry * 0.76)))
    if pitch > 0.35:
        stage.line("O", point(-width * 0.96, top), point(width * 0.96, top), weight=1.8 * grip)
        stage.line("G", point(-width * 0.82, top), point(width * 0.82, top), weight=1.1 * grip)
    if grip > 0.45 and pitch < 0.75:
        tea_ry = max(0.35, rim_ry * 0.52)
        stage.fill("M", *ring(0, top + 0.15, width * 0.68, tea_ry))
        if stage.grid.size >= 45 and pitch < 0.50:
            stage.fill("C", *ring(-width * 0.22, top + 0.05, width * 0.24, max(0.28, tea_ry * 0.48)))
    elif grip > 0.45:
        stage.line("M", point(-width * 0.52, top + 0.15), point(width * 0.52, top + 0.15), weight=1.0 * grip)
    if stage.grid.size >= 45 and grip > 0.6:
        emblem_y = 0.5 - 1.4 * pitch
        stage.line("G", point(-width * 0.72, emblem_y), point(width * 0.72, emblem_y))
        stage.fill("M", *ring(0, emblem_y, 1.5, max(0.95, 1.5 - 0.35 * pitch), 10))
        stage.fill("C", *ring(-0.3, emblem_y - 0.2, 0.7, max(0.5, 0.7 - 0.15 * pitch), 8))


def _tea_steam(stage, top, time, strength, blow, center=50.0, height_scale=1.0):
    if strength < 0.12:
        return
    for index in range(2):
        base_x = center + (-2.4 if index == 0 else 2.6)
        rise = (14.5 + 3.0 * index) * strength * height_scale
        points = []
        for step in range(7):
            ratio = step / 6
            drift = 10.0 * blow * ratio**1.3
            phase = time * tau / (1160 - 240 * blow) - ratio * 4.2 + index * 2.4
            wave = (1.7 + 1.3 * ratio) * sin(phase)
            points.append((base_x + drift + wave, max(8.0, top - 1.8 - rise * ratio)))
        stage.line("w", *points[:4], weight=2.0 * strength)
        if stage.grid.size >= 45:
            stage.line("W", *points[:3])
        stage.line("u", *points[3:], weight=1.4 * strength)


def _sip_tea(grid, pose, paint):
    time = pose.gesture_ms
    grip = _window(time, 80, 480, 3760, 400)
    if not grip:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)
    lean_in = _window(time, 680, 260, 1280, 220)
    blow = _window(time, 920, 160, 1240, 160)
    sip = _window(time, 1440, 320, 2400, 280)
    sip_bob = _arc(time, 1720, 360) + _arc(time, 2120, 360)
    tilt = min(1.0, _window(time, 1520, 280, 2380, 260) + 0.15 * sip_bob)
    sigh = _arc(time, 2760, 480)
    settle = _arc(time, 3440, 240)
    after = _window(time, 2720, 240, 3560, 280)
    crouch = 0.28 * lean_in + 0.10 * blow + 0.18 * settle
    bob = 0.55 * sigh + 0.16 * sip_bob
    body_shift = 3.8 * crouch - 2.0 * bob
    sway = sin((time - 2760) * tau / 960) * after
    close = smooth((sip - 0.2) / 0.55)
    face = pose.face
    mouth_style = "pout" if blow > 0.45 and not face.mouth_style else face.mouth_style
    pose = replace(
        pose,
        gesture="sip_tea",
        face=replace(
            face,
            right=face.right * (1 - close),
            left=face.left * (1 - close),
            curve=face.curve * (1 - close),
            jaw=face.jaw * (1 - close),
            mouth_style=mouth_style,
            down=_blend(face.down, 0.65 * lean_in, lean_in),
            lift=_blend(face.lift, 0.20 * sip + 0.22 * sip_bob + 0.30 * sigh, max(sip, sigh)),
            lean=_blend(face.lean, 0.28 * sway, after),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 0.55 * sigh + 0.14 * sip_bob,
        ribbon_lift=0.5 * sigh + 0.12 * sip_bob,
        hair_swing=-0.5 * sway,
        ribbon_swing=-0.42 * sway,
    )
    props = Stage(grid)
    picture, overflow, soles = props.actor(paint, pose)
    cup_row = 71.0 - 14.8 * sip - 0.9 * sip_bob + 0.6 * body_shift
    cup_x = 50.0
    hand_y = 1.4 - 0.7 * tilt
    wrists = []
    for sign, local_x in ((-1, -8.0), (1, 8.4)):
        shoulder = (50 + sign * 13, 63 + body_shift)
        rest = (50 + sign * 19, 75 + body_shift)
        hold = (cup_x + grip * local_x, cup_row + grip * hand_y)
        wrist = _safe_wrist(
            shoulder,
            (rest[0] + grip * (hold[0] - rest[0]), rest[1] + grip * (hold[1] - rest[1])),
        )
        props.sleeve(shoulder, wrist, sign, folded=True)
        wrists.append((wrist, sign))
    _teacup(props, cup_row, grip, tilt, cup_x)
    for wrist, sign in wrists:
        props.hand(wrist, sign)
    steam = _window(time, 480, 280, 3560, 280) * (1 - smooth((sip - 0.08) / 0.25))
    _tea_steam(props, cup_row - 4.3 * grip, time, steam, blow + 0.18 * after, cup_x, 1.0 - 0.36 * after)
    if 2760 < time < 3760:
        for col, row, delay, radius in ((15, 36, 0, 3.0), (85, 32, 120, 3.4), (82, 52, 220, 2.6)):
            glow = _window(time, 2760 + delay, 200, 3440 + delay // 2, 220)
            if glow > 0.15:
                rise = 3.8 * smooth((time - 2760 - delay) / 760)
                props.spark(col, row - rise, radius * glow)
    picture.alpha_composite(props.image())
    return picture, overflow, soles, (0, 0)


def _cheer_petals(stage, time, show, parallax):
    if show < 0.08:
        return
    for sign in (-1, 1):
        across = 50 + sign * (36 + 3.0 * sin(time * tau / 1360 + sign))
        level = min(88.0, 22 + 5 * cos(time * tau / 1180 + sign) + parallax)
        radius = (3.6 + 0.8 * sin(time * tau / 760 + sign)) * show
        stage.flower(across, level, radius, "d" if sign < 0 else "U")
        for index in range(3):
            fall = ((time - 320) / 1680 + index / 3 + (0.16 if sign > 0 else 0)) % 1
            alpha = show * min(1, fall * 5, (1 - fall) * 5)
            if alpha <= 0.25:
                continue
            petal_x = 50 + sign * (35 + 7 * sin(tau * fall + index * 1.4))
            petal_y = min(89.0, 11 + 75 * fall + parallax)
            tilt = 1.5 * cos(tau * fall + index)
            outer, inner = (("x", "p"), ("U", "v"), ("r", "h"))[index]
            if sign > 0 and index == 2:
                outer, inner = "U", "l"
            stage.line(outer, (petal_x - 1.6, petal_y + tilt), (petal_x + 1.6, petal_y - tilt), weight=2.5 * alpha)
            stage.line(inner, (petal_x - 1.0, petal_y + tilt * 0.6), (petal_x + 1.0, petal_y - tilt * 0.6))
    for index, (col, row) in enumerate(((11, 43), (89, 41), (15, 13), (85, 14))):
        twinkle = show * (0.45 + 0.55 * sin(time * tau / 540 + index * 1.6))
        if twinkle > 0.28:
            stage.spark(col, min(88.0, row + parallax), 2.9 * twinkle)


def _cheer(grid, pose, paint):
    time = pose.gesture_ms
    mount = _window(time, 80, 400, 3360, 440)
    if not mount:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)
    active = _window(time, 400, 240, 3200, 320)
    prep = _arc(time, 120, 360)
    h1 = _arc(time, 640, 560)
    h2 = _arc(time, 1520, 600)
    h3 = _arc(time, 2440, 560)
    hop = 0.85 * h1 + h2 + 0.85 * h3
    land = 0.42 * _arc(time, 1180, 220) + 0.48 * _arc(time, 2100, 220) + 0.42 * _arc(time, 2980, 240)
    crouch = 0.48 * prep + land
    bob = 0.55 * hop
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = pixel(grid.size * 0.062 * hop)
    wave = sin((time - 480) * tau / 900) * active
    pose = replace(
        pose,
        gesture="cheer",
        face=replace(
            pose.face,
            lean=_blend(pose.face.lean, 0.42 * wave, active),
            gaze=_blend(pose.face.gaze, 0.35 * wave, active),
            lift=_blend(pose.face.lift, 0.45 * hop, hop),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 1.25 * hop + 0.25 * active,
        ribbon_lift=1.15 * hop + 0.2 * active,
        hair_swing=-0.85 * wave,
        ribbon_swing=-0.75 * wave,
        hem_swing=0.75 * wave,
        right_step=-0.042 * h1 + 0.025 * h2 - 0.042 * h3,
        left_step=-0.025 * h1 + 0.045 * h2 - 0.025 * h3,
        right_lift=0.036 * h1 + 0.018 * h2 + 0.036 * h3,
        left_lift=0.018 * h1 + 0.038 * h2 + 0.018 * h3,
    )
    props = Stage(grid)
    picture, overflow, soles = props.actor(paint, pose)
    for sign in (-1, 1):
        shoulder = (50 + sign * 13, 62 + body_shift)
        rest = (50 + sign * 19, 75 + body_shift)
        pump = sin((time - 440) * tau / 620 + (0 if sign < 0 else pi)) * active
        target = (50 + sign * (17.5 + 2.5 * pump), 62 + body_shift - (12.0 + 2.5 * pump))
        arc = sign * 2.8 * sin(pi * mount)
        wrist = (rest[0] + mount * (target[0] - rest[0]) + arc, rest[1] + mount * (target[1] - rest[1]))
        props.sleeve(shoulder, wrist, sign)
        props.hand(wrist, sign)
    _cheer_petals(props, time, _window(time, 320, 320, 3240, 480), 0.35 * lift / props.scale)
    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


def _clock_gear(stage, cx, cy, radius, angle, show, teeth=8):
    if show < 0.08:
        return
    r = radius * show
    if r * stage.scale < 1.5:
        return
    count = teeth if stage.grid.size >= 45 else min(6, teeth)
    half_base = 0.22 * tau / count
    half_tip = 0.14 * tau / count

    def tooth(index, inner, outer, extra=0.0):
        theta = angle + tau * index / count
        return (
            (cx + inner * cos(theta - half_base - extra), cy + inner * sin(theta - half_base - extra)),
            (cx + outer * cos(theta - half_tip - extra), cy + outer * sin(theta - half_tip - extra)),
            (cx + outer * cos(theta + half_tip + extra), cy + outer * sin(theta + half_tip + extra)),
            (cx + inner * cos(theta + half_base + extra), cy + inner * sin(theta + half_base + extra)),
        )

    for index in range(count):
        stage.fill("#", *tooth(index, r * 0.72, r * 1.24, 0.03))
    stage.oval("#", cx, cy, r * 0.98, r * 0.98)
    for index in range(count):
        stage.fill("U", *tooth(index, r * 0.75, r * 1.15))
    stage.oval("U", cx, cy, r * 0.89, r * 0.89)
    stage.oval("V", cx, cy, r * 0.76, r * 0.76)
    if stage.grid.size >= 45:
        stage.oval("v", cx, cy, r * 0.62, r * 0.62)
        stage.oval("l", cx, cy, r * 0.50, r * 0.50)
    else:
        stage.oval("v", cx, cy, r * 0.55, r * 0.55)
    for spoke in range(4):
        theta = angle + spoke * tau / 4
        end = (cx + r * 0.72 * cos(theta), cy + r * 0.72 * sin(theta))
        stage.line("O", (cx, cy), end, weight=max(1.2, r * 0.16))
        if stage.grid.size >= 50:
            stage.line("G", (cx, cy), end, weight=max(0.8, r * 0.08))
    stage.oval("O", cx, cy, r * 0.34, r * 0.34)
    stage.oval("G", cx, cy, r * 0.24, r * 0.24)
    if stage.grid.size >= 42:
        stage.oval("W", cx, cy, max(0.8, r * 0.10), max(0.8, r * 0.10))


_BULB_PROFILE = (
    (0.0, 2.0),
    (2.6, 3.2),
    (6.2, 7.6),
    (10.8, 10.6),
    (15.6, 11.2),
    (19.6, 10.6),
)


def _bulb_width(level):
    level = min(19.6, max(0.0, level))
    for index in range(1, len(_BULB_PROFILE)):
        y0, w0 = _BULB_PROFILE[index - 1]
        y1, w1 = _BULB_PROFILE[index]
        if level <= y1:
            ratio = (level - y0) / (y1 - y0)
            return w0 + (w1 - w0) * ratio
    return _BULB_PROFILE[-1][1]


def _giant_hourglass(stage, cx, cy, scale, angle, sand_a, sand_b, show, stream=0.0, stream_dir=1, flash=0.0, time=0):
    if show < 0.08:
        return
    s = scale * show * (1.0 - 0.12 * sin(2 * angle) ** 2)
    ca, sa = cos(angle), sin(angle)
    large = stage.grid.size >= 45

    def pt(across, down):
        return (
            cx + s * (across * ca - down * sa),
            cy + s * (across * sa + down * ca),
        )

    def bulb_outline(inflate):
        right = [pt(w + inflate, -y) for y, w in reversed(_BULB_PROFILE)]
        right.extend(pt(w + inflate, y) for y, w in _BULB_PROFILE[1:])
        left = [pt(-w - inflate, y) for y, w in reversed(_BULB_PROFILE)]
        left.extend(pt(-w - inflate, -y) for y, w in _BULB_PROFILE[1:])
        return right + left

    outline_pad = 1.4 if large else 1.0
    stage.fill("#", *bulb_outline(outline_pad))
    stage.fill("U", *bulb_outline(0.65 if large else 0.4))
    stage.fill("V", *bulb_outline(0.0))
    for side in (-1, 1):
        sheen = [pt(-w * 0.85, side * y) for y, w in _BULB_PROFILE[1:]]
        sheen.extend(pt(w * 0.25, side * y) for y, w in reversed(_BULB_PROFILE[1:]))
        stage.fill("v", *sheen)
        glow_band = [pt(-w * 0.78, side * y) for y, w in _BULB_PROFILE[2:]]
        glow_band.extend(pt(-w * 0.30, side * y) for y, w in reversed(_BULB_PROFILE[2:]))
        stage.fill("l", *glow_band)
        if large:
            glint = [pt(-w * 0.65, side * y) for y, w in _BULB_PROFILE[2:-1]]
            stage.line("L", *glint, weight=max(1.0, 1.4 * s))

    for side, amount in ((-1, sand_a), (1, sand_b)):
        if amount <= 0.04:
            continue
        up_w = smooth(((-side * cos(angle)) + 0.5) / 1.0)
        y_c_near = _blend(19.2 - 15.2 * amount, 1.8, up_w)
        y_e_near = _blend(19.2 - 8.6 * amount, 3.2, up_w)
        y_mid = _blend(19.2 - 4.2 * amount, 3.2 + 7.8 * amount, up_w)
        y_far = _blend(19.2, 3.2 + 15.2 * amount, up_w)
        y_c_far = _blend(19.2, y_far - 1.2 * amount, up_w)

        def inner_w(level, margin):
            return max(0.7, _bulb_width(level) - margin)

        outer_poly = (
            pt(0.0, side * y_c_near),
            pt(inner_w(y_e_near, 1.0), side * y_e_near),
            pt(inner_w(y_mid, 1.0), side * y_mid),
            pt(inner_w(y_far, 1.0), side * y_far),
            pt(0.0, side * y_c_far),
            pt(-inner_w(y_far, 1.0), side * y_far),
            pt(-inner_w(y_mid, 1.0), side * y_mid),
            pt(-inner_w(y_e_near, 1.0), side * y_e_near),
        )
        stage.fill("O", *outer_poly)
        gold_poly = (
            pt(0.0, side * _blend(y_c_near + 0.6, y_c_near + 0.3, up_w)),
            pt(inner_w(y_e_near, 1.9), side * y_e_near),
            pt(inner_w(y_mid, 2.0), side * y_mid),
            pt(inner_w(y_far, 2.0), side * (y_far - 0.4)),
            pt(0.0, side * _blend(y_c_far - 0.6, y_c_far, up_w)),
            pt(-inner_w(y_far, 1.5), side * (y_far - 0.4)),
            pt(-inner_w(y_mid, 1.5), side * y_mid),
            pt(-inner_w(y_e_near, 1.5), side * y_e_near),
        )
        stage.fill("G", *gold_poly)
        if stage.grid.size >= 40:
            bright_poly = (
                pt(-inner_w(y_e_near, 2.2) * 0.25, side * (y_c_near + 0.7)),
                pt(-inner_w(y_e_near, 2.0), side * y_e_near),
                pt(-inner_w(y_mid, 2.0), side * y_mid),
                pt(-inner_w(y_far, 2.3) * 0.2, side * (y_far - 0.8)),
            )
            stage.fill("Y", *bright_poly)

    if stream > 0.08:
        lower = sand_b if stream_dir > 0 else sand_a
        y_end = stream_dir * max(3.0, 19.2 - 15.2 * lower)
        stage.line("O", pt(0, -stream_dir * 1.4), pt(0, y_end), weight=max(1.0, 2.0 * s * stream))
        stage.line("G", pt(0, -stream_dir * 1.0), pt(0, y_end), weight=max(0.8, 1.1 * s * stream))
        if large:
            for index in range(2):
                drop = ((time / 440) + index * 0.5) % 1
                dot_y = stream_dir * (1.4 + (abs(y_end) - 1.4) * drop)
                stage.line("W", pt(0, dot_y - 0.5), pt(0, dot_y + 0.5))

    for pillar_x in (-11.8, 11.8):
        if large:
            stage.line("#", pt(pillar_x, -20.0), pt(pillar_x, 20.0), weight=max(1.6, 3.2 * s))
            stage.line("O", pt(pillar_x, -19.6), pt(pillar_x, 19.6), weight=max(1.0, 1.8 * s))
            stage.line("G", pt(pillar_x - 0.3, -19.0), pt(pillar_x - 0.3, 19.0), weight=max(0.7, 0.9 * s))
            mid = pt(pillar_x, 0)
            stage.oval("#", *mid, max(1.0, 1.8 * s), max(1.0, 1.8 * s))
            stage.oval("U", *mid, max(0.7, 1.2 * s), max(0.7, 1.2 * s))
        else:
            stage.line("O", pt(pillar_x, -19.6), pt(pillar_x, 19.6), weight=1.0)

    for side in (-1, 1):
        stage.fill(
            "#",
            pt(-13.8, side * 19.2),
            pt(13.8, side * 19.2),
            pt(13.8, side * 23.8),
            pt(-13.8, side * 23.8),
        )
        stage.fill(
            "O",
            pt(-13.0, side * 19.8),
            pt(13.0, side * 19.8),
            pt(13.0, side * 23.1),
            pt(-13.0, side * 23.1),
        )
        stage.fill(
            "G",
            pt(-12.0, side * 20.5),
            pt(12.0, side * 20.5),
            pt(12.0, side * 22.3),
            pt(-12.0, side * 22.3),
        )
        if large:
            stage.line("Y", pt(-10.5, side * 21.3), pt(10.5, side * 21.3), weight=max(0.8, 1.1 * s))
            for corner in (-12.8, 12.8):
                orb = pt(corner, side * 21.5)
                stage.oval("#", *orb, max(1.0, 2.0 * s), max(1.0, 2.0 * s))
                stage.oval("O", *orb, max(0.7, 1.4 * s), max(0.7, 1.4 * s))
                stage.oval("G", *orb, max(0.4, 0.8 * s), max(0.4, 0.8 * s))
            crest = (
                pt(-5.6, side * 23.2),
                pt(-2.5, side * 24.8),
                pt(0.0, side * 25.5),
                pt(2.5, side * 24.8),
                pt(5.6, side * 23.2),
            )
            stage.fill("#", *crest)
            stage.fill(
                "O",
                pt(-4.4, side * 23.2),
                pt(-1.8, side * 24.3),
                pt(0.0, side * 24.8),
                pt(1.8, side * 24.3),
                pt(4.4, side * 23.2),
            )
            gem = pt(0.0, side * 23.4)
            stage.oval("U", *gem, max(0.9, 1.8 * s), max(0.8, 1.3 * s))
            stage.oval("v", *gem, max(0.5, 1.0 * s), max(0.5, 0.8 * s))
        else:
            stage.oval("U", *pt(0.0, side * 22.6), 1.4 * s, 1.1 * s)

    stage.line("#", pt(-4.2, 0.0), pt(4.2, 0.0), weight=max(1.2, 2.6 * s))
    stage.line("O", pt(-3.4, 0.0), pt(3.4, 0.0), weight=max(0.9, 1.5 * s))
    if large:
        stage.line("G", pt(-2.4, 0.0), pt(2.4, 0.0), weight=max(0.7, 0.9 * s))
    if flash > 0.12:
        for side in (-1, 1):
            rim = [pt(side * (w + 0.6), y) for y, w in _BULB_PROFILE]
            stage.line("G" if flash < 0.55 else "W", *rim, weight=max(1.0, 1.6 * flash))
        stage.oval("W" if flash > 0.45 else "G", *pt(0.0, 0.0), 2.8 * flash * s, 2.8 * flash * s)


def _reminisce(grid, pose, paint):
    time = pose.gesture_ms
    appear = _window(time, 80, 640, 4240, 680)
    if not appear:
        picture, overflow, soles = paint(grid, replace(pose, gesture=""))
        return picture, overflow, soles, (0, 0)
    prep = _arc(time, 120, 320)
    land = _arc(time, 4240, 280)
    float_w = _window(time, 400, 560, 3800, 560)
    reach = _window(time, 880, 440, 2240, 320)
    conduct = _window(time, 2360, 320, 3560, 400)
    cast = _window(time, 2360, 260, 3240, 280)
    flip = smooth((time - 2480) / 880)
    climax_hop = _arc(time, 2680, 920)
    flash = _arc(time, 3120, 640)
    crouch = 0.36 * prep + 0.38 * land
    bob = 0.28 * climax_hop
    body_shift = 3.8 * crouch - 2.0 * bob
    lift = max(
        0,
        pixel(grid.size * (0.048 * float_w + 0.011 * sin((time - 960) * tau / 1600) * float_w + 0.022 * climax_hop)),
    )
    kick = sin((time - 600) * tau / 1400) * float_w
    drift = sin((time - 800) * tau / 1720) * float_w
    conduct_sway = sin((time - 2480) * tau / 1120) * conduct
    face = pose.face
    pose = replace(
        pose,
        gesture="reminisce",
        face=replace(
            face,
            right=face.right * (1.0 - cast),
            left=face.left * (1.0 - cast),
            curve=face.curve * (1.0 - cast),
            heart=face.heart * (1.0 - cast),
            star=face.star * (1.0 - cast),
            spiral=face.spiral * (1.0 - cast),
            eye_style="" if cast > 0.35 else face.eye_style,
            smile=_blend(face.smile, 0.72, cast),
            jaw=face.jaw * (1.0 - cast),
            blush=max(face.blush, 0.42 * cast),
            gaze=_blend(face.gaze, -0.72 * reach + (-0.38 + 0.28 * conduct_sway) * conduct, max(reach, conduct)),
            lean=_blend(face.lean, -0.34 * reach + (-0.14 + 0.16 * conduct_sway) * conduct, max(reach, conduct)),
            lift=_blend(face.lift, 0.24 * float_w + 0.28 * cast + 0.30 * climax_hop, max(float_w, cast, climax_hop)),
        ),
        crouch=crouch,
        bob=bob,
        hair_lift=pose.hair_lift + 0.78 * float_w + 0.72 * climax_hop,
        ribbon_lift=0.88 * float_w + 0.62 * climax_hop,
        hair_swing=-0.45 * drift - 0.55 * conduct_sway,
        ribbon_swing=-0.55 * drift - 0.45 * conduct_sway,
        hem_swing=0.35 * drift + 0.42 * conduct_sway,
        right_step=-0.028 * float_w + 0.028 * kick,
        left_step=0.028 * float_w + 0.028 * kick,
        right_lift=0.020 * float_w + 0.024 * max(0.0, kick) + 0.018 * climax_hop,
        left_lift=0.020 * float_w + 0.024 * max(0.0, -kick) + 0.018 * climax_hop,
    )

    glide_out = _window(time, 160, 560, 4120, 640)
    climax_tuck = _window(time, 2320, 360, 3560, 320)
    desired_center = 50.0 + glide_out * (9.5 - 5.5 * climax_tuck)

    backdrop = Stage(grid)
    parallax = 0.30 * lift / backdrop.scale
    gear_spin = (time - 80) * tau / 4800 - 2.6 * flip
    _clock_gear(backdrop, 83.5, 24.0 + parallax, 11.0, gear_spin, appear, teeth=8)
    _clock_gear(backdrop, 14.5, 29.0 + parallax, 8.2, -gear_spin * 1.2 + 0.3, appear, teeth=6)
    if grid.size >= 42:
        _clock_gear(backdrop, 86.5, 43.5 + parallax, 7.2, -gear_spin * 1.33 + 0.35, appear, teeth=6)
        _clock_gear(backdrop, 83.0, 68.0 + parallax, 9.6, gear_spin * 0.9 + 0.15, appear, teeth=8)

    base_cx = 20.5 if grid.size >= 40 else 18.0
    hg_cx = base_cx + (10.0 if grid.size >= 40 else 11.0) * sin(pi * flip)
    hg_cy = 55.0 + 10.0 * sin(pi * flip) + 1.8 * sin((time - 600) * tau / 1800) * appear + parallax
    if cast > 0.12:
        aura_cx = hg_cx + 4.0
        aura_cy = hg_cy - 3.5
        aura_r = (21.5 + 3.0 * climax_hop) * (0.82 + 0.18 * cast)
        spin_a = pi * flip * 1.15

        def aura_pt(theta, scale_r=1.0):
            return (
                min(95.0, max(4.0, aura_cx + aura_r * scale_r * cos(theta))),
                min(90.0, max(8.0, aura_cy + aura_r * scale_r * sin(theta))),
            )

        if grid.size >= 40:
            ring_pts = [aura_pt(tau * step / 24) for step in range(25)]
            backdrop.line("v", *ring_pts, weight=max(1.1, 2.0 * cast))
            backdrop.line("l", *ring_pts, weight=max(0.8, 1.0 * cast))
            for offset in (0.0, pi):
                gold_arc = [aura_pt(spin_a + offset + 0.85 * step / 8, 0.96) for step in range(9)]
                backdrop.line("G", *gold_arc, weight=max(0.9, 1.4 * cast))
        else:
            crescent = [aura_pt(spin_a + 1.4 * step / 10) for step in range(11)]
            backdrop.line("l", *crescent, weight=1.0)
        if grid.size >= 42:
            for index, (sx, sy) in enumerate(((16.0, 13.5), (86.5, 11.5))):
                twinkle = cast * (0.65 + 0.35 * sin(time * tau / 560 + index * 2.1))
                backdrop.spark(
                    sx + 1.4 * sin(time * tau / 1120 + index),
                    min(88.0, max(8.0, sy + 0.3 * parallax)),
                    (2.2 + 0.5 * climax_hop) * twinkle,
                )
    if flash > 0.08:
        ring_r = 14.0 + 18.0 * smooth((time - 3120) / 640)
        ring_pts = [
            (
                min(95.0, max(3.0, hg_cx + ring_r * cos(tau * step / 24))),
                min(92.0, max(5.0, hg_cy + ring_r * sin(tau * step / 24))),
            )
            for step in range(25)
        ]
        backdrop.line("G" if flash > 0.45 else "l", *ring_pts, weight=max(1.2, 2.4 * flash))
        if grid.size >= 45:
            backdrop.line("W", *ring_pts[::2], weight=max(0.8, 1.0 * flash))

    picture = backdrop.image()
    actor, overflow, soles = backdrop.actor(paint, pose, center=desired_center)
    picture.alpha_composite(actor)

    actor_left = soles[0][0] - grid.at(10, 22, 44) if soles else 0
    center = 50.0 + actor_left / backdrop.scale

    props = Stage(grid)
    arm_show = appear
    left_shoulder = (center - 11.5, 59.5 + body_shift)
    right_shoulder = (center + 11.5, 59.5 + body_shift)
    left_rest = (center - 19.0, 75.0 + body_shift)
    right_rest = (center + 19.0, 75.0 + body_shift)

    left_reach = (
        center - 25.5 - 1.2 * sin((time - 960) * tau / 1360),
        52.5 + 1.6 * cos((time - 960) * tau / 1200) + body_shift,
    )
    left_conduct = (center - 24.5, 50.5 - 2.0 * sin(pi * flip) + body_shift)
    right_heart = (center + 5.0, 64.5 + body_shift)
    right_conduct = (center + 24.5, 50.5 + 1.5 * sin(pi * flip) + body_shift)

    left_target = (
        _blend(left_rest[0], _blend(left_reach[0], left_conduct[0], conduct), max(reach, conduct)),
        _blend(left_rest[1], _blend(left_reach[1], left_conduct[1], conduct), max(reach, conduct)),
    )
    right_target = (
        _blend(right_rest[0], _blend(right_heart[0], right_conduct[0], conduct), max(reach, conduct)),
        _blend(right_rest[1], _blend(right_heart[1], right_conduct[1], conduct), max(reach, conduct)),
    )
    left_wrist = _safe_wrist(
        left_shoulder,
        (_blend(left_rest[0], left_target[0], arm_show), _blend(left_rest[1], left_target[1], arm_show)),
    )
    right_wrist = _safe_wrist(
        right_shoulder,
        (_blend(right_rest[0], right_target[0], arm_show), _blend(right_rest[1], right_target[1], arm_show)),
    )
    right_folded = right_wrist[0] < right_shoulder[0]
    props.sleeve(left_shoulder, left_wrist, -1, folded=False)
    props.sleeve(right_shoulder, right_wrist, 1, folded=right_folded)
    props.hand(left_wrist, -1)
    props.hand(right_wrist, 1)

    if time < 2480:
        drain1 = smooth((time - 480) / 2000)
        sand_a = 0.86 - 0.68 * drain1
        sand_b = 1.0 - sand_a
        stream_dir = 1
        stream_w = appear * (1.0 - smooth((time - 2340) / 140))
    elif time < 3360:
        sand_a = 0.18
        sand_b = 0.82
        stream_dir = 1
        stream_w = 0.0
    else:
        drain2 = smooth((time - 3360) / 1440)
        sand_b = 0.82 - 0.36 * drain2
        sand_a = 1.0 - sand_b
        stream_dir = -1
        stream_w = appear * smooth((time - 3280) / 160)

    hg_scale = 1.0 if grid.size >= 40 else 0.92
    _giant_hourglass(
        props,
        hg_cx,
        hg_cy,
        hg_scale,
        pi * flip,
        sand_a,
        sand_b,
        appear,
        stream=stream_w,
        stream_dir=stream_dir,
        flash=flash,
        time=time,
    )

    if reach > 0.35:
        glow = reach * (0.75 + 0.25 * sin(time * tau / 520))
        props.spark(max(6.0, left_wrist[0] - 3.5), max(10.0, left_wrist[1] - 4.0), 2.8 * glow)

    if cast > 0.25:
        lx = min(96.0, max(4.0, left_wrist[0] - 2.6 + 1.1 * cos(time * tau / 600)))
        ly = min(90.0, max(8.0, left_wrist[1] - 4.2 + 1.1 * sin(time * tau / 600)))
        rx = min(96.0, max(4.0, right_wrist[0] + 4.0 + 1.0 * sin(time * tau / 640)))
        ry = min(90.0, max(8.0, right_wrist[1] - 4.8 + 1.0 * cos(time * tau / 640)))
        pulse_l = cast * (0.72 + 0.28 * sin(time * tau / 460))
        pulse_r = cast * (0.72 + 0.28 * cos(time * tau / 460))
        props.spark(lx, ly, (2.5 + 0.6 * climax_hop) * pulse_l)
        props.spark(rx, ry, (2.4 + 0.6 * climax_hop) * pulse_r)
        if grid.size >= 45:
            mx = min(96.0, max(4.0, _blend(lx, hg_cx, 0.42)))
            my = min(90.0, max(8.0, _blend(ly, hg_cy - 5.0, 0.42) - 1.2 * sin(pi * flip)))
            props.spark(mx, my, 1.8 * cast)

    mote_w = _window(time, 760, 440, 3960, 560)
    if mote_w > 0.08:
        mote_count = 7 if grid.size >= 45 else 4
        for index in range(mote_count):
            progress = ((time - 760) / 1760 + index / mote_count) % 1
            fade = mote_w * min(1.0, progress * 4.5, (1.0 - progress) * 4.5)
            if fade <= 0.15:
                continue
            left_side = index % 3 != 2
            base_x = (10.0 + (index % 3) * 9.5) if left_side else (86.0 + (index % 2) * 5.0)
            mx = min(94.5, max(5.5, base_x + 3.4 * sin(tau * progress * 1.4 + index * 1.7)))
            my = min(88.0, max(9.0, 82.0 - 68.0 * progress + parallax * 0.4))
            if index % 2 == 0:
                props.spark(mx, my, (1.8 + 1.2 * sin(pi * progress)) * fade)
            else:
                props.oval("O", mx, my, 1.3 * fade, 1.3 * fade)
                props.oval("G", mx, my, 0.9 * fade, 0.9 * fade)
                if grid.size >= 50:
                    props.line("W", (mx, my - 0.4), (mx, my - 0.4))

    if flash > 0.08:
        for index in range(5):
            theta = index * tau / 5 + time / 460
            sx = min(94.0, max(5.0, hg_cx + (18.0 + 10.0 * flash) * cos(theta)))
            sy = min(90.0, max(6.0, hg_cy + (22.0 + 8.0 * flash) * sin(theta)))
            if sx < center - 16.0 or sy < 24.0 or sy > 76.0:
                props.spark(sx, sy, 3.0 * flash)

    if 3200 < time < 4640:
        flight = (time - 3200) / 1440
        bf_fade = _window(time, 3200, 200, 4380, 260)
        if bf_fade > 0.12:
            bf_x = max(8.0, 18.0 - 6.0 * flight + 2.5 * sin(tau * flight))
            bf_y = max(8.0, 27.0 - 17.0 * smooth(flight) + 2.4 * sin(3 * pi * flight))
            _butterfly(props, bf_x, bf_y, time, (0.86 + 0.28 * sin(pi * flight)) * bf_fade)
            if grid.size >= 45:
                props.spark(min(94.0, bf_x + 6.0), min(88.0, bf_y + 4.5), 2.1 * bf_fade)
            if grid.size >= 42 and flight > 0.16:
                leg = (flight - 0.16) / 0.84
                rx = min(92.0, 86.0 + 5.0 * sin(pi * leg))
                ry = max(12.0, 38.0 - 20.0 * smooth(leg) + 2.5 * sin(3 * pi * leg))
                _butterfly(props, rx, ry, time + 60, (0.68 + 0.24 * sin(pi * leg)) * bf_fade)

    if time < 760 or time > 4160:
        dust = _arc(time, 80, 680) + _arc(time, 4200, 720)
        if dust > 0.12:
            for col, row, phase in ((14, 28, 0.0), (28, 72, 1.4), (84, 24, 2.7), (84, 72, 4.1)):
                props.spark(col + 2.0 * sin(time / 240 + phase), row - 3.0 * dust, 2.6 * dust)

    picture.alpha_composite(props.image())
    return picture, overflow, () if lift else soles, (0, -lift)


STORIES = {
    "water": _water,
    "mirror_in": _mirror_in,
    "mirror_out": _mirror_out,
    "swing": _swing,
    "summon": _summon,
    "sip_tea": _sip_tea,
    "cheer": _cheer,
    "reminisce": _reminisce,
    **ENTRANCE_STORIES,
    **PLAYFUL_STORIES,
    **COMEDY_STORIES,
    **POETIC_STORIES,
    **PORTAL_STORIES,
}
