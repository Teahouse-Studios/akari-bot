from collections.abc import Callable
from dataclasses import replace
from math import cos, sin, tau

from pixel_actor.face import smooth
from pixel_actor.layout import pixel
from pixel_actor.model import Face

EXPRESSIONS_ACTIVE: dict[str, Face] = {
    "wave": Face(
        0.08,
        0.08,
        1.0,
        blush=0.65,
        smile=1.0,
        jaw=0.55,
        lean=-0.25,
        lift=0.25,
        accent="wave_arcs",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=36.8,
        arm_ly=69.5,
        arm_rx=73.5,
        arm_ry=49.5,
        arm_fold="left",
    ),
    "clap": Face(
        0.08,
        0.08,
        1.0,
        blush=0.82,
        smile=1.0,
        jaw=0.72,
        lift=0.35,
        accent="clap_burst",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=46.5,
        arm_ly=60.5,
        arm_rx=53.5,
        arm_ry=60.5,
        arm_fold="in",
    ),
    "determined": Face(
        0.95,
        0.95,
        brow=-0.65,
        blush=0.75,
        smile=1.0,
        jaw=0.72,
        lift=0.55,
        eye_style="fire",
        accent="fire_aura",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=28.0,
        arm_ly=49.2,
        arm_rx=72.0,
        arm_ry=49.2,
        arm_fold="",
    ),
    "eager": Face(
        1.18,
        1.18,
        brow=0.45,
        blush=0.75,
        smile=1.0,
        jaw=0.58,
        lift=0.3,
        eye_style="spark",
        accent="eager_stars",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=42.5,
        arm_ly=59.0,
        arm_rx=57.5,
        arm_ry=62.5,
        arm_fold="in",
    ),
    "munch": Face(
        0.08,
        0.08,
        1.0,
        blush=0.85,
        smile=1.0,
        jaw=0.25,
        lift=0.2,
        mouth_style="chew",
        accent="munch_happy",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=42.0,
        arm_ly=64.0,
        arm_rx=58.0,
        arm_ry=64.0,
        arm_fold="in",
        arm_prop="cake",
    ),
    "brainstorm": Face(
        0.88,
        0.88,
        brow=0.35,
        gaze=0.6,
        down=-0.25,
        blush=0.25,
        smile=0.1,
        jaw=0.18,
        lean=0.35,
        accent="brainstorm_gears",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=32.0,
        arm_ly=59.5,
        arm_rx=60.5,
        arm_ry=57.0,
        arm_fold="right",
    ),
    "preen": Face(
        0.0,
        1.0,
        1.0,
        blush=0.72,
        smile=1.0,
        lean=-0.45,
        lift=0.25,
        mouth_style="cat",
        accent="bow_glint",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=36.8,
        arm_ly=69.5,
        arm_rx=71.5,
        arm_ry=55.5,
        arm_fold="left",
    ),
}

DURATIONS_ACTIVE: dict[str, int] = {
    "wave": 140,
    "clap": 120,
    "determined": 120,
    "eager": 120,
    "munch": 160,
    "brainstorm": 120,
    "preen": 150,
}

NO_BLINK_ACTIVE: frozenset[str] = frozenset(
    (
        "wave",
        "clap",
        "determined",
        "eager",
        "munch",
        "preen",
    )
)

SCENE_DURATIONS_ACTIVE: dict[str, int] = {
    "wave": 2080,
    "clap": 2080,
    "determined": 2240,
    "eager": 2080,
    "munch": 2400,
    "brainstorm": 2800,
    "preen": 2240,
}

EXPRESSION_MOMENTS_ACTIVE: dict[str, int] = {
    "wave": 520,
    "clap": 400,
    "determined": 760,
    "eager": 420,
    "munch": 560,
    "brainstorm": 640,
    "preen": 1400,
}


def _tail(elapsed: int, hold: int, fade: int = 240) -> float:
    return 1.0 - smooth((elapsed - (hold - fade)) / fade)


def _safe_scale(scale: float, squash: float, body_angle: float, head_angle: float) -> float:
    # 结合倾角造成的头顶蝴蝶结抬升，约束纵向缩放系数，使人物本体始终预留足够的顶部边距。
    bow_lift = 0.0028 * max(0.0, -(body_angle + head_angle))
    tilt_extra = 0.0008 * max(0.0, body_angle + head_angle)
    cap = (1.0 - bow_lift - tilt_extra) / max(0.85, 1.0 - squash * 0.88)
    return max(0.97, min(1.02, min(scale, cap)))


def animate_active(name: str, target: Face, elapsed: int, side: str = "right") -> Face | None:
    """计算 7 个动态表情在指定时刻的面部、双臂与形变状态。

    :param name: 表情名称。
    :param target: 对应表情的基础面部定义。
    :param elapsed: 表情开始后经过的毫秒数。
    :param side: 方向标识，默认 ``"right"``。
    :return: 更新后的 ``Face``，名称不在动态表情集合内时返回 ``None``。
    """
    t = max(0, elapsed)
    if name == "wave":
        env = _tail(t, 1640)
        enter = smooth(t / 220)
        phase = (t % 420) / 420
        sway = sin(tau * phase)
        bounce = (1 - cos(2 * tau * phase)) / 2
        # 右臂围绕右肩 (62.0, 60.6) 高举并沿弧线摆动，摆动半径的取值范围为 15.4 到 16.2。
        theta = -0.78 + 0.36 * sway
        radius = 15.4 + 0.8 * (sway + 1.0) / 2
        arm_rx = 62.0 + radius * cos(theta)
        arm_ry = 60.6 + radius * sin(theta)
        sq = (0.02 - 0.032 * bounce) * enter * env
        b_ang = 3.0 * sway * enter * env
        h_ang = 4.0 * sway * enter * env
        raw_scale = 1.0 + 0.01 * enter * env
        scale = _safe_scale(raw_scale, sq, b_ang, h_ang)
        return replace(
            target,
            lean=-0.22 + 0.22 * sway,
            lift=-0.26 + 0.14 * bounce,
            jaw=0.48 + 0.18 * bounce,
            blush=0.62 + 0.12 * bounce,
            eye_phase=phase,
            arm_lx=36.8 + 0.5 * sway,
            arm_ly=69.5 - 0.6 * bounce,
            arm_rx=arm_rx,
            arm_ry=arm_ry,
            arm_fold="left",
            body_scale=scale,
            body_angle=b_ang,
            head_angle=h_ang,
            squash=sq,
        )
    if name == "clap":
        env = _tail(t, 1640)
        enter = smooth(t / 160)
        period = 360
        phase = (t % period) / period
        beat_sign = 1.0 if (t // period) % 2 == 0 else -1.0
        sway = sin(tau * t / (period * 2))
        if phase < 0.22:
            impact = sin(tau * phase / 0.44)
            lx = 46.5
            rx = 53.5
            ly = ry = 60.5 - 0.5 * impact
            lift = -0.14 + 0.10 * impact
            jaw = 0.78 + 0.10 * impact
            blush = 0.88
            fold = "in"
            sq = 0.038 - 0.008 * smooth(phase / 0.22)
        elif phase < 0.56:
            u = smooth((phase - 0.22) / 0.34)
            arc = sin(tau * u / 2)
            lx = 46.5 - 15.0 * u
            rx = 53.5 + 15.0 * u
            ly = ry = 60.5 - 0.3 * u + 1.0 * arc
            lift = -0.14 - 0.18 * u
            jaw = 0.78 - 0.23 * u
            blush = 0.88 - 0.10 * u
            fold = "in" if u < 0.4 else ""
            sq = 0.030 - 0.045 * u
        elif phase < 0.72:
            lx = 31.5
            rx = 68.5
            ly = ry = 60.2
            lift = -0.32
            jaw = 0.55
            blush = 0.78
            fold = ""
            sq = -0.015
        else:
            v = ((phase - 0.72) / 0.28) ** 2
            lx = 31.5 + 15.0 * v
            rx = 68.5 - 15.0 * v
            ly = ry = 60.2 + 0.3 * v
            lift = -0.32 + 0.18 * v
            jaw = 0.55 + 0.23 * v
            blush = 0.78 + 0.10 * v
            fold = "in" if v > 0.4 else ""
            sq = -0.015 + 0.053 * v
        sq_out = sq * enter * env
        b_ang = 2.5 * sway * enter * env
        h_ang = 4.0 * sway * enter * env
        raw_scale = 1.0 + 0.01 * enter * env
        scale = _safe_scale(raw_scale, sq_out, b_ang, h_ang)
        return replace(
            target,
            lean=0.18 * sway + 0.05 * beat_sign,
            lift=lift,
            jaw=jaw,
            blush=blush,
            eye_phase=phase,
            arm_lx=lx,
            arm_ly=ly,
            arm_rx=rx,
            arm_ry=ry,
            arm_fold=fold,
            body_scale=scale,
            body_angle=b_ang,
            head_angle=h_ang,
            squash=sq_out,
        )
    if name == "determined":
        env = _tail(t, 1800)
        if t < 420:
            charge = smooth(t / 260)
            shiver = 0.55 * sin(tau * t / 90) if t >= 220 else 0.0
            return replace(
                target,
                right=0.84,
                left=0.84,
                brow=-0.65,
                blush=0.45 + 0.15 * charge,
                smile=0.65,
                jaw=0.12,
                lift=-0.42 * charge,
                lean=0.0,
                eye_style="fire",
                accent_level=0.35 + 0.35 * charge,
                eye_phase=(t % 320) / 320,
                arm_lx=42.5 + shiver,
                arm_ly=64.0,
                arm_rx=57.5 - shiver,
                arm_ry=64.0,
                arm_fold="in",
                body_scale=1.0 - 0.02 * charge,
                body_angle=2.0 * charge,
                head_angle=3.0 * charge,
                squash=0.045 * charge,
            )
        if t < 620:
            p = (t - 420) / 200
            burst = smooth(p)
            overshoot = sin(tau * p / 2)
            openness = 0.84 + 0.14 * burst
            sq = 0.045 - 0.060 * burst
            b_ang = 2.0 - 5.2 * burst
            h_ang = 3.0 - 7.2 * burst
            scale = _safe_scale(0.98 + 0.02 * burst, sq, b_ang, h_ang)
            return replace(
                target,
                right=openness,
                left=openness,
                brow=-0.65,
                blush=0.60 + 0.18 * burst,
                smile=1.0,
                jaw=0.12 + 0.62 * burst + 0.12 * overshoot,
                lift=-0.42 + 0.06 * burst,
                eye_style="fire",
                accent_level=1.0,
                eye_phase=((t - 420) % 360) / 360,
                arm_lx=42.5 - 14.5 * burst - 0.7 * overshoot,
                arm_ly=64.0 - 14.8 * burst - 0.8 * overshoot,
                arm_rx=57.5 + 14.5 * burst + 0.7 * overshoot,
                arm_ry=64.0 - 14.8 * burst - 0.8 * overshoot,
                arm_fold="in" if p < 0.25 else "",
                body_scale=scale,
                body_angle=b_ang,
                head_angle=h_ang,
                squash=sq,
            )
        hold_t = t - 620
        beat = (1 - cos(tau * hold_t / 480)) / 2
        tremor = 0.04 * sin(tau * hold_t / 140)
        sq = (-0.015 - 0.003 * beat) * env
        b_ang = (-3.2 - 0.5 * beat) * env
        h_ang = (-4.2 - 0.5 * beat) * env
        scale = _safe_scale(1.0 + 0.01 * env, sq, b_ang, h_ang)
        return replace(
            target,
            right=0.98,
            left=0.98,
            brow=-0.65,
            blush=0.74 + 0.10 * beat,
            smile=1.0,
            jaw=0.68 + 0.14 * beat,
            lift=(-0.36 + 0.04 * beat + tremor) * env,
            eye_style="fire",
            accent_level=1.0,
            eye_phase=((t - 420) % 360) / 360,
            arm_lx=28.0 - 0.6 * beat,
            arm_ly=49.2 - 1.2 * beat,
            arm_rx=72.0 + 0.6 * beat,
            arm_ry=49.2 - 1.2 * beat,
            arm_fold="",
            body_scale=scale,
            body_angle=b_ang,
            head_angle=h_ang,
            squash=sq,
        )
    if name == "eager":
        env = _tail(t, 1640)
        enter = smooth(t / 200)
        hop = (1 - cos(tau * t / 280)) / 2
        rub_sin = sin(tau * t / 240)
        rub_cos = cos(tau * t / 240)
        tilt = sin(tau * t / 560)
        sq = (0.025 - 0.040 * hop) * enter * env
        b_ang = 2.0 * tilt * enter * env
        h_ang = 3.5 * tilt * enter * env
        raw_scale = 1.0 + (0.010 * enter + 0.005 * hop) * env
        scale = _safe_scale(raw_scale, sq, b_ang, h_ang)
        return replace(
            target,
            lift=-0.30 + 0.14 * hop,
            lean=0.20 * tilt,
            jaw=0.50 + 0.22 * hop,
            blush=0.72 + 0.14 * hop,
            eye_phase=(t % 320) / 320,
            arm_lx=42.5 + 1.8 * rub_sin,
            arm_ly=60.5 - 2.8 * rub_cos,
            arm_rx=57.5 - 1.8 * rub_sin,
            arm_ry=60.5 + 2.8 * rub_cos,
            arm_fold="in",
            body_scale=scale,
            body_angle=b_ang,
            head_angle=h_ang,
            squash=sq,
        )
    if name == "munch":
        env = _tail(t, 1960)
        if t < 360:
            if t < 200:
                reach = smooth(t / 180)
                return replace(
                    target,
                    right=0.94,
                    left=0.94,
                    curve=0.0,
                    down=0.62 * reach,
                    blush=0.52 + 0.18 * reach,
                    smile=0.75,
                    jaw=0.45 + 0.38 * reach,
                    lift=-0.16 * reach,
                    lean=0.0,
                    mouth_style="",
                    accent_level=0.0,
                    eye_phase=(t % 400) / 400,
                    arm_lx=42.0,
                    arm_ly=64.0 - 3.2 * reach,
                    arm_rx=58.0,
                    arm_ry=64.0 - 3.2 * reach,
                    arm_fold="in",
                    arm_prop="cake",
                    body_scale=1.0 - 0.012 * reach,
                    body_angle=1.5 * reach,
                    head_angle=2.5 * reach,
                    squash=-0.010 * reach,
                )
            bite = smooth((t - 200) / 160)
            return replace(
                target,
                right=0.94 * (1 - bite) + 0.08 * bite,
                left=0.94 * (1 - bite) + 0.08 * bite,
                curve=bite,
                down=0.62 * (1 - bite),
                blush=0.70 + 0.15 * bite,
                smile=0.75 + 0.25 * bite,
                jaw=0.83 * (1 - bite) + 0.25 * bite,
                lift=-0.16 - 0.14 * bite,
                mouth_style="chew" if bite >= 0.45 else "",
                accent_level=bite,
                eye_phase=(t % 400) / 400,
                arm_lx=42.0,
                arm_ly=60.8 + 3.0 * bite,
                arm_rx=58.0,
                arm_ry=60.8 + 3.0 * bite,
                arm_fold="in",
                arm_prop="cake",
                body_scale=0.988 + 0.022 * bite,
                body_angle=1.5 * (1 - bite),
                head_angle=2.5 * (1 - bite),
                squash=-0.010 + 0.045 * bite,
            )
        chew_t = t - 360
        chew_phase = (chew_t % 400) / 400
        sway = sin(tau * chew_t / 800)
        bob = (1 - cos(tau * chew_t / 400)) / 2
        sq = (0.035 - 0.045 * bob) * env
        b_ang = 3.0 * sway * env
        h_ang = 4.5 * sway * env
        scale = _safe_scale(1.0 + 0.012 * env, sq, b_ang, h_ang)
        return replace(
            target,
            right=0.08,
            left=0.08,
            curve=1.0,
            blush=0.82 + 0.12 * bob,
            smile=1.0,
            jaw=0.22 + 0.12 * bob,
            lean=0.35 * sway,
            lift=-0.30 + 0.12 * bob,
            mouth_style="chew",
            accent_level=1.0,
            eye_phase=chew_phase,
            arm_lx=42.0 + 0.6 * sway,
            arm_ly=64.0 - 1.2 * bob,
            arm_rx=58.0 + 0.6 * sway,
            arm_ry=64.0 - 1.2 * bob,
            arm_fold="in",
            arm_prop="cake",
            body_scale=scale,
            body_angle=b_ang,
            head_angle=h_ang,
            squash=sq,
        )
    if name == "brainstorm":
        env = _tail(t, 2360)
        if t < 1720:
            intro = smooth(t / 220)
            progress = t / 1720
            gaze = 0.9 * sin(tau * t / 440)
            wave_a = sin(tau * t / 480)
            wave_b = cos(tau * t / 480)
            arm_lx = 36.5 + 7.0 * wave_a
            arm_ly = 60.0 - 5.2 * wave_b
            arm_rx = 63.5 + 7.0 * wave_a
            arm_ry = 60.0 + 5.2 * wave_b
            fold = "left" if arm_lx > 38.5 else "right" if arm_rx < 61.5 else ""
            gear_spin = (t / 320 + 1.4 * progress * progress) % 1.0
            return replace(
                target,
                right=0.88,
                left=0.88,
                brow=0.35 + 0.12 * abs(sin(tau * t / 440)),
                gaze=gaze,
                down=-0.25,
                blush=0.25 + 0.15 * progress,
                smile=0.1,
                jaw=0.14 + 0.12 * abs(sin(tau * t / 340)),
                lean=0.30 * cos(tau * t / 680),
                lift=-0.18 + 0.12 * sin(tau * t / 340),
                eye_style="",
                accent_level=1.0,
                eye_phase=gear_spin,
                arm_lx=arm_lx,
                arm_ly=arm_ly,
                arm_rx=arm_rx,
                arm_ry=arm_ry,
                arm_fold=fold,
                body_scale=1.0 - 0.018 * intro,
                body_angle=(3.2 + 0.8 * cos(tau * t / 680)) * intro,
                head_angle=(6.5 + 1.0 * sin(tau * t / 480)) * intro,
                squash=(0.028 + 0.014 * abs(wave_a)) * intro,
            )
        ding_t = t - 1720
        snap = smooth(ding_t / 160)
        hop = sin(tau * min(1.0, ding_t / 220) / 2)
        pulse = (1 - cos(tau * max(0, ding_t - 180) / 480)) / 2
        end_a = sin(tau * 1720 / 480)
        end_b = cos(tau * 1720 / 480)
        start_lx = 36.5 + 7.0 * end_a
        start_ly = 60.0 - 5.2 * end_b
        start_rx = 63.5 + 7.0 * end_a
        start_ry = 60.0 + 5.2 * end_b
        end_sq = 0.028 + 0.014 * abs(end_a)
        if ding_t < 180:
            sq = end_sq + (-0.018 - end_sq) * smooth(ding_t / 180)
        elif ding_t < 360:
            sq = -0.018 + 0.043 * smooth((ding_t - 180) / 180)
        else:
            settle = smooth((ding_t - 360) / 200)
            sq = 0.025 * (1 - settle) - 0.008 * pulse * settle
        start_body_a = 3.2 + 0.8 * cos(tau * 1720 / 680)
        start_head_a = 6.5 + 1.0 * end_a
        sq_out = sq * env
        b_ang = (start_body_a * (1 - snap) - 2.2 * snap) * env
        h_ang = (start_head_a * (1 - snap) - 3.8 * snap) * env
        scale = _safe_scale(1.0 + 0.015 * snap * env, sq_out, b_ang, h_ang)
        return replace(
            target,
            right=1.15,
            left=1.15,
            brow=0.55,
            gaze=0.0,
            down=0.0,
            blush=0.68,
            smile=1.0,
            jaw=0.72 + 0.10 * hop,
            lean=0.0,
            lift=-0.30 * snap + 0.06 * pulse,
            eye_style="spark",
            accent_level=1.0,
            eye_phase=(ding_t % 360) / 360,
            arm_lx=start_lx + (28.5 - start_lx) * snap - 0.8 * pulse,
            arm_ly=start_ly + (54.0 - start_ly) * snap - 1.5 * pulse,
            arm_rx=start_rx + (71.5 - start_rx) * snap + 0.8 * pulse,
            arm_ry=start_ry + (54.0 - start_ry) * snap - 1.5 * pulse,
            arm_fold="",
            body_scale=scale,
            body_angle=b_ang,
            head_angle=h_ang,
            squash=sq_out,
        )
    if name == "preen":
        env = _tail(t, 1800)
        if t < 1160:
            intro = smooth(t / 200)
            pat = sin(tau * t / 440)
            pat_c = cos(tau * t / 440)
            tilt = sin(tau * t / 760)
            sweep = cos(tau * t / 2320)
            b_ang = -3.5 * sweep * intro
            h_ang = -5.0 * sweep * intro
            sq = (0.018 - 0.026 * abs(pat)) * intro
            scale = _safe_scale(1.0 + 0.01 * intro, sq, b_ang, h_ang)
            return replace(
                target,
                right=0.88,
                left=0.88,
                curve=0.0,
                brow=0.28,
                gaze=-0.38 + 0.32 * tilt,
                down=-0.45,
                blush=0.55,
                smile=1.0,
                jaw=0.25,
                lean=0.30 * tilt,
                lift=-0.26 + 0.08 * abs(pat),
                mouth_style="",
                accent_level=0.52,
                eye_phase=(t % 580) / 580,
                arm_lx=29.5 + 0.8 * pat_c,
                arm_ly=48.6 - 1.9 * max(0.0, pat),
                arm_rx=70.5 - 0.8 * pat_c,
                arm_ry=48.8 - 1.9 * max(0.0, -pat),
                arm_fold="",
                body_scale=scale,
                body_angle=b_ang,
                head_angle=h_ang,
                squash=sq,
            )
        if t < 1360:
            p = smooth((t - 1160) / 200)
            pop = sin(tau * p / 2)
            end_pat = sin(tau * 1160 / 440)
            end_c = cos(tau * 1160 / 440)
            start_lx = 29.5 + 0.8 * end_c
            start_ly = 48.6 - 1.9 * max(0.0, end_pat)
            start_rx = 70.5 - 0.8 * end_c
            start_ry = 48.8 - 1.9 * max(0.0, -end_pat)
            start_sq = 0.018 - 0.026 * abs(end_pat)
            b_ang = 3.5 + 0.5 * p
            h_ang = 5.0 + 0.8 * p
            sq = start_sq * (1 - p) - 0.012 * pop + 0.015 * p
            scale = _safe_scale(1.01 + 0.005 * p, sq, b_ang, h_ang)
            return replace(
                target,
                right=0.88 * (1 - p),
                left=0.88 + 0.12 * p,
                curve=p,
                brow=0.28 * (1 - p),
                gaze=0.0,
                down=-0.45 * (1 - p),
                blush=0.55 + 0.17 * p,
                smile=1.0,
                jaw=0.25 * (1 - p),
                lean=-0.30 * p,
                lift=-0.20,
                mouth_style="cat" if p >= 0.4 else "",
                accent_level=0.52 + 0.48 * p,
                eye_phase=(t - 1160) / 640,
                arm_lx=start_lx + (36.8 - start_lx) * p,
                arm_ly=start_ly + (69.5 - start_ly) * p,
                arm_rx=start_rx + (71.5 - start_rx) * p + 1.0 * pop,
                arm_ry=start_ry + (55.5 - start_ry) * p - 1.5 * pop,
                arm_fold="left" if p >= 0.45 else "",
                body_scale=scale,
                body_angle=b_ang,
                head_angle=h_ang,
                squash=sq,
            )
        hold_t = t - 1360
        pulse = (1 - cos(tau * hold_t / 560)) / 2
        b_ang = (4.0 + 0.3 * pulse) * env
        h_ang = (5.8 + 0.4 * pulse) * env
        sq = (0.015 - 0.023 * pulse) * env
        scale = _safe_scale(1.0 + 0.012 * env, sq, b_ang, h_ang)
        return replace(
            target,
            right=0.0,
            left=1.0,
            curve=1.0,
            blush=0.72 + 0.08 * pulse,
            smile=1.0,
            jaw=0.0,
            lean=-0.30 - 0.05 * pulse,
            lift=-0.18 + 0.06 * pulse,
            mouth_style="cat",
            accent_level=1.0,
            eye_phase=((t - 1160) % 640) / 640,
            arm_lx=36.8,
            arm_ly=69.5 - 0.5 * pulse,
            arm_rx=71.5 + 1.0 * pulse,
            arm_ry=55.5 - 1.5 * pulse,
            arm_fold="left",
            body_scale=scale,
            body_angle=b_ang,
            head_angle=h_ang,
            squash=sq,
        )
    return None


def _spark(ink, column, row, radius):
    for level in range(-radius, radius + 1):
        half = radius if not level else max(0, radius // 2 - abs(level))
        ink.span("O", column - half, column + half, row + level)
        if half:
            ink.span("G", column - half + 1, column + half - 1, row + level)
    ink.span("W", column, column, row)


def _safe_spark(ink, column, row, radius, size, max_row):
    radius = max(1, radius)
    if 2 * radius + 1 > size or 2 * radius + 1 > max_row + 1:
        return
    column = max(radius, min(size - 1 - radius, column))
    row = max(radius, min(max_row - radius, row))
    _spark(ink, column, row, radius)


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


def _recolor(pattern, mapping):
    table = str.maketrans(mapping)
    return tuple(line.translate(table) for line in pattern)


def _mirror(pattern):
    return tuple(line[::-1] for line in pattern)


def _gear_pattern(size, rotated, bright=False):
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
    if bright:
        return _recolor(pattern, {"V": "G", "v": "W"})
    return pattern


def _mini_gear_pattern(size, rotated, bright=False):
    if size < 40:
        pattern = ("U.U", ".G.", "U.U") if rotated else (".U.", "UGU", ".U.")
    elif size < 70:
        pattern = (
            ("U...U", ".VGV.", ".GWG.", ".VGV.", "U...U") if rotated else ("..U..", ".VGV.", "UGWGU", ".VGV.", "..U..")
        )
    else:
        pattern = (
            (".U...U.", ".UVGVU.", "UVGWVVU", ".GWWWG.", "UVVWGVU", ".UVGVU.", ".U...U.")
            if rotated
            else ("...U...", ".UVGVU.", ".VGWVV.", "UGWWWGU", ".VVWGV.", ".UVGVU.", "...U...")
        )
    if bright:
        return _recolor(pattern, {"V": "G", "v": "W"})
    return pattern


def _draw_wave_arcs(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    sway = sin(tau * face.eye_phase)
    flash = sway >= 0
    if size < 40:
        arcs = (".G..", "p.G.", ".W.G", ".W.O", "p.G.") if flash else (".p..", "G.p.", ".W.W", ".O.W", "G.p.")
    elif size < 70:
        arcs = (
            (
                "..GG....",
                ".p..OG..",
                "..W..OG.",
                "..W...G.",
                "..W...WG",
                "..W...G.",
                "..W..OG.",
                ".p..OG..",
            )
            if flash
            else (
                "..pp....",
                ".G..pW..",
                "..W..pW.",
                "..O...W.",
                "..G...WW",
                "..O...W.",
                "..W..pW.",
                ".G..pW..",
            )
        )
    else:
        arcs = (
            (
                "...GGG.....",
                "..p...OG...",
                "...W...OG..",
                "...WW...GG.",
                "....W....GW",
                "....WW...GW",
                "....WW...GW",
                "....W....GW",
                "...WW...GG.",
                "...W...OG..",
                "..p...OG...",
            )
            if flash
            else (
                "...ppp.....",
                "..G...pW...",
                "...W...pW..",
                "...GW...WW.",
                "....G....WW",
                "....GW...WW",
                "....GW...WW",
                "....G....WW",
                "...GW...WW.",
                "...W...pW..",
                "..G...pW...",
            )
        )
    if peek:
        arcs = _mirror(arcs)
    drift = pixel(sway * size * 0.025)
    margin = grid.at(1, 2, 4)
    col = margin - drift if peek else size - len(arcs[0]) - margin + drift
    top = pixel(size * 0.29) - pixel(sway * size * 0.025)
    _outlined_stamp(ink, col, top, arcs, size, max_row)
    spark_col = grid.at(3, 7, 13) if peek else size - grid.at(3, 7, 13)
    spark_row = grid.at(2, 6, 13) + (0 if flash else grid.at(1, 2, 3))
    radius = max(1, pixel(size * (0.038 if flash else 0.024)))
    _safe_spark(ink, spark_col, spark_row, radius, size, max_row)
    if size >= 70:
        sub_col = spark_col + (7 if peek else -7)
        sub_row = min(max_row - 3, top + len(arcs) + 2)
        _safe_spark(ink, sub_col, sub_row, 2 if not flash else 1, size, max_row)


def _draw_clap_burst(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    phase = face.eye_phase
    beat = (pose.time_ms // 360) % 2
    if phase < 0.52:
        burst_p = phase / 0.52
        ease = 1 - (1 - burst_p) ** 2
        radius = max(1, pixel(size * (0.048 - 0.024 * burst_p)))
        spread = pixel(size * 0.035 * ease)
        rise = pixel(size * 0.055 * ease)
        for side in (-1, 1):
            col = pixel(grid.axis2 * (0.5 + side * 0.37)) + side * spread
            row = pixel(size * 0.14) - rise
            _safe_spark(ink, col, row, radius, size, max_row)
        if size >= 45 and phase < 0.34:
            ray_l = ("G..", ".W.", "..O") if size >= 70 else ("G.", ".W")
            ray_r = _mirror(ray_l)
            _outlined_stamp(ink, grid.at(2, 3, 7), grid.at(1, 2, 5), ray_l, size, max_row)
            _outlined_stamp(
                ink,
                size - len(ray_r[0]) - grid.at(2, 3, 7),
                grid.at(1, 2, 5),
                ray_r,
                size,
                max_row,
            )
    else:
        mote_p = (phase - 0.52) / 0.48
        for side in (-1, 1):
            col = pixel(grid.axis2 * (0.5 + side * 0.39))
            row = pixel(size * (0.14 - 0.06 * mote_p))
            _clamp_stamp(ink, col, row, ("G", "W") if size >= 50 else ("G",), size, max_row, pad=1)
    if size < 40:
        notes = ((".pp", ".p.", "pp.", "pp."),)
    elif size < 70:
        notes = (
            ("..vvv", "..v.v", "..v..", "vvv..", "vvv.."),
            ("..ppp", "..p.p", "..p..", "ppp..", "ppp.."),
        )
    else:
        notes = (
            ("..VVvv", "..Vllv", "..V..v", "..V...", "VVV...", "VlV...", "VVV..."),
            ("..rrpp", "..rWWp", "..r..p", "..r...", "rrr...", "rpr...", "rrr..."),
        )
    margin = grid.at(1, 2, 4)
    for index, glyph in enumerate(notes):
        side = (index + beat) % 2
        if len(notes) == 1:
            side = 0 if pose.gesture == "peek" else 1
        hop = abs(sin(tau * (phase + 0.25 * index)))
        col = margin if not side else size - len(glyph[0]) - margin
        row = pixel(size * (0.31 - 0.09 * hop))
        _outlined_stamp(ink, col, row, glyph, size, max_row)


def _draw_fire_aura(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    full = face.accent_level >= 0.75
    step = int(face.eye_phase * 3) % 3
    if size < 40:
        small_flames = (
            (".G.", "OGW", "OGr"),
            ("G..", "OGW", "rGO"),
            ("..G", "WGO", "OGr"),
        )
        big_flames = (
            (".G.", "OG.", "OGW", "GWG", "OGr"),
            ("..G", ".OG", "WGW", "OGG", "rGO"),
            ("G.G", "OGO", "GWG", "OGG", "rOr"),
        )
    elif size < 70:
        small_flames = (
            ("..G..", ".OGW.", "OGWWG", "OOGGO", ".rOr."),
            (".G...", "OGW..", "OGWWG", "OOGGO", ".rOr."),
            ("...G.", "..WGO", "GWWGO", "OOGGO", ".rOr."),
        )
        big_flames = (
            ("...G...", "..OG...", ".OGWG..", "OGWWGO.", "OGWWGOG", "OOGWGO.", ".rOGOr.", "..rOr.."),
            ("..G....", ".OG..G.", ".OGWGO.", "OGWWGO.", "rGWWGO.", "OOGGGO.", ".rOGOr.", "..rOr.."),
            (".G..G..", ".OGOGO.", "OGWWWGO", "OGWWWGO", "OOGWGOO", "rOGGGOr", ".rOGOr.", "..rOr.."),
        )
    else:
        small_flames = (
            ("...G...", "..OGW..", ".OGWWG.", "OGWWWGO", "OOGWGOO", ".rOGOr.", "..rrr.."),
            ("..G....", ".OGW...", ".OGWWG.", "OGWWWGO", "OOGWGOO", ".rOGOr.", "..rrr.."),
            ("....G..", "...WGO.", ".GWWGO.", "OGWWWGO", "OOGWGOO", ".rOGOr.", "..rrr.."),
        )
        big_flames = (
            (
                ".....G...",
                "....OG...",
                "...OGG...",
                "..OGWG.G.",
                "..OGWWGO.",
                ".OGWWWGO.",
                ".OGWWWWGO",
                "OOGWWWGOO",
                "OOGGWWGOO",
                ".rOGGGGO.",
                ".rOGGGOr.",
                "..rOOOr..",
                "...rrr...",
            ),
            (
                "...G.....",
                "...GO....",
                "..GWG..G.",
                "..GWG.GO.",
                ".OGWWGGO.",
                ".OGWWWGO.",
                "OGWWWWGO.",
                "OOGWWWGOO",
                "OOGWWGGOO",
                ".rOGGGGO.",
                ".rOGGGOr.",
                "..rOOOr..",
                "...rrr...",
            ),
            (
                "..G...G..",
                "..OG.GO..",
                ".OGWGWGO.",
                ".OGWWWGO.",
                "OOGWWWGOO",
                "OGWWWWWGO",
                "OOGWWWGOO",
                "OOGGWWGOO",
                ".rOGGGGO.",
                ".rOGGGOr.",
                "..rOGOr..",
                "...rOr...",
                "....r....",
            ),
        )
    bank = big_flames if full else small_flames
    margin = grid.at(1, 2, 4)
    for side in (0, 1):
        glyph = bank[(step + side) % 3]
        if side == 0:
            glyph = _mirror(glyph)
        col = margin if not side else size - len(glyph[0]) - margin
        bob = pixel(sin(tau * (face.eye_phase + 0.5 * side)) * size * 0.025)
        # 火焰悬浮于头部两侧空白区域，避免与双马尾及举起的手臂重叠。
        base_row = pixel(size * (0.20 if full else 0.25)) + bob
        _outlined_stamp(ink, col, base_row, glyph, size, max_row)
    ember_count = 1 if size < 40 else 2
    for side in (0, 1):
        for idx in range(ember_count):
            p = (face.eye_phase + 0.5 * side + 0.45 * idx) % 1.0
            sway = pixel(sin(tau * p + side * 1.7) * size * 0.025)
            ember_col = grid.at(3, 6, 11) + sway if not side else size - grid.at(3, 6, 11) - 1 + sway
            ember_row = pixel(size * (0.20 - 0.16 * p))
            if full and idx == 0 and p < 0.72:
                _safe_spark(ink, ember_col, ember_row, max(1, pixel(size * 0.032)), size, max_row)
            else:
                mote = ("W", "G") if size >= 50 else ("G",)
                _clamp_stamp(ink, ember_col, ember_row, mote, size, max_row, pad=1)


def _draw_eager_stars(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = face.eye_phase
    for side in (-1, 1):
        wave = side * sin(tau * p)
        col = pixel(grid.axis2 * (0.5 + side * 0.41))
        row = pixel(size * (0.22 + 0.06 * wave))
        radius = max(1, pixel(size * (0.038 + 0.012 * wave)))
        _safe_spark(ink, col, row, radius, size, max_row)
    if size < 40:
        alt = int(p * 4) % 2
        dot_col = grid.at(2, 4, 8) if alt else size - grid.at(3, 5, 10)
        _clamp_stamp(ink, dot_col, grid.at(1, 2, 4), ("W",), size, max_row, pad=1)
        return
    if size < 70:
        star_gold = ("..O..", ".GWG.", "OGWGO", ".GWG.", "..O..")
        star_pink = (".p.", "pWp", ".p.")
    else:
        star_gold = (
            "...O...",
            "...G...",
            "..GWG..",
            "OGWWWGO",
            "..GWG..",
            "...G...",
            "...O...",
        )
        star_pink = ("..p..", ".pWp.", "pWWWp", ".pWp.", "..p..")
    for idx, side in enumerate((-1, 1)):
        phase = (p + 0.5 * idx) % 1.0
        glyph = star_gold if phase < 0.55 else star_pink
        col = pixel(grid.axis2 * (0.5 + side * 0.36)) - len(glyph[0]) // 2
        row = pixel(size * (0.06 + 0.04 * cos(tau * phase)))
        _outlined_stamp(ink, col, row, glyph, size, max_row)
    if size >= 70:
        for idx, side in enumerate((-1, 1)):
            twinkle = int((p + 0.25 * idx) * 4) % 2
            col = pixel(grid.axis2 * (0.5 + side * 0.44))
            row = pixel(size * 0.37) + (2 if twinkle else -2)
            _outlined_stamp(ink, col, row, ("G", "W") if twinkle else ("p", "W"), size, max_row)


def _draw_munch_happy(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = (pose.time_ms / 1120) % 1.0
    rot = int(face.eye_phase * 2) % 2
    if size < 40:
        flowers = ((".p.", "pGp", ".p."), ("p.p", ".G.", "p.p"))
        note = (".pp", ".p.", "pp.", "pp.")
    elif size < 70:
        flowers = (
            ("..p..", ".pWp.", "pWGWp", ".pWp.", "..p.."),
            (".p.p.", "pWWWp", ".WGW.", "pWWWp", ".p.p."),
        )
        note = ("..ppp", "..p.p", "..p..", "ppp..", "ppp..")
    else:
        flowers = (
            ("..pWp..", ".pWWWp.", "pWWGWWp", "pWWWWWp", ".pWWWp.", ".pW.Wp.", "..p.p.."),
            (".pW.Wp.", "pWWWWWp", ".pWGWp.", "pWWWWWp", ".pWWWp.", "..pWp..", "...p..."),
        )
        note = ("..rrpp", "..rWWp", "..r..p", "..r...", "rrr...", "rpr...", "rrr...")
    margin = grid.at(1, 2, 4)
    f_glyph = flowers[rot]
    f_sway = pixel(sin(tau * p) * size * 0.025)
    f_col = margin + f_sway
    f_row = pixel(size * (0.21 - 0.10 * abs(sin(tau * p))))
    _outlined_stamp(ink, f_col, f_row, f_glyph, size, max_row)
    n_p = (p + 0.4) % 1.0
    if n_p < 0.88:
        n_sway = pixel(sin(tau * n_p) * size * 0.025)
        n_col = size - len(note[0]) - margin + n_sway
        if pose.gesture == "peek":
            n_col = margin + len(f_glyph[0]) + 2
        n_row = pixel(size * (0.23 - 0.14 * n_p))
        _outlined_stamp(ink, n_col, n_row, note, size, max_row)
    if size >= 45:
        spark_side = 1 if int(pose.time_ms / 800) % 2 == 0 else -1
        if pose.gesture == "peek":
            spark_side = -1
        spark_col = pixel(grid.axis2 * (0.5 + spark_side * 0.37))
        spark_row = grid.at(2, 5, 11)
        _safe_spark(ink, spark_col, spark_row, max(1, pixel(size * 0.030)), size, max_row)
    if size >= 70:
        for idx, side in enumerate((-1, 1)):
            mp = (p + 0.5 * idx) % 1.0
            m_col = pixel(grid.axis2 * (0.5 + side * 0.43))
            m_row = pixel(size * (0.37 - 0.12 * mp))
            _outlined_stamp(ink, m_col, m_row, ("p", "W") if idx == 0 else ("G", "W"), size, max_row)


def _draw_brainstorm_gears(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    ding = face.eye_style == "spark"
    step = int(face.eye_phase * 8) % 2
    margin = grid.at(1, 2, 4)
    main_gear = _gear_pattern(size, bool(step), bright=ding)
    mini_gear = _mini_gear_pattern(size, not bool(step), bright=ding)
    main_col = margin if peek else size - len(main_gear[0]) - margin
    main_row = grid.at(1, 3, 6)
    _outlined_stamp(ink, main_col, main_row, main_gear, size, max_row)
    if size < 40:
        alt_col = size - len(mini_gear[0]) - margin if peek else margin
        _outlined_stamp(ink, alt_col, grid.at(3, 6, 12), mini_gear, size, max_row)
    else:
        meshed_col = main_col + grid.at(0, 3, 5) if peek else main_col - grid.at(0, 3, 5)
        meshed_row = main_row + len(main_gear) - grid.at(0, 2, 2)
        _outlined_stamp(ink, meshed_col, meshed_row, mini_gear, size, max_row)
        left_gear = _mini_gear_pattern(size, bool(step), bright=ding)
        left_col = size - len(left_gear[0]) - margin if peek else margin
        _outlined_stamp(ink, left_col, grid.at(2, 5, 11), left_gear, size, max_row)
    if ding:
        twinkle = int(face.eye_phase * 4) % 2
        burst_r = max(1, pixel(size * (0.052 if twinkle else 0.040)))
        burst_col = main_col + len(main_gear[0]) // 2
        burst_row = max(burst_r, main_row - grid.at(0, 1, 2))
        _safe_spark(ink, burst_col, burst_row, burst_r, size, max_row)
        other_col = pixel(grid.axis2 * (0.85 if peek else 0.15))
        _safe_spark(ink, other_col, grid.at(2, 5, 10), max(1, pixel(size * 0.036)), size, max_row)
        if size >= 70:
            for dx, dy in ((-7, -4), (7, -4), (-7, 6), (7, 6)):
                _clamp_stamp(
                    ink,
                    burst_col + dx,
                    burst_row + dy,
                    ("GW",) if twinkle else ("WG",),
                    size,
                    max_row,
                    pad=1,
                )
        return
    motes = (("GW", "O."), ("vW", "U."), ("uW", "g.")) if size >= 50 else (("G",), ("v",), ("u",))
    count = 2 if size < 40 else 3
    for idx in range(count):
        mp = (face.eye_phase + idx / count) % 1.0
        side = idx % 2
        sway = pixel(sin(tau * mp + idx) * size * 0.02)
        m_col = grid.at(1, 3, 6) + sway if not side else size - grid.at(3, 6, 11) + sway
        m_row = pixel(size * (0.37 - 0.25 * mp))
        if size >= 70:
            _outlined_stamp(ink, m_col, m_row, motes[idx % len(motes)], size, max_row)
        else:
            _clamp_stamp(ink, m_col, m_row, motes[idx % len(motes)], size, max_row, pad=1)


def _draw_bow_glint(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    p = face.eye_phase
    if face.accent_level < 0.7:
        twinkle = int(p * 2) % 2
        col = pixel(size * (0.37 if twinkle else 0.17))
        row = max(2, pixel(size * (0.06 if twinkle else 0.14)))
        _safe_spark(ink, col, row, max(1, pixel(size * 0.028)), size, max_row)
        return
    if size < 40:
        glint_big = (".G.", "GWG", ".G.")
        glint_small = ("W",)
    elif size < 70:
        glint_big = ("..G..", ".GWG.", "GWWWG", ".GWG.", "..G..")
        glint_small = (".G.", "GWG", ".G.")
    else:
        glint_big = (
            "...G...",
            "...W...",
            "..GWG..",
            "GWWWWWG",
            "..GWG..",
            "...W...",
            "...G...",
        )
        glint_small = ("..G..", ".GWG.", "GWWWG", ".GWG.", "..G..")
    anchors = [
        (pixel(size * 0.37), max(2, pixel(size * 0.05))),
        (pixel(size * 0.17), max(2, pixel(size * 0.14))),
        (pixel(size * 0.14), max(3, pixel(size * 0.27))),
    ]
    if not peek:
        anchors.append((pixel(size * 0.85), max(2, pixel(size * 0.19))))
    for idx, (cx, cy) in enumerate(anchors):
        local = (p - idx * 0.22) % 1.0
        if local >= 0.62:
            continue
        strength = sin(tau * local / 1.24)
        if strength < 0.2:
            continue
        glyph = glint_big if strength >= 0.62 else glint_small
        left = cx - len(glyph[0]) // 2
        top = cy - len(glyph) // 2
        if len(glyph[0]) == 1:
            _clamp_stamp(ink, left, top, glyph, size, max_row, pad=1)
        else:
            _outlined_stamp(ink, left, top, glyph, size, max_row)


ACCENTS_ACTIVE: dict[str, Callable] = {
    "wave_arcs": _draw_wave_arcs,
    "clap_burst": _draw_clap_burst,
    "fire_aura": _draw_fire_aura,
    "eager_stars": _draw_eager_stars,
    "munch_happy": _draw_munch_happy,
    "brainstorm_gears": _draw_brainstorm_gears,
    "bow_glint": _draw_bow_glint,
}


def draw_mini_cake(stage, left_wrist, right_wrist, weight, phase):
    """在双手之间绘制草莓奶油小蛋糕道具。

    :param stage: 角色手臂绘制画布。
    :param left_wrist: 左手腕坐标 ``(x, y)``。
    :param right_wrist: 右手腕坐标 ``(x, y)``。
    :param weight: 手臂表情权重，取值范围为 0 到 1。
    :param phase: 咀嚼或闪光周期相位，取值范围为 0 到 1。
    """
    grid = stage.grid
    size = grid.size
    scale_w = 0.65 + 0.35 * min(1.0, max(0.0, weight))
    max_row = min(grid.hem - grid.at(2, 3, 7) - 1, pixel(76 * stage.scale) - 1)
    cx = (left_wrist[0] + right_wrist[0]) * 0.5
    wy = (left_wrist[1] + right_wrist[1]) * 0.5
    glint = int(phase * 2) % 2

    if size < 40:
        px_x, px_y = stage.point(cx, wy - 3.0)
        if size < 32:
            berry = "..#kM#." if glint else "..#jM#."
            pattern = (
                berry,
                ".#WWW#.",
                "#WjjjW#",
                "#OGYGO#",
                ".#####.",
            )
        else:
            berry = "...#kM#.." if glint else "...#jM#.."
            pattern = (
                berry,
                "..#kWj#..",
                ".#WWWWW#.",
                "#WYjjjYW#",
                "#OGYYYGO#",
                ".#LLLLL#.",
                "..#####..",
            )
        width = len(pattern[0])
        height = len(pattern)
        left = max(1, min(size - width - 1, px_x - width // 2))
        top = max(1, min(max_row - height + 1, px_y - height // 2))
        stage.ink.stamp(left, top, pattern)
        return

    s = scale_w
    px = 1.0 / stage.scale
    half_plate = 7.4 * s
    half_cake = 5.5 * s
    # 下边界由底盘底缘加 1 像素轮廓确定，严格约束在 max_row 以内。
    bot_drop = 3.5 * s + px
    max_cy = (max_row + 0.35) / stage.scale - bot_drop
    cy = min(wy - 2.6, max_cy)

    def pt(dx, dy):
        return cx + dx, cy + dy

    # 连续外轮廓包裹整块草莓蛋糕与托盘，避免主体区域产生孤立像素。
    stage.fill(
        "#",
        pt(-half_cake - px, -4.4 * s - px),
        pt(-3.5 * s - px, -6.0 * s - px),
        pt(0.0, -8.3 * s - px),
        pt(3.7 * s + px, -6.2 * s - px),
        pt(half_cake + px, -4.4 * s - px),
        pt(half_cake + px, 1.5 * s),
        pt(half_plate + px, 1.6 * s),
        pt(half_plate * 0.80 + px, bot_drop),
        pt(-half_plate * 0.80 - px, bot_drop),
        pt(-half_plate - px, 1.6 * s),
        pt(-half_cake - px, 1.5 * s),
    )

    # 浅紫白瓷托盘，承托在双手掌心之上。
    stage.fill(
        "U",
        pt(-half_plate, 1.8 * s),
        pt(half_plate, 1.8 * s),
        pt(half_plate * 0.78, 3.3 * s),
        pt(-half_plate * 0.78, 3.3 * s),
    )
    stage.fill(
        "L",
        pt(-half_plate + 0.4 * s, 1.6 * s),
        pt(half_plate - 0.4 * s, 1.6 * s),
        pt(half_plate * 0.84, 2.5 * s),
        pt(-half_plate * 0.84, 2.5 * s),
    )

    # 暖金奶黄海绵蛋糕主体与烤色边缘。
    stage.fill(
        "G",
        pt(-half_cake, -3.2 * s),
        pt(half_cake, -3.2 * s),
        pt(half_cake, 2.0 * s),
        pt(-half_cake, 2.0 * s),
    )
    stage.fill(
        "Y",
        pt(-half_cake + 0.9 * s, -3.0 * s),
        pt(half_cake - 0.9 * s, -3.0 * s),
        pt(half_cake - 0.9 * s, 1.6 * s),
        pt(-half_cake + 0.9 * s, 1.6 * s),
    )
    stage.fill(
        "O",
        pt(-half_cake, 0.8 * s),
        pt(-half_cake + 1.2 * s, 0.8 * s),
        pt(-half_cake + 1.2 * s, 2.0 * s),
        pt(-half_cake, 2.0 * s),
    )
    stage.fill(
        "O",
        pt(half_cake - 1.2 * s, 0.8 * s),
        pt(half_cake, 0.8 * s),
        pt(half_cake, 2.0 * s),
        pt(half_cake - 1.2 * s, 2.0 * s),
    )
    stage.line("O", pt(-half_cake + 0.2 * s, 1.8 * s), pt(half_cake - 0.2 * s, 1.8 * s), weight=1.0)

    # 鲜红草莓果酱与奶油夹心层。
    stage.fill(
        "j",
        pt(-half_cake, -1.0 * s),
        pt(half_cake, -1.0 * s),
        pt(half_cake, 0.35 * s),
        pt(-half_cake, 0.35 * s),
    )
    stage.line("W", pt(-half_cake + 0.5 * s, -0.35 * s), pt(half_cake - 0.5 * s, -0.35 * s), weight=1.0)
    if size >= 60:
        for offset in (-2.8, 0.0, 2.8):
            stage.oval("r", cx + offset * s, cy - 0.3 * s, 0.85 * s, 0.55 * s)

    # 顶层洁白奶油冠与立体波浪滴边。
    stage.fill(
        "W",
        pt(-half_cake, -4.4 * s),
        pt(half_cake, -4.4 * s),
        pt(half_cake, -2.1 * s),
        pt(-half_cake, -2.1 * s),
    )
    for offset in (-3.6, -1.2, 1.2, 3.6):
        stage.oval("v", cx + offset * s, cy - 1.9 * s, 1.45 * s, 1.05 * s)
        stage.oval("W", cx + offset * s, cy - 2.4 * s, 1.45 * s, 1.15 * s)

    # 左右薄荷绿叶与亮绿叶脉。
    stage.fill(
        "M",
        pt(1.3 * s, -5.0 * s),
        pt(4.1 * s, -6.1 * s),
        pt(4.5 * s, -4.5 * s),
        pt(2.0 * s, -3.9 * s),
    )
    stage.line("C", pt(1.9 * s, -4.9 * s), pt(3.7 * s, -5.4 * s), weight=1.0)
    stage.fill(
        "M",
        pt(-1.3 * s, -4.9 * s),
        pt(-3.9 * s, -5.9 * s),
        pt(-4.2 * s, -4.4 * s),
        pt(-1.9 * s, -3.9 * s),
    )
    stage.line("C", pt(-1.8 * s, -4.8 * s), pt(-3.4 * s, -5.2 * s), weight=1.0)

    # 顶冠饱满鲜草莓与光泽高光。
    stage.oval("#", cx, cy - 5.8 * s, 2.55 * s, 2.35 * s)
    stage.oval("i", cx, cy - 5.8 * s, 2.25 * s, 2.05 * s)
    stage.oval("j", cx, cy - 6.0 * s, 1.85 * s, 1.70 * s)
    stage.oval("k", cx - 0.5 * s, cy - 6.4 * s, 0.90 * s, 0.80 * s)
    if glint or size >= 60:
        stage.oval("W", cx - 0.65 * s, cy - 6.6 * s, 0.50 * s, 0.45 * s)

    if size >= 68:
        for side in (-1, 1):
            stage.oval("i", cx + side * 3.9 * s, cy - 4.0 * s, 0.95 * s, 0.85 * s)
            stage.oval("j", cx + side * 3.9 * s, cy - 4.1 * s, 0.65 * s, 0.55 * s)
            stage.oval("W", cx + side * 3.9 * s - 0.25 * s, cy - 4.3 * s, 0.25 * s, 0.25 * s)
