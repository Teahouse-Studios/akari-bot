from dataclasses import replace
from functools import cache, lru_cache
from math import cos, sin, tau

from PIL import Image

from pixel_actor.face import blink, smooth
from pixel_actor.layout import layout, pixel
from pixel_actor.model import Face

from .expressions_active import (
    DURATIONS_ACTIVE,
    EXPRESSIONS_ACTIVE,
    NO_BLINK_ACTIVE,
    animate_active,
)
from .expressions_comedy import (
    DURATIONS_COMEDY,
    EXPRESSIONS_COMEDY,
    NO_BLINK_COMEDY,
    animate_comedy,
)
from .expressions_creative import (
    DURATIONS_CREATIVE,
    EXPRESSIONS_CREATIVE,
    NO_BLINK_CREATIVE,
    animate_creative,
)
from .expressions_kinetic import (
    DURATIONS_KINETIC,
    EXPRESSIONS_KINETIC,
    NO_BLINK_KINETIC,
    animate_kinetic,
)
from .front import EYE_BOX, MOUTH, master
from .ink import PAD

EXPRESSIONS = {
    "smile": Face(),
    "happy": Face(
        0,
        0,
        1,
        blush=0.7,
        jaw=0.65,
        lift=0.4,
        arm_weight=1.0,
        arm_lx=29.5,
        arm_ly=57.0,
        arm_rx=70.5,
        arm_ry=57.0,
    ),
    "laugh": Face(
        0,
        0,
        1,
        blush=1,
        jaw=1,
        arm_weight=1.0,
        arm_lx=26.0,
        arm_ly=53.5,
        arm_rx=74.0,
        arm_ry=53.5,
    ),
    "surprise": Face(
        1.25,
        1.25,
        brow=1,
        smile=0,
        jaw=0.8,
        accent="exclaim",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=31.0,
        arm_ly=57.5,
        arm_rx=69.0,
        arm_ry=57.5,
    ),
    "shy": Face(
        0.83,
        0.83,
        gaze=-1,
        down=1,
        blush=1,
        lean=-0.45,
        lift=-0.8,
        accent="blush_puff",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=45.0,
        arm_ly=68.0,
        arm_rx=55.0,
        arm_ry=68.0,
        arm_fold="in",
    ),
    "puzzled": Face(
        0.59,
        1.1,
        brow=0.9,
        gaze=1,
        smile=0,
        jaw=0.44,
        lean=1,
        arm_weight=1.0,
        arm_lx=27.0,
        arm_ly=66.0,
        arm_rx=57.0,
        arm_ry=57.5,
        arm_fold="right",
    ),
    "sad": Face(
        0.83,
        0.83,
        brow=0.8,
        smile=-1,
        tear=1,
        lift=-0.5,
        arm_weight=1.0,
        arm_lx=44.0,
        arm_ly=68.5,
        arm_rx=56.0,
        arm_ry=68.5,
        arm_fold="in",
    ),
    "angry": Face(
        0.63,
        0.63,
        brow=-0.9,
        blush=0.75,
        smile=-0.3,
        mouth_style="pout",
        accent="anger",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=36.8,
        arm_ly=69.5,
        arm_rx=63.2,
        arm_ry=69.5,
        arm_fold="in",
    ),
    "sleepy": Face(
        0.42,
        0.42,
        gaze=0,
        down=0.7,
        smile=0,
        lift=-1,
        accent="zzz",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=41.0,
        arm_ly=56.5,
        arm_rx=69.0,
        arm_ry=70.5,
        arm_fold="left",
    ),
    "wink": Face(
        0,
        1,
        1,
        blush=0.7,
        smile=1,
        jaw=0.3,
        lean=-0.5,
        accent="wink_star",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=36.8,
        arm_ly=69.5,
        arm_rx=70.5,
        arm_ry=56.0,
        arm_fold="left",
    ),
    "question": Face(
        1,
        0.76,
        brow=0.9,
        gaze=1,
        smile=0,
        jaw=0.5,
        lean=-0.72,
        question=1,
        arm_weight=1.0,
        arm_lx=25.0,
        arm_ly=62.0,
        arm_rx=58.0,
        arm_ry=57.5,
        arm_fold="right",
    ),
    "cry": Face(
        0,
        0,
        brow=1,
        blush=0.8,
        smile=-1,
        jaw=1,
        sob=1,
        arm_weight=1.0,
        arm_lx=38.5,
        arm_ly=57.5,
        arm_rx=61.5,
        arm_ry=57.5,
        arm_fold="in",
    ),
    "love": Face(
        blush=1,
        jaw=0.8,
        heart=1,
        arm_weight=1.0,
        arm_lx=42.0,
        arm_ly=61.5,
        arm_rx=58.0,
        arm_ry=61.5,
        arm_fold="in",
    ),
    "sparkle": Face(
        blush=0.6,
        jaw=0.65,
        star=1,
        arm_weight=1.0,
        arm_lx=42.5,
        arm_ly=64.0,
        arm_rx=57.5,
        arm_ry=64.0,
        arm_fold="in",
    ),
    "dizzy": Face(
        smile=0,
        jaw=0.65,
        spiral=1,
        arm_weight=1.0,
        arm_lx=24.0,
        arm_ly=63.0,
        arm_rx=76.0,
        arm_ry=63.0,
    ),
    "think": Face(
        0.82,
        0.82,
        down=-0.55,
        smile=0.15,
        jaw=0.12,
        lean=0.65,
        accent="gear",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=41.0,
        arm_ly=68.0,
        arm_rx=56.0,
        arm_ry=57.0,
        arm_fold="in",
    ),
    "eureka": Face(
        1.15,
        1.15,
        brow=0.75,
        blush=0.6,
        smile=1,
        jaw=0.75,
        lift=0.45,
        eye_style="spark",
        accent="starburst",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=37.5,
        arm_ly=68.5,
        arm_rx=70.0,
        arm_ry=54.5,
        arm_fold="left",
        arm_prop="book",
    ),
    "glitch": Face(
        0.68,
        0.68,
        brow=0.65,
        blush=0.78,
        smile=0,
        jaw=0.38,
        lift=-0.3,
        eye_style="dazed",
        accent="glitch",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=31.5,
        arm_ly=70.0,
        arm_rx=70.0,
        arm_ry=56.0,
    ),
    "revive": Face(
        1.1,
        1.1,
        brow=0.35,
        blush=0.7,
        smile=1,
        jaw=0.75,
        lift=0.45,
        eye_style="spark",
        accent="revive",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=26.0,
        arm_ly=54.5,
        arm_rx=74.0,
        arm_ry=54.5,
    ),
    "proud": Face(
        0.68,
        0.68,
        brow=0.4,
        blush=0.55,
        smile=1,
        mouth_style="cat",
        accent="proud",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=36.8,
        arm_ly=69.5,
        arm_rx=69.0,
        arm_ry=57.0,
        arm_fold="left",
    ),
    "flustered": Face(
        blush=1.2,
        smile=0,
        jaw=0.3,
        lift=-0.45,
        eye_style="tight",
        mouth_style="wavy",
        accent="steam",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=41.5,
        arm_ly=58.0,
        arm_rx=58.5,
        arm_ry=58.0,
        arm_fold="in",
    ),
    "bloom": Face(
        blush=0.6,
        smile=1,
        jaw=0.35,
        accent="petal",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=25.0,
        arm_ly=62.0,
        arm_rx=75.0,
        arm_ry=62.0,
    ),
    "panic": Face(
        1.12,
        1.12,
        brow=0.9,
        blush=0.72,
        smile=-0.2,
        jaw=0.15,
        lift=-0.25,
        eye_style="watery",
        mouth_style="wavy",
        accent="sweat",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=31.0,
        arm_ly=59.0,
        arm_rx=69.0,
        arm_ry=61.0,
    ),
    "hum": Face(
        0,
        0,
        1,
        blush=0.45,
        smile=1,
        jaw=0.35,
        accent="note",
        accent_level=1,
        arm_weight=1.0,
        arm_lx=31.0,
        arm_ly=63.5,
        arm_rx=69.0,
        arm_ry=63.5,
    ),
    **EXPRESSIONS_COMEDY,
    **EXPRESSIONS_ACTIVE,
    **EXPRESSIONS_KINETIC,
    **EXPRESSIONS_CREATIVE,
}

FACE_DURATIONS = {
    "happy": 220,
    "sleepy": 240,
    "wink": 120,
    "surprise": 120,
    "eureka": 140,
    "glitch": 100,
    "panic": 120,
    "flustered": 140,
    "revive": 160,
    "bloom": 200,
    **DURATIONS_COMEDY,
    **DURATIONS_ACTIVE,
    **DURATIONS_KINETIC,
    **DURATIONS_CREATIVE,
}

NO_BLINK_FACES = (
    frozenset(
        (
            "happy",
            "laugh",
            "wink",
            "sleepy",
            "sad",
            "cry",
            "love",
            "sparkle",
            "dizzy",
            "glitch",
            "flustered",
            "panic",
            "hum",
            "revive",
        )
    )
    | NO_BLINK_COMEDY
    | NO_BLINK_ACTIVE
    | NO_BLINK_KINETIC
    | NO_BLINK_CREATIVE
)


def animate_face(name: str, target: Face, elapsed: int, side: str = "right") -> Face:
    t = max(0, elapsed)
    if name == "smile":
        return target
    if name == "happy":
        pulse = (1 - cos(tau * t / 640)) / 2
        sway = sin(tau * t / 1280)
        return replace(
            target,
            lift=-0.38 + 0.24 * pulse,
            blush=0.7 + 0.15 * pulse,
            arm_lx=29.5 - 1.0 * pulse,
            arm_ly=57.0 - 2.2 * pulse,
            arm_rx=70.5 + 1.0 * pulse,
            arm_ry=57.0 - 2.2 * pulse,
            body_scale=0.98 + 0.012 * pulse,
            body_angle=2.6 * sway,
            head_angle=4.2 * sway,
            squash=0.045 - 0.025 * pulse,
        )
    if name == "laugh":
        pulse = (1 - cos(tau * t / 320)) / 2
        sway = sin(tau * t / 640)
        head_sway = sin(tau * t / 640 + 0.45)
        return replace(
            target,
            lift=-0.50 + 0.34 * pulse,
            jaw=0.65 + 0.35 * pulse,
            arm_lx=26.0 - 1.0 * pulse,
            arm_ly=53.5 - 2.2 * pulse,
            arm_rx=74.0 + 1.0 * pulse,
            arm_ry=53.5 - 2.2 * pulse,
            body_scale=0.975 + 0.015 * pulse,
            body_angle=3.2 * sway,
            head_angle=4.6 * head_sway,
            squash=0.055 - 0.032 * pulse,
        )
    if name == "surprise":
        hop = 0.18 * sin(tau * t / 480) if t < 240 else 0.0
        openness = 1.25 * blink(t - 480) if 480 <= t <= 680 else target.right
        if t < 720:
            level = 0.72 + 0.28 * abs(sin(tau * t / 240))
        else:
            level = max(0.55, 1.0 - (t - 720) / 800 * 0.45)
        ease = smooth((t - 240) / 280) if t >= 240 else 0.0
        tremor = 0.4 * sin(tau * t / 240) if t < 720 else 0.0
        if t < 220:
            pop = sin(tau * (t / 220) / 2)
            body_scale = 1.0 + 0.015 * pop
            squash = 0.025 * pop
            body_angle = -2.2 * pop
            head_angle = 4.2 * pop
        elif t < 440:
            land = sin(tau * ((t - 220) / 220) / 2)
            body_scale = 1.0 - 0.01 * land
            squash = 0.05 * land
            body_angle = 1.8 * land
            head_angle = -2.2 * land
        elif t < 720:
            decay = 1.0 - smooth((t - 440) / 280)
            body_scale = 1.0 - 0.005 * decay
            squash = 0.02 * decay
            body_angle = -1.0 * decay * sin(tau * (t - 440) / 280)
            head_angle = 1.5 * decay * sin(tau * (t - 440) / 280)
        else:
            body_scale = 1.0
            squash = 0.0
            body_angle = 0.0
            head_angle = 0.0
        lx = 31.0 + 0.5 * ease - 3.6 * hop + tremor
        ly = 57.5 + 3.0 * ease - 5.5 * hop
        rx = 69.0 - 0.5 * ease + 3.6 * hop - tremor
        ry = 57.5 + 3.0 * ease - 5.5 * hop
        return replace(
            target,
            right=openness,
            left=openness,
            lift=hop - 0.32 * (1.0 if t < 440 else 0.0),
            accent_level=level,
            eye_phase=(t % 240) / 240,
            arm_lx=lx,
            arm_ly=ly,
            arm_rx=rx,
            arm_ry=ry,
            body_scale=body_scale,
            body_angle=body_angle,
            head_angle=head_angle,
            squash=squash,
        )
    if name == "shy":
        sway = sin(tau * t / 960)
        head_sway = sin(tau * t / 960 - 0.35)
        tap = (1 - cos(tau * t / 480)) / 2
        lean = -0.35 + 0.2 * sway
        if t >= 550:
            cycle = (t - 550) % 1920
            gaze = -1.0 + smooth(cycle / 350) - smooth((cycle - 960) / 350)
        else:
            gaze = -1.0
        return replace(
            target,
            lean=lean,
            gaze=gaze,
            eye_phase=(t % 960) / 960,
            arm_lx=45.0 + 0.8 * sway + 0.6 * tap,
            arm_ly=68.0 - 0.8 * tap,
            arm_rx=55.0 + 0.8 * sway - 0.6 * tap,
            arm_ry=68.0 - 0.8 * tap,
            body_scale=0.96 - 0.008 * tap,
            body_angle=3.5 * sway,
            head_angle=5.5 * head_sway,
            squash=0.03 + 0.015 * tap,
        )
    if name == "puzzled":
        wave = cos(tau * t / 1280)
        entry = smooth(t / 220)
        overshoot = sin(tau * min(1.0, t / 420)) * (1.0 - smooth((t - 220) / 200))
        return replace(
            target,
            lean=0.45 + 0.15 * wave,
            lift=-0.45 * entry,
            brow=0.82 + 0.14 * wave,
            arm_lx=27.0 - 1.2 * wave,
            arm_ly=66.0 - 1.0 * wave,
            arm_rx=57.0 + 0.8 * wave,
            arm_ry=57.5 - 0.8 * wave,
            body_scale=1.0 - 0.025 * entry,
            body_angle=-(2.4 + 0.6 * wave) * entry,
            head_angle=-(6.6 + 0.8 * wave) * entry - 0.6 * overshoot,
            squash=0.025 * entry + 0.01 * (1 - wave) / 2,
        )
    if name == "sad":
        sigh = (1 - cos(tau * t / 1280)) / 2
        amount = 0.83 * blink(((t % 2400) - 520) / 2)
        return replace(
            target,
            right=amount,
            left=amount,
            lift=-0.5 - 0.25 * sigh,
            eye_phase=(t % 320) / 320,
            arm_lx=44.0 + 0.6 * sigh,
            arm_ly=68.5 + 1.5 * sigh,
            arm_rx=56.0 - 0.6 * sigh,
            arm_ry=68.5 + 1.5 * sigh,
            body_scale=0.955 - 0.005 * sigh,
            body_angle=2.2 + 1.0 * sigh,
            head_angle=5.0 + 1.2 * sigh,
            squash=0.035 + 0.025 * sigh,
        )
    if name == "angry":
        phase = (t % 640) / 640
        if phase < 0.45:
            puff = smooth(phase / 0.45)
        elif phase < 0.6:
            puff = 1.0
        else:
            puff = 1.0 - smooth((phase - 0.6) / 0.4)
        if phase < 0.18:
            stomp = sin(tau * (phase / 0.18) / 2)
            body_scale = 1.0 - 0.02 * stomp
            squash = 0.06 * stomp
            body_angle = 3.0 * stomp
            head_angle = 2.5 * stomp
            lift = -0.35 * stomp
        elif phase < 0.6:
            swell = smooth((phase - 0.18) / 0.27)
            body_scale = 0.985 + 0.01 * swell
            squash = 0.04 - 0.015 * swell
            body_angle = -2.0 * swell
            head_angle = -4.6 * swell
            lift = -0.50 + 0.18 * swell
        else:
            release = 1.0 - smooth((phase - 0.6) / 0.4)
            body_scale = 1.0 - 0.005 * release
            squash = 0.025 * release
            body_angle = -2.0 * release
            head_angle = -4.6 * release
            lift = -0.32 * release
        return replace(
            target,
            lift=lift,
            blush=0.65 + 0.35 * puff,
            eye_phase=phase,
            arm_lx=36.8 - 0.8 * puff,
            arm_ly=69.5 - 1.2 * puff,
            arm_rx=63.2 + 0.8 * puff,
            arm_ry=69.5 - 1.2 * puff,
            body_scale=body_scale,
            body_angle=body_angle,
            head_angle=head_angle,
            squash=squash,
        )
    if name == "sleepy":
        phase_ms = t % 1920
        if phase_ms < 1280:
            drop = smooth(phase_ms / 1280)
            close = smooth(phase_ms / 520)
            lift = -0.9 * drop
            lean = -0.25 * drop
            openness = 0.42 * (1 - close) + 0.1 * close
            rub = 0.8 * sin(tau * phase_ms / 640) * (1 - drop)
            lx = 41.0 - 1.0 * drop + rub
            ly = 56.5 + 5.5 * drop
            rx = 69.0 + 0.8 * drop
            ry = 70.5 + 1.0 * drop
            body_scale = 1.0 - 0.03 * drop
            body_angle = 3.5 * drop
            head_angle = 7.8 * drop
            squash = 0.05 * drop
        elif phase_ms < 1440:
            jolt = smooth((phase_ms - 1280) / 160)
            lift = -0.9 + 0.55 * jolt
            lean = -0.25 * (1 - jolt)
            openness = 0.1 + 0.45 * jolt
            lx = 40.0 - 2.5 * jolt
            ly = 62.0 - 6.5 * jolt
            rx = 69.8 + 1.7 * jolt
            ry = 71.5 - 4.5 * jolt
            body_scale = 0.97 + 0.02 * jolt
            body_angle = 3.5 * (1 - jolt) - 1.0 * jolt
            head_angle = 7.8 * (1 - jolt) - 1.8 * jolt
            squash = 0.05 * (1 - jolt) + 0.015 * jolt
        else:
            settle = smooth((phase_ms - 1440) / 480)
            lift = -0.35 * (1 - settle)
            lean = 0.0
            openness = 0.55 - 0.13 * settle
            lx = 37.5 + 3.5 * settle
            ly = 55.5 + 1.0 * settle
            rx = 71.5 - 2.5 * settle
            ry = 67.0 + 3.5 * settle
            body_scale = 0.99 + 0.01 * settle
            body_angle = -1.0 * (1 - settle)
            head_angle = -1.8 * (1 - settle)
            squash = 0.015 * (1 - settle)
        return replace(
            target,
            right=openness,
            left=openness,
            lift=lift,
            lean=lean,
            eye_phase=phase_ms / 1920,
            arm_lx=lx,
            arm_ly=ly,
            arm_rx=rx,
            arm_ry=ry,
            body_scale=body_scale,
            body_angle=body_angle,
            head_angle=head_angle,
            squash=squash,
        )
    if name == "wink":
        pop = sin(tau * min(1.0, t / 280) / 2)
        tilt_sign = -1.0 if side == "left" else 1.0
        target = replace(
            target,
            lift=-0.35 * pop if side == "left" else -0.20 * pop,
            arm_rx=target.arm_rx + 1.0 * pop,
            arm_ry=target.arm_ry - 2.0 * pop,
            arm_ly=target.arm_ly - 0.6 * pop,
            body_scale=1.0 + 0.005 * pop,
            body_angle=2.0 * pop * tilt_sign,
            head_angle=4.5 * pop * tilt_sign,
            squash=0.025 * pop if side == "left" else 0.015 * pop,
        )
        if side == "left":
            fold_map = {"left": "right", "right": "left"}
            target = replace(
                target,
                right=target.left,
                left=target.right,
                lean=-target.lean,
                arm_lx=100.0 - target.arm_rx,
                arm_ly=target.arm_ry,
                arm_rx=100.0 - target.arm_lx,
                arm_ry=target.arm_ly,
                arm_fold=fold_map.get(target.arm_fold, target.arm_fold),
            )
        return replace(target, eye_phase=min(1.0, t / 280))
    if name == "question":
        perk = 1.0 - blink(t - 380)
        shift = smooth((t - 600) / 320)
        entry = smooth(t / 220)
        overshoot = sin(tau * min(1.0, t / 400)) * (1.0 - smooth((t - 200) / 200))
        return replace(
            target,
            gaze=1 - 1.6 * shift,
            lean=-0.42,
            lift=-0.10 + 0.25 * blink(t - 380),
            arm_lx=25.0 - 1.5 * perk + 0.8 * shift,
            arm_ly=62.0 - 2.5 * perk + 0.8 * shift,
            arm_rx=58.0 - 0.8 * perk,
            arm_ry=57.5 - 1.5 * perk,
            body_scale=1.0 - 0.01 * entry,
            body_angle=2.8 * entry - 0.8 * shift,
            head_angle=(6.8 - 1.0 * shift) * entry + 1.0 * overshoot + 0.8 * perk,
            squash=0.01 - 0.02 * perk,
        )
    if name == "cry":
        sob = (1 - cos(tau * t / 440)) / 2
        alt = sin(tau * t / 880)
        return replace(
            target,
            jaw=0.5 + 0.5 * sob,
            lift=0.4 * sob - 0.8,
            arm_lx=38.5 + 0.8 * alt,
            arm_ly=57.5 - 1.2 * max(0.0, alt) + 0.8 * sob,
            arm_rx=61.5 + 0.8 * alt,
            arm_ry=57.5 - 1.2 * max(0.0, -alt) + 0.8 * sob,
            body_scale=0.95,
            body_angle=2.5 * alt,
            head_angle=5.5 + 1.2 * alt,
            squash=0.04 + 0.03 * sob,
        )
    if name == "love":
        beat = (1 - cos(tau * t / 560)) / 2
        sway = sin(tau * t / 1120)
        return replace(
            target,
            lift=-0.42 + 0.24 * beat,
            eye_phase=(t % 560) / 560,
            arm_lx=42.0 - 0.8 * beat,
            arm_ly=61.5 - 1.8 * beat,
            arm_rx=58.0 + 0.8 * beat,
            arm_ry=61.5 - 1.8 * beat,
            body_scale=0.985 + 0.015 * beat,
            body_angle=2.6 * sway,
            head_angle=4.8 * sway,
            squash=0.045 - 0.015 * beat,
        )
    if name == "sparkle":
        pulse = (1 - cos(tau * t / 560)) / 2
        sway = sin(tau * t / 1120)
        tremble = sin(tau * t / 200)
        return replace(
            target,
            lift=-0.42 + 0.24 * pulse,
            eye_phase=(t % 400) / 400,
            arm_lx=42.5 - 0.7 * pulse + 0.5 * tremble,
            arm_ly=64.0 - 1.8 * pulse,
            arm_rx=57.5 + 0.7 * pulse - 0.5 * tremble,
            arm_ry=64.0 - 1.8 * pulse,
            body_scale=0.985 + 0.015 * pulse,
            body_angle=2.4 * sway,
            head_angle=4.6 * sway,
            squash=0.045 - 0.015 * pulse,
        )
    if name == "dizzy":
        sway = cos(tau * t / 880)
        head_sway = cos(tau * t / 880 - 0.75)
        wobble = sin(tau * t / 440)
        return replace(
            target,
            lean=0.35 * sway,
            lift=-0.35,
            eye_phase=(t % 480) / 480,
            arm_lx=24.0 - 1.2 * sway,
            arm_ly=63.0 - 3.5 * sway,
            arm_rx=76.0 - 1.2 * sway,
            arm_ry=63.0 + 3.5 * sway,
            body_scale=0.975,
            body_angle=-5.0 * sway,
            head_angle=-6.0 * head_sway,
            squash=0.025 + 0.025 * wobble,
        )
    if name == "think":
        gaze = 0.75 * sin(tau * t / 1600)
        bob = cos(tau * t / 1600)
        rock = sin(tau * t / 1600)
        tap = sin(tau * t / 800)
        lean = 0.35 + 0.12 * bob
        return replace(
            target,
            gaze=gaze,
            lean=lean,
            lift=-0.45,
            eye_phase=(t % 1600) / 1600,
            arm_lx=41.0 + 0.6 * bob,
            arm_ly=68.0 + 0.8 * bob,
            arm_rx=56.0 + 0.7 * bob,
            arm_ry=57.0 - 0.9 * bob + 0.5 * tap,
            body_scale=0.98,
            body_angle=-2.2 * rock,
            head_angle=-(5.5 + 0.8 * bob),
            squash=0.025 + 0.015 * (1 - bob) / 2,
        )
    if name == "eureka":
        if t < 320:
            squint = smooth(t / 200)
            return replace(
                target,
                right=0.55,
                left=0.55,
                brow=0.25,
                down=0.45 * squint,
                blush=0.2,
                smile=0.2,
                jaw=0.0,
                lift=-0.4 * squint,
                lean=0.25 * squint,
                eye_style="",
                accent_level=0.0,
                arm_lx=38.0,
                arm_ly=68.5,
                arm_rx=52.5,
                arm_ry=67.5,
                arm_fold="in",
                body_scale=1.0 - 0.03 * squint,
                body_angle=-2.0 * squint,
                head_angle=-4.0 * squint,
                squash=0.045 * squint,
            )
        if t < 560:
            p = (t - 320) / 240
            if p < 0.5:
                rise = smooth(p * 2)
                lift = -0.45 + 0.25 * rise
                surge = rise
                body_scale = 0.97 + 0.04 * rise
                squash = 0.05 - 0.03 * rise
                body_angle = -2.0 + 5.0 * rise
                head_angle = -4.0 + 8.8 * rise
            else:
                fall = smooth((p - 0.5) * 2)
                lift = -0.20 - 0.15 * fall
                surge = 1.0 - fall
                body_scale = 1.01 - 0.015 * fall
                squash = 0.02 + 0.035 * fall
                body_angle = 3.0 * (1 - fall)
                head_angle = 4.8 * (1 - fall) - 1.8 * fall
            shoot = smooth(p)
            arc = sin(tau * shoot / 2)
            openness = 0.55 + 0.6 * smooth(p * 2)
            return replace(
                target,
                right=openness,
                left=openness,
                down=0.45 * (1 - smooth(p * 2)),
                lift=lift,
                lean=0.25 * (1 - smooth(p * 2)),
                jaw=0.75 + 0.15 * surge,
                accent_level=smooth(p * 2),
                eye_phase=((t - 320) % 480) / 480,
                arm_lx=38.0 - 0.5 * shoot,
                arm_ly=68.5 - 1.5 * surge,
                arm_rx=52.5 + 17.5 * shoot + 0.5 * surge,
                arm_ry=67.5 - 13.0 * shoot - 0.5 * surge + 3.5 * arc,
                arm_fold="in" if p < 0.25 else "left",
                body_scale=body_scale,
                body_angle=body_angle,
                head_angle=head_angle,
                squash=squash,
            )
        settle = smooth((t - 560) / 260)
        pulse = (1 - cos(tau * (t - 560) / 640)) / 2
        return replace(
            target,
            lift=-0.35 + 0.18 * pulse,
            eye_phase=((t - 320) % 480) / 480,
            arm_lx=37.5,
            arm_ly=68.5,
            arm_rx=70.0 + 1.0 * pulse,
            arm_ry=54.5 - 1.5 * pulse,
            arm_fold="left",
            body_scale=0.995 * (1 - settle) + (0.985 + 0.012 * pulse) * settle,
            body_angle=1.5 * sin(tau * (t - 560) / 1280) * settle,
            head_angle=-1.8 * (1 - settle) + 2.5 * sin(tau * (t - 560) / 1280) * settle,
            squash=0.055 * (1 - settle) + (0.03 - 0.015 * pulse) * settle,
        )
    if name == "glitch":
        sway = sin(tau * t / 960)
        jitter = sin(tau * t / 480)
        openness = 0.68 - 0.1 * (1 - cos(tau * t / 960)) / 2
        step = (t // 120) % 8
        head_steps = (0.0, 4.0, 4.0, -3.0, 0.0, -4.5, -4.5, 2.5)
        body_steps = (0.0, 2.0, 2.0, -1.5, 0.0, -2.2, -2.2, 1.2)
        squash_steps = (0.015, 0.04, 0.015, 0.01, 0.035, 0.015, 0.04, 0.01)
        return replace(
            target,
            right=openness,
            left=openness,
            gaze=0.38 * sway,
            lean=0.25 * sway,
            lift=-0.35 + 0.12 * jitter,
            jaw=0.34 + 0.1 * (1 - cos(tau * t / 480)) / 2,
            eye_phase=(t % 960) / 960,
            arm_lx=31.5 + 0.8 * sway,
            arm_ly=70.0 + 1.0 * abs(sway),
            arm_rx=70.0 + 1.5 * sway,
            arm_ry=56.0 + 1.4 * jitter,
            body_scale=0.99,
            body_angle=body_steps[step],
            head_angle=head_steps[step],
            squash=squash_steps[step],
        )
    if name == "revive":
        if t < 520:
            droop = smooth(t / 240)
            return replace(
                target,
                right=0.68,
                left=0.68,
                brow=0.4,
                blush=0.0,
                smile=-0.2,
                jaw=0.1,
                lift=-0.6 * droop,
                lean=-0.2 * droop,
                eye_style="dull",
                eye_phase=0.1 + 0.15 * (t / 520),
                arm_lx=31.0 + 0.5 * droop,
                arm_ly=69.5 + 1.5 * droop,
                arm_rx=69.0 - 0.5 * droop,
                arm_ry=69.5 + 1.5 * droop,
                arm_fold="",
                body_scale=1.0 - 0.045 * droop,
                body_angle=3.2 * droop,
                head_angle=7.2 * droop,
                squash=0.075 * droop,
            )
        if t < 760:
            p = (t - 520) / 240
            if p < 0.45:
                tuck = smooth(p / 0.45)
                return replace(
                    target,
                    right=0.8,
                    left=0.8,
                    brow=0.5,
                    blush=0.4,
                    smile=0.4,
                    jaw=0.35,
                    lift=-0.6 + 0.45 * tuck,
                    lean=0.0,
                    eye_style="tight",
                    tint=0.0,
                    eye_phase=0.45,
                    arm_lx=31.5 + 7.0 * tuck,
                    arm_ly=71.0 - 6.5 * tuck,
                    arm_rx=68.5 - 7.0 * tuck,
                    arm_ry=71.0 - 6.5 * tuck,
                    arm_fold="" if tuck < 0.3 else "in",
                    body_scale=0.955 - 0.005 * tuck,
                    body_angle=3.2 * (1 - tuck),
                    head_angle=7.2 * (1 - tuck),
                    squash=0.075 + 0.005 * tuck,
                )
            pop = smooth((p - 0.45) / 0.55)
            arc = sin(tau * pop / 2)
            return replace(
                target,
                right=1.15,
                left=1.15,
                brow=0.6,
                blush=0.7,
                smile=1.0,
                jaw=0.85,
                lift=-0.45 + 0.20 * pop,
                lean=0.0,
                eye_style="spark",
                tint=0.0,
                eye_phase=0.55,
                arm_lx=38.5 - 12.5 * pop - 3.5 * arc,
                arm_ly=64.5 - 10.0 * pop + 2.0 * arc,
                arm_rx=61.5 + 12.5 * pop + 3.5 * arc,
                arm_ry=64.5 - 10.0 * pop + 2.0 * arc,
                arm_fold="in" if pop < 0.25 else "",
                body_scale=0.95 + 0.045 * pop,
                head_angle=3.5 * arc,
                squash=0.08 - 0.075 * pop,
            )
        settle = smooth((t - 760) / 320)
        hop = (1 - cos(tau * (t - 760) / 480)) / 2
        alt = sin(tau * (t - 760) / 960)
        return replace(
            target,
            lift=-0.42 + 0.22 * hop,
            jaw=0.65 + 0.2 * hop,
            eye_phase=0.75 + 0.25 * ((t - 760) % 480) / 480,
            arm_lx=26.0 - 0.8 * hop,
            arm_ly=54.5 - 1.8 * hop - 1.0 * alt,
            arm_rx=74.0 + 0.8 * hop,
            arm_ry=54.5 - 1.8 * hop + 1.0 * alt,
            arm_fold="",
            body_scale=0.995 * (1 - settle) + (0.98 + 0.012 * hop) * settle,
            body_angle=2.2 * alt * settle,
            head_angle=3.5 * alt * settle,
            squash=0.005 * (1 - settle) + (0.045 - 0.025 * hop) * settle,
        )
    if name == "proud":
        wave = sin(tau * t / 720)
        return replace(
            target,
            lean=0.25 * wave,
            lift=-0.48 + 0.18 * abs(wave),
            eye_phase=(t % 720) / 720,
            arm_lx=36.8 + 0.6 * wave,
            arm_ly=69.5 - 0.8 * abs(wave),
            arm_rx=69.0 + 1.5 * wave,
            arm_ry=57.0 - 1.8 * abs(wave),
            body_scale=0.98 + 0.01 * abs(wave),
            body_angle=-2.8 * wave,
            head_angle=-5.0 + 1.4 * wave,
            squash=0.035 - 0.01 * abs(wave),
        )
    if name == "flustered":
        shiver = sin(tau * t / 200)
        fidget = cos(tau * t / 400)
        return replace(
            target,
            lean=0.25 * shiver,
            blush=1.1 + 0.15 * sin(tau * t / 400),
            eye_phase=(t % 800) / 800,
            arm_lx=41.5 + 1.0 * shiver,
            arm_ly=58.0 + 0.8 * fidget,
            arm_rx=58.5 + 1.0 * shiver,
            arm_ry=58.0 - 0.8 * fidget,
            body_scale=0.96 + 0.008 * fidget,
            body_angle=3.8 * shiver,
            head_angle=6.0 * sin(tau * t / 400),
            squash=0.035 + 0.015 * abs(shiver),
        )
    if name == "bloom":
        sway = sin(tau * t / 1280)
        rise = (1 - cos(tau * t / 1280)) / 2
        return replace(
            target,
            lean=0.25 * sway,
            lift=-0.42 + 0.24 * rise,
            eye_phase=(t % 1280) / 1280,
            arm_lx=25.0 - 1.2 * rise + 0.8 * sway,
            arm_ly=62.0 - 3.0 * rise + 0.8 * sway,
            arm_rx=75.0 + 1.2 * rise + 0.8 * sway,
            arm_ry=62.0 - 3.0 * rise - 0.8 * sway,
            body_scale=0.985 + 0.014 * rise,
            body_angle=-2.8 * sway,
            head_angle=-4.8 * sway,
            squash=0.042 - 0.015 * rise,
        )
    if name == "panic":
        wave = sin(tau * t / 320)
        sway = cos(tau * t / 320)
        return replace(
            target,
            gaze=0.75 * sin(tau * t / 640),
            lean=0.22 * sin(tau * t / 480),
            lift=-0.50 + 0.12 * abs(sin(tau * t / 480)),
            eye_phase=(t % 800) / 800,
            arm_lx=31.0 + 2.5 * sway,
            arm_ly=60.0 - 3.0 * wave,
            arm_rx=69.0 - 2.5 * sway,
            arm_ry=60.0 + 3.0 * wave,
            body_scale=0.97 + 0.01 * abs(wave),
            body_angle=4.8 * wave,
            head_angle=-5.6 * sway,
            squash=0.032 + 0.02 * sin(tau * t / 160),
        )
    if name == "hum":
        sway = sin(tau * t / 960)
        bounce = abs(cos(tau * t / 960))
        return replace(
            target,
            lean=0.32 * sway,
            lift=-0.38 + 0.22 * bounce,
            jaw=0.35 + 0.2 * sin(tau * t / 480),
            eye_phase=(t % 960) / 960,
            arm_lx=31.0 - 2.5 * sway,
            arm_ly=63.5 + 3.0 * sway - 1.5 * bounce,
            arm_rx=69.0 - 2.5 * sway,
            arm_ry=63.5 - 3.0 * sway - 1.5 * bounce,
            body_scale=0.985 + 0.012 * bounce,
            body_angle=-3.6 * sway,
            head_angle=5.2 * sway,
            squash=0.045 - 0.028 * bounce,
        )
    animated = animate_comedy(name, target, t, side)
    if animated is not None:
        return animated
    animated = animate_active(name, target, t, side)
    if animated is not None:
        return animated
    animated = animate_kinetic(name, target, t, side)
    if animated is not None:
        return animated
    animated = animate_creative(name, target, t, side)
    if animated is not None:
        return animated
    return target


@cache
def _pattern(width, height, side):
    if width == 1:
        return 0, 1, ["#"] + ["i"] * (height - 1) + ["j"]
    if 3 <= width <= 5:
        palette = {3: ("iWi", "ijj", "jkk"), 4: ("iiii", "iWij", "jkkj"), 5: ("miiim", "iWWij", "jkkkj")}
        upper, middle, lower = palette[width]
        first = upper if height >= 3 or width == 3 else middle
        lines = ["#" * width, first] + [middle] * (height - 2) + [lower]
        if height >= 4:
            lines[-2] = {3: "ijj", 4: "ijWj", 5: "ijjWj"}[width]
        return 0, 1, lines
    size = 25 if width <= 3 else 50 if width <= 6 else 100
    source = layout(size)
    start, top, end = EYE_BOX[size]
    lines = master(size)[1][side]
    extra = start - source.eye if not side else source.eye + source.eye_width - end
    brow = source.eye_top - top
    thickness = max(1, pixel(width * brow / source.eye_width))
    result = []
    for row in range(-thickness, height):
        original = (
            pixel(row * brow / thickness)
            if row < 0
            else pixel(row * (source.eye_bottom - source.eye_top) / max(1, height - 1))
        )
        line = lines[brow + original]
        values = []
        for col in range(extra, width + len(line) - source.eye_width + extra):
            index = (
                pixel(col * (source.eye_width - 1) / max(1, width - 1))
                if 0 <= col < width
                else col
                if col < 0
                else source.eye_width
            )
            values.append(line[index - extra])
        result.append("".join(values))
    return extra, thickness, result


def _rotate90(grid, steps):
    result = grid
    for _ in range(steps % 4):
        size = len(result)
        result = tuple("".join(result[size - 1 - row][col] for row in range(size)) for col in range(size))
    return result


@lru_cache(maxsize=256)
def _resampled_patch(pattern, diameter):
    src_h = len(pattern) - 1
    src_w = len(pattern[0]) - 1
    denom = diameter - 1
    pixels = bytearray(diameter * diameter)
    mask = bytearray(diameter * diameter)
    for row in range(diameter):
        src_line = pattern[pixel(row * src_h / denom)]
        row_off = row * diameter
        for column in range(diameter):
            key = src_line[pixel(column * src_w / denom)]
            if key != ".":
                pos = row_off + column
                pixels[pos] = ord(key)
                mask[pos] = 255
    return (
        Image.frombytes("L", (diameter, diameter), bytes(pixels)),
        Image.frombytes("L", (diameter, diameter), bytes(mask)),
    )


def _draw_resampled(ink, pattern, left, top, diameter):
    patch, mask = _resampled_patch(pattern if type(pattern) is tuple else tuple(pattern), diameter)
    ink.image.paste(patch, (left + PAD, top + PAD), mask)


@lru_cache(maxsize=1024)
def _eye_patch(width, height, side, gaze, down, lids, style):
    extra, brow, pattern = _pattern(width, height, side)
    if width >= 5:
        hl = max(1, min(width - 3, 1 + gaze))
        hl_cols = (hl, hl + 1)
    elif width == 4:
        hl_cols = (max(0, min(2, 1 + gaze)),)
    elif width == 3:
        hl_cols = (1,)
    elif width == 2 and not gaze:
        hl_cols = (1,)
    else:
        hl_cols = ()
    patch_h = len(pattern)
    patch_w = len(pattern[0])
    pixels = bytearray(patch_w * patch_h)
    mask = bytearray(patch_w * patch_h)
    half_h = height // 2
    wide_lid = int(width >= 7)
    shift_iris = bool(gaze or down)
    for row_pos, line in enumerate(pattern):
        offset = row_pos - brow
        row_off = row_pos * patch_w
        src_line = pattern[min(patch_h - 1, max(0, row_pos - down))] if shift_iris else ""
        for col_pos, key in enumerate(line):
            index = col_pos + extra
            if shift_iris and key in "ijkWpP":
                original = col_pos - gaze
                value = src_line[original] if 0 <= original < patch_w else "."
                key = value if value in "ijkWpP" else "W"
            if lids is not None:
                lid = lids[col_pos]
                if offset < lid - wide_lid:
                    continue
                if offset <= lid:
                    key = ("#" if offset == lid else "m") if 0 <= index < width else "."
                elif offset == lid + 1 and index in hl_cols and key in "ijkpPW":
                    key = "W"
                elif offset == lid + 1 and width == 2 and height == 2 and not gaze and index == 0 and key in "jk":
                    key = "i"
            if style == "dull" and key == "W":
                if width <= 3 or 0 < index < width - 1:
                    key = "i" if offset < half_h else "j"
                else:
                    key = "l"
            elif style == "dazed" and key == "W":
                if width <= 3 or 0 < index < width - 1:
                    key = "h" if offset < half_h else "P"
                else:
                    key = "h"
            if key != ".":
                pos = row_off + col_pos
                pixels[pos] = ord(key)
                mask[pos] = 255
    return (
        Image.frombytes("L", (patch_w, patch_h), bytes(pixels)),
        Image.frombytes("L", (patch_w, patch_h), bytes(mask)),
    )


def _symbol_eye(ink, face, side, left, top, diameter):
    if face.heart >= 0.5:
        beat = int(face.eye_phase * 2) % 2
        if not beat:
            pattern = (
                ".mm...mm.",
                "mkkm.mkkm",
                "kWWkkkkkj",
                "kWkkkkkkj",
                "jkkkkkkji",
                ".jkkkjji.",
                "..jjjji..",
                "...iji...",
                "....i....",
            )
            small = ("k.k", "iji", ".i.")
        else:
            pattern = (
                ".mm...mm.",
                "mWWm.mkkm",
                "kWWkkpkkj",
                "kWkkppkkj",
                "jkkkppkji",
                ".jkkkkji.",
                "..jjjji..",
                "...iji...",
                "....i....",
            )
            small = ("m.m", "jWj", ".i.")
        if diameter == 3:
            ink.stamp(left, top, small)
            return
        _draw_resampled(ink, pattern, left, top, diameter)
        return
    if face.star >= 0.5:
        beat = int(face.eye_phase * 2) % 2
        if not beat:
            pattern = (
                "..#####..",
                ".miiGiim.",
                "mijjGjjim",
                "ijjGWGjji",
                "iGGWWWGGi",
                "ijjGWGjji",
                "ikkkGkkki",
                ".ikkGkki.",
                "..ikkki..",
            )
            small = ("#G#", "GWG", "iGi")
        else:
            pattern = (
                "..#####..",
                ".miiWiim.",
                "mijGWGjim",
                "ijGWWWGji",
                "iGWWWWWiG",
                "ijGWWWGji",
                "ikkkWkkki",
                ".ikkWkki.",
                "..ikkki..",
            )
            small = ("#G#", "WWW", "iGi")
        if diameter == 3:
            ink.stamp(left, top, small)
            return
        _draw_resampled(ink, pattern, left, top, diameter)
        return
    if face.spiral >= 0.5:
        rot = int(face.eye_phase * 4) % 4
        pattern = _rotate90(
            (
                "..#####..",
                ".#.....#.",
                "#.......#",
                "#..mmm..#",
                "#.m..m..#",
                "#.m.....#",
                "#..mmmmm.",
                ".#.......",
                "..#####..",
            ),
            rot,
        )
        small = _rotate90(("###", "#.m", ".m#"), rot)
        if diameter == 3:
            ink.stamp(left, top, small)
            return
        _draw_resampled(ink, pattern, left, top, diameter)
        return
    if face.eye_style == "tight":
        if diameter == 3:
            small = ("..#", "##.", "..#") if side else ("#..", ".##", "#..")
            ink.stamp(left, top, small)
            return
        outer = left + diameter - 1 if side else left
        apex = left if side else left + diameter - 1
        mid = top + diameter // 2
        ink.line("#", (outer, top + 1), (apex, mid))
        ink.line("#", (outer, top + diameter - 2), (apex, mid))
        if diameter >= 7:
            inner = apex + (1 if side else -1)
            ink.line("m", (outer, top + 2), (inner, mid))
            ink.line("m", (outer, top + diameter - 3), (inner, mid))
        return


def eye(ink, face, side, start, top, width, height, symbol_width=None):
    openness = face.left if side else face.right
    extra, brow, pattern = _pattern(width, height, side)
    bottom = top + height - 1
    end = start + width - 1
    middle = (start + end) / 2
    sign = 1 if side else -1
    if face.blush > 0.34:
        center = pixel(middle + sign * width * 0.22)
        radius = max(1, pixel(width * (0.16 + face.blush * 0.13)))
        if width <= 3:
            ink.span("c", center, center, bottom + 1)
        else:
            ink.span("c" if face.blush > 0.8 else "b", center - radius, center + radius, bottom + 1)
        if width >= 5 and face.blush > 0.65:
            ink.span("b", center - radius + 1, center + radius - 1, bottom + 2)
            for column in range(center - radius + 1, center + radius, 2):
                ink.span("d", column, column, bottom + 1)
    if face.mouth_style == "pout" and width >= 4:
        cheek = pixel(middle + sign * width * 0.22)
        puff = max(1, pixel(width * 0.22))
        ink.span("c", cheek - puff, cheek + puff, bottom + 2)
        if width >= 7:
            ink.span("b", cheek - puff, cheek + puff, bottom + 3)
            ink.span("h", min(cheek, cheek + sign), max(cheek, cheek + sign), bottom + 1)
    if face.mouth_style == "chew" and width >= 4:
        active_side = 1 if sin(tau * face.eye_phase) >= 0 else 0
        cheek = pixel(middle + sign * width * 0.22)
        puff = max(1, pixel(width * (0.28 if side == active_side else 0.16)))
        ink.span("c" if side == active_side else "b", cheek - puff, cheek + puff, bottom + 2)
        if width >= 7 and side == active_side:
            ink.span("b", cheek - puff, cheek + puff, bottom + 3)
            ink.span("h", min(cheek, cheek + sign), max(cheek, cheek + sign), bottom + 1)
    if face.sob > 0.4:
        center = pixel(middle + sign * width * 0.24)
        source = top + pixel(height * 0.6)
        tip = bottom + max(1, pixel(width * (0.25 + face.jaw * 0.35)))
        radius = pixel(width * 0.14)
        for row in range(source, tip + 1):
            half = max(0, radius - int(row == tip))
            ink.span("g", center - half, center + half, row)
            if half:
                ink.span("u", center - half + 1, center + half, row)
            if row == source + 1 or row == tip - 1:
                ink.span("w" if half else "u", center, center, row)
    if openness <= 0.18:
        level = top + pixel((height - 1) * 0.55)
        if width < 4:
            left = start - (not side)
            right = end + side
            smile = face.curve >= 0.45
            ink.span("#", left + 1, right - 1, level - int(smile))
            for corner in (left, right):
                ink.span("#", corner, corner, level - int(not smile))
            return
        arch = max(1, pixel(width / 4))
        for index in range(-1 if not side else 0, width + side):
            fraction = (index + 0.5) / width * 2 - 1
            rise = pixel(arch * min(1, fraction**2))
            row = level + rise - arch if face.curve >= 0.45 else level - rise + arch // 2
            ink.span("#", start + index, start + index, row)
            if width > 6:
                ink.span("m", start + index, start + index, row + 1)
        return
    if max(face.heart, face.star, face.spiral) >= 0.5 or face.eye_style == "tight":
        diameter = max(3, (symbol_width or width) | 1)
        left = start + (width - diameter + side) // 2
        _symbol_eye(ink, face, side, left, top + (height - diameter) // 2, diameter)
        return
    if face.eye_style == "dot":
        dot_size = 3 if width >= 8 else 2 if width >= 4 else 1
        left = start + (width - dot_size + side) // 2
        row_top = top + (height - dot_size) // 2
        for dy in range(dot_size):
            ink.span("#", left, left + dot_size - 1, row_top + dy)
        if dot_size == 3:
            ink.span("m", left + 1, left + 1, row_top + 1)
        return
    gaze = pixel(face.gaze * max(1, width * 0.16))
    down = pixel(face.down * height * 0.15)
    cut = pixel(height * (1 - min(1, openness)))
    if width <= 3 and face.brow < -0.5:
        ink.line("#", (start - (not side), top - side), (end + side, top - (not side)))
        ink.span("i", start, end, bottom)
        if width >= 2 and face.eye_style not in ("dull", "dazed"):
            ink.span("W", start + 1, start + 1, bottom)
        return
    if cut or face.brow < -0.4:
        half_w = (width - 1) / 2
        patch_w = len(pattern[0])
        lids = tuple(
            min(
                height - 1,
                cut
                - 1
                + pixel(-face.brow * sign * (index - half_w) * 0.35)
                + pixel((abs(index - half_w) / width) ** 2 * width * 0.54),
            )
            for index in range(extra, extra + patch_w)
        )
    else:
        lids = None
    style = face.eye_style if face.eye_style in ("dull", "dazed") else ""
    patch_img, patch_mask = _eye_patch(width, height, side, gaze, down, lids, style)
    ink.image.paste(patch_img, (start + extra + PAD, top - brow + PAD), patch_mask)
    if face.eye_style == "dazed" and width >= 2:
        sway = sin(tau * face.eye_phase)
        if width >= 7:
            cx = min(end - 2, max(start + 1, pixel(middle + gaze * 0.5 + sway)))
            cy = min(bottom - 2, max(top + cut + 1, top + pixel(height * 0.52)))
            ink.span("W", cx, cx, cy)
            ink.span("l", cx + 1, cx + 1, cy)
        elif width >= 4:
            cx = min(end - 1, max(start + 1, pixel(middle + 0.6 * sway)))
            cy = min(bottom - 1, max(top + cut + 1, top + pixel(height * 0.55)))
            ink.span("W", cx, cx, cy)
            if width >= 6:
                ink.span("l", min(end - 1, cx + 1), min(end - 1, cx + 1), cy)
        else:
            cx = start + (int(face.eye_phase * 2) % 2 if width == 2 else 1)
            ink.span("l", cx, cx, bottom)
    if face.eye_style == "watery":
        pulse = int(face.eye_phase * 4) % 2
        if width >= 7:
            inset = 2 if width >= 9 else 1
            left_x = start + inset
            right_x = end - inset - 1
            by = bottom - 2 - pulse
            ink.span("W", left_x, left_x + 1, by)
            ink.span("w" if not pulse else "W", left_x, left_x, by + 1)
            ink.span("W" if not pulse else "w", left_x + 1, left_x + 1, by + 1)
            ink.span("w" if not pulse else "W", right_x, right_x, bottom - 1)
            ink.span("W" if not pulse else "w", right_x + 1, right_x + 1, bottom - 1 - pulse)
            ink.span("w", left_x + 1, right_x, bottom)
            glint_x = min(right_x, max(left_x + 1, pixel(middle) + (1 if pulse else -1)))
            ink.span("W", glint_x, glint_x, bottom)
        elif width >= 4:
            ink.span("W" if not pulse else "w", start + 1, start + 1, bottom - pulse)
            ink.span("w" if not pulse else "W", end - 1, end - 1, bottom - (1 - pulse))
            if width >= 5:
                glint_x = start + 2 if not pulse else end - 2
                ink.span("w", glint_x, glint_x, bottom)
        else:
            if width == 1:
                col = start
            elif width == 2:
                col = end if gaze < 0 else start
            else:
                col = start + 1
            key = "w" if (gaze and width == 2) or pulse else "W"
            ink.span(key, col, col, bottom)
    if face.eye_style == "spark":
        twinkle = int(face.eye_phase * 4) % 2
        cx = pixel(middle)
        cy = top + pixel((height - 1) * 0.42)
        if width >= 9:
            key = "W" if twinkle else "Y"
            ink.span(key, cx - 1, cx + 1, cy)
            ink.span(key, cx, cx, cy - 1)
            ink.span(key, cx, cx, cy + 1)
            ink.span("W", cx, cx, cy)
            if twinkle:
                ink.span("G", cx + sign * 2, cx + sign * 2, cy - 2)
        elif width >= 5:
            ink.span("W", cx, cx, cy)
            ink.span("Y" if twinkle else "W", cx - 1, cx - 1, cy - 1)
            if twinkle:
                ink.span("G", cx + 1, cx + 1, cy)
        else:
            ink.span("W" if twinkle else "Y", cx, cx, cy)
    if face.eye_style == "fire":
        flicker = int(face.eye_phase * 4) % 2
        cx = pixel(middle)
        cy = top + pixel((height - 1) * 0.48)
        if width >= 9:
            ink.span("O", cx - 1, cx + 1, cy + 1)
            ink.span("G", cx - 1, cx + 1, cy)
            ink.span("G", cx, cx, cy - 1)
            ink.span("W", cx, cx, cy)
            tip_x = cx + (sign if flicker else 0)
            ink.span("G" if flicker else "O", tip_x, tip_x, cy - 2)
        elif width >= 5:
            ink.span("O", cx - 1, cx + 1, cy + 1)
            ink.span("G", cx - 1, cx + 1, cy)
            ink.span("W", cx, cx, cy)
            ink.span("G" if flicker else "Y", cx, cx, cy - 1)
        else:
            ink.span("G" if flicker else "W", cx, cx, cy)
    if cut and width >= 4:
        outside = end if side else start
        level = top + cut - 1 + pixel(width * 0.1 - face.brow * width * 0.14)
        ink.line("#", (outside, level), (outside + sign, level - 1))
    if openness > 1.13:
        ink.span("#", start, end, top - brow)
        ink.span("W", start, end, bottom + 1)
        ink.span("k", pixel(middle), pixel(middle), bottom)
    if abs(face.brow) >= 0.5 and width > 3:
        inside = end if not side else start
        outside = start if not side else end
        level = top - brow - 1 + cut
        ink.line("x", (outside, level), (inside, level - face.brow * max(1, width * 0.18)))
    if face.tear > 0.4:
        outside = start if not side else end
        shimmer = int(face.eye_phase * 2) % 2
        ink.span("w" if shimmer else "W", outside, outside, bottom)
        ink.span("u" if shimmer else "l", outside, outside, bottom + 1)
        if width >= 6 and shimmer:
            ink.span("w", outside, outside, bottom + 1)
            ink.span("u", outside, outside, bottom + 2)


def profile_mouth(ink, grid, face, sign, row):
    if face.mouth_style == "cat":
        edge = ink.edge(row, sign)
        width = grid.at(2, 3, 5)
        corner = edge - sign * (width - 1)
        ink.span("x", corner, corner, row - 1)
        ink.line("m", (corner + sign, row), (edge, row))
        if width >= 4:
            ink.span("d", edge - sign, edge - sign, row + 1)
        return
    if face.mouth_style == "pout":
        pout_row = row - (1 if grid.size >= 45 else 0)
        edge = ink.edge(pout_row, sign)
        width = grid.at(1, 2, 3)
        inside = edge - sign * (width - 1)
        ink.span("m", min(edge, inside), max(edge, inside), pout_row)
        if width >= 2:
            ink.span("d", edge, edge, pout_row + 1)
        return
    if face.mouth_style == "wavy":
        edge = ink.edge(row, sign)
        width = grid.at(2, 3, 5)
        for step in range(width):
            column = edge - sign * step
            wave = step % 2
            ink.span("m" if wave else "x", column, column, row + wave)
        return
    if face.mouth_style == "o_mouth":
        edge = ink.edge(row, sign)
        width = grid.at(1, 2, 3)
        inside = edge - sign * (width - 1)
        ink.span("m", min(edge, inside), max(edge, inside), row)
        ink.span("d", min(edge, inside), max(edge, inside), row + 1)
        if width >= 3:
            ink.span("k", edge - sign, edge - sign, row + 1)
        return
    if face.mouth_style == "chew":
        edge = ink.edge(row, sign)
        width = grid.at(1, 2, 3)
        inside = edge - sign * (width - 1)
        ink.span("x", min(edge, inside), max(edge, inside), row)
        if abs(sin(tau * face.eye_phase)) > 0.45:
            ink.span("m", edge, edge, row + 1)
        return
    if face.mouth_style == "whistle":
        edge = ink.edge(row, sign)
        ink.span("m", edge, edge, row)
        if grid.size >= 40:
            ink.span("d", edge, edge, row + 1)
        if grid.size >= 70:
            ink.span("x", edge - sign, edge - sign, row)
        return
    height = max(1, pixel(face.jaw * grid.at(2, 3, 5)))
    if height == 1 and abs(face.smile) > 0.55:
        edge = ink.edge(row, sign)
        width = grid.at(2, 3, 4) if face.smile > 0 else grid.at(3, 3, 6)
        corner = edge - sign * (width - 1)
        ink.span("x", corner, corner, row - 1 if face.smile > 0 else row + 1)
        ink.line("m", (corner + sign, row), (edge, row))
        return
    width = grid.at(2, 3, 6)
    if face.jaw > 0.2 and face.smile < 0.5:
        width = max(1, width - 1)
    for offset in range(height):
        level = row + offset - (height - 1) // 2
        edge = ink.edge(level, sign)
        inset = int(width > 2 and height > 1 and offset in (0, height - 1))
        inside = edge - sign * (width - 1 - inset)
        ink.span("m" if offset < height * 0.55 else "d", min(edge, inside), max(edge, inside), level)
        if width >= 4 and 0 < offset < height - 1:
            ink.span("k" if offset > height * 0.35 else "i", min(edge, inside) + 1, max(edge, inside) - 1, level)


def mouth(ink, grid, face, center, row):
    if face.mouth_style == "cat":
        if grid.size >= 70:
            if grid.size % 2 == 0:
                left = pixel(center - 3.5)
                ink.span("x", left, left, row)
                ink.span("m", left + 3, left + 4, row)
                ink.span("x", left + 7, left + 7, row)
                ink.span("m", left + 1, left + 2, row + 1)
                ink.span("m", left + 5, left + 6, row + 1)
            else:
                cx = pixel(center)
                ink.span("x", cx - 3, cx - 3, row)
                ink.span("m", cx, cx, row)
                ink.span("x", cx + 3, cx + 3, row)
                ink.span("m", cx - 2, cx - 1, row + 1)
                ink.span("m", cx + 1, cx + 2, row + 1)
        elif grid.size >= 40 and grid.size % 2 == 0:
            left = pixel(center - 2.5)
            ink.span("x", left, left, row)
            ink.span("m", left + 2, left + 3, row)
            ink.span("x", left + 5, left + 5, row)
            ink.span("m", left + 1, left + 1, row + 1)
            ink.span("m", left + 4, left + 4, row + 1)
        else:
            cx = pixel(center)
            ink.span("x", cx - 2, cx - 2, row)
            ink.span("m", cx, cx, row)
            ink.span("x", cx + 2, cx + 2, row)
            ink.span("m", cx - 1, cx - 1, row + 1)
            ink.span("m", cx + 1, cx + 1, row + 1)
        return
    if face.mouth_style == "wavy":
        if grid.size < 40:
            cx = pixel(center)
            ink.span("d", cx - 1, cx - 1, row + 1)
            ink.span("m", cx, cx, row)
            ink.span("d", cx + 1, cx + 1, row + 1)
        elif grid.size < 70:
            cx = pixel(center)
            ink.span("d", cx - 2, cx - 2, row + 1)
            ink.span("m", cx - 1, cx - 1, row)
            ink.span("x", cx, cx, row + 1)
            ink.span("m", cx + 1, cx + 1, row)
            ink.span("d", cx + 2, cx + 2, row + 1)
        else:
            left = pixel(center - 2.5)
            ink.span("d", left, left, row + 1)
            ink.span("m", left + 1, left + 1, row)
            ink.span("x", left + 2, left + 3, row + 1)
            ink.span("m", left + 4, left + 4, row)
            ink.span("d", left + 5, left + 5, row + 1)
        return
    if face.mouth_style == "pout":
        cx = pixel(center)
        pout_row = row - (1 if grid.size >= 45 else 0)
        if grid.size < 40:
            ink.span("m", cx, cx, pout_row)
            ink.span("d", cx, cx, pout_row + 1)
        elif grid.size < 70:
            ink.span("m", cx - 1, cx + 1, pout_row)
            ink.span("d", cx, cx, pout_row + 1)
        else:
            left = pixel(center - 1.5)
            ink.span("m", left + 1, left + 2, pout_row)
            ink.span("x", left, left, pout_row + 1)
            ink.span("d", left + 1, left + 2, pout_row + 1)
            ink.span("x", left + 3, left + 3, pout_row + 1)
        return
    if face.mouth_style == "o_mouth":
        cx = pixel(center)
        if grid.size < 40:
            ink.span("m", cx, cx, row)
            ink.span("d", cx, cx, row + 1)
        elif grid.size < 70:
            left = pixel(center - 0.5)
            ink.span("m", left, left + 1, row)
            ink.span("d", left, left + 1, row + 1)
            if grid.size >= 50:
                ink.span("k", cx, cx, row + 1)
        else:
            left = pixel(center - 1.5)
            ink.span("m", left + 1, left + 2, row - 1)
            ink.span("m", left, left, row)
            ink.span("k", left + 1, left + 2, row)
            ink.span("m", left + 3, left + 3, row)
            ink.span("d", left, left, row + 1)
            ink.span("k", left + 1, left + 2, row + 1)
            ink.span("d", left + 3, left + 3, row + 1)
            ink.span("d", left + 1, left + 2, row + 2)
        return
    if face.mouth_style == "chew":
        chomp = abs(sin(tau * face.eye_phase)) > 0.45
        cx = pixel(center)
        if grid.size < 40:
            ink.span("m" if chomp else "x", cx, cx, row)
            if chomp:
                ink.span("d", cx, cx, row + 1)
        elif grid.size < 70:
            ink.span("x", cx - 1, cx + 1, row)
            if chomp:
                ink.span("m", cx, cx, row + 1)
        else:
            left = pixel(center - 1.5)
            ink.span("x", left, left, row)
            ink.span("m", left + 1, left + 2, row + (1 if chomp else 0))
            ink.span("x", left + 3, left + 3, row)
            if chomp:
                ink.span("d", left + 1, left + 2, row + 2)
        return
    if face.mouth_style == "whistle":
        cx = pixel(center)
        puff = cos(tau * face.eye_phase * 2) > 0.15
        if grid.size < 40:
            ink.span("m", cx + 1, cx + 1, row)
            if puff:
                ink.span("d", cx + 1, cx + 1, row + 1)
        elif grid.size < 70:
            ink.span("m", cx, cx + 1, row)
            ink.span("d", cx, cx, row + 1)
            ink.span("k" if puff else "i", cx + 1, cx + 1, row + 1)
        else:
            x = cx + 1
            ink.span("m", x, x + 1, row - 1)
            ink.span("W", x - 2, x - 2, row)
            ink.span("m", x - 1, x - 1, row)
            ink.span("k" if puff else "i", x, x, row)
            ink.span("x", x + 1, x + 1, row)
            ink.span("d", x, x + 1, row + 1)
        return
    if face.jaw < 0.21 and face.smile > 0.55 and grid.size in MOUTH:
        start, _, lips = MOUTH[grid.size]
        ink.stamp(start + pixel(center - grid.axis2 / 2), row, lips.splitlines())
        return
    width = max(1, grid.center_width(1, 4, 6))
    if face.smile <= 0.55 and face.jaw > 0.2:
        width = max(1, width - 2)
    if width < 3 and (face.jaw > 0.25 and face.smile > 0.55 or face.smile < -0.55):
        width += 2
    left = pixel(center - (width - 1) / 2)
    right = left + width - 1
    if face.smile > 0.55 and face.jaw > 0.21:
        if width <= 3:
            if face.jaw > 0.75:
                ink.span("m", left, right, row)
                ink.span("k", pixel(center), pixel(center), row + 1)
            else:
                ink.span("x", left, right, row)
            return
        if face.jaw > 0.78:
            left -= 1
            right += 1
            width += 2
    if face.jaw > 0.2:
        height = max(1, pixel(face.jaw * grid.at(2, 3, 5)))
        top = row - (height - 1) // 2
        for offset in range(height):
            inset = int(width > 2 and ((offset == 0 and face.smile < 0.5) or (offset == height - 1 and height > 1)))
            ink.span("m" if offset < height * 0.55 else "d", left + inset, right - inset, top + offset)
            if width > 3 and 0 < offset < height - 1:
                ink.span("k" if offset > height * 0.35 else "i", left + 1, right - 1, top + offset)
    elif width > 2 and abs(face.smile) > 0.55:
        raised = int(face.smile < 0)
        ink.span("x", left + 1, right - 1, row + 1 - raised)
        for column in (left, right):
            ink.span("d", column, column, row + raised)
    else:
        ink.span("m" if face.smile < 0.3 else "x", left, right, row)


def front_face(ink, grid, face, offset):
    shift, drop = offset
    if face.tint > 0.2:
        left_eye, right_eye = grid.pair(grid.eye, grid.eye_width)
        span_left = left_eye + shift
        span_right = right_eye + grid.eye_width - 1 + shift
        band_top = max(grid.crown + 2, grid.eye_top - max(2, grid.at(1, 2, 4))) + drop
        band_bottom = grid.eye_top - 1 + drop
        for row in range(band_top, band_bottom + 1):
            key = "V" if row == band_top and face.tint > 0.35 else "v"
            ink.span(key, span_left, span_right, row)
    for side, start in enumerate(grid.pair(grid.eye, grid.eye_width)):
        eye(ink, face, side, start + shift, grid.eye_top + drop, grid.eye_width, grid.eye_bottom - grid.eye_top + 1)
    mouth(ink, grid, face, grid.axis2 / 2 + shift, grid.at(11, 25, 51) + drop)
