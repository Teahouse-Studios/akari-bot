from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache
from math import cos, exp, hypot, pi, radians, sin, tau

from PIL import Image

from pixel_actor.face import smooth
from pixel_actor.layout import pixel
from pixel_actor.model import Face

EXPRESSIONS_CREATIVE: dict[str, Face] = {
    "knock_glass": Face(
        1.08,
        1.08,
        brow=0.35,
        blush=0.62,
        smile=1.0,
        jaw=0.32,
        lift=-0.25,
        eye_style="spark",
        eye_phase=0.64,
        accent="knock_glass",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=35.0,
        arm_ly=57.0,
        arm_rx=67.0,
        arm_ry=49.5,
        arm_fold="left",
    ),
    "heart_toss": Face(
        0.08,
        1.08,
        1.0,
        brow=0.25,
        blush=0.78,
        smile=1.0,
        jaw=0.18,
        lift=-0.15,
        eye_style="spark",
        eye_phase=0.42,
        mouth_style="whistle",
        accent="heart_toss",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=46.5,
        arm_ly=56.5,
        arm_rx=53.5,
        arm_ry=56.5,
        arm_fold="in",
    ),
    "paper_doll": Face(
        1.18,
        1.18,
        brow=0.78,
        blush=0.58,
        smile=0.0,
        jaw=0.45,
        lift=-0.20,
        eye_phase=0.36,
        mouth_style="o_mouth",
        accent="paper_doll",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=33.5,
        arm_ly=67.5,
        arm_rx=66.5,
        arm_ry=67.5,
        arm_fold="",
    ),
    "puff_cheeks": Face(
        0.78,
        0.78,
        brow=-0.56,
        blush=1.0,
        smile=-0.15,
        jaw=0.0,
        lift=-0.30,
        eye_phase=0.44,
        mouth_style="pout",
        accent="puff_cheeks",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=36.0,
        arm_ly=66.5,
        arm_rx=64.0,
        arm_ry=66.5,
        arm_fold="in",
    ),
    "loading_doll": Face(
        0.85,
        0.85,
        brow=0.35,
        blush=0.28,
        smile=0.0,
        jaw=0.24,
        lift=-0.30,
        eye_style="dot",
        eye_phase=0.45,
        mouth_style="o_mouth",
        accent="loading_doll",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=33.5,
        arm_ly=69.0,
        arm_rx=59.0,
        arm_ry=60.0,
        arm_fold="right",
    ),
}

DURATIONS_CREATIVE: dict[str, int] = {
    "knock_glass": 140,
    "heart_toss": 140,
    "paper_doll": 140,
    "puff_cheeks": 140,
    "loading_doll": 140,
}

NO_BLINK_CREATIVE: frozenset[str] = frozenset(
    (
        "knock_glass",
        "heart_toss",
        "paper_doll",
        "puff_cheeks",
        "loading_doll",
    )
)

SCENE_DURATIONS_CREATIVE: dict[str, int] = {
    "knock_glass": 3040,
    "heart_toss": 2640,
    "paper_doll": 2840,
    "puff_cheeks": 2440,
    "loading_doll": 2840,
}

EXPRESSION_MOMENTS_CREATIVE: dict[str, int] = {
    "knock_glass": 1680,
    "heart_toss": 920,
    "paper_doll": 880,
    "puff_cheeks": 880,
    "loading_doll": 1120,
}

_HOLD_MS: dict[str, int] = {
    "knock_glass": 2600,
    "heart_toss": 2200,
    "paper_doll": 2400,
    "puff_cheeks": 2000,
    "loading_doll": 2400,
}

_TRANSFORM_ACCENTS: frozenset[str] = frozenset(
    (
        "knock_glass",
        "heart_toss",
        "paper_doll",
        "puff_cheeks",
    )
)

_BAYER4: tuple[tuple[int, ...], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)

_FROST_TINT_MAP: dict[int, int] = {
    ord("#"): ord("g"),
    ord("x"): ord("u"),
    ord("m"): ord("u"),
    ord("d"): ord("w"),
    ord("c"): ord("w"),
    ord("s"): ord("w"),
    ord("b"): ord("h"),
    ord("o"): ord("h"),
    ord("a"): ord("W"),
    ord("A"): ord("W"),
    ord("S"): ord("W"),
    ord("h"): ord("W"),
    ord("T"): ord("W"),
    ord("W"): ord("W"),
    ord("N"): ord("W"),
    ord("R"): ord("u"),
    ord("r"): ord("w"),
    ord("E"): ord("w"),
    ord("p"): ord("h"),
    ord("P"): ord("W"),
    ord("e"): ord("W"),
    ord("t"): ord("W"),
    ord("U"): ord("g"),
    ord("V"): ord("l"),
    ord("Q"): ord("l"),
    ord("v"): ord("L"),
    ord("l"): ord("w"),
    ord("q"): ord("w"),
    ord("L"): ord("W"),
    ord("n"): ord("W"),
    ord("f"): ord("W"),
    ord("F"): ord("W"),
    ord("Y"): ord("W"),
    ord("y"): ord("W"),
    ord("i"): ord("u"),
    ord("j"): ord("w"),
    ord("k"): ord("h"),
    ord("g"): ord("u"),
    ord("u"): ord("w"),
    ord("w"): ord("W"),
    ord("O"): ord("h"),
    ord("G"): ord("W"),
    ord("M"): ord("w"),
    ord("C"): ord("W"),
}


def _lerp(start: float, end: float, factor: float) -> float:
    return start + (end - start) * factor


def _settled_face(target: Face) -> Face:
    return replace(
        target,
        right=1.0,
        left=1.0,
        curve=0.0,
        brow=0.0,
        gaze=0.0,
        down=0.0,
        blush=0.0,
        smile=1.0,
        jaw=0.0,
        lean=0.0,
        lift=0.0,
        eye_style="",
        eye_phase=1.0,
        mouth_style="",
        tint=0.0,
        accent_level=0.0,
        arm_weight=0.0,
        arm_lx=30.5,
        arm_ly=72.0,
        arm_rx=69.5,
        arm_ry=72.0,
        arm_fold="",
        body_scale=1.0,
        body_angle=0.0,
        head_angle=0.0,
        squash=0.0,
    )


def _animate_knock_glass(target: Face, t: int) -> Face:
    hold = _HOLD_MS["knock_glass"]
    ep = min(1.0, t / hold)
    if t >= 2440:
        return _settled_face(target)

    if t < 320:
        u = smooth(t / 320)
        return replace(
            target,
            right=1.0 + 0.06 * u,
            left=1.0 + 0.06 * u,
            curve=0.0,
            brow=0.30 * u,
            blush=0.35 * u,
            smile=0.35,
            jaw=0.0,
            lift=-0.38 * u,
            eye_style="",
            eye_phase=ep,
            mouth_style="",
            accent_level=0.45 * u,
            arm_weight=1.0,
            arm_lx=_lerp(30.5, 36.0, u),
            arm_ly=_lerp(72.0, 59.0, u),
            arm_rx=_lerp(69.5, 64.0, u),
            arm_ry=_lerp(72.0, 58.5, u),
            arm_fold="in",
            body_scale=1.0 + 0.12 * u,
            body_angle=1.8 * u,
            head_angle=3.8 * u,
            squash=-0.015 * sin(pi * u),
        )

    if t < 680:
        u = smooth((t - 320) / 360)
        puff = sin(pi * u)
        return replace(
            target,
            right=1.06 - 0.18 * puff,
            left=1.06 - 0.18 * puff,
            curve=0.0,
            brow=0.30 + 0.12 * puff,
            blush=0.35 + 0.28 * u,
            smile=0.25,
            jaw=0.14 * puff,
            lift=-0.38 - 0.08 * puff,
            eye_style="",
            eye_phase=ep,
            mouth_style="whistle",
            accent_level=0.45 + 0.55 * u,
            arm_weight=1.0,
            arm_lx=36.0 - 0.8 * puff,
            arm_ly=59.0 - 1.2 * puff,
            arm_rx=64.0 + 0.8 * puff,
            arm_ry=58.5 - 2.5 * u,
            arm_fold="in",
            body_scale=1.12 + 0.015 * puff,
            body_angle=1.8 * (1.0 - 0.6 * u),
            head_angle=3.8 * (1.0 - 0.55 * u),
            squash=0.022 * puff,
        )

    if t < 1480:
        dt = t - 680
        enter = smooth(dt / 140)
        wipe = sin(tau * dt / 400)
        exit_w = smooth((dt - 660) / 140)
        openness = 1.06 * (1.0 - enter) + 0.08 * enter
        return replace(
            target,
            right=openness,
            left=openness,
            curve=enter,
            brow=0.30 * (1.0 - enter),
            blush=0.63 + 0.14 * enter,
            smile=1.0,
            jaw=0.42 * enter,
            lift=-0.40 + 0.08 * abs(wipe),
            eye_style="",
            eye_phase=ep,
            mouth_style="",
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=35.5,
            arm_ly=58.0,
            arm_rx=62.5 + 8.5 * wipe * (1.0 - 0.55 * exit_w) + 5.0 * exit_w,
            arm_ry=51.8 - 2.2 * cos(tau * dt / 400) * (1.0 - 0.5 * exit_w) - 2.2 * exit_w,
            arm_fold="left",
            body_scale=1.12,
            body_angle=0.72 * (1.0 - enter) + 2.4 * wipe * (1.0 - exit_w),
            head_angle=1.71 * (1.0 - enter) + 3.4 * wipe * (1.0 - exit_w),
            squash=0.014 * abs(wipe),
        )

    if t < 2160:
        dt = t - 1480
        reveal = smooth(dt / 100)
        k1 = sin(pi * min(1.0, max(0.0, (t - 1560) / 180)))
        k2 = sin(pi * min(1.0, max(0.0, (t - 1880) / 180)))
        tap = max(k1, k2)
        openness = 0.08 + 1.04 * reveal
        rx_pos = 67.8 - 1.6 * smooth((t - 1780) / 120) - 1.4 * tap
        ry_pos = 49.6 + 1.6 * smooth((t - 1780) / 120) - 1.8 * tap
        return replace(
            target,
            right=openness,
            left=openness,
            curve=1.0 - reveal,
            brow=0.38 * reveal,
            blush=0.77 - 0.08 * reveal,
            smile=1.0,
            jaw=0.35 + 0.14 * tap,
            lift=-0.40 - 0.08 * tap,
            eye_style="spark" if reveal >= 0.45 else "",
            eye_phase=ep,
            mouth_style="",
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=35.5,
            arm_ly=58.0,
            arm_rx=rx_pos,
            arm_ry=ry_pos,
            arm_fold="left",
            body_scale=1.12 + 0.026 * tap,
            body_angle=-1.6 * tap,
            head_angle=-2.4 * tap,
            squash=0.022 * tap,
        )

    back = smooth((t - 2160) / 280)
    return replace(
        target,
        right=_lerp(1.12, 1.0, back),
        left=_lerp(1.12, 1.0, back),
        curve=0.0,
        brow=0.38 * (1.0 - back),
        blush=0.69 * (1.0 - back),
        smile=1.0,
        jaw=0.35 * (1.0 - back),
        lift=-0.40 * (1.0 - back),
        eye_style="spark" if back < 0.45 else "",
        eye_phase=ep,
        mouth_style="",
        accent_level=max(0.0, 1.0 - smooth((t - 2160) / 220)),
        arm_weight=1.0 - back,
        arm_lx=_lerp(35.5, 30.5, back),
        arm_ly=_lerp(58.0, 72.0, back),
        arm_rx=_lerp(66.2, 69.5, back),
        arm_ry=_lerp(51.2, 72.0, back),
        arm_fold="left" if back < 0.4 else "",
        body_scale=1.12 - 0.12 * back,
        body_angle=0.0,
        head_angle=0.0,
        squash=0.0,
    )


def _animate_heart_toss(target: Face, t: int) -> Face:
    hold = _HOLD_MS["heart_toss"]
    ep = min(1.0, t / hold)
    if t >= 2040:
        return _settled_face(target)

    if t < 480:
        u = smooth(t / 480)
        return replace(
            target,
            right=_lerp(1.0, 0.08, u),
            left=_lerp(1.0, 1.08, u),
            curve=u,
            brow=0.25 * u,
            blush=0.32 + 0.42 * u,
            smile=1.0,
            jaw=0.14 * u,
            lift=-0.32 * u,
            eye_style="spark" if u >= 0.45 else "",
            eye_phase=ep,
            mouth_style="whistle" if u >= 0.35 else "",
            accent_level=0.55 * u,
            arm_weight=1.0,
            arm_lx=_lerp(30.5, 46.5, u),
            arm_ly=_lerp(72.0, 56.5, u),
            arm_rx=_lerp(69.5, 53.5, u),
            arm_ry=_lerp(72.0, 56.5, u),
            arm_fold="in",
            body_scale=1.0 + 0.012 * u,
            body_angle=2.2 * u,
            head_angle=4.6 * u,
            squash=0.026 * u,
        )

    if t < 1240:
        dt = t - 480
        blow = smooth(dt / 260)
        puff = sin(pi * min(1.0, dt / 360))
        follow = smooth((dt - 260) / 500)
        return replace(
            target,
            right=0.08,
            left=1.08,
            curve=1.0,
            brow=0.25 + 0.15 * puff,
            blush=0.74 + 0.12 * blow,
            smile=1.0,
            jaw=0.14 + 0.10 * puff,
            lift=-0.32 - 0.08 * puff + 0.04 * follow,
            eye_style="spark",
            eye_phase=ep,
            mouth_style="whistle" if dt < 460 else "",
            accent_level=0.55 + 0.45 * blow,
            arm_weight=1.0,
            arm_lx=_lerp(46.5, 34.5, blow),
            arm_ly=_lerp(56.5, 54.0, blow) + 1.5 * follow,
            arm_rx=_lerp(53.5, 65.5, blow),
            arm_ry=_lerp(56.5, 54.0, blow) + 1.5 * follow,
            arm_fold="in" if blow < 0.45 else "",
            body_scale=1.012 + 0.008 * puff - 0.012 * follow,
            body_angle=2.2 * (1.0 - 0.55 * follow),
            head_angle=4.6 * (1.0 - 0.45 * follow),
            squash=0.026 + 0.012 * puff + 0.008 * follow,
        )

    if t < 1820:
        dt = t - 1240
        shy = smooth(dt / 140)
        wiggle = sin(tau * max(0, dt - 120) / 480)
        return replace(
            target,
            right=0.08,
            left=_lerp(1.08, 0.08, shy),
            curve=1.0,
            brow=0.25 * (1.0 - shy) + 0.32 * shy,
            blush=0.86 + 0.14 * shy,
            smile=1.0,
            jaw=0.0,
            lift=-0.20 - 0.28 * shy,
            eye_style="" if shy >= 0.45 else "spark",
            eye_phase=ep,
            mouth_style="cat" if shy >= 0.4 else "",
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=_lerp(34.5, 43.0, shy) + 0.8 * wiggle * shy,
            arm_ly=_lerp(55.5, 62.0, shy),
            arm_rx=_lerp(65.5, 57.0, shy) + 0.8 * wiggle * shy,
            arm_ry=_lerp(55.5, 62.0, shy),
            arm_fold="in",
            body_scale=_lerp(1.0, 0.97, shy),
            body_angle=_lerp(0.99, -2.4, shy) + 1.0 * wiggle * shy,
            head_angle=_lerp(2.53, -5.2, shy) + 1.4 * wiggle * shy,
            squash=_lerp(0.034, 0.048, shy),
        )

    settle = smooth((t - 1820) / 220)
    return replace(
        target,
        right=_lerp(0.08, 1.0, settle),
        left=_lerp(0.08, 1.0, settle),
        curve=1.0 - settle,
        brow=0.32 * (1.0 - settle),
        blush=1.0 * (1.0 - settle),
        smile=1.0,
        jaw=0.0,
        lift=-0.48 * (1.0 - settle),
        eye_style="",
        eye_phase=ep,
        mouth_style="cat" if settle < 0.45 else "",
        accent_level=max(0.0, 1.0 - smooth((t - 1820) / 180)),
        arm_weight=1.0 - settle,
        arm_lx=_lerp(43.0, 30.5, settle),
        arm_ly=_lerp(62.0, 72.0, settle),
        arm_rx=_lerp(57.0, 69.5, settle),
        arm_ry=_lerp(62.0, 72.0, settle),
        arm_fold="in" if settle < 0.45 else "",
        body_scale=_lerp(0.97, 1.0, settle),
        body_angle=-2.4 * (1.0 - settle),
        head_angle=-5.2 * (1.0 - settle),
        squash=0.048 * (1.0 - settle),
    )


def _animate_paper_doll(target: Face, t: int) -> Face:
    hold = _HOLD_MS["paper_doll"]
    ep = min(1.0, t / hold)
    if t >= 2240:
        return _settled_face(target)

    if t < 320:
        u = smooth(t / 320)
        jolt = sin(pi * u)
        return replace(
            target,
            right=1.0 + 0.22 * u,
            left=1.0 + 0.22 * u,
            curve=0.0,
            brow=0.85 * u,
            blush=0.55 * u,
            smile=0.0,
            jaw=0.52 * u,
            lift=-0.30 * u,
            eye_style="",
            eye_phase=ep,
            mouth_style="o_mouth" if u >= 0.35 else "",
            accent_level=0.55 * u,
            arm_weight=1.0,
            arm_lx=_lerp(30.5, 26.5, u),
            arm_ly=_lerp(72.0, 57.5, u),
            arm_rx=_lerp(69.5, 73.5, u),
            arm_ry=_lerp(72.0, 57.5, u),
            arm_fold="",
            body_scale=1.0 - 0.015 * jolt,
            body_angle=-2.4 * jolt,
            head_angle=3.6 * jolt,
            squash=0.042 * jolt,
        )

    if t < 740:
        u = smooth((t - 320) / 420)
        return replace(
            target,
            right=_lerp(1.22, 1.12, u),
            left=_lerp(1.22, 1.12, u),
            curve=0.0,
            brow=0.85 - 0.15 * u,
            blush=0.55 + 0.10 * u,
            smile=0.0,
            jaw=0.52 - 0.12 * u,
            lift=-0.30,
            eye_style="",
            eye_phase=ep,
            mouth_style="o_mouth",
            accent_level=0.55 + 0.45 * u,
            arm_weight=1.0,
            arm_lx=_lerp(26.5, 33.5, u),
            arm_ly=_lerp(57.5, 67.5, u),
            arm_rx=_lerp(73.5, 66.5, u),
            arm_ry=_lerp(57.5, 67.5, u),
            arm_fold="",
            body_scale=1.0,
            body_angle=0.0,
            head_angle=0.0,
            squash=0.02 + 0.24 * u,
        )

    if t < 1800:
        dt = t - 740
        sway = sin(tau * dt / 1060)
        return replace(
            target,
            right=1.12,
            left=1.12,
            curve=0.0,
            brow=0.70,
            blush=0.65,
            smile=0.0,
            jaw=0.40,
            lift=-0.30,
            eye_style="",
            eye_phase=ep,
            mouth_style="o_mouth",
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=33.5,
            arm_ly=67.5,
            arm_rx=66.5,
            arm_ry=67.5,
            arm_fold="",
            body_scale=1.0,
            body_angle=1.2 * sway,
            head_angle=0.0,
            squash=0.26,
        )

    if t < 2000:
        u = smooth((t - 1800) / 200)
        pop = sin(pi * u)
        return replace(
            target,
            right=_lerp(1.12, 0.72, u),
            left=_lerp(1.12, 0.72, u),
            curve=0.0,
            brow=0.70 - 0.35 * u,
            blush=0.65 - 0.05 * u,
            smile=u,
            jaw=0.40 - 0.16 * u,
            lift=-0.30 - 0.10 * pop,
            eye_style="",
            eye_phase=ep,
            mouth_style="o_mouth" if u < 0.45 else "",
            accent_level=1.0 - 0.35 * u,
            arm_weight=1.0,
            arm_lx=_lerp(33.5, 34.0, u),
            arm_ly=_lerp(67.5, 69.0, u),
            arm_rx=_lerp(66.5, 55.5, u),
            arm_ry=_lerp(67.5, 60.5, u),
            arm_fold="right" if u >= 0.45 else "",
            body_scale=1.0 - 0.015 * pop,
            body_angle=1.8 * u,
            head_angle=3.2 * u,
            squash=0.26 * (1.0 - u) + 0.045 * pop,
        )

    dt = t - 2000
    pat = sin(tau * dt / 180)
    settle = smooth((t - 2060) / 180)
    env = 1.0 - settle
    return replace(
        target,
        right=_lerp(0.72, 1.0, settle),
        left=_lerp(0.72, 1.0, settle),
        curve=0.0,
        brow=0.35 * env,
        blush=0.60 * env,
        smile=1.0,
        jaw=0.24 * env,
        lift=-0.30 * env,
        eye_style="",
        eye_phase=ep,
        mouth_style="",
        accent_level=max(0.0, 0.65 * env),
        arm_weight=env,
        arm_lx=_lerp(34.0, 30.5, settle),
        arm_ly=_lerp(69.0, 72.0, settle),
        arm_rx=_lerp(55.5, 69.5, settle),
        arm_ry=_lerp(60.5 + 1.6 * pat * env, 72.0, settle),
        arm_fold="right" if settle < 0.45 else "",
        body_scale=1.0 - 0.01 * env,
        body_angle=1.8 * env,
        head_angle=3.2 * env,
        squash=0.025 * env,
    )


def _animate_puff_cheeks(target: Face, t: int) -> Face:
    hold = _HOLD_MS["puff_cheeks"]
    ep = min(1.0, t / hold)
    if t >= 1840:
        return _settled_face(target)

    if t < 380:
        u = smooth(t / 380)
        dip = sin(pi * u)
        return replace(
            target,
            right=1.0 - 0.22 * u - 0.24 * dip,
            left=1.0 - 0.22 * u - 0.24 * dip,
            curve=0.0,
            brow=-0.56 * u,
            blush=0.35 + 0.65 * u,
            smile=_lerp(0.2, -0.15, u),
            jaw=0.0,
            lift=-0.35 * u,
            eye_style="",
            eye_phase=ep,
            mouth_style="pout" if u >= 0.35 else "",
            accent_level=0.65 * u,
            arm_weight=1.0,
            arm_lx=_lerp(30.5, 36.0, u),
            arm_ly=_lerp(72.0, 66.5, u),
            arm_rx=_lerp(69.5, 64.0, u),
            arm_ry=_lerp(72.0, 66.5, u),
            arm_fold="in" if u >= 0.35 else "",
            body_scale=1.0 + 0.015 * u,
            body_angle=-1.5 * dip,
            head_angle=-2.2 * dip,
            squash=0.045 * u,
        )

    if t < 1380:
        dt = t - 380
        sway = sin(tau * dt / 500)
        pulse = (1.0 - cos(tau * dt / 500)) * 0.5
        return replace(
            target,
            right=0.78,
            left=0.78,
            curve=0.0,
            brow=-0.56,
            gaze=0.22 * sway,
            blush=1.0,
            smile=-0.15,
            jaw=0.0,
            lift=-0.35 - 0.08 * pulse,
            eye_style="",
            eye_phase=ep,
            mouth_style="pout",
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=36.0 - 0.8 * pulse,
            arm_ly=66.5 - 1.4 * pulse,
            arm_rx=64.0 + 0.8 * pulse,
            arm_ry=66.5 - 1.4 * pulse,
            arm_fold="in",
            body_scale=1.015 + 0.008 * pulse,
            body_angle=2.8 * sway,
            head_angle=3.8 * sway,
            squash=0.045 + 0.012 * pulse,
        )

    if t < 1620:
        u = smooth((t - 1380) / 240)
        exhale = sin(pi * min(1.0, (t - 1380) / 180))
        smile_u = smooth((t - 1500) / 120)
        return replace(
            target,
            right=_lerp(0.78, 0.08, smile_u),
            left=_lerp(0.78, 0.08, smile_u),
            curve=smile_u,
            brow=-0.56 * (1.0 - u),
            gaze=0.0,
            blush=1.0 - 0.15 * u,
            smile=_lerp(-0.15, 1.0, smile_u),
            jaw=0.18 * exhale + 0.16 * smile_u,
            lift=-0.35 + 0.10 * u,
            eye_style="",
            eye_phase=ep,
            mouth_style="whistle" if t < 1540 else "",
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=_lerp(36.0, 39.0, u),
            arm_ly=_lerp(66.5, 65.5, u),
            arm_rx=_lerp(64.0, 61.0, u),
            arm_ry=_lerp(66.5, 65.5, u),
            arm_fold="in",
            body_scale=_lerp(1.015, 0.985, u),
            body_angle=2.0 * smile_u,
            head_angle=3.4 * smile_u,
            squash=0.045 * (1.0 - u) + 0.018 * smile_u,
        )

    if t < 1740:
        return replace(
            target,
            right=0.08,
            left=0.08,
            curve=1.0,
            brow=0.0,
            gaze=0.0,
            blush=0.85,
            smile=1.0,
            jaw=0.16,
            lift=-0.25,
            eye_style="",
            eye_phase=ep,
            mouth_style="",
            accent_level=0.85,
            arm_weight=1.0,
            arm_lx=39.0,
            arm_ly=65.5,
            arm_rx=61.0,
            arm_ry=65.5,
            arm_fold="in",
            body_scale=0.985,
            body_angle=2.0,
            head_angle=3.4,
            squash=0.018,
        )

    settle = smooth((t - 1740) / 100)
    env = 1.0 - settle
    return replace(
        target,
        right=_lerp(0.08, 1.0, settle),
        left=_lerp(0.08, 1.0, settle),
        curve=env,
        brow=0.0,
        gaze=0.0,
        blush=0.85 * env,
        smile=1.0,
        jaw=0.16 * env,
        lift=-0.25 * env,
        eye_style="",
        eye_phase=ep,
        mouth_style="",
        accent_level=max(0.0, 0.85 * env),
        arm_weight=env,
        arm_lx=_lerp(39.0, 30.5, settle),
        arm_ly=_lerp(65.5, 72.0, settle),
        arm_rx=_lerp(61.0, 69.5, settle),
        arm_ry=_lerp(65.5, 72.0, settle),
        arm_fold="in" if settle < 0.45 else "",
        body_scale=_lerp(0.985, 1.0, settle),
        body_angle=2.0 * env,
        head_angle=3.4 * env,
        squash=0.018 * env,
    )


def _animate_loading_doll(target: Face, t: int) -> Face:
    hold = _HOLD_MS["loading_doll"]
    ep = min(1.0, t / hold)
    if t >= 2240:
        return _settled_face(target)

    if t < 400:
        u = smooth(t / 400)
        return replace(
            target,
            right=_lerp(1.0, 0.85, u),
            left=_lerp(1.0, 0.85, u),
            curve=0.0,
            brow=0.35 * u,
            blush=0.25 * u,
            smile=1.0 - u,
            jaw=0.24 * u,
            lift=-0.35 * u,
            eye_style="dot" if u >= 0.45 else "",
            eye_phase=ep,
            mouth_style="o_mouth" if u >= 0.45 else "",
            tint=0.0,
            accent_level=u,
            arm_weight=1.0,
            arm_lx=_lerp(30.5, 33.5, u),
            arm_ly=_lerp(72.0, 69.0, u),
            arm_rx=_lerp(69.5, 59.0, u),
            arm_ry=_lerp(72.0, 60.0, u),
            arm_fold="right" if u >= 0.4 else "",
            body_scale=1.0 - 0.015 * u,
            body_angle=1.8 * u,
            head_angle=5.2 * u,
            squash=0.024 * u,
        )

    if t < 1760:
        dt = t - 400
        tick = sin(tau * dt / 680)
        bob = (1.0 - cos(tau * dt / 340)) * 0.5
        return replace(
            target,
            right=0.85,
            left=0.85,
            curve=0.0,
            brow=0.35,
            blush=0.25 + 0.12 * bob,
            smile=0.0,
            jaw=0.24,
            lift=-0.35 - 0.08 * bob,
            eye_style="dot",
            eye_phase=ep,
            mouth_style="o_mouth",
            tint=0.0,
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=33.5 + 0.4 * tick,
            arm_ly=69.0 + 0.6 * bob,
            arm_rx=59.0 + 0.6 * tick,
            arm_ry=60.0 - 0.8 * bob,
            arm_fold="right",
            body_scale=0.985,
            body_angle=1.8 + 0.8 * tick,
            head_angle=5.2 + 1.4 * tick,
            squash=0.024 + 0.012 * bob,
        )

    if t < 2100:
        dt = t - 1760
        wake = smooth(dt / 120)
        perk = sin(pi * min(1.0, dt / 240))
        return replace(
            target,
            right=_lerp(0.85, 1.14, wake),
            left=_lerp(0.85, 1.14, wake),
            curve=0.0,
            brow=0.35 + 0.22 * wake,
            blush=0.25 + 0.48 * wake,
            smile=wake,
            jaw=_lerp(0.24, 0.64, wake),
            lift=-0.35 + 0.25 * wake,
            eye_style="spark" if wake >= 0.35 else "dot",
            eye_phase=ep,
            mouth_style="" if wake >= 0.35 else "o_mouth",
            tint=0.0,
            accent_level=1.0,
            arm_weight=1.0,
            arm_lx=_lerp(33.5, 31.0, wake),
            arm_ly=_lerp(69.0, 57.5, wake) - 1.5 * perk,
            arm_rx=_lerp(59.0, 71.0, wake),
            arm_ry=_lerp(60.0, 52.5, wake) - 1.5 * perk,
            arm_fold="" if wake >= 0.4 else "right",
            body_scale=_lerp(0.985, 1.0, wake),
            body_angle=_lerp(1.8, -1.6, wake) * (1.0 - 0.5 * smooth((dt - 160) / 180)),
            head_angle=_lerp(5.2, -3.2, wake) * (1.0 - 0.5 * smooth((dt - 160) / 180)),
            squash=0.024 * (1.0 - wake) + 0.026 * perk,
        )

    settle = smooth((t - 2100) / 140)
    env = 1.0 - settle
    return replace(
        target,
        right=_lerp(1.14, 1.0, settle),
        left=_lerp(1.14, 1.0, settle),
        curve=0.0,
        brow=0.57 * env,
        blush=0.73 * env,
        smile=1.0,
        jaw=0.64 * env,
        lift=-0.10 * env,
        eye_style="spark" if settle < 0.45 else "",
        eye_phase=ep,
        mouth_style="",
        tint=0.0,
        accent_level=max(0.0, env),
        arm_weight=env,
        arm_lx=_lerp(31.0, 30.5, settle),
        arm_ly=_lerp(57.5, 72.0, settle),
        arm_rx=_lerp(71.0, 69.5, settle),
        arm_ry=_lerp(52.5, 72.0, settle),
        arm_fold="",
        body_scale=1.0,
        body_angle=-0.8 * env,
        head_angle=-1.6 * env,
        squash=0.0,
    )


def animate_creative(name: str, target: Face, elapsed_ms: int, phase: str | float = "right") -> Face | None:
    """计算 5 个创意高动态表情在指定时刻的面部、双臂与镜头形变状态。

    :param name: 表情名称。
    :param target: 对应表情的基础面部定义。
    :param elapsed_ms: 表情开始后经过的毫秒数。
    :param phase: 方向标识或兼容相位参数，默认 ``"right"``。
    :return: 更新后的 ``Face``，名称不在该模块集合内时返回 ``None``。
    """
    t = max(0, elapsed_ms)
    if name == "knock_glass":
        return _animate_knock_glass(target, t)
    if name == "heart_toss":
        return _animate_heart_toss(target, t)
    if name == "paper_doll":
        return _animate_paper_doll(target, t)
    if name == "puff_cheeks":
        return _animate_puff_cheeks(target, t)
    if name == "loading_doll":
        return _animate_loading_doll(target, t)
    return None


def _ground_align(image: Image.Image, grid) -> Image.Image:
    size = grid.size
    ground = grid.ground
    if ground + 1 < size:
        image.paste(0, (0, ground + 1, size, size))
    box = image.getbbox()
    if box is not None and box[3] != ground + 1:
        shift_y = (ground + 1) - box[3]
        if box[1] + shift_y < 0:
            shift_y = -box[1]
        if shift_y != 0:
            aligned = Image.new("L", (size, size), 0)
            aligned.paste(image, (0, shift_y))
            if ground + 1 < size:
                aligned.paste(0, (0, ground + 1, size, size))
            return aligned
    return image


def _affine_body(
    crop: Image.Image,
    grid,
    scale: float,
    squash: float,
    angle: float,
    *,
    anchor_y: float | None = None,
) -> Image.Image:
    size = grid.size
    scale = max(0.65, min(1.26, float(scale)))
    squash = max(-0.22, min(0.32, float(squash)))
    angle = max(-24.0, min(24.0, float(angle)))
    if size < 34:
        angle *= 0.72
    if abs(scale - 1.0) <= 1e-3 and abs(squash) <= 1e-3 and abs(angle) <= 0.25:
        return _ground_align(crop.copy(), grid)

    sx = max(0.60, min(1.32, scale * (1.0 + squash)))
    sy = max(0.60, min(1.32, scale * (1.0 - squash * 0.88)))
    cx = grid.axis2 / 2.0
    if anchor_y is not None:
        cy = anchor_y
    elif scale > 1.02 and squash <= 0.02:
        zoom_t = min(1.0, (scale - 1.0) / 0.18)
        cy = grid.ground - zoom_t * (grid.ground - grid.eye_top) * 0.62
    else:
        cy = float(grid.ground)
    rad = radians(angle)
    ca, sa = cos(rad), sin(rad)
    inv_sx, inv_sy = 1.0 / sx, 1.0 / sy
    a = ca * inv_sx
    b = -sa * inv_sy
    d = sa * inv_sx
    e = ca * inv_sy
    c = cx - a * cx - b * cy
    f = cy - d * cx - e * cy
    out = crop.transform(
        (size, size),
        Image.Transform.AFFINE,
        (a, b, c, d, e, f),
        resample=Image.Resampling.NEAREST,
        fillcolor=0,
    )
    return _ground_align(out, grid)


def _stamp_indexed_safe(dst, cx: int, cy: int, pattern: tuple[str, ...], size: int, ground: int) -> None:
    height = len(pattern)
    width = len(pattern[0])
    left = cx - width // 2
    top = cy - height // 2
    for row_idx, line in enumerate(pattern):
        row = top + row_idx
        if not 1 <= row < ground:
            continue
        for col_idx, key in enumerate(line):
            if key == ".":
                continue
            col = left + col_idx
            if 1 <= col < size - 1:
                dst[col, row] = ord(key)


def _draw_indexed_ring(
    dst,
    cx: float,
    cy: float,
    radius: float,
    size: int,
    ground: int,
    thick: float,
    outer_code: int,
    mid_code: int,
    hi_code: int,
) -> None:
    x0 = max(1, int(cx - radius - thick - 1))
    x1 = min(size - 2, int(cx + radius + thick + 1))
    y0 = max(1, int(cy - radius - thick - 1))
    y1 = min(ground - 1, int(cy + radius + thick + 1))
    inner_r = max(0.0, radius - thick)
    outer_r = radius + thick
    for row in range(y0, y1 + 1):
        dy = row - cy
        for col in range(x0, x1 + 1):
            dx = col - cx
            dist = hypot(dx, dy)
            if inner_r <= dist <= outer_r:
                if abs(dist - radius) <= thick * 0.48:
                    dst[col, row] = hi_code if dx + dy < 0 else mid_code
                else:
                    dst[col, row] = outer_code


def _draw_indexed_star(dst, cx: int, cy: int, radius: int, size: int, ground: int, edge: str, mid: str) -> None:
    edge_c = ord(edge)
    mid_c = ord(mid)
    white_c = ord("W")
    for level in range(-radius, radius + 1):
        row = cy + level
        if not 1 <= row < ground:
            continue
        half = radius if not level else max(0, radius // 2 - abs(level))
        for col in range(max(1, cx - half), min(size - 1, cx + half + 1)):
            if col == cx and level == 0:
                dst[col, row] = white_c
            elif cx - half < col < cx + half:
                dst[col, row] = mid_c
            else:
                dst[col, row] = edge_c


def _draw_3d_heart(dst, hcx: float, hcy: float, radius: float, size: int, ground: int, style: str = "ruby") -> None:
    radius = max(2.2, min(size * 0.22, radius))
    x0 = max(1, int(hcx - radius * 1.25 - 2))
    x1 = min(size - 2, int(hcx + radius * 1.25 + 2))
    y0 = max(1, int(hcy - radius * 1.15 - 2))
    y1 = min(ground - 1, int(hcy + radius * 1.25 + 2))
    mask: set[tuple[int, int]] = set()
    for row in range(y0, y1 + 1):
        ny = -(row - hcy) / radius
        for col in range(x0, x1 + 1):
            nx = (col - hcx) / radius
            # 心形隐式方程在顶部保留圆润凹口，底部自然收敛为立体尖端。
            ay = ny + 0.14 - 0.56 * (abs(nx) ** 0.72)
            if nx * nx + ay * ay <= 0.72:
                mask.add((col, row))
    if not mask:
        return

    if style == "puff":
        c_edge, c_hi, c_mid, c_deep, c_spec = ord("x"), ord("W"), ord("h"), ord("P"), ord("W")
    else:
        c_edge, c_hi, c_mid, c_deep, c_spec = ord("#"), ord("P"), ord("k"), ord("i"), ord("W")
    c_body = ord("p") if style == "puff" else ord("j")

    for col, row in mask:
        is_edge = any((col + dx, row + dy) not in mask for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)))
        if is_edge:
            dst[col, row] = c_edge
            continue
        nx = (col - hcx) / radius
        ny = -(row - hcy) / radius
        spec_d = ((nx + 0.38) ** 2) / 0.11 + ((ny - 0.24) ** 2) / 0.08
        if spec_d <= 1.0 and radius >= 3.2:
            dst[col, row] = c_spec
            continue
        light = -0.52 * nx + 0.64 * ny
        if light > 0.34:
            dst[col, row] = c_hi
        elif light > 0.02:
            dst[col, row] = c_mid
        elif light > -0.34:
            dst[col, row] = c_body
        else:
            dst[col, row] = c_deep

    if radius < 3.5:
        sx = max(1, min(size - 2, int(round(hcx - radius * 0.32))))
        sy = max(1, min(ground - 1, int(round(hcy - radius * 0.20))))
        if (sx, sy) in mask:
            dst[sx, sy] = c_spec


_PETAL_LARGE = (
    ("..###..", ".#pWW#.", "#pPPWp#", "#rpPP#.", ".##r#..", "..##..."),
    (".###...", "#pWW#..", "#pPPp#.", ".#rp#..", "..##..."),
)
_PETAL_MEDIUM = (
    (".##.", "#pW#", "#rp#", ".##."),
    (".#..", "#W#.", ".#p."),
)
_PETAL_SMALL = (
    ("pW", "r."),
    ("Wp", ".r"),
)
_LILAC_LARGE = (
    ("..###..", ".#vWW#.", "#vllWv#", "#Vvlv#.", ".##V#..", "..##..."),
    (".###...", "#vWW#..", "#vllv#.", ".#Vv#..", "..##..."),
)
_LILAC_MEDIUM = (
    (".##.", "#vW#", "#Vv#", ".##."),
    (".#..", "#W#.", ".#v."),
)
_LILAC_SMALL = (
    ("vW", "V."),
    ("Wv", ".V"),
)


def _heart_flight_center(cx: float, size: int, u: float) -> tuple[float, float]:
    arc_x = sin(pi * u) * (1.0 - 0.55 * u)
    hcx = cx + size * 0.29 * arc_x
    hcy = size * (0.52 - 0.07 * u - 0.20 * sin(pi * u))
    return hcx, hcy


def _transform_knock_glass(crop: Image.Image, grid, pose) -> Image.Image:
    face = pose.face
    size = grid.size
    ground = grid.ground
    if pose.action != "idle" or pose.head != 0:
        return _affine_body(crop, grid, min(1.06, face.body_scale), face.squash * 0.5, face.body_angle * 0.6)

    # 凑近玻璃时以发冠偏下位置作为缩放基准，保留头顶蝴蝶结完整轮廓并使鞋底自然落出窗下沿。
    zoom_anchor = float(grid.crown + grid.at(0, 1, 5))
    out = _affine_body(crop, grid, face.body_scale, face.squash, face.body_angle, anchor_y=zoom_anchor)
    t = face.eye_phase * _HOLD_MS["knock_glass"]
    fade = smooth(face.accent_level / 0.30)
    if fade <= 0.02 or t >= 2420:
        return out

    dst = out.load()
    cx = grid.axis2 / 2.0

    # 雾气云团先随哈气扩散，再在擦拭阶段被清空出圆形透明视窗。
    if t < 310:
        fog_alpha = 0.0
    elif t < 680:
        fog_alpha = smooth((t - 310) / 340) * fade
    elif t < 1480:
        fog_alpha = 0.96 * fade
    elif t < 2320:
        base_rem = 0.72 - 0.62 * smooth((t - 1560) / 720)
        fog_alpha = (0.0 if size < 36 else base_rem) * fade
    else:
        fog_alpha = 0.0

    if fog_alpha > 0.03:
        grow = smooth((t - 310) / 340)
        fog_cx = cx
        fog_cy = size * 0.48
        rx_fog = size * (0.15 + 0.27 * grow)
        ry_fog = size * (0.11 + 0.18 * grow)

        wipe_prog = smooth((t - 680) / 680) if t >= 680 else 0.0
        wipe_shift = sin(tau * (t - 680) / 400) * size * 0.055 * (1.0 - wipe_prog) if 680 <= t < 1480 else 0.0
        clear_cx = cx + wipe_shift
        clear_cy = size * 0.48
        clear_rx = size * (0.285 * wipe_prog + (0.045 * smooth((t - 1480) / 300) if t >= 1480 else 0.0))
        clear_ry = size * (0.215 * wipe_prog + (0.085 * smooth((t - 1480) / 260) if t >= 1480 else 0.0))

        x0 = max(2, int(fog_cx - rx_fog - 2))
        x1 = min(size - 3, int(fog_cx + rx_fog + 2))
        y0 = max(2, int(fog_cy - ry_fog - 2))
        y1 = min(ground - 2, int(fog_cy + ry_fog + 2))

        eye_top = grid.eye_top - 1
        eye_bot = grid.eye_bottom + 1
        c_white, c_frost, c_cyan = ord("W"), ord("w"), ord("u")
        for row in range(y0, y1 + 1):
            ny = (row - fog_cy) / max(1.0, ry_fog)
            in_eye = eye_top <= row <= eye_bot
            for col in range(x0, x1 + 1):
                nx = (col - fog_cx) / max(1.0, rx_fog)
                lobe = 0.07 * sin(nx * 4.2 + ny * 3.1)
                dist = hypot(nx, ny) - lobe
                if dist > 1.0:
                    continue
                clear_d = 2.0
                if wipe_prog > 0.04:
                    clear_d = hypot((col - clear_cx) / max(1.0, clear_rx), (row - clear_cy) / max(1.0, clear_ry))
                    if clear_d < 0.88:
                        continue
                density = smooth((1.0 - dist) / 0.40) * fog_alpha
                if size < 40 and in_eye:
                    density *= 0.42
                if wipe_prog > 0.08 and 0.88 <= clear_d <= 1.06:
                    if ((col + row) & 1) == 0:
                        dst[col, row] = c_white if ny < 0 else c_frost
                    continue
                bayer = (_BAYER4[row & 3][col & 3] + 0.5) / 16.0
                val = dst[col, row]
                sheen = abs((nx + ny * 0.72) + 0.36) < 0.09 or abs((nx + ny * 0.72) - 0.56) < 0.06
                if val != 0:
                    if bayer < density * 0.66:
                        dst[col, row] = c_white if sheen else _FROST_TINT_MAP.get(val, c_frost)
                elif bayer < density * (0.48 if size >= 36 else 0.28):
                    if sheen:
                        dst[col, row] = c_white
                    elif dist > 0.72:
                        dst[col, row] = c_cyan if ((col + row) & 1) == 0 else c_frost
                    else:
                        dst[col, row] = c_frost

    # 敲击阶段在抬起指尖外侧激起双层扩散圆环、短冲击线与轻敲星芒。
    for start_ms, dur_ms, ox, oy in ((1560, 400, 0.21, 0.515), (1880, 400, 0.18, 0.545)):
        if start_ms <= t <= start_ms + dur_ms:
            kt = (t - start_ms) / dur_ms
            kcx = cx + size * ox
            kcy = size * oy
            r_out = size * (0.055 + 0.175 * smooth(kt))
            thick = max(0.85, size * 0.017)
            _draw_indexed_ring(
                dst,
                kcx,
                kcy,
                r_out,
                size,
                ground,
                thick,
                ord("g"),
                ord("u"),
                ord("W") if kt < 0.68 else ord("w"),
            )
            if kt < 0.78 and size >= 40:
                r_in = size * (0.022 + 0.11 * smooth(kt))
                _draw_indexed_ring(
                    dst, kcx, kcy, r_in, size, ground, max(0.7, thick * 0.72), ord("u"), ord("w"), ord("W")
                )
            if kt < 0.46:
                star_r = max(1, pixel(size * (0.044 * (1.0 - kt * 1.3))))
                _draw_indexed_star(dst, int(round(kcx)), int(round(kcy)), star_r, size, ground, "g", "u")
                if size >= 62:
                    tick_r = r_out + size * 0.042
                    for ang in (-0.85, -0.20, 0.45, 2.35):
                        for step in range(2):
                            tx = int(round(kcx + cos(ang) * (tick_r + step)))
                            ty = int(round(kcy + sin(ang) * (tick_r + step)))
                            if 1 <= tx <= size - 2 and 1 <= ty <= ground - 1:
                                dst[tx, ty] = ord("g") if step else ord("u")

    return _ground_align(out, grid)


def _transform_heart_toss(crop: Image.Image, grid, pose) -> Image.Image:
    face = pose.face
    size = grid.size
    ground = grid.ground
    if pose.action != "idle" or pose.head != 0:
        return _affine_body(crop, grid, min(1.04, face.body_scale), face.squash * 0.6, face.body_angle * 0.6)

    out = _affine_body(crop, grid, face.body_scale, face.squash, face.body_angle)
    t = face.eye_phase * _HOLD_MS["heart_toss"]
    fade = smooth(face.accent_level / 0.30)
    if fade <= 0.02 or t >= 2000:
        return out

    dst = out.load()
    cx = grid.axis2 / 2.0

    if 460 <= t < 1240:
        u = (t - 460.0) / 780.0
        persp = 0.30 + 0.95 * (0.40 * u + 0.60 * u * u)
        if u > 0.85:
            persp += 0.06 * sin(pi * (u - 0.85) / 0.15)
        hcx, hcy = _heart_flight_center(cx, size, u)
        base_r = size * 0.165
        radius = base_r * persp * fade
        for lag, edge_c, mid_c in ((0.18, "O", "G"), (0.32, "r", "p")):
            tu = u - lag
            if tu > 0.02:
                tx, ty = _heart_flight_center(cx, size, tu)
                _draw_indexed_star(
                    dst, int(round(tx)), int(round(ty)), max(1, pixel(size * 0.028)), size, ground, edge_c, mid_c
                )
        _draw_3d_heart(dst, hcx, hcy, radius, size, ground, style="ruby")
    elif 1240 <= t <= 1980:
        bt = (t - 1240.0) / 740.0
        burst_cx = cx
        burst_cy = size * 0.44
        if bt < 0.26:
            ring_r = size * (0.10 + 0.21 * smooth(bt / 0.26))
            _draw_indexed_ring(
                dst,
                burst_cx,
                burst_cy,
                ring_r,
                size,
                ground,
                max(0.8, size * 0.016),
                ord("r"),
                ord("P"),
                ord("W"),
            )
        petal_set = _PETAL_LARGE if size >= 70 else (_PETAL_MEDIUM if size >= 40 else _PETAL_SMALL)
        lilac_set = _LILAC_LARGE if size >= 70 else (_LILAC_MEDIUM if size >= 40 else _LILAC_SMALL)
        ease_out = 1.0 - (1.0 - min(1.0, bt * 1.85)) ** 2.3
        burst_specs = (
            (-2.72, 0.43, 0),
            (-2.22, 0.39, 2),
            (-1.68, 0.37, 1),
            (-1.08, 0.39, 2),
            (-0.44, 0.44, 0),
            (0.18, 0.42, 2),
            (0.76, 0.40, 1),
            (1.36, 0.38, 2),
            (1.94, 0.39, 0),
            (2.48, 0.41, 2),
            (2.96, 0.43, 1),
            (-0.82, 0.34, 0),
        )
        alpha_drop = 1.0 - smooth((bt - 0.74) / 0.24)
        if alpha_drop > 0.05:
            count = 12 if size >= 52 else (8 if size >= 36 else 6)
            for idx in range(count):
                ang, reach, kind = burst_specs[idx]
                dist = size * reach * ease_out
                px = int(round(burst_cx + cos(ang) * dist + sin(bt * tau + idx) * size * 0.025))
                py = int(round(burst_cy + sin(ang) * dist + size * 0.11 * bt * bt))
                if not (2 <= px <= size - 3 and 2 <= py <= ground - 2):
                    continue
                if kind == 0:
                    glyph = petal_set[int(bt * 6 + idx) % 2]
                    _stamp_indexed_safe(dst, px, py, glyph, size, ground)
                elif kind == 1:
                    glyph = lilac_set[int(bt * 6 + idx) % 2]
                    _stamp_indexed_safe(dst, px, py, glyph, size, ground)
                else:
                    star_r = max(1, pixel(size * (0.042 if idx % 3 == 0 else 0.028) * alpha_drop))
                    _draw_indexed_star(dst, px, py, star_r, size, ground, "O", "G")

    return _ground_align(out, grid)


def _transform_paper_doll(crop: Image.Image, grid, pose) -> Image.Image:
    face = pose.face
    size = grid.size
    ground = grid.ground
    t = face.eye_phase * _HOLD_MS["paper_doll"]
    fade = smooth(face.accent_level / 0.30)

    # 非正面待机状态下仅轻度横向压缩，避免转身或跳跃时剪影断裂。
    if pose.action != "idle" or pose.head != 0:
        flat = smooth((t - 320) / 420) * (1.0 - smooth((t - 1800) / 180)) if 320 <= t <= 1980 else 0.0
        mild_sx = 1.0 - 0.22 * flat * fade
        cx = grid.axis2 / 2.0
        cy = float(ground)
        inv_sx = 1.0 / max(0.72, mild_sx)
        out = crop.transform(
            (size, size),
            Image.Transform.AFFINE,
            (inv_sx, 0.0, cx - inv_sx * cx, 0.0, 1.0, cy - cy),
            resample=Image.Resampling.NEAREST,
            fillcolor=0,
        )
        return _ground_align(out, grid)

    if t < 320 or t >= 1980 or fade <= 0.02:
        return _affine_body(crop, grid, face.body_scale, face.squash, face.body_angle)

    sway_x = 0.0
    tilt = 0.0
    snap_flash = 0.0
    if t < 740:
        u = smooth((t - 320) / 420)
        signed_sx = 1.0 - 0.86 * u
    elif t < 1800:
        ft = (t - 740.0) / 1060.0
        sway = sin(tau * ft)
        sway_x = sway * size * 0.075
        tilt = -8.5 * sway
        if ft < 0.22:
            signed_sx = 0.14 + 0.16 * sin(pi * ft / 0.22)
        elif ft < 0.56:
            signed_sx = -0.14 - 0.22 * sin(pi * (ft - 0.22) / 0.34)
        elif ft < 0.90:
            signed_sx = 0.14 + 0.18 * sin(pi * (ft - 0.56) / 0.34)
        else:
            signed_sx = 0.14 + 0.02 * ((ft - 0.90) / 0.10)
    else:
        u = (t - 1800.0) / 180.0
        if u < 0.65:
            signed_sx = 0.16 + 0.92 * smooth(u / 0.65)
        else:
            signed_sx = 1.08 - 0.08 * smooth((u - 0.65) / 0.35)
        snap_flash = sin(pi * min(1.0, max(0.0, (u - 0.15) / 0.85)))

    mag_x = max(0.14, abs(signed_sx))
    is_back = signed_sx < 0
    src = crop.load()
    out = Image.new("L", (size, size), 0)
    dst = out.load()
    cx = grid.axis2 / 2.0
    center_x = cx + sway_x
    edge_side = 1 if sway_x >= 0 else -1
    show_card_edge = mag_x < 0.58
    edge_px = 2 if size >= 62 else 1

    c_out, c_trim, c_paper, c_mid, c_pink, c_white = ord("#"), ord("x"), ord("h"), ord("P"), ord("p"), ord("W")
    c_violet, c_lav, c_gold = ord("U"), ord("v"), ord("G")

    for row in range(ground + 1):
        row_min = -1
        row_max = -1
        for col in range(size):
            if src[col, row] != 0:
                if row_min < 0:
                    row_min = col
                row_max = col
        if row_min < 0:
            continue
        dst_left = max(1, int(round(center_x + (row_min - cx) * mag_x)))
        dst_right = min(size - 2, int(round(center_x + (row_max - cx) * mag_x)))
        if dst_right - dst_left < 2:
            mid = max(2, min(size - 3, int(round(center_x))))
            dst_left = mid - 1
            dst_right = mid + 1
        span = max(1, dst_right - dst_left)

        for col in range(dst_left, dst_right + 1):
            if is_back:
                if col == dst_left or col == dst_right or row <= grid.crown + 1 or row == ground:
                    dst[col, row] = c_out
                elif size >= 50 and (col == dst_left + 1 or col == dst_right - 1):
                    dst[col, row] = c_trim if (row & 3) != 0 else c_pink
                else:
                    u_col = (col - dst_left) / span
                    v_row = row / max(1.0, float(ground))
                    emblem_d = abs(u_col - 0.5) * 2.2 + abs(v_row - 0.45) * 5.2
                    band_line = size >= 54 and (abs(v_row - 0.28) < 0.015 or abs(v_row - 0.64) < 0.015)
                    if emblem_d < 0.30 and size >= 36:
                        dst[col, row] = c_gold if emblem_d < 0.14 else c_violet
                    elif emblem_d < 0.48 and size >= 54:
                        dst[col, row] = c_lav
                    elif band_line and 0.18 <= u_col <= 0.82:
                        dst[col, row] = c_pink if ((col + row) & 1) == 0 else c_lav
                    elif abs((u_col * 0.9 - v_row * 0.55) + 0.05) < 0.09:
                        dst[col, row] = c_white
                    elif v_row < 0.46:
                        dst[col, row] = c_paper
                    else:
                        dst[col, row] = c_mid
            else:
                sx = max(row_min, min(row_max, int(round(cx + (col - center_x) / mag_x))))
                val = src[sx, row]
                if not val:
                    val = c_mid
                if show_card_edge and (col == dst_left or col == dst_right):
                    val = c_out
                dst[col, row] = val

        # 纸片压薄后在侧缘绘制樱粉卡片厚度与高光边。
        if show_card_edge:
            for step in range(1, edge_px + 2):
                ec = dst_right + step if edge_side > 0 else dst_left - step
                if not 1 <= ec <= size - 2:
                    continue
                if step == edge_px + 1:
                    dst[ec, row] = c_out
                elif step == 1:
                    dst[ec, row] = c_white if (row % 5) in (0, 1) else c_mid
                else:
                    dst[ec, row] = c_pink

    if abs(tilt) > 0.25:
        out = out.rotate(
            tilt,
            resample=Image.Resampling.NEAREST,
            center=(center_x, float(ground)),
            fillcolor=0,
        )
    out = _ground_align(out, grid)
    dst = out.load()

    if 740 <= t <= 1840:
        pt = (t - 740.0) / 1100.0
        petal_set = _PETAL_LARGE if size >= 70 else (_PETAL_MEDIUM if size >= 40 else _PETAL_SMALL)
        for idx, (base_x, phase_off) in enumerate(((0.22, 0.0), (0.78, 0.36))):
            pp = (pt + phase_off) % 1.0
            px = int(round(size * base_x + sin(tau * pp + idx * 1.7) * size * 0.055))
            py = int(round(size * (0.16 + 0.58 * pp)))
            glyph = petal_set[int(pp * 6 + idx) % 2]
            _stamp_indexed_safe(dst, px, py, glyph, size, ground)

    if snap_flash > 0.25:
        star_r = max(1, pixel(size * 0.036 * snap_flash))
        for side in (-1, 1):
            sx = int(round(cx + side * size * 0.36))
            sy = int(round(size * 0.42))
            _draw_indexed_star(dst, sx, sy, star_r, size, ground, "O", "G")

    return _ground_align(out, grid)


def _transform_puff_cheeks(crop: Image.Image, grid, pose) -> Image.Image:
    face = pose.face
    size = grid.size
    ground = grid.ground
    if pose.action != "idle" or pose.head != 0:
        return _affine_body(crop, grid, min(1.01, face.body_scale), face.squash * 0.6, face.body_angle * 0.6)

    t = face.eye_phase * _HOLD_MS["puff_cheeks"]
    fade = smooth(face.accent_level / 0.30)
    work = crop.copy()

    if t < 380:
        puff = smooth(t / 340) * fade
    elif t < 1380:
        puff = fade
    elif t < 1540:
        puff = (1.0 - smooth((t - 1380) / 160)) * fade
    else:
        puff = 0.0

    # 沿下半张脸施加局部高斯横向鼓胀并叠加腮红鼓包与受压折纹，形成圆润鼓腮轮廓。
    if puff > 0.16:
        drop = max(-grid.crown, pixel(-pose.inhale * min(1, size * 0.02) - face.lift * size * 0.018))
        shift = pixel(face.lean * size * 0.021)
        cheek_y = grid.eye_bottom + max(1, grid.at(1, 2, 4)) + drop
        min_row = grid.eye_bottom + 1 + drop
        max_row = min(ground - 2, grid.chin + 1 + drop)

        if size >= 40:
            src_px = work.load()
            bulged = work.copy()
            bdst = bulged.load()
            face_cx = grid.axis2 / 2.0 + shift
            sigma = max(2.2, (grid.chin - grid.eye_bottom) * 0.56)
            face_half = size * 0.25
            max_expand = 0.175 * puff
            for row in range(max(min_row, int(cheek_y - sigma * 1.9)), min(max_row, int(cheek_y + sigma * 1.9)) + 1):
                bell = exp(-0.5 * ((row - cheek_y) / sigma) ** 2)
                if max_expand * bell <= 0.015:
                    continue
                for col in range(max(3, int(face_cx - face_half)), min(size - 3, int(face_cx + face_half) + 1)):
                    off = col - face_cx
                    radial_fade = smooth(1.0 - max(0.0, (abs(off) - face_half * 0.55) / (face_half * 0.45)))
                    row_scale = 1.0 + max_expand * bell * radial_fade
                    sx = int(round(face_cx + off / row_scale))
                    bdst[col, row] = src_px[sx, row] if 0 <= sx < size else 0
            work = bulged

        wdst = work.load()
        left_eye, right_eye = grid.pair(grid.eye, grid.eye_width)
        cheek_max_row = min(ground - 2, grid.chin - 1 + drop)
        if size >= 70:
            rx = 5.4 * puff * (size / 100.0)
            ry = 3.8 * puff * (size / 100.0)
        elif size >= 40:
            rx = max(2.2, 5.2 * puff * (size / 100.0))
            ry = max(1.6, 3.6 * puff * (size / 100.0))
        else:
            rx = max(1.0, 1.45 * puff)
            ry = 1.0

        c_rim, c_deep, c_mid, c_hi, c_spec = ord("x"), ord("c"), ord("b"), ord("h"), ord("W")
        for side, start in ((0, left_eye), (1, right_eye)):
            ccx = start + grid.eye_width * (0.20 if side == 0 else 0.80) + shift
            sign = -1 if side == 0 else 1
            for row in range(max(min_row, int(cheek_y - ry - 1)), min(cheek_max_row, int(cheek_y + ry + 1)) + 1):
                dy = (row - cheek_y) / max(0.8, ry)
                for col in range(max(3, int(ccx - rx - 1)), min(size - 4, int(ccx + rx + 1)) + 1):
                    dx = (col - ccx) / max(0.8, rx)
                    dist = hypot(dx, dy)
                    if dist > 1.0:
                        continue
                    if size < 40:
                        wdst[col, row] = c_deep if dist < 0.72 else c_mid
                    elif dist > 0.76 and (dy > 0.08 or dx * sign > 0.58):
                        wdst[col, row] = c_rim
                    elif dist > 0.44:
                        wdst[col, row] = c_deep
                    elif dx * sign > 0.06 and dy < 0.08 and size >= 58:
                        wdst[col, row] = c_spec if dist < 0.34 else c_hi
                    else:
                        wdst[col, row] = c_mid

    out = _affine_body(work, grid, face.body_scale, face.squash, face.body_angle)
    dst = out.load()
    cx = grid.axis2 / 2.0

    # 泄气阶段从嘴边吐出粉白心形小蒸汽并向右上方轻飘消散。
    if 1380 <= t <= 1840 and fade > 0.05:
        et = (t - 1380.0) / 460.0
        scale_p = smooth(et / 0.34) * (1.0 - smooth((et - 0.72) / 0.28))
        if scale_p > 0.08:
            pcx = cx + size * (0.07 + 0.24 * smooth(et))
            pcy = size * (0.50 - 0.24 * et - 0.04 * sin(pi * et))
            heart_r = max(2.2, size * 0.095 * scale_p)
            _draw_3d_heart(dst, pcx, pcy, heart_r, size, ground, style="puff")
            if et < 0.56 and size >= 44:
                tx = int(round(cx + size * (0.04 + 0.11 * et)))
                ty = int(round(size * (0.51 - 0.09 * et)))
                trail = (".x.", "xWx", ".P.") if size >= 70 else ("xW", "P.")
                _stamp_indexed_safe(dst, tx, ty, trail, size, ground)

    return _ground_align(out, grid)


def apply_creative_transform(crop: Image.Image, grid, pose) -> Image.Image | None:
    """对需要前景合成或整图变形的创意动态表情应用索引图层变换。

    :param crop: 角色原始索引图层。
    :param grid: 角色尺寸布局。
    :param pose: 当前帧姿态。
    :return: 变换后的 ``mode="L"`` 索引图层，未触发特殊变换时返回 ``None``。
    """
    face = pose.face
    if face.accent not in _TRANSFORM_ACCENTS:
        return None
    if abs(face.body_scale - 1.0) <= 1e-3 and abs(face.squash) <= 1e-3 and abs(face.body_angle) <= 0.25:
        return None
    if face.accent == "knock_glass":
        return _transform_knock_glass(crop, grid, pose)
    if face.accent == "heart_toss":
        return _transform_heart_toss(crop, grid, pose)
    if face.accent == "paper_doll":
        return _transform_paper_doll(crop, grid, pose)
    if face.accent == "puff_cheeks":
        return _transform_puff_cheeks(crop, grid, pose)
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


def _mirror(pattern):
    return tuple(line[::-1] for line in pattern)


def _has_active_transform(face: Face) -> bool:
    return abs(face.body_scale - 1.0) > 1e-3 or abs(face.squash) > 1e-3 or abs(face.body_angle) > 0.25


def _draw_knock_glass_accent(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    twinkle = int(face.eye_phase * 12) % 2
    if size < 40:
        corner = ("wu", "u.")
    elif size < 70:
        corner = ("wwu", "w..", "u..")
    else:
        corner = ("wwwwu", "wWW..", "w....", "u....")
    margin = grid.at(1, 2, 4)
    _outlined_stamp(ink, margin, grid.at(1, 2, 4), corner, size, max_row)
    if not peek:
        right_corner = _mirror(corner)
        _outlined_stamp(ink, size - len(right_corner[0]) - margin, grid.at(1, 2, 4), right_corner, size, max_row)
    if size >= 44:
        glint_col = grid.at(4, 8, 15) if peek else size - grid.at(4, 8, 15)
        glint_row = grid.at(3, 6, 13) + twinkle
        _safe_spark(
            ink,
            glint_col,
            glint_row,
            max(1, pixel(size * (0.032 if twinkle else 0.022))),
            size,
            max_row,
            edge="g",
            mid="u",
        )


def _draw_heart_toss_accent(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    twinkle = int(face.eye_phase * 10) % 2
    t = face.eye_phase * _HOLD_MS["heart_toss"]
    heart_flying = (
        pose.action == "idle"
        and pose.head == 0
        and not pose.gesture
        and _has_active_transform(face)
        and 460 <= t < 1240
    )
    if not heart_flying:
        if size < 40:
            mini_heart = ("j.j", "kjk", ".j.")
        elif size < 70:
            mini_heart = (".j.j.", "jWkj.", "jkjj.", ".jjj.", "..j..")
        else:
            mini_heart = (".kk.kk.", "kWWkkkj", "kWkkkkj", "jkkkkji", ".jkkji.", "..jji..", "...i...")
        margin = grid.at(1, 2, 5)
        col = margin if peek else size - len(mini_heart[0]) - margin
        row = grid.at(1, 3, 6) + (0 if twinkle else 1)
        _outlined_stamp(ink, col, row, mini_heart, size, max_row)
    if not peek and size >= 36:
        _safe_spark(
            ink,
            grid.at(4, 8, 14),
            grid.at(3, 7, 13),
            max(1, pixel(size * (0.034 if not twinkle else 0.024))),
            size,
            max_row,
            edge="O",
            mid="G",
        )


def _draw_paper_doll_accent(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    t = face.eye_phase * _HOLD_MS["paper_doll"]
    # 正面纸片漂浮阶段已由前景绘制 2 片飘落樱瓣，此处跳过顶部角标花瓣以避免重复堆叠。
    if (
        pose.action == "idle"
        and pose.head == 0
        and not pose.gesture
        and _has_active_transform(face)
        and 740 <= t <= 1840
    ):
        return
    p = face.eye_phase
    if size < 40:
        petal = ("pW", "r.")
    elif size < 70:
        petal = (".pp", "pWp", "r..")
    else:
        petal = ("..pp", ".pWp", "pPr.", "r...")
    margin = grid.at(1, 2, 5)
    drift = pixel(sin(tau * p * 3.0) * size * 0.025)
    _outlined_stamp(ink, margin + drift, grid.at(2, 4, 9), petal, size, max_row)
    if not peek:
        _outlined_stamp(ink, size - len(petal[0]) - margin - drift, grid.at(2, 5, 11), _mirror(petal), size, max_row)


def _draw_puff_cheeks_accent(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    t = face.eye_phase * _HOLD_MS["puff_cheeks"]
    if pose.action == "idle" and pose.head == 0 and not pose.gesture and _has_active_transform(face) and t >= 1380:
        return
    pulse = int(face.eye_phase * 12) % 2
    if size < 40:
        puff = ("pW", "Pp")
    elif size < 70:
        puff = (".pP.", "pWWP", ".PP.")
    else:
        puff = ("..pP..", ".pWWP.", "pWWPPp", ".pPPP.")
    margin = grid.at(2, 4, 7)
    row = grid.at(3, 7, 15) - pulse
    _outlined_stamp(ink, margin, row, puff, size, max_row)
    if not peek:
        _outlined_stamp(ink, size - len(puff[0]) - margin, row + pulse, _mirror(puff), size, max_row)


@lru_cache(maxsize=128)
def _build_loading_ring_pattern(bucket: int, head_idx: int, is_done: bool, flash: int) -> tuple[str, ...]:
    trail_keys = ("W", "G", "O", "l", "v", "V", "V", "U")
    if bucket == 0:
        if is_done:
            return (
                ("..C..", ".CWC.", "MWWWM", ".CMC.", "..M..")
                if flash
                else ("..M..", ".CMC.", "CWWWC", ".CWC.", "..C..")
            )
        coords = ((2, 0), (3, 1), (4, 2), (3, 3), (2, 4), (1, 3), (0, 2), (1, 1))
        small = [["."] * 5 for _ in range(5)]
        for idx, (col, row) in enumerate(coords):
            small[row][col] = trail_keys[(head_idx - idx) % 8]
        return tuple("".join(row) for row in small)

    if bucket == 1:
        dim = 11
        ring_r = 4.0
        bead_r = 0.95
    else:
        dim = 19
        ring_r = 7.4
        bead_r = 1.65

    grid_chars = [["."] * dim for _ in range(dim)]
    center = (dim - 1) / 2.0

    if is_done:
        for row in range(dim):
            for col in range(dim):
                dist = hypot(col - center, row - center)
                if abs(dist - ring_r) <= bead_r * 0.78:
                    if abs(dist - ring_r) <= bead_r * 0.34:
                        grid_chars[row][col] = "W" if ((col + row + flash) & 1) == 0 else "C"
                    else:
                        grid_chars[row][col] = "C" if flash else "M"
        mid = dim // 2
        if bucket == 2:
            core = (
                ("..C..", ".CWC.", "CWWWC", ".CWC.", "..M..")
                if flash
                else ("..M..", ".CMC.", "CMWMC", ".CMC.", "..M..")
            )
            for dy, line in enumerate(core):
                for dx, key in enumerate(line):
                    if key != ".":
                        grid_chars[mid - 2 + dy][mid - 2 + dx] = key
        else:
            grid_chars[mid][mid] = "W"
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                grid_chars[mid + dy][mid + dx] = "C" if flash else "M"
    else:
        for idx in range(8):
            ang = -pi / 2.0 + idx * tau / 8.0
            bx = center + cos(ang) * ring_r
            by = center + sin(ang) * ring_r
            lag = (head_idx - idx) % 8
            key = trail_keys[lag]
            for row in range(dim):
                for col in range(dim):
                    if hypot(col - bx, row - by) <= bead_r:
                        if lag == 0 and hypot(col - bx, row - by) <= bead_r * 0.55:
                            grid_chars[row][col] = "W"
                        elif lag == 0:
                            grid_chars[row][col] = "G"
                        else:
                            grid_chars[row][col] = key
        if bucket == 2:
            mid = dim // 2
            cog = (
                (".U.U.", "UVGVU", ".GWG.", "UVGVU", ".U.U.")
                if head_idx % 2
                else ("..U..", ".VGV.", "UGWGU", ".VGV.", "..U..")
            )
            for dy, line in enumerate(cog):
                for dx, key in enumerate(line):
                    if key != ".":
                        grid_chars[mid - 2 + dy][mid - 2 + dx] = key

    return tuple("".join(row) for row in grid_chars)


def _draw_loading_doll_accent(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    peek = pose.gesture == "peek"
    t = face.eye_phase * _HOLD_MS["loading_doll"]
    is_done = t >= 1760.0
    head_idx = int(t / 120.0) % 8
    flash = int(t / 80.0) % 2
    margin = grid.at(1, 2, 4)

    bucket = 0 if size < 40 else (1 if size < 70 else 2)
    ring_pat = _build_loading_ring_pattern(bucket, head_idx, is_done, flash)
    ring_w = len(ring_pat[0])
    ring_h = len(ring_pat)
    ring_left = margin if peek else size - ring_w - margin
    ring_top = grid.at(1, 2, 5)
    _outlined_stamp(ink, ring_left, ring_top, ring_pat, size, max_row)

    if is_done:
        star_col = size - grid.at(4, 9, 16) if peek else grid.at(4, 9, 16)
        star_row = grid.at(3, 7, 15)
        _safe_spark(ink, star_col, star_row, max(1, pixel(size * 0.044)), size, max_row, edge="O", mid="G")
        if size >= 68:
            _safe_spark(ink, star_col + (7 if not peek else -7), star_row - 6, 2, size, max_row, edge="M", mid="C")
            _safe_spark(
                ink,
                ring_left - 4 if not peek else ring_left + ring_w + 3,
                ring_top + ring_h + 2,
                2,
                size,
                max_row,
                edge="O",
                mid="G",
            )
    elif size >= 40:
        steam = ("..LL..", ".LWWL.", "LWWlhL", ".lhh..") if size >= 70 else (".LL.", "LWWl", ".lh.")
        sp = (t / 760.0) % 1.0
        if sp < 0.86:
            sway = pixel(sin(tau * sp) * size * 0.024)
            scol = size - len(steam[0]) - margin + sway if peek else margin + sway
            srow = pixel(size * (0.20 - 0.14 * sp))
            _outlined_stamp(ink, scol, srow, steam, size, max_row)


_CREATIVE_ACCENTS: dict[str, Callable] = {
    "knock_glass": _draw_knock_glass_accent,
    "heart_toss": _draw_heart_toss_accent,
    "paper_doll": _draw_paper_doll_accent,
    "puff_cheeks": _draw_puff_cheeks_accent,
    "loading_doll": _draw_loading_doll_accent,
}


def draw_creative_accent(ink, grid, pose) -> bool:
    """绘制 5 个创意动态表情的专属装饰特效。

    :param ink: 目标像素画布。
    :param grid: 角色尺寸布局。
    :param pose: 当前帧姿态。
    :return: 特效名称属于该模块时返回 ``True``，否则返回 ``False``。
    """
    face = pose.face
    handler = _CREATIVE_ACCENTS.get(face.accent)
    if handler is None:
        return False
    if face.accent_level > 0.25:
        handler(ink, grid, pose, max(2, grid.chin - 2))
    return True
