from collections.abc import Callable
from dataclasses import replace
from math import cos, sin, tau

from pixel_actor.face import blink, smooth
from pixel_actor.layout import pixel
from pixel_actor.model import Face

EXPRESSIONS_COMEDY: dict[str, Face] = {
    "sneeze": Face(
        1.0,
        1.0,
        brow=0.75,
        blush=0.85,
        smile=0.0,
        jaw=0.95,
        lift=-0.95,
        eye_style="tight",
        eye_phase=0.42,
        accent="sneeze_burst",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=23.5,
        arm_ly=55.5,
        arm_rx=76.5,
        arm_ry=55.5,
    ),
    "soul_out": Face(
        1.0,
        1.0,
        brow=0.2,
        smile=0.0,
        jaw=0.32,
        lift=-0.18,
        eye_style="dot",
        eye_phase=0.45,
        mouth_style="o_mouth",
        tint=0.45,
        accent="soul_wisp",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=28.0,
        arm_ly=59.5,
        arm_rx=72.0,
        arm_ry=59.5,
    ),
    "yawn": Face(
        0.08,
        0.08,
        curve=0.2,
        brow=0.55,
        blush=0.5,
        smile=0.0,
        jaw=0.98,
        lift=0.82,
        tear=0.9,
        eye_phase=0.48,
        accent="yawn_bubble",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=25.2,
        arm_ly=49.8,
        arm_rx=74.8,
        arm_ry=49.8,
    ),
    "hmph": Face(
        0.68,
        0.68,
        brow=-0.9,
        gaze=-1.0,
        blush=0.75,
        smile=-0.25,
        lean=-1.0,
        lift=0.3,
        eye_phase=0.18,
        mouth_style="pout",
        accent="hmph_puff",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=43.5,
        arm_ly=65.5,
        arm_rx=56.5,
        arm_ry=65.5,
        arm_fold="in",
    ),
    "whistle": Face(
        0.92,
        0.92,
        brow=0.2,
        gaze=0.88,
        down=-0.85,
        blush=0.25,
        smile=0.2,
        jaw=0.24,
        lean=0.22,
        lift=0.06,
        eye_phase=0.35,
        mouth_style="whistle",
        accent="whistle_note",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=34.5,
        arm_ly=69.0,
        arm_rx=65.5,
        arm_ry=69.0,
    ),
    "giggle": Face(
        0.08,
        0.08,
        curve=1.0,
        brow=0.25,
        blush=0.82,
        smile=1.0,
        jaw=0.28,
        lean=-0.35,
        lift=0.35,
        eye_phase=0.3,
        accent="giggle_wave",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=28.5,
        arm_ly=64.0,
        arm_rx=52.8,
        arm_ry=54.0,
        arm_fold="right",
    ),
    "touched": Face(
        1.18,
        1.18,
        brow=0.72,
        blush=0.95,
        smile=0.95,
        jaw=0.35,
        lift=0.32,
        tear=0.9,
        eye_style="watery",
        eye_phase=0.35,
        accent="touched_glow",
        accent_level=1.0,
        arm_weight=1.0,
        arm_lx=43.0,
        arm_ly=63.0,
        arm_rx=57.0,
        arm_ry=63.0,
        arm_fold="in",
    ),
}

DURATIONS_COMEDY: dict[str, int] = {
    "sneeze": 120,
    "soul_out": 100,
    "yawn": 180,
    "hmph": 120,
    "whistle": 150,
    "giggle": 140,
    "touched": 160,
}

NO_BLINK_COMEDY: frozenset[str] = frozenset(
    (
        "sneeze",
        "soul_out",
        "yawn",
        "hmph",
        "giggle",
        "touched",
    )
)

SCENE_DURATIONS_COMEDY: dict[str, int] = {
    "sneeze": 2400,
    "soul_out": 2400,
    "yawn": 2600,
    "hmph": 2400,
    "whistle": 2240,
    "giggle": 2080,
    "touched": 2240,
}

EXPRESSION_MOMENTS_COMEDY: dict[str, int] = {
    "sneeze": 720,
    "soul_out": 880,
    "yawn": 960,
    "hmph": 1760,
    "whistle": 560,
    "giggle": 420,
    "touched": 640,
}


def animate_comedy(name: str, target: Face, elapsed: int, side: str = "right") -> Face | None:
    del side
    t = max(0, elapsed)
    if name == "sneeze":
        if t < 640:
            p = t / 640
            inhale = smooth(p)
            shiver = sin(tau * t / 110) * smooth((p - 0.35) / 0.65)
            squint_phase = t < 360
            openness = 0.78 - 0.50 * smooth(t / 360) if squint_phase else 1.0
            return replace(
                target,
                right=openness,
                left=openness,
                brow=0.5 + 0.35 * inhale,
                blush=0.25 + 0.35 * inhale,
                smile=0.0,
                jaw=0.22 + 0.16 * inhale,
                lean=0.18 * shiver,
                lift=-0.55 + 0.15 * inhale + 0.05 * shiver,
                tear=0.0,
                eye_style="" if squint_phase else "tight",
                mouth_style="o_mouth",
                eye_phase=0.30 * p,
                arm_lx=41.0 + 0.55 * shiver,
                arm_ly=58.0 - 0.8 * inhale,
                arm_rx=59.0 - 0.55 * shiver,
                arm_ry=58.0 - 0.8 * inhale,
                arm_fold="in",
                body_scale=0.97 + 0.01 * inhale,
                body_angle=-3.4 * inhale,
                head_angle=-4.4 * inhale - 0.6 * shiver,
                squash=0.045 - 0.03 * inhale,
            )
        if t < 1040:
            p = (t - 640) / 400
            snap = smooth(p / 0.20)
            rebound = smooth((p - 0.55) / 0.45)
            shock = (1.0 - p) * sin(tau * p * 2.5)
            fling = smooth(p / 0.28)
            arc = sin(tau * fling / 2)
            recoil = 0.7 * (1.0 - p) * sin(tau * p * 2.0)
            lift = -0.40 - 0.65 * snap + 0.14 * shock + 0.45 * rebound
            return replace(
                target,
                right=1.0,
                left=1.0,
                brow=0.85,
                blush=0.65 + 0.35 * snap,
                smile=0.0,
                jaw=0.95 * (1.0 - 0.35 * smooth((p - 0.65) / 0.35)),
                lean=0.22 * (1.0 - p) * sin(tau * p * 3.0),
                lift=lift,
                tear=0.0,
                eye_style="tight",
                mouth_style="",
                eye_phase=0.32 + 0.25 * p,
                arm_lx=41.0 - 15.8 * fling - recoil,
                arm_ly=57.2 - 1.5 * fling + 1.5 * arc,
                arm_rx=59.0 + 15.8 * fling + recoil,
                arm_ry=57.2 - 1.5 * fling + 1.5 * arc,
                arm_fold="in" if p < 0.12 else "",
                body_scale=0.98 + 0.01 * snap,
                body_angle=-3.4 + 7.2 * snap - 2.0 * rebound,
                head_angle=-4.4 + 9.6 * snap - 2.8 * rebound,
                squash=0.015 + 0.065 * snap - 0.045 * rebound,
            )
        s = t - 1040
        enter = smooth(s / 240)
        sniff = (1.0 - cos(tau * s / 680)) / 2
        rub = sin(tau * s / 340)
        openness = 0.82 * blink((s % 920) - 360)
        damping = 1.0 - smooth(s / 760)
        wobble = sin(tau * s / 360) * damping
        head_wobble = sin(tau * s / 360 - 0.45) * damping
        return replace(
            target,
            right=openness,
            left=openness,
            brow=0.68,
            blush=1.05 + 0.08 * sniff,
            smile=0.35,
            jaw=0.10 + 0.08 * sniff,
            lean=-0.16 * enter + 0.08 * sin(tau * s / 1360),
            lift=-0.50 * (1.0 - enter) + (-0.42 + 0.14 * sniff) * enter,
            tear=0.55,
            eye_style="watery",
            mouth_style="",
            eye_phase=0.58 + 0.41 * ((s % 1360) / 1360),
            arm_lx=25.2 + (34.0 - 25.2) * enter + 0.5 * sniff,
            arm_ly=55.7 + (68.0 - 55.7) * enter + 0.6 * sniff,
            arm_rx=74.8 + (54.5 - 74.8) * enter + 0.7 * rub * enter,
            arm_ry=55.7 - 0.6 * sniff * enter,
            arm_fold="" if enter < 0.45 else "right",
            body_scale=0.99 + 0.01 * enter,
            body_angle=1.8 * (1.0 - enter) + 2.2 * wobble,
            head_angle=2.4 * (1.0 - enter) + 3.6 * head_wobble,
            squash=0.035 * (1.0 - enter) + 0.025 * damping - 0.008 * cos(tau * s / 360) * damping,
        )

    if name == "soul_out":
        phase_ms = t % 2000
        if phase_ms < 1460:
            deflate = smooth(phase_ms / 280)
            drift = sin(tau * phase_ms / 1120)
            pulse = (1.0 - cos(tau * phase_ms / 1120)) / 2
            shiver = sin(tau * phase_ms / 160)
            twitch = 1.0 if (phase_ms % 640) < 160 else 0.0
            jolt = -0.24 * sin(tau * phase_ms / 480) if phase_ms < 240 else 0.0
            amp = 0.35 + 0.65 * twitch
            return replace(
                target,
                lean=0.10 * drift + 0.08 * shiver * twitch,
                lift=-0.28 - 0.12 * pulse + jolt,
                jaw=0.30 + 0.08 * pulse,
                tint=0.42 + 0.08 * pulse,
                eye_phase=0.78 * (phase_ms / 1460),
                arm_lx=28.0 + 0.55 * shiver * amp + 0.5 * drift,
                arm_ly=59.5 + 0.85 * drift + 0.35 * cos(tau * phase_ms / 160) * twitch,
                arm_rx=72.0 - 0.55 * shiver * amp + 0.5 * drift,
                arm_ry=59.5 - 0.85 * drift + 0.35 * cos(tau * phase_ms / 160) * twitch,
                body_scale=1.0 - 0.05 * deflate,
                body_angle=(3.4 + 0.5 * drift) * deflate,
                head_angle=(6.2 + 0.6 * drift) * deflate,
                squash=(0.072 + 0.008 * pulse) * deflate,
            )
        if phase_ms < 1720:
            p = (phase_ms - 1460) / 260
            snap = smooth(p / 0.55)
            overshoot = sin(tau * min(1.0, p / 0.85) / 2)
            return replace(
                target,
                right=1.0,
                left=1.0,
                brow=0.2 + 0.3 * overshoot,
                smile=0.3 * snap,
                jaw=0.32 * (1.0 - 0.6 * snap),
                lean=0.0,
                lift=-0.42 + 0.12 * overshoot,
                tint=0.45 * (1.0 - snap),
                eye_style="dot" if p < 0.45 else "",
                mouth_style="o_mouth" if p < 0.5 else "",
                eye_phase=0.78 + 0.22 * p,
                accent_level=max(0.0, 1.0 - 1.3 * p),
                arm_lx=28.0 + 3.0 * snap,
                arm_ly=59.5 - 3.5 * overshoot + 7.5 * snap,
                arm_rx=72.0 - 3.0 * snap,
                arm_ry=59.5 - 3.5 * overshoot + 7.5 * snap,
                body_scale=0.95 + 0.04 * snap,
                body_angle=3.4 * (1.0 - snap) - 0.8 * overshoot,
                head_angle=6.2 * (1.0 - snap) - 1.2 * overshoot,
                squash=0.075 - 0.065 * snap,
            )
        settle = smooth((phase_ms - 1720) / 240)
        rebound = sin(tau * settle / 2)
        return replace(
            target,
            right=1.0,
            left=1.0,
            brow=0.15 * (1.0 - settle),
            smile=0.3 + 0.5 * settle,
            jaw=0.12 * (1.0 - settle),
            lean=0.0,
            lift=-0.30 * (1.0 - settle),
            tint=0.0,
            eye_style="",
            mouth_style="",
            eye_phase=0.0,
            accent_level=0.0,
            arm_lx=31.0 - 0.5 * settle,
            arm_ly=67.0 + 2.0 * settle,
            arm_rx=69.0 + 0.5 * settle,
            arm_ry=67.0 + 2.0 * settle,
            body_scale=0.99 + 0.01 * settle,
            body_angle=-0.8 * (1.0 - settle),
            head_angle=-1.2 * (1.0 - settle),
            squash=0.01 * (1.0 - settle) + 0.012 * rebound,
        )

    if name == "yawn":
        if t < 420:
            p = smooth(t / 420)
            openness = 0.52 * (1.0 - p) + 0.12 * p
            return replace(
                target,
                right=openness,
                left=openness,
                curve=0.2,
                brow=0.45 * p,
                down=0.6 * (1.0 - p),
                blush=0.25 * p,
                smile=0.2 * (1.0 - p),
                jaw=0.15 * p,
                lean=0.0,
                lift=-0.42 * p,
                tear=0.45 * p,
                eye_phase=0.15 * p,
                accent_level=0.35 * p,
                arm_lx=34.0 + 7.0 * p,
                arm_ly=68.0 - 2.5 * p,
                arm_rx=66.0 - 7.0 * p,
                arm_ry=68.0 - 2.5 * p,
                arm_fold="in",
                body_scale=1.0 - 0.02 * p,
                body_angle=1.5 * p,
                head_angle=3.0 * p,
                squash=0.045 * p,
            )
        if t < 1520:
            p = (t - 420) / 1100
            rise = smooth(p / 0.34)
            ease_out = smooth((p - 0.72) / 0.28)
            stretch = rise - 0.22 * ease_out
            quiver = 0.05 * sin(tau * (p - 0.34) / 0.38) if 0.34 <= p <= 0.72 else 0.0
            jaw = 0.15 + 0.85 * smooth(p / 0.36) - 0.38 * ease_out
            sweep = smooth(p / 0.38)
            arc = sin(tau * sweep / 2)
            return replace(
                target,
                right=0.08,
                left=0.08,
                curve=0.2,
                brow=0.58,
                down=0.0,
                blush=0.25 + 0.30 * rise,
                smile=0.0,
                jaw=jaw,
                lean=0.12 * sin(tau * p),
                lift=-0.42 + 0.22 * stretch + 0.04 * quiver,
                tear=0.9,
                eye_phase=0.15 + 0.60 * p,
                accent_level=0.35 + 0.65 * rise,
                arm_lx=41.0 + (25.2 - 41.0) * sweep - 0.8 * arc + 4.0 * quiver,
                arm_ly=65.5 + (49.8 - 65.5) * sweep - 3.5 * quiver,
                arm_rx=59.0 + (74.8 - 59.0) * sweep + 0.8 * arc - 4.0 * quiver,
                arm_ry=65.5 + (49.8 - 65.5) * sweep - 3.5 * quiver,
                arm_fold="in" if sweep < 0.22 else "",
                body_scale=0.98 - 0.005 * stretch,
                body_angle=1.5 * (1.0 - rise) - 3.6 * stretch,
                head_angle=3.0 * (1.0 - rise) - 5.6 * stretch,
                squash=0.045 * (1.0 - rise) - 0.015 * stretch,
            )
        s = t - 1520
        enter = smooth(s / 300)
        recover = smooth((s - 380) / 260)
        cozy = enter * (1.0 - recover)
        rub = sin(tau * s / 480)
        sigh = (1.0 - cos(tau * s / 960)) / 2
        return replace(
            target,
            right=0.1,
            left=0.1,
            curve=1.0,
            brow=0.35,
            down=0.0,
            blush=0.55,
            smile=1.0,
            jaw=0.62 * (1.0 - enter) + (0.15 + 0.08 * sigh) * enter,
            lean=-0.16 * enter + 0.08 * rub * enter,
            lift=-0.25 * (1.0 - enter) + (-0.08 - 0.16 * sigh) * enter,
            tear=0.65 * (1.0 - enter),
            eye_phase=0.75 + 0.24 * ((s % 960) / 960),
            accent_level=max(0.35, 1.0 - 0.55 * enter),
            arm_lx=25.2 + (43.5 - 25.2) * enter + 0.85 * rub * enter,
            arm_ly=49.8 + (55.5 - 49.8) * enter + 0.55 * cos(tau * s / 480) * enter,
            arm_rx=74.8 + (68.5 - 74.8) * enter,
            arm_ry=49.8 + (69.5 - 49.8) * enter + 0.7 * sigh * enter,
            arm_fold="" if enter < 0.4 else "left",
            body_scale=0.976 * (1.0 - enter) + (1.0 - 0.03 * cozy) * enter,
            body_angle=-2.8 * (1.0 - enter) + 2.5 * cozy,
            head_angle=-4.4 * (1.0 - enter) + (6.0 + 1.0 * rub) * cozy,
            squash=-0.012 * (1.0 - enter) + 0.055 * cozy,
        )

    if name == "hmph":
        phase_ms = t % 2400
        if phase_ms < 920:
            p = phase_ms / 920
            huff = sin(tau * min(1.0, p / 0.30) / 2)
            stomp = sin(tau * min(1.0, p / 0.24) / 2)
            twist = smooth(p / 0.20)
            return replace(
                target,
                right=0.68,
                left=0.68,
                brow=-0.9,
                gaze=-1.0,
                blush=0.75 + 0.12 * huff,
                lean=-0.50,
                lift=-0.28 + 0.18 * huff,
                eye_phase=0.36 * p,
                arm_lx=43.5 + 0.5 * huff,
                arm_ly=65.5 - 1.0 * huff,
                arm_rx=56.5 - 0.5 * huff,
                arm_ry=65.5 - 1.0 * huff,
                arm_fold="in",
                body_scale=1.0 - 0.025 * twist,
                body_angle=5.0 * twist,
                head_angle=-7.2 * twist,
                squash=0.065 * stomp + 0.02 * twist * (1.0 - stomp),
            )
        if phase_ms < 1620:
            p = (phase_ms - 920) / 700
            peek = smooth(p / 0.42)
            return replace(
                target,
                right=0.68 + 0.12 * peek,
                left=0.68 + 0.12 * peek,
                brow=-0.9 + 0.52 * peek,
                gaze=-1.0 + 1.85 * peek,
                blush=0.75 - 0.13 * peek,
                lean=-0.50 + 0.24 * peek,
                lift=-0.28 - 0.14 * peek,
                eye_phase=0.36 + 0.24 * p,
                arm_lx=43.5 - 0.6 * peek,
                arm_ly=65.5 + 0.8 * peek,
                arm_rx=56.5 + 0.6 * peek,
                arm_ry=65.5 + 0.8 * peek,
                arm_fold="in",
                body_scale=0.975 + 0.025 * peek,
                body_angle=5.0 * (1.0 - 0.64 * peek),
                head_angle=-7.2 + 10.7 * peek,
                squash=0.02 - 0.025 * peek,
            )
        p = (phase_ms - 1620) / 780
        snap = smooth(p / 0.18)
        hop = sin(tau * min(1.0, p / 0.42) / 2)
        stomp = sin(tau * min(1.0, p / 0.30) / 2)
        shiver = sin(tau * p * 5.0) * max(0.0, 1.0 - p / 0.55)
        settle = smooth((p - 0.50) / 0.42)
        openness = 0.80 - 0.18 * snap + 0.06 * settle
        return replace(
            target,
            right=openness,
            left=openness,
            brow=-0.38 - 0.62 * snap + 0.10 * settle,
            gaze=0.85 - 1.85 * snap,
            blush=0.62 + 0.58 * snap - 0.45 * settle,
            lean=-0.26 - 0.24 * snap,
            lift=-0.42 + 0.18 * snap + 0.18 * hop,
            eye_phase=0.60 + 0.39 * p,
            arm_lx=42.9 + 1.4 * snap + 0.7 * shiver - 0.8 * settle,
            arm_ly=66.3 - 1.8 * snap - 0.8 * hop + 1.0 * settle,
            arm_rx=57.1 - 1.4 * snap + 0.7 * shiver + 0.8 * settle,
            arm_ry=66.3 - 1.8 * snap - 0.8 * hop + 1.0 * settle,
            arm_fold="in",
            body_scale=(1.0 - 0.025 * snap) * (1.0 - settle) + settle,
            body_angle=(1.8 + 3.7 * snap) * (1.0 - settle),
            head_angle=(3.5 - 11.2 * snap) * (1.0 - settle),
            squash=(-0.005 * (1.0 - snap) + 0.07 * stomp) * (1.0 - settle),
        )

    if name == "whistle":
        sway = sin(tau * t / 1120)
        bob = (1.0 - cos(tau * t / 560)) / 2
        dart = 0.5 + 0.5 * sin(tau * t / 760)
        return replace(
            target,
            gaze=0.75 + 0.25 * dart,
            down=-0.85,
            jaw=0.22 + 0.08 * bob,
            lean=0.24 * sway,
            lift=-0.12 + 0.16 * bob,
            eye_phase=(t % 1120) / 1120,
            arm_lx=34.5 - 0.9 * sway,
            arm_ly=69.0 + 0.8 * sway - 0.6 * bob,
            arm_rx=65.5 - 0.9 * sway,
            arm_ry=69.0 - 0.8 * sway - 0.6 * bob,
            body_scale=1.0,
            body_angle=-3.0 * sway,
            head_angle=4.0 * sway,
            squash=0.015 * (1.0 - bob),
        )

    if name == "giggle":
        giggle = (1.0 - cos(tau * t / 280)) / 2
        sway = sin(tau * t / 1120)
        enter = smooth(t / 220)
        return replace(
            target,
            blush=0.78 + 0.14 * giggle,
            jaw=0.18 + 0.22 * giggle,
            lean=-0.20 + 0.18 * sway,
            lift=-0.22 + 0.34 * giggle,
            eye_phase=(t % 840) / 840,
            arm_lx=28.5 - 1.2 * giggle + 1.0 * sway,
            arm_ly=64.0 - 1.6 * giggle + 0.8 * sway,
            arm_rx=52.8 + 0.5 * sway,
            arm_ry=54.0 - 1.2 * giggle,
            body_scale=1.0 + 0.015 * enter,
            body_angle=(2.2 + 1.4 * sway) * enter,
            head_angle=(5.2 + 1.2 * sway) * enter,
            squash=0.045 * giggle + 0.015 * enter,
        )

    if name == "touched":
        swell = (1.0 - cos(tau * t / 1120)) / 2
        sway = sin(tau * t / 2240)
        quiver = sin(tau * t / 280)
        enter = smooth(t / 280)
        openness = 1.16 + 0.04 * swell
        return replace(
            target,
            right=openness,
            left=openness,
            brow=0.72 + 0.08 * swell,
            blush=0.90 + 0.14 * swell,
            jaw=0.28 + 0.16 * swell + 0.05 * abs(quiver),
            lean=0.12 * sway,
            lift=-0.22 + 0.28 * swell + 0.04 * quiver,
            eye_phase=(t % 1120) / 1120,
            arm_lx=43.0 - 0.5 * swell + 0.35 * quiver,
            arm_ly=63.0 - 1.5 * swell + 0.3 * quiver,
            arm_rx=57.0 + 0.5 * swell - 0.35 * quiver,
            arm_ry=63.0 - 1.5 * swell + 0.3 * quiver,
            body_scale=1.0 + 0.015 * enter * (0.7 + 0.3 * swell),
            body_angle=3.2 * sway,
            head_angle=(5.5 + 1.0 * sway) * enter,
            squash=(0.015 + 0.035 * (1.0 - swell)) * enter,
        )

    return None


def _spark(ink, column, row, radius, outer="O", mid="G"):
    for level in range(-radius, radius + 1):
        half = radius if not level else max(0, radius // 2 - abs(level))
        ink.span(outer, column - half, column + half, row + level)
        if half:
            ink.span(mid, column - half + 1, column + half - 1, row + level)
    ink.span("W", column, column, row)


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


def _safe_spark(ink, column, row, radius, size, max_row, outer="O", mid="G"):
    radius = max(1, radius)
    if 2 * radius + 1 > size or 2 * radius + 1 > max_row + 1:
        return
    column = max(radius, min(size - 1 - radius, column))
    row = max(radius, min(max_row - radius, row))
    _spark(ink, column, row, radius, outer=outer, mid=mid)


def _draw_sneeze_burst(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    phase = face.eye_phase
    peek = pose.gesture == "peek"
    if size < 40:
        petals = (("xp", "r."), ("rp", ".x"))
        beam_l = ("GG.", ".GW", "..W")
        beam_r = tuple(line[::-1] for line in beam_l)
        streak_l = ("GW",)
        streak_r = ("WG",)
    elif size < 70:
        petals = ((".xp", "xWp", "r.."), ("..x", ".xP", "r.."))
        beam_l = ("GG..", "GGW.", ".GWW", "..WW")
        beam_r = tuple(line[::-1] for line in beam_l)
        streak_l = ("GGW",)
        streak_r = ("WGG",)
    else:
        petals = (("..xp", ".xWp", "xPr.", "r..."), ("..x.", ".xP.", ".Wr.", "..r."))
        beam_l = (
            "GG....",
            "GGW...",
            ".GGW..",
            "..GWW.",
            "...GWW",
            "....WW",
        )
        beam_r = tuple(line[::-1] for line in beam_l)
        streak_l = ("GGWW.", ".GGWW")
        streak_r = tuple(line[::-1] for line in streak_l)

    margin = grid.at(1, 2, 4)
    if phase < 0.32:
        p = phase / 0.32
        side_dir = 1 if peek else -1
        base_col = margin if peek else size - len(petals[0][0]) - margin
        p_col = base_col + side_dir * pixel(p * size * 0.08)
        p_row = pixel(size * (0.08 + 0.14 * p) + sin(tau * p * 1.5) * size * 0.02)
        _clamp_stamp(ink, p_col, p_row, petals[int(p * 4) % 2], size, max_row, pad=1)
        if size >= 40:
            mote_col = p_col - side_dir * grid.at(2, 4, 8)
            mote_row = p_row - grid.at(1, 2, 5)
            _clamp_stamp(ink, mote_col, mote_row, ("GY",) if size >= 70 else ("G",), size, max_row, pad=1)
        if size >= 50:
            second_col = base_col + side_dir * pixel(p * size * 0.04) - side_dir * grid.at(0, 3, 6)
            second_row = pixel(size * (0.20 + 0.08 * p))
            _clamp_stamp(ink, second_col, second_row, petals[1 - int(p * 4) % 2], size, max_row, pad=1)
        return

    if phase < 0.58:
        p = (phase - 0.32) / 0.26
        spread = 1.0 - (1.0 - p) ** 2
        sides = (0,) if peek else (0, 1)
        for side in sides:
            beam = beam_l if not side else beam_r
            beam_col = (
                margin + pixel((1.0 - spread) * size * 0.05)
                if not side
                else size - len(beam[0]) - margin - pixel((1.0 - spread) * size * 0.05)
            )
            beam_row = grid.at(1, 2, 5) + pixel((1.0 - spread) * size * 0.04)
            _outlined_stamp(ink, beam_col, beam_row, beam, size, max_row)
            streak = streak_l if not side else streak_r
            streak_col = (
                margin + pixel((1.0 - spread) * size * 0.04)
                if not side
                else size - len(streak[0]) - margin - pixel((1.0 - spread) * size * 0.04)
            )
            streak_row = grid.at(5, 10, 18) - pixel(spread * size * 0.02)
            _outlined_stamp(ink, streak_col, streak_row, streak, size, max_row)
            if size >= 40:
                spark_col = (
                    grid.at(3, 6, 11) + pixel((1.0 - spread) * size * 0.04)
                    if not side
                    else size - grid.at(3, 6, 11) - pixel((1.0 - spread) * size * 0.04)
                )
                spark_row = grid.at(5, 14, 27) - pixel(spread * size * 0.03)
                _safe_spark(ink, spark_col, spark_row, max(1, pixel(size * (0.038 - 0.01 * p))), size, max_row)
            petal = petals[(side + int(p * 4)) % 2]
            petal_col = (
                margin + pixel(size * (0.08 - 0.05 * spread))
                if not side
                else size - len(petal[0]) - margin - pixel(size * (0.08 - 0.05 * spread))
            )
            petal_row = pixel(size * (0.34 - 0.14 * spread))
            _clamp_stamp(ink, petal_col, petal_row, petal, size, max_row, pad=1)
        return

    p = (phase - 0.58) / 0.42
    sides = (0,) if peek else (0, 1)
    for side in sides:
        petal = petals[(side + int(p * 4)) % 2]
        sway = pixel(sin(tau * p + side * 2.0) * size * 0.025)
        col = margin + sway if not side else size - len(petal[0]) - margin + sway
        row = pixel(size * (0.07 + 0.22 * ((p + 0.35 * side) % 1)))
        _clamp_stamp(ink, col, row, petal, size, max_row, pad=1)


def _draw_soul_wisp(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = face.eye_phase
    wag = int(p * 6) % 2
    if size < 40:
        sprites = (
            ("..V..", ".VLV.", "V#W#V", ".LWL.", ".Vv..", "..v.."),
            ("..V..", ".VLV.", "V#W#V", ".LWL.", "..vV.", ".v..."),
        )
        mote = ("l",)
    elif size < 70:
        sprites = (
            (
                "..VVV..",
                ".VLWLV.",
                "VLWWLLV",
                "VL#W#LV",
                "VLLLLLV",
                ".VvLLV.",
                ".VvvV..",
                "..Vv...",
                "...v...",
            ),
            (
                "..VVV..",
                ".VLWLV.",
                "VLWWLLV",
                "VL#W#LV",
                "VLLLLLV",
                ".VLLvV.",
                "..VvvV.",
                "...vV..",
                "..v....",
            ),
        )
        mote = (".l.", "lWl", ".v.")
    else:
        sprites = (
            (
                "....UUUU....",
                "..UVvLLvVU..",
                ".UVLWWWWLVU.",
                ".ULWWWWWLLU.",
                "UVL##WW##LVU",
                "UVL##WW##LVU",
                "UVLpLLLLpLVU",
                ".ULvLLLLvLU.",
                ".UVvvLLvvVU.",
                "..UVvLLvVU..",
                "..UVvvvVU...",
                "...UVvvU....",
                "....UVvU....",
                ".....UV.....",
                "......v.....",
            ),
            (
                "....UUUU....",
                "..UVvLLvVU..",
                ".UVLWWWWLVU.",
                ".ULWWWWWLLU.",
                "UVL##WW##LVU",
                "UVL##WW##LVU",
                "UVLpLLLLpLVU",
                ".ULvLLLLvLU.",
                ".UVvvLLvvVU.",
                "..UVvLLvVU..",
                "...UVvvvVU..",
                "....UVvvU...",
                "....UvVU....",
                ".....VU.....",
                ".....v......",
            ),
        )
        mote = (".v.", "vWv", ".l.")

    glyph = sprites[wag]
    margin = grid.at(1, 2, 3)
    figure_x = pixel(sin(tau * p) * size * 0.022)
    figure_y = pixel(sin(2 * tau * p) * size * 0.015)
    rise = pixel(size * (0.16 - 0.10 * ((1.0 - cos(tau * p)) / 2)))
    base_col = margin if pose.gesture == "peek" else size - len(glyph[0]) - margin
    col = base_col + figure_x
    top = max(1, rise + figure_y)
    _clamp_stamp(ink, col, top, glyph, size, max_row, pad=1)

    if size >= 40:
        trail_p = (p + 0.5) % 1
        trail_col = col + (len(glyph[0]) // 2) - pixel(sin(tau * p) * size * 0.025)
        trail_row = top + len(glyph) + grid.at(0, 1, 2) - pixel(trail_p * size * 0.03)
        _clamp_stamp(ink, trail_col, trail_row, mote, size, max_row, pad=1)
    if size >= 70:
        halo_col = col + (len(glyph[0]) - 2 if pose.gesture == "peek" else -3)
        halo_row = max(2, top - 1 + (1 if wag else 0))
        _clamp_stamp(ink, halo_col, halo_row, ("lW", "vl"), size, max_row, pad=1)


def _draw_yawn_bubble(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = face.eye_phase
    peek = pose.gesture == "peek"
    if size < 40:
        big = (".V.", "vWU", ".U.")
        small = ("lW", "vU")
    elif size < 70:
        big = (".VVU.", "VlWWU", "VllLU", "VvllU", ".VUU.")
        small = (".V.", "vWU", ".U.")
    else:
        big = (
            "..VVVU..",
            ".VlWWlU.",
            "VlWWLllU",
            "VllLLllU",
            "VvlllvlU",
            ".VvvvlU.",
            "..VUUU..",
        )
        small = (".VVU.", "VlWWU", "VllLU", ".VUU.")

    margin = grid.at(1, 2, 4)
    rise = p / 0.75 if p < 0.75 else 1.0 - 0.25 * ((p - 0.75) / 0.25)
    sway = pixel(sin(tau * p * 1.5) * size * 0.022)
    col = margin + sway if peek else size - len(big[0]) - margin + sway
    top = pixel(size * (0.20 - 0.12 * rise))
    _clamp_stamp(ink, col, top, big, size, max_row, pad=1)

    if p < 0.88:
        s_col = col + len(big[0]) - grid.at(1, 1, 2) if peek else col + grid.at(0, 1, 3)
        s_row = top + len(big) + grid.at(1, 2, 3) - pixel(rise * size * 0.04)
        _clamp_stamp(ink, s_col, s_row, small, size, max_row, pad=1)

    if size >= 50:
        star_col = col + len(big[0]) + grid.at(0, 1, 2) if peek else col - grid.at(0, 3, 6)
        star_row = max(2, top - grid.at(0, 1, 2) + int(int(p * 6) % 2))
        _safe_spark(ink, star_col, star_row, max(1, pixel(size * 0.024)), size, max_row, outer="U", mid="l")


def _draw_hmph_puff(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    phase = face.eye_phase
    peek = pose.gesture == "peek"
    if 0.36 <= phase < 0.60:
        return
    caught = phase >= 0.60
    p = (phase - 0.60) / 0.40 if caught else phase / 0.36
    if p > 0.88:
        return

    if size < 40:
        small = ("WW", "hP")
        large = (".WW", "WWh", "PP.")
        pop = ("p", "W", ".", "r")
    elif size < 70:
        small = (".WW.", "WWhP", ".PP.")
        large = ("..WW.", ".WWWh", "WWhPP", ".PPP.")
        pop = ("pp", "WW", "pp", "..", "rr")
    else:
        small = ("..WWW..", ".WWWhh.", "WWhhPP.", ".PPPP..")
        large = (
            "..WWW...",
            ".WWWWWh.",
            "WWWWWWhP",
            "WWhhPPP.",
            ".PPPP...",
        )
        pop = (
            ".pp.",
            "pWWp",
            "pWWp",
            "prrp",
            ".rr.",
            "....",
            ".pp.",
            ".rr.",
        )

    glyph = large if (caught or p >= 0.25) else small
    margin = grid.at(1, 2, 4)
    drift_x = pixel((1.0 - p) * size * 0.04)
    col = margin + drift_x
    row = pixel(size * (0.11 - 0.06 * p))
    _outlined_stamp(ink, col, row, glyph, size, max_row)

    if size >= 50 and p < 0.72:
        dash = ("W",) if size < 70 else ("WW",)
        dash_col = col + len(glyph[0]) + 2
        dash_row = row + len(glyph)
        _outlined_stamp(ink, dash_col, dash_row, dash, size, max_row)

    if caught and not peek and p < 0.78:
        pop_col = size - len(pop[0]) - grid.at(2, 4, 7)
        pop_row = grid.at(1, 3, 6) - int(p < 0.35)
        _outlined_stamp(ink, pop_col, pop_row, pop, size, max_row)


def _draw_whistle_note(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = face.eye_phase
    peek = pose.gesture == "peek"
    wiggle = int(p * 4) % 2
    if size < 40:
        high = (".GG", ".G.", "GG.", "GG.") if not wiggle else ("GG.", ".G.", ".GG", ".GG")
        low = (".u", "uu", "u.")
    elif size < 70:
        high = (
            ("..GGG", "..G.Y", "..G..", "OGG..", "OGG..")
            if not wiggle
            else ("GGG..", "Y.G..", "..G..", "..GGO", "..GGO")
        )
        low = ("..uu", "..u.", "wuu.", "uu..")
    else:
        high = (
            (
                "...GGGG",
                "..OGYYG",
                "..OG..G",
                "..OG...",
                ".OGG...",
                "OGYG...",
                "OGG....",
            )
            if not wiggle
            else (
                "GGGG...",
                "GYYGO..",
                "G..GO..",
                "...GO..",
                "...GGO.",
                "...GYGO",
                "....GGO",
            )
        )
        low = (
            "..uuuu",
            "..uw.u",
            "..u...",
            ".uuu..",
            "uwuu..",
            ".uu...",
        )

    margin = grid.at(1, 1, 3)
    p1 = p
    p2 = (p + 0.45) % 1
    wave1 = pixel(sin(tau * p1 * 1.5) * size * 0.02)
    wave2 = pixel(cos(tau * p2 * 1.5) * size * 0.015)
    if peek:
        col1 = margin + grid.at(2, 4, 9) + wave1
        col2 = margin + wave2
    else:
        col1 = size - len(high[0]) - margin - grid.at(2, 4, 9) + wave1
        col2 = size - len(low[0]) - margin + wave2
    row1 = pixel(size * (0.09 - 0.06 * ((1.0 - cos(tau * p1)) / 2)))
    row2 = pixel(size * (0.25 - 0.07 * ((1.0 - cos(tau * p2)) / 2)))
    _outlined_stamp(ink, col1, row1, high, size, max_row)
    _outlined_stamp(ink, col2, row2, low, size, max_row)
    if size >= 70:
        dot_col = col1 + (len(high[0]) + 1 if peek else -3)
        dot_row = row1 + 6
        _clamp_stamp(ink, dot_col, dot_row, ("GW",), size, max_row, pad=1)


def _draw_giggle_wave(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = face.eye_phase
    peek = pose.gesture == "peek"
    pulse = int(p * 6) % 3
    if size < 40:
        arc_r = (".p.", "r.G", ".p.") if pulse != 2 else ("r.p", ".WG", "r.p")
        arc_l = tuple(line[::-1] for line in arc_r)
    elif size < 70:
        arc_r = (
            (".r.p.", "..p.W", "..p.W", ".r.p.")
            if pulse == 0
            else (".p.r.", "..W.p", "..W.p", ".p.r.")
            if pulse == 1
            else (".r.G.", "..p.W", "..p.W", ".r.G.")
        )
        arc_l = tuple(line[::-1] for line in arc_r)
    else:
        arc_r = (
            (
                ".r..p..",
                "..p..W.",
                "...W..p",
                "...W..p",
                "...W..p",
                "..p..W.",
                ".r..p..",
            )
            if pulse == 0
            else (
                ".p..r..",
                "..W..p.",
                "...p..W",
                "...p..W",
                "...p..W",
                "..W..p.",
                ".p..r..",
            )
            if pulse == 1
            else (
                ".r..G..",
                "..p..Y.",
                "...W..W",
                "...W..W",
                "...W..W",
                "..p..Y.",
                ".r..G..",
            )
        )
        arc_l = tuple(line[::-1] for line in arc_r)

    glyph = arc_l if peek else arc_r
    margin = grid.at(1, 2, 4)
    bounce = -pixel(abs(sin(tau * p * 1.5)) * size * 0.03)
    col = margin if peek else size - len(glyph[0]) - margin
    row = grid.at(2, 5, 11) + bounce
    _outlined_stamp(ink, col, row, glyph, size, max_row)

    if size >= 40:
        star_col = col + len(glyph[0]) + grid.at(0, 1, 2) if peek else col - grid.at(1, 3, 5)
        star_row = max(2, row - grid.at(1, 2, 4))
        _safe_spark(
            ink,
            star_col,
            star_row,
            max(1, pixel(size * (0.028 if pulse == 1 else 0.022))),
            size,
            max_row,
            outer="r" if pulse == 2 else "O",
            mid="p" if pulse == 2 else "G",
        )
    if size >= 50 and not peek:
        left_col = grid.at(3, 6, 12)
        left_row = grid.at(3, 6, 13) - bounce
        _safe_spark(
            ink,
            left_col,
            left_row,
            max(1, pixel(size * (0.024 if pulse != 1 else 0.018))),
            size,
            max_row,
            outer="r",
            mid="P",
        )


def _draw_touched_glow(ink, grid, pose, max_row):
    face = pose.face
    size = grid.size
    p = face.eye_phase
    peek = pose.gesture == "peek"
    twinkle = int(p * 4) % 2
    if size < 40:
        heart = ("p.p", "pWp", ".x.")
    elif size < 70:
        heart = (".x.x.", "xpWpx", "xPPpx", ".xpx.", "..x..")
    else:
        heart = (
            ".xx.xx.",
            "xpWxppx",
            "xWPPPpx",
            "xPPPPpx",
            ".xPPpx.",
            "..xpx..",
            "...x...",
        )

    margin = grid.at(1, 2, 4)
    rise = (1.0 - cos(tau * p)) / 2
    h_col = margin if peek else size - len(heart[0]) - margin
    h_row = pixel(size * (0.14 - 0.07 * rise))
    _clamp_stamp(ink, h_col, h_row, heart, size, max_row, pad=1)

    star_radius = max(1, pixel(size * (0.036 if twinkle else 0.026)))
    if not peek:
        left_col = grid.at(3, 6, 12)
        left_row = pixel(size * (0.16 - 0.06 * ((p + 0.5) % 1)))
        _safe_spark(ink, left_col, left_row, star_radius, size, max_row, outer="O", mid="G")
        if size >= 50:
            mini_col = left_col + grid.at(0, 4, 8)
            mini_row = max(2, left_row - grid.at(0, 3, 7))
            _safe_spark(ink, mini_col, mini_row, max(1, pixel(size * 0.02)), size, max_row, outer="r", mid="P")

    if size >= 40:
        near_col = h_col + len(heart[0]) // 2
        near_row = min(max_row - 2, h_row + len(heart) + grid.at(1, 3, 6))
        _safe_spark(ink, near_col, near_row, max(1, pixel(size * (0.024 if not twinkle else 0.032))), size, max_row)
    if size >= 70:
        mote_p = (p + 0.35) % 1
        mote_col = h_col + (len(heart[0]) + 1 if peek else -5)
        mote_row = max(3, h_row - 1 + pixel(sin(tau * mote_p) * 2))
        _clamp_stamp(ink, mote_col, mote_row, ("YW", "PY") if twinkle else ("GW", "YP"), size, max_row, pad=1)


ACCENTS_COMEDY: dict[str, Callable] = {
    "sneeze_burst": _draw_sneeze_burst,
    "soul_wisp": _draw_soul_wisp,
    "yawn_bubble": _draw_yawn_bubble,
    "hmph_puff": _draw_hmph_puff,
    "whistle_note": _draw_whistle_note,
    "giggle_wave": _draw_giggle_wave,
    "touched_glow": _draw_touched_glow,
}
