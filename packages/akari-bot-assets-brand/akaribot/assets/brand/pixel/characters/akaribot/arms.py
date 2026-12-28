from dataclasses import replace
from math import floor, hypot, sqrt

from PIL import Image

from pixel_actor.layout import layout, pixel

from .costume import Brush
from .expressions_active import draw_mini_cake
from .gestures import _hand, _spark
from .ink import PAD, Ink

_SPINE_STEPS = 8


def _elbow_control(shoulder, wrist, sign, scale, folded):
    sx, sy = shoulder
    wx, wy = wrist
    dx, dy = wx - sx, wy - sy
    span = hypot(dx, dy)
    if span < 1e-4:
        ux, uy = sign * 0.5, 0.866
    else:
        ux, uy = dx / span, dy / span
    inward = min(1.0, max(0.0, (-sign * dx) / (4.5 * scale)))
    fold_mix = 1.0 if folded else inward
    px = sign * (0.58 + 0.18 * fold_mix)
    py = 0.81 - 0.16 * fold_mix
    plen = hypot(px, py)
    px, py = px / plen, py / plen
    dot = px * ux + py * uy
    vx = px - 0.68 * dot * ux
    vy = py - 0.68 * dot * uy
    vlen = hypot(vx, vy)
    ex, ey = vx / vlen, vy / vlen
    reach = 8.6 * scale
    h_ik = sqrt(max(0.0, reach * reach - (span * 0.5) ** 2))
    h_open = min(3.4 * scale, 0.42 * h_ik)
    h_fold = min(6.2 * scale, 0.80 * h_ik)
    bend = h_open + (h_fold - h_open) * fold_mix
    return (sx + wx) * 0.5 + 2.0 * bend * ex, (sy + wy) * 0.5 + 2.0 * bend * ey


def _sleeve_spine(shoulder, wrist, sign, scale=1.0, folded=False):
    sx, sy = shoulder
    wx, wy = wrist
    cx, cy = _elbow_control(shoulder, wrist, sign, scale, folded)

    def bezier(t):
        inv = 1.0 - t
        return (
            inv * inv * sx + 2.0 * inv * t * cx + t * t * wx,
            inv * inv * sy + 2.0 * inv * t * cy + t * t * wy,
        )

    samples = [bezier(i / 16) for i in range(17)]
    lengths = [0.0]
    for i in range(16):
        lengths.append(lengths[-1] + hypot(samples[i + 1][0] - samples[i][0], samples[i + 1][1] - samples[i][1]))
    arc_len = lengths[-1]
    target_len = max(arc_len * 0.72, arc_len - 2.1 * scale)
    t_end = 1.0
    if arc_len > 1e-4:
        for i in range(16):
            if lengths[i + 1] >= target_len:
                seg = lengths[i + 1] - lengths[i]
                frac = (target_len - lengths[i]) / seg if seg > 1e-6 else 0.0
                t_end = (i + frac) / 16
                break
    cuff_r = 3.65 + 0.55 * min(1.0, arc_len / max(1e-4, 13.0 * scale))
    points = []
    radii = []
    for i in range(_SPINE_STEPS + 1):
        u = i / _SPINE_STEPS
        points.append(bezier(u * t_end))
        if u <= 0.5:
            f = u * 2.0
            s = f * f * (3.0 - 2.0 * f)
            radius = 2.85 + 0.20 * s
        else:
            f = (u - 0.5) * 2.0
            s = f * f * (3.0 - 2.0 * f)
            radius = 3.05 + (cuff_r - 3.05) * s
        radii.append(radius * scale)
    return points, radii, (wx - points[-1][0], wy - points[-1][1])


def _miniature(sprite, side, angle):
    if side < 17:
        return sprite.resize((side, side), Image.Resampling.NEAREST)
    columns = (1, 21, 5, 8, 13, 19, 23, 3) if angle else (1, 23, 5, 19, 10, 14, 3, 21)
    rows = (4, 18, 2, 16, 6, 20, 14, 15)
    across = [column for column in range(25) if column not in columns[: 25 - side]]
    down = [row for row in range(25) if row not in rows[: 25 - side]]
    source = sprite.load()
    result = Image.new("RGBA", (side, side))
    result.putdata([source[column, row] for row in down for column in across])
    return result


class Stage(Brush):
    def __init__(self, grid, ink=None):
        super().__init__(Ink(grid.size) if ink is None else ink, grid, 0)
        self.scale = grid.ground / 100

    def point(self, column, row):
        return pixel(self.axis + (column - 50) * self.scale), pixel(row * self.scale)

    def oval(self, key, column, row, width, height):
        left, top = self.point(column - width, row - height)
        right, bottom = self.point(column + width, row + height)
        self.ink._draw_ellipse((left + PAD, top + PAD, right + PAD, bottom + PAD), ord(key), 1)

    def spark(self, column, row, radius):
        _spark(self.ink, *self.point(column, row), max(1, pixel(radius * self.scale)))

    def hand(self, point, sign, scale=1):
        size = self.grid.size * scale
        if size < 80:
            _hand(self.ink, *self.point(*point), pixel(size * 0.85), sign)
            return
        palm = (".xxx.", "xfffx", "xfWfx", "xhffx", "xhhfx", ".xxx.")
        column, row = self.point(*point)
        self.ink.stamp(column - 2, row - 3, [line[::sign] for line in palm])

    def sleeve(self, shoulder, wrist, sign, scale=1, folded=False, spine=None):
        points, radii, tip_vec = _sleeve_spine(shoulder, wrist, sign, scale, folded) if spine is None else spine
        seg_frames = []
        for i in range(len(points) - 1):
            ax, ay = points[i]
            bx, by = points[i + 1]
            dx, dy = bx - ax, by - ay
            seg = hypot(dx, dy)
            if seg > 1e-5:
                tx, ty = dx / seg, dy / seg
            else:
                tip_len = hypot(*tip_vec)
                tx, ty = (tip_vec[0] / tip_len, tip_vec[1] / tip_len) if tip_len > 1e-5 else (sign * 0.5, 0.866)
            seg_frames.append((tx, ty, -ty, tx))
        end_x, end_y = points[-1]
        end_tx, end_ty, end_nx, end_ny = seg_frames[-1]

        axis = self.axis
        px_scale = self.scale
        pad = PAD
        draw_polygon = self.ink._draw_polygon
        draw_ellipse = self.ink._draw_ellipse
        seg_count = len(points) - 1

        for key, inset in (("#", 0.0), ("P", 1.05), ("h", 1.95)):
            code = ord(key)
            ins = inset * scale
            layer_radii = [max(0.5 * scale, r - ins) if key == "P" else r - ins for r in radii]
            for i in range(seg_count):
                r0, r1 = layer_radii[i], layer_radii[i + 1]
                if r0 <= 0.2 * scale and r1 <= 0.2 * scale:
                    continue
                if r0 < 0.2 * scale:
                    r0 = 0.2 * scale
                if r1 < 0.2 * scale:
                    r1 = 0.2 * scale
                ax, ay = points[i]
                bx, by = points[i + 1]
                _, _, nx, ny = seg_frames[i]
                nx0, ny0 = nx * r0, ny * r0
                nx1, ny1 = nx * r1, ny * r1
                draw_polygon(
                    [
                        (
                            floor(axis + (ax - nx0 - 50) * px_scale + 0.5) + pad,
                            floor((ay - ny0) * px_scale + 0.5) + pad,
                        ),
                        (
                            floor(axis + (ax + nx0 - 50) * px_scale + 0.5) + pad,
                            floor((ay + ny0) * px_scale + 0.5) + pad,
                        ),
                        (
                            floor(axis + (bx + nx1 - 50) * px_scale + 0.5) + pad,
                            floor((by + ny1) * px_scale + 0.5) + pad,
                        ),
                        (
                            floor(axis + (bx - nx1 - 50) * px_scale + 0.5) + pad,
                            floor((by - ny1) * px_scale + 0.5) + pad,
                        ),
                    ],
                    code,
                    1,
                )
            for i in range(seg_count):
                ri = layer_radii[i]
                if ri > 0.25 * scale:
                    px_c, py_c = points[i]
                    draw_ellipse(
                        (
                            floor(axis + (px_c - ri - 50) * px_scale + 0.5) + pad,
                            floor((py_c - ri) * px_scale + 0.5) + pad,
                            floor(axis + (px_c + ri - 50) * px_scale + 0.5) + pad,
                            floor((py_c + ri) * px_scale + 0.5) + pad,
                        ),
                        code,
                        1,
                    )
            w = layer_radii[-1]
            cap = max(0.0, 1.3 * scale - ins * 0.65)
            if w > 0.25 * scale:
                w72 = w * 0.72
                cap68 = cap * 0.68
                draw_polygon(
                    [
                        (
                            floor(axis + (end_x - end_nx * w - 50) * px_scale + 0.5) + pad,
                            floor((end_y - end_ny * w) * px_scale + 0.5) + pad,
                        ),
                        (
                            floor(axis + (end_x - end_nx * w72 + end_tx * cap68 - 50) * px_scale + 0.5) + pad,
                            floor((end_y - end_ny * w72 + end_ty * cap68) * px_scale + 0.5) + pad,
                        ),
                        (
                            floor(axis + (end_x + end_tx * cap - 50) * px_scale + 0.5) + pad,
                            floor((end_y + end_ty * cap) * px_scale + 0.5) + pad,
                        ),
                        (
                            floor(axis + (end_x + end_nx * w72 + end_tx * cap68 - 50) * px_scale + 0.5) + pad,
                            floor((end_y + end_ny * w72 + end_ty * cap68) * px_scale + 0.5) + pad,
                        ),
                        (
                            floor(axis + (end_x + end_nx * w - 50) * px_scale + 0.5) + pad,
                            floor((end_y + end_ny * w) * px_scale + 0.5) + pad,
                        ),
                    ],
                    code,
                    1,
                )

        if self.grid.size * scale >= 45:
            ux, uy = points[2]
            utx, uty, unx, uny = seg_frames[2]
            u_span = max(0.6 * scale, radii[2] - 1.5 * scale)
            self.line(
                "v" if sign < 0 else "p",
                (ux - unx * u_span, uy - uny * u_span),
                (ux + utx * (0.4 * scale), uy + uty * (0.4 * scale)),
                (ux + unx * u_span, uy + uny * u_span),
                weight=1.2 * scale,
            )
            bx = (points[-2][0] + end_x) * 0.5
            by = (points[-2][1] + end_y) * 0.5
            b_rad = (radii[-2] + radii[-1]) * 0.5
            b_span = max(0.8 * scale, b_rad - 1.45 * scale)
            self.line(
                "r",
                (bx - end_nx * b_span, by - end_ny * b_span),
                (bx + end_tx * (0.5 * scale), by + end_ty * (0.5 * scale)),
                (bx + end_nx * b_span, by + end_ny * b_span),
                weight=1.25 * scale,
            )
            l_span = max(0.8 * scale, radii[-1] - 1.45 * scale)
            self.line(
                "W",
                (end_x - end_nx * l_span, end_y - end_ny * l_span),
                (end_x + end_tx * (0.65 * scale), end_y + end_ty * (0.65 * scale)),
                (end_x + end_nx * l_span, end_y + end_ny * l_span),
                weight=1.0 * scale,
            )

    def image(self):
        return self.ink.finish()[0]

    def actor(self, paint, pose, center=50, bottom=100, scale=1, *, angle=0.0, squash=0.0):
        side = max(1, pixel(self.grid.size * scale))
        local = layout(max(25, min(100, side)))
        if local.eye_width <= 3:
            pose = replace(pose, face=replace(pose.face, gaze=0))
        sprite, overflow, soles = paint(local, pose)
        if side < local.size:
            sprite = _miniature(sprite, side, pose.head)
        elif side > local.size:
            sprite = sprite.resize((side, side), Image.Resampling.NEAREST)
        if abs(squash) > 1e-3:
            sx = max(0.70, min(1.30, 1.0 + squash))
            sy = max(0.70, min(1.30, 1.0 - squash * 0.88))
            w_sq = max(1, pixel(side * sx))
            h_sq = max(1, pixel(side * sy))
            squashed = sprite.resize((w_sq, h_sq), Image.Resampling.NEAREST)
            ground_ratio = local.ground / local.size
            out = Image.new("RGBA", (side, side))
            out.paste(squashed, ((side - w_sq) // 2, pixel(side * ground_ratio) - pixel(h_sq * ground_ratio)))
            sprite = out
        if abs(angle) > 0.25:
            ground_y = min(side - 1, pixel(local.ground * side / local.size))
            sprite = sprite.rotate(
                angle,
                resample=Image.Resampling.NEAREST,
                center=((side - 1) / 2.0, float(ground_y)),
                fillcolor=(0, 0, 0, 0),
            )
        level = pixel(bottom * self.scale)
        left = pixel(self.axis + (center - 50) * self.scale - (side - 1) / 2)
        box = sprite.getbbox()
        if box is not None and (left < 0 or left + side > self.grid.size):
            start, _, end, _ = box
            if end - start <= self.grid.size:
                left = min(self.grid.size - end, max(-start, left))
        ground_scaled = min(side - 1, pixel(local.ground * side / local.size))
        top = level - ground_scaled
        if box is not None and side > self.grid.size and top + box[1] < 0:
            top = -box[1]
        picture = Image.new("RGBA", (self.grid.size,) * 2)
        picture.paste(sprite, (left, top))
        if self.grid.ground + 1 < self.grid.size:
            picture.paste((0, 0, 0, 0), (0, self.grid.ground + 1, self.grid.size, self.grid.size))
        if bottom == 100:
            ratio = side / local.size
            contacts = tuple(
                (left + pixel(column * ratio), self.grid.ground)
                for column, row in soles
                if row == local.ground and 0 <= left + pixel(column * ratio) < self.grid.size
            )
        else:
            contacts = ()
        return picture, overflow, contacts


def use_expression_arms(pose) -> bool:
    return (
        not pose.gesture
        and not pose.head
        and not pose.shoulder
        and not pose.skirt
        and not pose.feet
        and pose.action == "idle"
        and pose.face.arm_weight > 0.08
    )


def _cuff_bottom(shoulder, wrist, sign, folded):
    spine = _sleeve_spine(shoulder, wrist, sign, 1.0, folded)
    points, radii, tip_vec = spine
    lowest = max(py + radius for (_, py), radius in zip(points[:-1], radii[:-1]))
    ax, ay = points[-2]
    bx, by = points[-1]
    dx, dy = bx - ax, by - ay
    seg = hypot(dx, dy)
    if seg > 1e-5:
        tx, ty = dx / seg, dy / seg
    else:
        tip_len = hypot(*tip_vec)
        tx, ty = (tip_vec[0] / tip_len, tip_vec[1] / tip_len) if tip_len > 1e-5 else (sign * 0.5, 0.866)
    ny = abs(tx)
    end_r = radii[-1]
    bottom = max(
        lowest,
        by + ny * end_r,
        by + ty * 1.3,
        by + ny * (end_r * 0.72) + ty * (1.3 * 0.68),
    )
    return bottom, spine


def _clamp_wrist(shoulder_pt, wrist, sign, folded):
    sx, sy = shoulder_pt
    wx, wy = wrist[0], min(72.5, wrist[1])
    spine = None
    for _ in range(5):
        dx, dy = wx - sx, wy - sy
        span = hypot(dx, dy)
        if span < 0.5:
            wx, wy = sx, min(72.5, sy + 0.5)
        elif span > 17.4:
            ratio = 17.4 / span
            wx, wy = sx + dx * ratio, min(72.5, sy + dy * ratio)
        bottom, spine = _cuff_bottom(shoulder_pt, (wx, wy), sign, folded)
        if bottom <= 75.5:
            break
        wy -= bottom - 75.5
        spine = None
    dx, dy = wx - sx, wy - sy
    span = hypot(dx, dy)
    if span > 17.4:
        ratio = 17.4 / span
        wx, wy = sx + dx * ratio, min(72.5, sy + dy * ratio)
        spine = None
    return (wx, wy), spine


def _mini_book(stage, x, y, weight, glow):
    grid = stage.grid
    size = grid.size
    scale_w = 0.65 + 0.35 * min(1.0, max(0.0, weight))
    max_row = min(grid.hem - grid.at(2, 3, 7) - 1, pixel(76 * stage.scale) - 1)
    if size < 40:
        cx, cy = stage.point(x, y - 2.0)
        if size < 32:
            top_row = ".WGW." if glow > 0.35 else ".W.W."
            pattern = (top_row, "UWYWU", "#UOU#", ".#U#.")
        else:
            top_row = ".WWGWW." if glow > 0.35 else ".WW.WW."
            pattern = (top_row, "UWYvYWU", "UVWOWVU", "#UVOVU#", ".##U##.")
        width = len(pattern[0])
        height = len(pattern)
        left = max(1, min(size - width - 1, cx - width // 2))
        top = max(1, min(max_row - height + 1, cy - height // 2))
        stage.ink.stamp(left, top, pattern)
        return

    cx = x
    px = 1.0 / stage.scale
    half = 8.4 * scale_w
    bot_drop = 3.7 * scale_w + px
    max_cy = (max_row + 0.4) / stage.scale - bot_drop
    cy = min(y - 2.0, max_cy)

    def pt(dx, dy):
        return cx + dx, cy + dy

    s = scale_w
    stage.fill(
        "#",
        pt(0, -1.8 * s - px),
        pt(-half * 0.48, -4.1 * s - px),
        pt(-half - px, -3.5 * s - px),
        pt(-half - px, 1.4 * s + px),
        pt(0, bot_drop),
        pt(half + px, 1.4 * s + px),
        pt(half + px, -3.5 * s - px),
        pt(half * 0.48, -4.1 * s - px),
    )
    stage.fill(
        "U",
        pt(0, -1.6 * s),
        pt(-half, -3.3 * s),
        pt(-half, 1.3 * s),
        pt(0, 3.6 * s),
        pt(half, 1.3 * s),
        pt(half, -3.3 * s),
    )
    for side in (-1, 1):
        stage.line("V", pt(side * 1.1 * s, 2.4 * s), pt(side * (half - 0.8 * s), 0.5 * s), weight=1.5 * s)
        page_out = max(1.5 * s, half - max(1.0 * s, px))
        stage.fill(
            "Y",
            pt(0, -1.5 * s),
            pt(side * half * 0.45, -3.7 * s),
            pt(side * page_out, -3.2 * s),
            pt(side * page_out, 0.3 * s - 0.5 * px),
            pt(0, 1.9 * s - 0.5 * px),
        )
        stage.fill(
            "W",
            pt(side * 0.6 * s, -1.7 * s),
            pt(side * half * 0.48, -3.6 * s),
            pt(side * max(1.2 * s, page_out - 0.4 * s), -3.1 * s),
            pt(side * max(1.2 * s, page_out - 0.5 * s), -0.4 * s - 0.4 * px),
            pt(side * 0.6 * s, 0.9 * s - 0.4 * px),
        )
        stage.line("G", pt(side * 2.0 * s, -1.7 * s), pt(side * max(2.4 * s, page_out - 1.2 * s), -2.4 * s), weight=1.0)
        if size >= 58:
            stage.line(
                "G", pt(side * 2.0 * s, -0.3 * s), pt(side * max(2.4 * s, page_out - 1.5 * s), -1.0 * s), weight=1.0
            )
    if glow > 0.35:
        stage.line("G", pt(-1.6 * s, -2.1 * s), pt(0, -2.6 * s), pt(1.6 * s, -2.1 * s), weight=1.0)
    stage.line("v", pt(0, -1.6 * s), pt(0, 1.4 * s), weight=1.1 * s)
    stage.line("O", pt(0, 1.5 * s), pt(0, 3.1 * s), weight=1.5 * s)
    if glow > 0.25 or size >= 60:
        stage.line("G", pt(0, 1.8 * s), pt(0, 2.3 * s), weight=1.0)


def expression_arms(ink, grid, pose, shoulder):
    if not use_expression_arms(pose):
        return
    face = pose.face
    stage = Stage(grid, ink=ink)
    shift = shoulder / stage.scale
    weight = min(1.0, max(0.0, face.arm_weight))
    left_shoulder = (38.0, 60.6 + shift)
    right_shoulder = (62.0, 60.6 + shift)
    left_rest = (30.5, 72.0 + shift * 0.5)
    right_rest = (69.5, 72.0 + shift * 0.5)
    left_target = (face.arm_lx, face.arm_ly + shift * 0.6)
    right_target = (face.arm_rx, face.arm_ry + shift * 0.6)
    left_folded = face.arm_fold in ("in", "left")
    right_folded = face.arm_fold in ("in", "right")
    left_wrist, left_spine = _clamp_wrist(
        left_shoulder,
        (
            left_rest[0] + (left_target[0] - left_rest[0]) * weight,
            left_rest[1] + (left_target[1] - left_rest[1]) * weight,
        ),
        -1,
        left_folded,
    )
    right_wrist, right_spine = _clamp_wrist(
        right_shoulder,
        (
            right_rest[0] + (right_target[0] - right_rest[0]) * weight,
            right_rest[1] + (right_target[1] - right_rest[1]) * weight,
        ),
        1,
        right_folded,
    )
    stage.sleeve(left_shoulder, left_wrist, -1, folded=left_folded, spine=left_spine)
    stage.sleeve(right_shoulder, right_wrist, 1, folded=right_folded, spine=right_spine)
    if face.arm_prop == "book" and weight > 0.25:
        _mini_book(stage, left_wrist[0] + 1.5, left_wrist[1] - 2.0, weight, face.accent_level)
    elif face.arm_prop == "cake" and weight > 0.25:
        draw_mini_cake(stage, left_wrist, right_wrist, weight, face.eye_phase)
    stage.hand(left_wrist, -1)
    stage.hand(right_wrist, 1)
