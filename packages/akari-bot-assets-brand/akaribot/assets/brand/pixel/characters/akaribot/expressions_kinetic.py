from collections.abc import Callable
from dataclasses import replace
from math import cos, hypot, pi, sin, tau

from PIL import Image

from pixel_actor.face import smooth
from pixel_actor.layout import pixel
from pixel_actor.model import Face

EXPRESSIONS_KINETIC: dict[str, Face] = {
    "stare": Face(
        1.12,
        1.12,
        brow=0.35,
        blush=0.55,
        smile=0.25,
        jaw=0.0,
        eye_style="spark",
        mouth_style="cat",
        accent="stare_spark",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=35.0,
        arm_ly=52.0,
        arm_rx=65.0,
        arm_ry=52.0,
        arm_fold="in",
    ),
    "melt": Face(
        0.52,
        0.52,
        brow=0.55,
        down=0.55,
        blush=0.72,
        smile=0.0,
        jaw=0.22,
        lift=-0.4,
        eye_style="dazed",
        mouth_style="wavy",
        accent="melt_drops",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=24.5,
        arm_ly=70.0,
        arm_rx=75.5,
        arm_ry=70.0,
        arm_fold="",
    ),
    "twirl": Face(
        0.08,
        0.08,
        1.0,
        blush=0.72,
        smile=1.0,
        jaw=0.65,
        lift=0.3,
        accent="twirl_ribbon",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=25.0,
        arm_ly=57.5,
        arm_rx=75.0,
        arm_ry=57.5,
        arm_fold="",
    ),
    "curtsy": Face(
        0.08,
        0.08,
        1.0,
        blush=0.62,
        smile=1.0,
        jaw=0.22,
        lift=-0.1,
        accent="curtsy_petals",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=24.5,
        arm_ly=69.0,
        arm_rx=75.5,
        arm_ry=69.0,
        arm_fold="",
    ),
}

DURATIONS_KINETIC: dict[str, int] = {
    "stare": 140,
    "melt": 160,
    "twirl": 120,
    "curtsy": 160,
}

NO_BLINK_KINETIC: frozenset[str] = frozenset(
    (
        "stare",
        "melt",
        "twirl",
        "curtsy",
    )
)

SCENE_DURATIONS_KINETIC: dict[str, int] = {
    "stare": 2640,
    "melt": 3640,
    "twirl": 2640,
    "curtsy": 2640,
}

EXPRESSION_MOMENTS_KINETIC: dict[str, int] = {
    "stare": 1160,
    "melt": 1480,
    "twirl": 800,
    "curtsy": 920,
}


def animate_kinetic(name: str, target: Face, elapsed_ms: int, phase: str | float = "right") -> Face | None:
    """计算 4 个强形变动态表情在指定时刻的面部、双臂与镜头形变状态。

    :param name: 表情名称。
    :param target: 对应表情的基础面部定义。
    :param elapsed_ms: 表情开始后经过的毫秒数。
    :param phase: 方向标识或兼容相位参数，默认 ``"right"``。
    :return: 更新后的 ``Face``，名称不在该模块集合内时返回 ``None``。
    """
    t = max(0, elapsed_ms)
    if name == "stare":
        if t < 420:
            u = smooth(t / 420)
            openness = 1.05 + 0.10 * u
            return replace(
                target,
                right=openness,
                left=openness,
                curve=0.0,
                brow=0.35 * u,
                gaze=0.0,
                blush=0.38 * u,
                smile=0.25,
                jaw=0.0,
                lift=0.12 * u,
                eye_style="",
                mouth_style="",
                accent_level=0.38 * u,
                eye_phase=(t % 640) / 640,
                arm_lx=33.0 + 2.5 * u,
                arm_ly=62.0 - 9.0 * u,
                arm_rx=67.0 - 2.5 * u,
                arm_ry=62.0 - 9.0 * u,
                arm_fold="in",
                body_scale=1.0 + 0.09 * u,
                body_angle=2.0 * u,
                head_angle=6.0 * u,
                squash=-0.02 * sin(tau * u / 2),
            )
        if t < 780:
            p = smooth((t - 420) / 360)
            openness = 1.15 - 0.23 * p
            return replace(
                target,
                right=openness,
                left=openness,
                curve=0.0,
                brow=0.35 - 0.45 * p,
                gaze=0.0,
                blush=0.38 + 0.10 * p,
                smile=0.20,
                jaw=0.0,
                lift=0.12 - 0.06 * p,
                eye_style="spark",
                mouth_style="cat" if p >= 0.45 else "",
                accent_level=0.38 + 0.24 * p,
                eye_phase=((t - 420) % 480) / 480,
                arm_lx=35.5,
                arm_ly=53.0,
                arm_rx=64.5,
                arm_ry=53.0,
                arm_fold="in",
                body_scale=1.09,
                body_angle=2.0 * (1 - 0.5 * p),
                head_angle=6.0 * (1 - 0.35 * p),
                squash=0.02 * sin(tau * p / 2),
            )
        if t < 1660:
            dt = t - 780
            lunge = smooth(dt / 200)
            inspect = sin(tau * max(0, dt - 180) / 700)
            openness = 0.92 + 0.26 * lunge
            return replace(
                target,
                right=openness,
                left=openness,
                curve=0.0,
                brow=-0.10 + 0.38 * lunge,
                gaze=0.32 * inspect * lunge,
                blush=0.48 + 0.14 * lunge,
                smile=0.30,
                jaw=0.0,
                lift=0.06 - 0.66 * lunge,
                eye_style="spark",
                mouth_style="cat",
                accent_level=0.62 + 0.38 * lunge,
                eye_phase=(dt % 440) / 440,
                arm_lx=35.5 - 5.0 * lunge,
                arm_ly=53.0 - 2.0 * lunge,
                arm_rx=64.5 + 5.0 * lunge,
                arm_ry=53.0 - 2.0 * lunge,
                arm_fold="" if lunge >= 0.4 else "in",
                body_scale=1.09 + 0.11 * lunge,
                body_angle=1.0 * (1 - lunge) + 1.2 * inspect * lunge,
                head_angle=3.9 * (1 - lunge) + 3.0 * inspect * lunge,
                squash=-0.02 * lunge,
            )
        dt = t - 1660
        back = smooth(dt / 280)
        settle = smooth((dt - 280) / 260)
        end_inspect = sin(tau * (1660 - 960) / 700)
        start_body_a = 1.2 * end_inspect
        start_head_a = 3.0 * end_inspect
        sq = -0.02 + 0.08 * back if dt < 280 else 0.06 * (1 - settle)
        openness = 1.18 * (1 - back) + 0.08 * back
        return replace(
            target,
            right=openness,
            left=openness,
            curve=back,
            brow=0.28 * (1 - back),
            gaze=0.0,
            blush=0.62 + 0.12 * back,
            smile=1.0,
            jaw=0.18 * back * (1 - 0.5 * settle),
            lift=-0.60 * (1 - back) + 0.18 * back * (1 - settle),
            eye_style="" if back >= 0.45 else "spark",
            mouth_style="cat",
            accent_level=max(0.0, 1.0 - back * 1.15),
            eye_phase=(dt % 440) / 440,
            arm_lx=30.5 + 3.5 * back,
            arm_ly=51.0 + 15.0 * back,
            arm_rx=69.5 - 3.5 * back,
            arm_ry=51.0 + 15.0 * back,
            arm_fold="",
            body_scale=1.20 - 0.20 * back,
            body_angle=start_body_a * (1 - back),
            head_angle=start_head_a * (1 - back),
            squash=sq,
        )

    if name == "melt":
        if t < 380:
            u = smooth(t / 380)
            openness = 0.72 - 0.20 * u
            return replace(
                target,
                right=openness,
                left=openness,
                curve=0.0,
                brow=0.55,
                down=0.52 * u,
                blush=0.54 + 0.18 * u,
                smile=0.0,
                jaw=0.14 + 0.06 * u,
                lift=-0.30 * u,
                eye_style="dazed",
                mouth_style="wavy",
                accent_level=0.50 * u,
                eye_phase=(t % 1120) / 1120,
                arm_lx=30.5 - 3.5 * u,
                arm_ly=71.0 - 0.5 * u,
                arm_rx=69.5 + 3.5 * u,
                arm_ry=71.0 - 0.5 * u,
                arm_fold="",
                body_scale=1.0,
                body_angle=2.0 * u,
                head_angle=4.5 * u,
                squash=0.042 * u,
            )
        if t < 1420:
            dt = t - 380
            raw = smooth(dt / 1040)
            visc = 0.35 * raw + 0.65 * raw * raw
            openness = 0.52 - 0.22 * raw
            return replace(
                target,
                right=openness,
                left=openness,
                curve=0.0,
                brow=0.55 + 0.15 * raw,
                down=0.52 + 0.18 * raw,
                blush=0.72 + 0.14 * raw,
                smile=0.0,
                jaw=0.20 + 0.08 * raw,
                lift=-0.30 - 0.50 * raw,
                eye_style="dazed",
                mouth_style="wavy",
                accent_level=0.50 + 0.50 * raw,
                eye_phase=(t % 1120) / 1120,
                arm_lx=27.0 - 2.2 * raw,
                arm_ly=70.5 + 0.5 * raw,
                arm_rx=73.0 + 2.2 * raw,
                arm_ry=70.5 + 0.5 * raw,
                arm_fold="",
                body_scale=1.0,
                body_angle=2.0 * (1.0 - raw),
                head_angle=4.5 * (1.0 - raw),
                squash=0.042 + 0.258 * visc,
            )
        if t < 2360:
            return replace(
                target,
                right=0.30,
                left=0.30,
                curve=0.0,
                brow=0.70,
                down=0.70,
                blush=0.86,
                smile=0.0,
                jaw=0.28,
                lift=-0.80,
                eye_style="dazed",
                mouth_style="wavy",
                accent_level=1.0,
                eye_phase=(t % 1120) / 1120,
                arm_lx=24.8,
                arm_ly=71.0,
                arm_rx=75.2,
                arm_ry=71.0,
                arm_fold="",
                body_scale=1.0,
                body_angle=0.0,
                head_angle=0.0,
                squash=0.30,
            )
        dt = t - 2360
        recover = smooth(dt / 660)
        openness = 0.30 + 0.65 * recover
        return replace(
            target,
            right=openness,
            left=openness,
            curve=0.0,
            brow=0.70 - 0.38 * recover,
            down=0.70 * (1.0 - recover),
            blush=0.86 - 0.12 * recover,
            smile=recover,
            jaw=0.28 * (1.0 - recover) + 0.12 * recover,
            lean=-0.14 * sin(tau * recover / 2),
            lift=-0.80 * (1.0 - recover),
            eye_style="" if recover >= 0.48 else "dazed",
            mouth_style="" if recover >= 0.48 else "wavy",
            accent_level=max(0.0, 1.0 - smooth(dt / 520)),
            eye_phase=(t % 1120) / 1120,
            arm_lx=24.8 + 6.0 * recover,
            arm_ly=71.0,
            arm_rx=75.2 - 6.0 * recover,
            arm_ry=71.0,
            arm_fold="",
            body_scale=1.0,
            body_angle=0.0,
            head_angle=0.0,
            squash=0.30 * (1.0 - recover),
        )

    if name == "twirl":
        if t < 1520:
            enter = smooth(t / 180)
            sway = -sin(tau * t / 1120)
            bounce = cos(tau * t / 320)
            up = (1 - bounce) / 2
            return replace(
                target,
                right=0.08,
                left=0.08,
                curve=1.0,
                blush=0.72 + 0.10 * abs(sway),
                smile=1.0,
                jaw=0.58 + 0.22 * abs(sway),
                lean=0.25 * sway,
                lift=-0.24 + 0.10 * up,
                eye_style="",
                accent_level=0.45 + 0.55 * enter,
                eye_phase=(t % 560) / 560,
                arm_lx=25.0 - 1.5 * sway,
                arm_ly=57.5 - 4.8 * sway,
                arm_rx=75.0 - 1.5 * sway,
                arm_ry=57.5 + 4.8 * sway,
                arm_fold="",
                body_scale=1.0 - 0.018 * up * enter,
                body_angle=4.2 * sway * enter,
                head_angle=-3.4 * sway * enter,
                squash=(0.002 + 0.018 * bounce) * enter,
            )
        dt = t - 1520
        p = smooth(dt / 200)
        pop = sin(tau * min(1.0, dt / 260) / 2)
        tail = smooth((t - 1920) / 280)
        env = 1.0 - tail
        end_sway = -sin(tau * 1520 / 1120)
        end_bounce = cos(tau * 1520 / 320)
        end_up = (1 - end_bounce) / 2
        start_lx = 25.0 - 1.5 * end_sway
        start_ly = 57.5 - 4.8 * end_sway
        start_rx = 75.0 - 1.5 * end_sway
        start_ry = 57.5 + 4.8 * end_sway
        start_sq = 0.002 + 0.018 * end_bounce
        start_s_off = -0.018 * end_up
        if dt < 220:
            sq = start_sq * (1 - p) - 0.016 * pop
            s_off = start_s_off * (1 - p) - 0.018 * pop
        else:
            k = smooth((dt - 220) / 200)
            sq = 0.016 * (1 - k)
            s_off = 0.012 * (1 - k)
        openness = 0.08 + 1.04 * p
        return replace(
            target,
            right=openness,
            left=openness,
            curve=1.0 - p,
            brow=0.45 * p,
            blush=0.80,
            smile=1.0,
            jaw=0.72 * (1 - 0.35 * tail),
            lean=0.25 * end_sway * (1 - p),
            lift=-0.20 * env,
            eye_style="spark" if p >= 0.35 else "",
            accent_level=max(0.0, 1.0 - tail * 0.9),
            eye_phase=(dt % 360) / 360,
            arm_lx=start_lx + (26.5 - start_lx) * p,
            arm_ly=start_ly + (53.0 - start_ly) * p,
            arm_rx=start_rx + (73.5 - start_rx) * p,
            arm_ry=start_ry + (53.0 - start_ry) * p,
            arm_fold="",
            body_scale=1.0 + s_off * env,
            body_angle=(4.2 * end_sway * (1 - p) - 2.5 * p) * env,
            head_angle=(-3.4 * end_sway * (1 - p) + 3.0 * p) * env,
            squash=sq * env,
        )

    if name == "curtsy":
        if t < 420:
            u = smooth(t / 420)
            poise = sin(tau * u / 2)
            openness = 1.0 - 0.15 * u
            return replace(
                target,
                right=openness,
                left=openness,
                curve=0.0,
                brow=0.25 * u,
                blush=0.45 * u,
                smile=1.0,
                jaw=0.15,
                lift=0.08 * u,
                eye_style="",
                accent_level=0.40 * u,
                eye_phase=(t % 960) / 960,
                arm_lx=30.5 - 6.0 * u,
                arm_ly=71.0 - 2.0 * u,
                arm_rx=69.5 + 6.0 * u,
                arm_ry=71.0 - 2.0 * u,
                arm_fold="",
                body_scale=1.0,
                body_angle=-1.0 * poise,
                head_angle=-1.2 * poise,
                squash=0.0,
            )
        if t < 1380:
            dt = t - 420
            dip = smooth(dt / 420)
            breath = sin(tau * max(0, dt - 420) / 540)
            openness = 0.85 * (1 - dip) + 0.08 * dip
            return replace(
                target,
                right=openness,
                left=openness,
                curve=dip,
                brow=0.25 * (1 - dip),
                blush=0.45 + 0.22 * dip,
                smile=1.0,
                jaw=0.15 + 0.12 * dip,
                lift=0.08 - 0.36 * dip,
                eye_style="",
                accent_level=0.40 + 0.60 * dip,
                eye_phase=(dt % 960) / 960,
                arm_lx=24.5 - 0.7 * dip,
                arm_ly=69.0 - 1.2 * dip,
                arm_rx=75.5 + 0.7 * dip,
                arm_ry=69.0 - 1.2 * dip,
                arm_fold="",
                body_scale=1.0 - 0.025 * dip,
                body_angle=(2.8 + 0.2 * breath) * dip,
                head_angle=(3.8 + 0.2 * breath) * dip,
                squash=(0.042 + 0.003 * breath) * dip,
            )
        if t < 1900:
            rise = smooth((t - 1380) / 520)
            openness = 0.08 + 0.94 * rise
            return replace(
                target,
                right=openness,
                left=openness,
                curve=1.0 - rise,
                brow=0.28 * rise,
                blush=0.67 + 0.08 * rise,
                smile=1.0,
                jaw=0.27 + 0.30 * rise,
                lift=-0.28 + 0.38 * rise,
                eye_style="spark" if rise >= 0.55 else "",
                accent_level=max(0.0, 1.0 - smooth((t - 1680) / 360)),
                eye_phase=((t - 420) % 960) / 960,
                arm_lx=23.8 + 4.7 * rise,
                arm_ly=67.8 + 2.2 * rise,
                arm_rx=76.2 - 4.7 * rise,
                arm_ry=67.8 + 2.2 * rise,
                arm_fold="",
                body_scale=0.975 + 0.025 * rise,
                body_angle=2.8 * (1 - rise),
                head_angle=3.8 * (1 - rise),
                squash=0.042 * (1 - rise),
            )
        settle = smooth((t - 1900) / 300)
        return replace(
            target,
            right=1.02 - 0.02 * settle,
            left=1.02 - 0.02 * settle,
            curve=0.0,
            brow=0.28 * (1 - settle),
            blush=0.75 - 0.12 * settle,
            smile=1.0,
            jaw=0.57 - 0.22 * settle,
            lift=0.10 * (1 - settle),
            eye_style="spark" if settle < 0.6 else "",
            accent_level=0.0,
            eye_phase=((t - 420) % 960) / 960,
            arm_lx=28.5 + 1.5 * settle,
            arm_ly=70.0 + 1.0 * settle,
            arm_rx=71.5 - 1.5 * settle,
            arm_ry=70.0 + 1.0 * settle,
            arm_fold="",
            body_scale=1.0,
            body_angle=0.0,
            head_angle=0.0,
            squash=0.0,
        )

    return None


def _spark(ink, column, row, radius, edge="O", mid="G"):
    for level in range(-radius, radius + 1):
        half = radius if not level else max(0, radius // 2 - abs(level))
        ink.span(edge, column - half, column + half, row + level)
        if half:
            ink.span(mid, column - half + 1, column + half - 1, row + level)
    ink.span("W", column, column, row)


def _safe_spark(ink, column, row, radius, size, max_row, edge="O", mid="G"):
    radius = max(1, radius)
    if 2 * radius + 1 > size or 2 * radius + 1 > max_row + 1:
        return
    column = max(radius, min(size - 1 - radius, column))
    row = max(radius, min(max_row - radius, row))
    _spark(ink, column, row, radius, edge=edge, mid=mid)


def _outlined_stamp(ink, left, top, pattern, size, max_row):
    height = len(pattern)
    width = len(pattern[0])
    if width + 2 > size or height + 1 > max_row:
        return
    clamped_left = max(1, min(size - width - 1, left))
    clamped_top = max(1, min(max_row - height, top))
    ink.stamp_outlined(clamped_left, clamped_top, pattern)


def _outlined_side_stamp(ink, left, top, pattern, size, min_col, max_col, max_row):
    height = len(pattern)
    width = len(pattern[0])
    if max_col - min_col + 1 < width + 2 or height + 2 > max_row + 1:
        return
    clamped_left = max(min_col + 1, min(max_col - width, left))
    clamped_top = max(1, min(max_row - height, top))
    ink.stamp_outlined(clamped_left, clamped_top, pattern)


def _mirror(pattern):
    return tuple(line[::-1] for line in pattern)


def _draw_stare_spark(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    p = face.eye_phase
    twinkle = int(p * 4) % 2
    intense = face.accent_level >= 0.72
    if size < 40:
        corner = ("wu", "u.")
        star = (".u.", "uWu", ".u.") if twinkle else (".G.", "GWG", ".G.")
    elif size < 70:
        corner = ("wwu", "w..", "u..")
        star = (
            ("..u..", ".wWw.", "uwWwu", ".wWw.", "..u..") if twinkle else ("..G..", ".GWG.", "GWWWG", ".GWG.", "..G..")
        )
    else:
        corner = ("wwwwu", "wWW..", "w....", "w....", "u....")
        star = (
            (
                "...u...",
                "...w...",
                "..wWw..",
                "uwWWWwu",
                "..wWw..",
                "...w...",
                "...u...",
            )
            if twinkle
            else (
                "...G...",
                "...W...",
                "..GWG..",
                "GWWWWWG",
                "..GWG..",
                "...W...",
                "...G...",
            )
        )
    margin = grid.at(1, 2, 4)
    # 在顶部四角绘制玻璃反光角标与星芒，呈现贴近屏幕直视的视觉效果。
    _outlined_stamp(ink, margin, grid.at(1, 2, 4), corner, size, max_row)
    if not peek:
        right_corner = _mirror(corner)
        _outlined_stamp(ink, size - len(right_corner[0]) - margin, grid.at(1, 2, 4), right_corner, size, max_row)
    star_col = grid.at(3, 6, 11) if peek else size - len(star[0]) - grid.at(3, 6, 11)
    star_row = grid.at(2, 5, 11) + (0 if twinkle else 1)
    _outlined_stamp(ink, star_col, star_row, star, size, max_row)
    if size >= 45:
        other_col = size - grid.at(5, 9, 16) if peek else grid.at(5, 9, 16)
        _safe_spark(
            ink,
            other_col,
            grid.at(3, 7, 15),
            max(1, pixel(size * (0.032 if not twinkle else 0.022))),
            size,
            max_row,
            edge="g",
            mid="u",
        )
    if intense and size >= 40:
        if size >= 70:
            sheen = ("..wW", ".wW.", "uW..")
            _outlined_stamp(ink, grid.at(2, 4, 9), grid.at(3, 6, 13), sheen, size, max_row)
            if not peek:
                gaze_l = ("uu", "ww")
                _outlined_stamp(ink, margin, pixel(size * 0.36), gaze_l, size, max_row)
                _outlined_stamp(ink, size - len(gaze_l[0]) - margin, pixel(size * 0.36), gaze_l, size, max_row)
        hem_margin = grid.at(6, 14, 28)
        safe_bottom = grid.ground - 1
        bot_corner = tuple(reversed(corner))
        bot_row = safe_bottom - len(bot_corner) - grid.at(1, 2, 4)
        _outlined_side_stamp(ink, margin, bot_row, bot_corner, size, 0, hem_margin - 1, safe_bottom)
        if not peek:
            bot_right = _mirror(bot_corner)
            _outlined_side_stamp(
                ink,
                size - len(bot_right[0]) - margin,
                bot_row,
                bot_right,
                size,
                size - hem_margin,
                size - 1,
                safe_bottom,
            )


_PUDDLE_BOW_LARGE = (
    "......#####..........",
    "....##ppWWp##........",
    "...#pWWppWWpp#.......",
    "..#pWpppWWppWp#......",
    "..#ppWWppR#Rppp##....",
    "...##pppr#W#rppWWp#..",
    "....##rrr#R#ppWWppp#.",
    "...#ppWWpp#rpppWWpp#.",
    "..#pWWppWW#xppWWppp#.",
    "..#ppWWpppr#.xppWp#..",
    "...##ppppp#...####...",
    ".....#####...........",
)
_PUDDLE_BOW_MEDIUM = (
    "..####.....",
    ".#pWWp##...",
    "#pWppR#p#..",
    ".#rrrWppp#.",
    "#pWWp#WWp#.",
    ".####.###..",
)
_PUDDLE_BOW_SMALL = (
    ".##...",
    "pWp#..",
    "#RpW#.",
    ".###..",
)
_PUDDLE_LILAC_LARGE = (
    "..UUU..",
    ".UVWWU.",
    "UVvGWvU",
    ".UvVVU.",
    "..UUU..",
)
_PUDDLE_LILAC_MEDIUM = (
    ".UU.",
    "UVWU",
    ".UU.",
)
_BUBBLE_STAMPS = (
    (
        ".xx.",
        "xWhx",
        "xhPx",
        ".xx.",
    ),
    (
        "..xx..",
        ".xWhx.",
        "xWhhPx",
        "xhhhPx",
        ".xPPx.",
        "..xx..",
    ),
    (
        "..xxxx..",
        ".xWWhhx.",
        "xWWhhhPx",
        "xWhhhhPx",
        "xhhhhPPx",
        "xhhhPPpx",
        ".xPPppx.",
        "..xxxx..",
    ),
    (
        "...xxxx...",
        ".xxWWhhxx.",
        ".xWWhhhhx.",
        "xWWhhhhhPx",
        "xWhhhhhhPx",
        "xhhhhhhhPx",
        "xhhhhhhPPx",
        ".xhhhPPpx.",
        ".xxPPppxx.",
        "...xxxx...",
    ),
)
_WATER_VAPOR_LARGE = ("..xx..", ".xWWx.", "xWWhx.", ".xhh..")
_WATER_VAPOR_MEDIUM = (".x.", "xWx", ".h.")
_LIQUID_TINT_MAP = {
    ord("#"): ord("x"),
    ord("x"): ord("d"),
    ord("m"): ord("d"),
    ord("d"): ord("p"),
    ord("c"): ord("P"),
    ord("b"): ord("P"),
    ord("a"): ord("h"),
    ord("h"): ord("W"),
    ord("p"): ord("P"),
    ord("P"): ord("h"),
    ord("r"): ord("p"),
    ord("R"): ord("r"),
    ord("U"): ord("V"),
    ord("V"): ord("v"),
    ord("v"): ord("l"),
    ord("l"): ord("L"),
    ord("L"): ord("W"),
    ord("f"): ord("h"),
    ord("W"): ord("W"),
}


def _stamp_indexed(dst, cx: int, cy: int, pattern: tuple[str, ...], size: int, ground: int) -> None:
    height = len(pattern)
    width = len(pattern[0])
    left = cx - width // 2
    top = cy - height // 2
    for row_idx, line in enumerate(pattern):
        row = top + row_idx
        if not 0 <= row <= ground:
            continue
        for col_idx, key in enumerate(line):
            if key == ".":
                continue
            col = left + col_idx
            if 0 <= col < size:
                dst[col, row] = ord(key)


def apply_liquid_melt(crop: Image.Image, grid, melt: float, phase: float, angle: float) -> Image.Image:
    """将角色按融化进度逐层液化为带波纹、气泡与漂浮发饰的粉色液体。

    :param crop: 角色原始索引图层。
    :param grid: 角色尺寸布局。
    :param melt: 融化进度，取值范围为 ``0.0`` 到 ``1.0``。
    :param phase: 循环动画相位，用于驱动液面波纹、气泡与蝴蝶结起伏。
    :param angle: 躯干轻倾角度，随角色溶入液面逐步归零。
    :return: 融化变形后的索引图层。
    """
    size = grid.size
    ground = grid.ground
    chin = grid.chin
    cx = grid.axis2 / 2.0
    src = crop.load()
    out = Image.new("L", (size, size), 0)
    dst = out.load()

    pool_t = smooth((melt - 0.12) / 0.68)
    rx = max(4.0, size * (0.16 + 0.255 * pool_t))
    ry = max(2.0, size * (0.032 + 0.056 * pool_t))
    cy = ground - ry + 0.35
    water_top = cy - ry * 0.72

    # 下半身先向下融化，头部随后沉入液面并过渡为半透明浅色，避免帧间突然跳变。
    body_vis = 1.0 - smooth((melt - 0.54) / 0.22)
    if body_vis > 0.02:
        m_low = smooth(melt / 0.50)
        m_up = smooth(melt / 0.80)
        upper_s = max(0.22, 1.0 - 0.74 * m_up)
        lower_s = max(0.05, 1.0 - 0.94 * m_low)
        total_h = chin * upper_s + (ground - chin) * lower_s
        submerge_sink = size * 0.14 * smooth((melt - 0.44) / 0.36)
        top_dst = ground - total_h + submerge_sink
        mid_dst = top_dst + chin * upper_s

        for dy in range(size):
            if dy > ground or dy < top_dst:
                continue
            if pool_t > 0.25 and dy > cy + ry * 0.2:
                continue
            if dy <= mid_dst:
                sy_f = (dy - top_dst) / max(1e-5, upper_s)
                wx = 1.0 + 0.10 * m_up + 0.08 * smooth((melt - 0.40) / 0.40)
                drip_amp = 0.0
            else:
                frac = min(1.0, max(0.0, (dy - mid_dst) / max(1e-5, (ground - mid_dst) + submerge_sink * 0.4)))
                sy_f = chin + frac * (ground - chin)
                wx = 1.0 + 0.10 * m_up + 0.36 * m_low * (frac**1.25)
                drip_amp = 2.8 * (size / 100.0) * m_low * (1.0 - pool_t * 0.5)

            for dx in range(size):
                drip = drip_amp * sin((dx - cx) * 0.42 + phase * tau) if drip_amp > 0.2 else 0.0
                sy = max(0, min(ground, int(sy_f - drip + 0.5)))
                sx = int(cx + (dx - cx) / wx + 0.5)
                if 0 <= sx < size:
                    val = src[sx, sy]
                    if val:
                        if pool_t > 0.20 and dy >= water_top - size * 0.03:
                            if body_vis < 0.55 and ((dx + dy) & 1):
                                continue
                            val = _LIQUID_TINT_MAP.get(val, ord("h"))
                        dst[dx, dy] = val

    if pool_t > 0.02:
        ripple_r1 = 0.18 + 0.72 * ((phase * 1.15) % 1.0)
        ripple_r2 = 0.18 + 0.72 * ((phase * 1.15 + 0.5) % 1.0)
        y_min = max(0, int(cy - ry - 2))
        x_min = max(1, int(cx - rx - 3))
        x_max = min(size - 2, int(cx + rx + 3))
        puddle_mask: set[tuple[int, int]] = set()
        for row in range(y_min, ground + 1):
            ny = (row - cy) / max(1.0, ry)
            ny_eff = ny * (0.90 if ny > 0 else 1.08)
            for col in range(x_min, x_max + 1):
                nx = (col - cx) / max(1.0, rx)
                end_fade = max(0.0, 1.0 - nx * nx)
                lobe = 0.045 * sin(2.0 * pi * nx + phase * tau) * end_fade
                dist_edge = (abs(nx) ** 2.15 + abs(ny_eff) ** 2.0) ** 0.48 - lobe * pool_t
                if dist_edge <= 1.0:
                    puddle_mask.add((col, row))

        # 在两侧补充小型液滴，使边缘的液态轮廓更自然。
        sat_mask: set[tuple[int, int]] = set()
        if pool_t > 0.75 and size >= 44:
            sat_t = smooth((pool_t - 0.75) / 0.25)
            sat_specs = (
                (-rx - size * 0.038, 0.8, max(1.4, size * 0.028 * sat_t), max(1.0, size * 0.017 * sat_t)),
                (rx + size * 0.036, 0.4, max(1.2, size * 0.024 * sat_t), max(0.9, size * 0.015 * sat_t)),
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
            if not is_sat and body_vis > 0.15 and row < cy - ry * 0.15 and dst[col, row] != 0:
                continue
            is_edge = any((col + dx, row + dy) not in all_water for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)))
            if is_sat:
                dst[col, row] = ord(
                    "#" if is_edge and row >= ground - 1 else ("x" if is_edge else ("W" if row < ground - 1 else "P"))
                )
                continue
            nx = (col - cx) / max(1.0, rx)
            ny = (row - cy) / max(1.0, ry)
            radial = hypot(nx, ny * 0.92)
            on_rip1 = abs(radial - ripple_r1) < tol and row < ground - 1 and pool_t > 0.45
            on_rip2 = abs(radial - ripple_r2) < tol * 0.85 and row < ground - 1 and pool_t > 0.65 and size >= 52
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

        # 完全液化阶段从液面冒出粉色气泡，随后破裂为小液珠。
        if pool_t > 0.80 and size >= 30:
            b_cyc = (phase * 1.25) % 1.0
            bcx = int(cx + rx * 0.42)
            base_by = int(cy - ry * 0.42)
            if b_cyc < 0.68:
                bt = sin(pi * (b_cyc / 0.68))
                if size < 42:
                    if bt > 0.35:
                        by = max(1, base_by - 1)
                        dst[bcx, by] = ord("W")
                        if bcx + 1 < size - 1:
                            dst[bcx + 1, by] = ord("p")
                else:
                    max_idx = 3 if size >= 82 else (2 if size >= 62 else (1 if size >= 48 else 0))
                    idx = min(max_idx, int(bt * (max_idx + 0.99)))
                    stamp = _BUBBLE_STAMPS[idx]
                    bcy = max(len(stamp) // 2 + 1, base_by - len(stamp) // 2 + 1)
                    _stamp_indexed(dst, bcx, bcy, stamp, size, ground)
            elif b_cyc < 0.88 and size >= 44:
                pt = (b_cyc - 0.68) / 0.20
                rad_p = size * (0.038 + 0.052 * pt)
                for ang in (-2.35, -1.55, -0.78):
                    px = int(bcx + rad_p * cos(ang))
                    py = int(base_by - size * 0.055 + rad_p * sin(ang))
                    if 1 <= px < size - 2 and 1 <= py < ground - 1:
                        key = "W" if pt < 0.48 else "p"
                        dst[px, py] = ord(key)
                        if size >= 72 and pt < 0.65:
                            dst[px + 1, py] = ord("P")

        # 头部沉入液面时，使粉白蝴蝶结与丁香小花浮于液面。
        bow_show = smooth((melt - 0.50) / 0.20)
        if bow_show > 0.30:
            bob = int(round(sin(tau * phase) * (1.2 if size >= 48 else 0.0)))
            bow_pat = _PUDDLE_BOW_LARGE if size >= 72 else (_PUDDLE_BOW_MEDIUM if size >= 40 else _PUDDLE_BOW_SMALL)
            bow_x = int(cx - rx * (0.28 + 0.08 * (1.0 - bow_show)))
            bow_y = int(cy - ry * 0.66 - size * 0.04 * (1.0 - bow_show)) + bob
            _stamp_indexed(dst, bow_x, bow_y, bow_pat, size, ground)
            if size >= 50:
                ry_bow = min(ground - 1, bow_y + len(bow_pat) // 2 + 1)
                for bx in range(max(2, bow_x - 6), min(size - 2, bow_x + 7)):
                    if dst[bx, ry_bow] in (ord("p"), ord("P"), ord("h"), ord("l")) and (bx - bow_x) % 3 != 0:
                        dst[bx, ry_bow] = ord("W")
            if size >= 48 and bow_show > 0.60:
                lilac_pat = _PUDDLE_LILAC_LARGE if size >= 75 else _PUDDLE_LILAC_MEDIUM
                lx = int(cx + rx * 0.14)
                ly = int(cy - ry * 0.18) - bob
                _stamp_indexed(dst, lx, ly, lilac_pat, size, ground)

        # 完全液化后在液面上方绘制上升的淡粉白细雾，衔接液面与上方留白。
        if pool_t > 0.72 and size >= 44:
            vapor = _WATER_VAPOR_LARGE if size >= 72 else _WATER_VAPOR_MEDIUM
            for side in (-1, 1):
                vp = (phase + (0.0 if side < 0 else 0.5)) % 1.0
                if vp < 0.78:
                    vx = int(cx + side * rx * 0.52 + sin(tau * vp) * size * 0.025)
                    vy = int(water_top - size * (0.06 + 0.18 * vp))
                    _stamp_indexed(dst, vx, vy, vapor, size, ground)

    if abs(angle) > 0.25 and body_vis > 0.1:
        out = out.rotate(
            angle * body_vis,
            resample=Image.Resampling.NEAREST,
            center=(cx, float(ground)),
            fillcolor=0,
        )
    return out


def _draw_melt_drops(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = face.eye_phase
    melt = min(1.0, max(0.0, face.squash / 0.30))
    # 角色下沉液化后，液面气泡与细雾会替代顶部水滴与蒸气，避免画布上方出现悬空滴落物。
    if melt >= 0.34 and not pose.gesture and pose.action == "idle" and pose.head == 0:
        return
    if size < 40:
        drop = (".p.", "pWp", "ppp")
        puff = ("xW", "pP")
    elif size < 70:
        drop = ("..p..", ".pWp.", "pWWPp", "pPPpp", ".ppp.")
        puff = (".xx.", "xWWp", ".pP.")
    else:
        drop = (
            "...p...",
            "..pWp..",
            ".pWWPp.",
            "pWWPPpp",
            "pWPPPpp",
            "pPPPPpp",
            ".ppppp.",
        )
        puff = ("..xxx..", ".xWWWhx", "xWWhPPx", ".ppPPp.")
    margin = grid.at(1, 2, 4)
    steam_base = 0.20 + 0.14 * melt
    for side in (0, 1):
        sp = (p + 0.5 * side) % 1.0
        if sp < 0.86:
            sway = pixel(sin(tau * sp) * size * 0.025)
            col = margin + sway if not side else size - len(puff[0]) - margin + sway
            row = pixel(size * (steam_base - 0.15 * sp))
            _outlined_stamp(ink, col, row, puff, size, max_row)
    travel = max(1, grid.at(2, 6, 14))
    drop_base = pixel(size * (0.22 + 0.14 * melt))
    for side in (0, 1):
        dp = (p + 0.35 + 0.5 * side) % 1.0
        col = grid.at(2, 4, 8) if not side else size - len(drop[0]) - grid.at(2, 4, 8)
        row = pixel(drop_base + dp * travel)
        _outlined_stamp(ink, col, row, drop, size, max_row)


def _draw_twirl_ribbon(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    p = face.eye_phase
    swap = int(p * 4) % 2
    if size < 40:
        pink_arc = ("..p", ".Wp", "rp.")
        lilac_arc = ("v..", "Wl.", ".Vv")
    elif size < 70:
        pink_arc = ("...pp", "..pWp", ".pWr.", "rr...")
        lilac_arc = ("vv...", ".lWv.", "..lVv", "...VV")
    else:
        pink_arc = (
            ".....ppp..",
            "...ppWWpp.",
            "..pWpr..r.",
            ".pWrr.....",
            "pWr.......",
            "rr........",
        )
        lilac_arc = (
            "..vvv.....",
            ".vvWWlv...",
            ".v..lWvV..",
            ".....lVVV.",
            ".......vVV",
            "........VV",
        )
    margin = grid.at(1, 2, 4)
    wave = sin(tau * p)
    left_arc = pink_arc if not swap else _mirror(lilac_arc)
    right_arc = lilac_arc if not swap else _mirror(pink_arc)
    left_row = pixel(size * (0.24 + 0.06 * wave))
    right_row = pixel(size * (0.24 - 0.06 * wave))
    _outlined_stamp(ink, margin, left_row, left_arc, size, max_row)
    if not peek:
        _outlined_stamp(ink, size - len(right_arc[0]) - margin, right_row, right_arc, size, max_row)
    for idx, side in enumerate((-1, 1)):
        if peek and side > 0:
            continue
        sp = (p + 0.5 * idx) % 1.0
        col = pixel(grid.axis2 * (0.5 + side * (0.38 + 0.04 * sin(tau * sp))))
        row = pixel(size * (0.14 - 0.06 * cos(tau * sp)))
        radius = max(1, pixel(size * (0.036 if (idx + swap) % 2 == 0 else 0.024)))
        _safe_spark(ink, col, row, radius, size, max_row)
    if size >= 48:
        hem_margin = grid.at(6, 14, 28)
        safe_bottom = grid.ground - 1
        lower_row = pixel(size * (0.64 - 0.04 * wave))
        _outlined_side_stamp(ink, margin, lower_row, lilac_arc, size, 0, hem_margin - 1, safe_bottom)
        if not peek:
            _outlined_side_stamp(
                ink,
                size - len(pink_arc[0]) - margin,
                pixel(size * (0.64 + 0.04 * wave)),
                pink_arc,
                size,
                size - hem_margin,
                size - 1,
                safe_bottom,
            )


def _draw_curtsy_petals(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    p = face.eye_phase
    if size < 40:
        pink = (("pW", "r."), ("rp", ".W"))
        lilac = (("vW", "V."), ("Vl", ".v"))
    elif size < 70:
        pink = ((".pp", "pWp", "r.."), ("..p", ".pW", "r.."))
        lilac = ((".vv", "vWl", "V.."), ("..v", ".vW", "V.."))
    else:
        pink = (("..pp", ".pWp", "pPr.", "r..."), ("..p.", ".pW.", ".pr.", "..r."))
        lilac = (("..vv", ".vWl", "vlV.", "V..."), ("..v.", ".vW.", ".lV.", "..V."))
    margin = grid.at(1, 2, 4)
    for idx in range(3 if size < 40 else 4):
        pp = (p + idx * 0.25) % 1.0
        side = idx % 2
        if peek and side == 1:
            side = 0
        glyph = (pink if idx % 2 == 0 else lilac)[int(pp * 4) % 2]
        sway = pixel(sin(tau * pp + idx) * size * 0.03)
        base_col = (
            margin + idx * grid.at(1, 2, 3) if side == 0 else size - len(glyph[0]) - margin - idx * grid.at(0, 1, 2)
        )
        row = pixel(size * (0.06 + 0.26 * pp))
        _outlined_stamp(ink, base_col + sway, row, glyph, size, max_row)
    for idx, side in enumerate((-1, 1)):
        if peek and side > 0:
            continue
        twinkle = int((p + 0.5 * idx) * 4) % 2
        col = pixel(grid.axis2 * (0.5 + side * 0.39))
        row = pixel(size * (0.14 + 0.03 * sin(tau * (p + 0.5 * idx))))
        _safe_spark(ink, col, row, max(1, pixel(size * (0.036 if twinkle else 0.022))), size, max_row)
    if size >= 48:
        hem_margin = grid.at(6, 14, 28)
        safe_bottom = grid.ground - 1
        for side in (0, 1):
            if peek and side == 1:
                continue
            pp = (p + 0.35 + 0.5 * side) % 1.0
            glyph = (pink if side == 0 else lilac)[int(pp * 4) % 2]
            row = pixel(size * (0.58 + 0.22 * pp))
            if side == 0:
                _outlined_side_stamp(ink, margin, row, glyph, size, 0, hem_margin - 1, safe_bottom)
            else:
                _outlined_side_stamp(
                    ink,
                    size - len(glyph[0]) - margin,
                    row,
                    glyph,
                    size,
                    size - hem_margin,
                    size - 1,
                    safe_bottom,
                )


_KINETIC_ACCENTS: dict[str, Callable] = {
    "stare_spark": _draw_stare_spark,
    "melt_drops": _draw_melt_drops,
    "twirl_ribbon": _draw_twirl_ribbon,
    "curtsy_petals": _draw_curtsy_petals,
}


def draw_kinetic_accent(ink, grid, pose) -> bool:
    """绘制 4 个强形变动态表情的专属装饰特效。

    :param ink: 目标像素画布。
    :param grid: 角色尺寸布局。
    :param pose: 当前帧姿态。
    :return: 特效名称属于该模块时返回 ``True``，否则返回 ``False``。
    """
    face = pose.face
    handler = _KINETIC_ACCENTS.get(face.accent)
    if handler is None:
        return False
    if face.accent_level > 0.25:
        handler(ink, grid, pose, max(2, grid.chin - 2))
    return True
