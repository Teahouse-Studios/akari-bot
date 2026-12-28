from collections import defaultdict
from functools import cache
from itertools import groupby

import draw
from pixel_actor.layout import layout, pixel, project

from .arms import use_expression_arms
from .ink import PAD, RGB, Ink, _MASK_LUT
from .stories_comedy import COMEDY_CUSTOM_ARMS, COMEDY_CUSTOM_LEGS
from .stories_entrances import ENTRANCE_CUSTOM_ARMS, ENTRANCE_CUSTOM_LEGS
from .stories_playful import PLAYFUL_CUSTOM_ARMS, PLAYFUL_CUSTOM_LEGS
from .stories_poetic import POETIC_CUSTOM_ARMS, POETIC_CUSTOM_LEGS
from .stories_portals import PORTAL_CUSTOM_ARMS, PORTAL_CUSTOM_LEGS


EYE_BOX = {25: (8, 8, 11), 50: (16, 18, 23), 100: (33, 37, 46)}
MOUTH = {
    25: (12, 11, "x"),
    50: draw.MEDIUM_SMILE,
    100: (draw.LARGE_SMILE[0], draw.LARGE_SMILE[1] + 3, draw.LARGE_SMILE[2]),
}
SLEEVE_EDGES = {25: (7, 7, 9, 8, 7, 7), 50: (20, 20, 20, 20, 20, 19, 18, 17)}
UNDERLAYS = {
    25: (
        ("collar", 7, 12, ("xllUxx", "....xW")),
        ("skirt", 5, 15, ("...x", "..#", ".#", "#p")),
        ("leg", 8, 21, ("#WWLx",)),
    ),
    50: (
        ("collar", 18, 28, ("xUllUxx", "......x")),
        ("arm", 16, 29, (".#Ul", "#")),
        ("skirt", 15, 31, ("....x", "....x", "....x", "...#r", "..#r", "#pt", "#t")),
        ("leg", 20, 41, ("xLWWx",)),
    ),
}


def _small_part(size, column, row):
    outside = min(column, size - 1 - column)
    if size == 25:
        if row < 13 or row == 13 and (outside < 5 or outside >= 11):
            return "hair"
        if 14 <= row <= 21 and outside < (5, 5, 5, 4, 4, 4, 5, 4)[row - 14]:
            return "pony"
        if row >= 22:
            return "leg"
        shoulder = 13
    else:
        if row < 29 or row == 29 and (outside < 20 or outside >= 24) or row == 30 and outside < 17:
            return "hair"
        if 31 <= row <= 40 and outside < (12 if row == 40 else 14):
            return "pony"
        if row > 42 or row == 42 and outside >= 17:
            return "tail" if row < 45 and outside < 20 else "leg"
        shoulder = 30
    edges = SLEEVE_EDGES[size]
    if shoulder <= row < shoulder + len(edges) and outside < edges[row - shoulder]:
        return "arm"
    return "collar" if row < layout(size).waist else "skirt"


def _artwork(size, hide_bag=False):
    cells = [[[] for _ in range(size)] for _ in range(size)]
    if size == 100:
        for name, image, offset in draw._large_layers(include_bag=not hide_bag):
            sprite = draw.Sprite(size)
            sprite.image.alpha_composite(image, (0, offset))
            mask = sprite.image.getchannel("A").tobytes()
            for index, color in enumerate(draw.flat_pixels(sprite.outline())):
                if not color[3]:
                    continue
                row, column = divmod(index, size)
                cell = cells[row][column]
                if not mask[index] and cell:
                    continue
                tail = name == "leg" and row < 90 and min(column, size - 1 - column) < 41
                cell.append(("tail" if tail else name, RGB[color[:3]]))
        return cells

    image = draw._small(include_bag=not hide_bag) if size == 25 else draw._medium(include_bag=not hide_bag)
    for index, color in enumerate(draw.flat_pixels(image)):
        if color[3]:
            row, column = divmod(index, size)
            cells[row][column].append((_small_part(size, column, row), RGB[color[:3]]))
    for part, left, top, pattern in UNDERLAYS[size]:
        for row, line in enumerate(pattern, top):
            for column, key in enumerate(line, left):
                if key != ".":
                    for side in {column, size - 1 - column}:
                        cells[row][side].insert(0, (part, key))
    return cells


@cache
def master(size, hide_bag=False):
    cells = _artwork(size, hide_bag=hide_bag)
    start, top, end = EYE_BOX[size]
    mouth, lip, pattern = MOUTH[size]
    eyes = [[], []]
    for row in range(top, layout(size).eye_bottom + 1):
        for side, left in enumerate((start, size - end)):
            eye = []
            for cell in cells[row][left : left + end - start]:
                color = cell[-1][1]
                if color in "#mxijkWpP":
                    eye.append(color)
                    cell[-1] = "hair", "f"
                else:
                    eye.append(".")
            eyes[side].append("".join(eye))
    for offset, line in enumerate(pattern.splitlines()):
        for index, key in enumerate(line):
            if key != ".":
                cells[lip + offset][mouth + index][-1] = "hair", "f"
    return cells, eyes


def _guides(grid, row):
    if row <= grid.chin:
        return grid.at(1, 5, 11), grid.at(4, 9, 18), grid.eye, grid.eye + grid.eye_width - 1, grid.axis2 / 2
    if row < grid.hem or row == grid.hem and grid.size <= 31:
        return grid.at(0, 6, 12), grid.at(4, 12, 23), grid.at(5, 14, 27), grid.at(9, 19, 38), grid.axis2 / 2
    return grid.at(5, 13, 24), grid.at(8, 17, 33), grid.at(9, 20, 41), grid.axis2 / 2


def _row_map(grid, source, row, original):
    target = _guides(grid, row)
    master_guides = _guides(source, original)
    if len(target) != len(master_guides):
        master_guides = _guides(source, source.hem - 1 if row < grid.hem else source.hem + 1)
    columns = []
    for column in range((grid.size + 1) // 2):
        if column < target[0]:
            columns.append(-1)
        else:
            columns.append(min((source.size - 1) // 2, pixel(project(column, target, master_guides))))
    return columns + [source.axis2 - column for column in reversed(columns[: grid.size // 2])]


def _detail_size(grid, row):
    if row < grid.eye_top - 2:
        return 25 if grid.size < 30 else 50 if grid.size < 64 else 100
    if row <= grid.chin:
        return 25 if grid.size < 32 else 50 if grid.size < 67 else 100
    if row < grid.hem:
        return 25 if grid.size < 33 else 50 if grid.size < 70 else 100
    return 25 if grid.size < 36 else 50 if grid.size < 73 else 100


def _compact_legs(mapped, grid, row):
    level = row - grid.hem
    start = grid.at(8, 19, 39)
    if level == 0:
        for column in range(start - 1, grid.size - start + 1):
            mapped[column] = "skirt", "#"
        mapped[start] = "skirt", "v"
        mapped[grid.axis2 - start] = "skirt", "p"
        return
    for column in range(grid.size):
        outside = min(column, grid.axis2 - column)
        center = abs(grid.axis2 - 2 * column)
        if outside < start or (row == grid.ground and (outside == start or center <= 1)):
            mapped[column] = "", "."
        elif row == grid.ground or outside == start:
            mapped[column] = "leg", "#"
        elif center <= 1:
            mapped[column] = "leg", "x"
        elif row == grid.ground - 1:
            mapped[column] = "leg", "P" if outside == start + 2 else "p"
        elif row == grid.ground - 2 and level > 1:
            mapped[column] = "leg", "W" if outside == start + 1 else "r"
        else:
            mapped[column] = "leg", "L" if center <= 3 else "W"


@cache
def components(grid, hide_bag=False):
    result = defaultdict(list)
    for row in range(grid.crown, grid.ground + 1):
        scale = _detail_size(grid, row)
        source = layout(scale)
        original = pixel(project(row, grid.rows, source.rows))
        line = master(scale, hide_bag=hide_bag)[0][original]
        columns = range(scale) if scale == grid.size else _row_map(grid, source, row, original)
        mapped = []
        for column, index in enumerate(columns):
            cell = line[index] if 0 <= index < scale else ()
            for part, key in cell[:-1]:
                result[part].append((row, column, column, key))
            mapped.append(cell[-1] if cell else ("", "."))
        if scale != grid.size:
            if row < grid.at(2, 4, 8) and pixel(project(row + 1, grid.rows, source.rows)) > original + 1:
                skipped = master(scale, hide_bag=hide_bag)[0][original + 1]
                for column, index in enumerate(columns):
                    if (
                        0 <= index < scale
                        and mapped[column][1] == "."
                        and skipped[index]
                        and skipped[index][-1][1] == "#"
                    ):
                        mapped[column] = skipped[index][-1]
            if grid.size < 36 and row >= grid.hem:
                _compact_legs(mapped, grid, row)
            for side in (0, 1):
                indexes = range(grid.size // 2) if not side else range(grid.axis2, grid.size // 2, -1)
                previous = "."
                for column in indexes:
                    part, color = mapped[column]
                    if (
                        previous == "."
                        and color != "."
                        and (row > grid.chin or column < grid.eye or column > grid.axis2 - grid.eye)
                    ):
                        mapped[column] = part, "#"
                    previous = color
        for (part, color), run in groupby(enumerate(mapped), key=lambda item: item[1]):
            if color != ".":
                positions = [column for column, _ in run]
                result[part].append((row, positions[0], positions[-1], color))
    return result


def _split(grid, start, end):
    if start < grid.size // 2:
        yield start, min(end, grid.size // 2 - 1), -1
    if end >= grid.size // 2:
        yield max(start, grid.size // 2), end, 1


@cache
def _part_layer(grid, part, hide_bag=False):
    spans = components(grid, hide_bag=hide_bag)[part]
    if not spans:
        return None
    layer = Ink(grid.size)
    for row, start, end, key in spans:
        layer.span(key, start, end, row)
    bbox = layer.image.getbbox()
    if bbox is None:
        return None
    cropped = layer.image.crop(bbox)
    mask = cropped.point(_MASK_LUT)
    rows = tuple(dict.fromkeys(row for row, _, _, _ in spans))
    return cropped, mask, bbox[0], bbox[1], bbox[2], rows


@cache
def _part_split_rows(grid, part, hide_bag=False):
    grouped = []
    for row, items in groupby(components(grid, hide_bag=hide_bag)[part], key=lambda item: item[0]):
        split_spans = []
        for _, start, end, key in items:
            code = ord(key)
            for left, right, sign in _split(grid, start, end):
                split_spans.append((left, right, sign, code))
        grouped.append((row, tuple(split_spans)))
    return tuple(grouped)


def _paste_part(ink, grid, part, dx=0, dy=0, *, hide_bag=False):
    layer = _part_layer(grid, part, hide_bag=hide_bag)
    if layer is not None:
        cropped, mask, x0, y0, _, _ = layer
        ink.image.paste(cropped, (x0 + dx, y0 + dy), mask)


def _paste_shifted_rows(ink, grid, part, shift_fn, *, hide_bag=False):
    layer = _part_layer(grid, part, hide_bag=hide_bag)
    if layer is None:
        return
    cropped, mask, x0, y0, x1, rows = layer
    width = x1 - x0
    dest = ink.image
    pad = PAD
    previous = None
    previous_target = 0
    band_start = None
    band_end = None
    band_dx = 0
    band_dy = 0

    def flush():
        if band_start is None:
            return
        top = band_start + pad - y0
        bottom = band_end + 1 + pad - y0
        if top == 0 and bottom == cropped.height:
            dest.paste(cropped, (x0 + band_dx, y0 + band_dy), mask)
        else:
            box = (0, top, width, bottom)
            dest.paste(cropped.crop(box), (x0 + band_dx, band_start + pad + band_dy), mask.crop(box))

    for row in rows:
        dy, dx = shift_fn(row)
        target = row + dy
        first = previous_target + 1 if previous == row - 1 else target
        first = min(first, target)
        previous_target = target
        previous = row
        if first == target:
            if band_start is not None and row == band_end + 1 and dx == band_dx and dy == band_dy:
                band_end = row
            else:
                flush()
                band_start = row
                band_end = row
                band_dx = dx
                band_dy = dy
        else:
            flush()
            band_start = None
            box = (0, row + pad - y0, width, row + 1 + pad - y0)
            row_img = cropped.crop(box)
            row_mask = mask.crop(box)
            dst_x = x0 + dx
            for level in range(first, target + 1):
                dest.paste(row_img, (dst_x, level + pad), row_mask)
    flush()


def _iter_row_levels(grouped, offset):
    previous = None
    previous_target = 0
    for row, spans in grouped:
        target = row + offset(row)
        first = previous_target + 1 if previous == row - 1 else target
        first = min(first, target)
        previous_target = target
        previous = row
        yield row, first, target, spans


def _raised_arms(ink, grid, shoulder, spread):
    sleeves = Ink(grid.size)
    for sign, angle in ((-1, -84), (1, 64)):
        layer = Ink(grid.size)
        for row, start, end, key in components(grid)["arm"]:
            if (start < grid.size // 2) == (sign < 0):
                layer.span(key, start, end, row)
        pivot = PAD + grid.size * (0.5 + sign * 0.12), PAD + grid.at(14, 30, 60) + 0.5
        layer.image = layer.image.rotate(angle * spread, center=pivot)
        sleeves.paste(layer, (0, shoulder))
    ink.paste(sleeves)
    edge = grid.at(7, 15, 30)
    sleeves.image.paste(0, (PAD + edge, 0, PAD + grid.size - edge, sleeves.image.height))
    return sleeves


_CUSTOM_LEG_GESTURES = (
    frozenset(("swing", "mirror_out", "cheer", "reminisce"))
    | ENTRANCE_CUSTOM_LEGS
    | PLAYFUL_CUSTOM_LEGS
    | COMEDY_CUSTOM_LEGS
    | POETIC_CUSTOM_LEGS
    | PORTAL_CUSTOM_LEGS
)
_CUSTOM_ARM_GESTURES = (
    frozenset(("mirror_out", "swing", "summon", "sip_tea", "cheer", "reminisce"))
    | ENTRANCE_CUSTOM_ARMS
    | PLAYFUL_CUSTOM_ARMS
    | COMEDY_CUSTOM_ARMS
    | POETIC_CUSTOM_ARMS
    | PORTAL_CUSTOM_ARMS
)


def front_body(ink, grid, pose, shoulder, waist, hem, drop, *, hide_bag=False):
    size = grid.size
    center = grid.axis2 / 2
    stretch = pixel(pose.crouch * size * 0.032 + abs(pose.hem_swing) * size * 0.018)
    reach = pixel((pose.height * 0.50 - pose.crouch * 0.024) * size)
    span_code = ink.span_code
    if not pose.feet:
        if hem == 0 and pose.ribbon_lift == 0 and pose.ribbon_swing == 0:
            _paste_part(ink, grid, "tail")
        else:
            tail_den = grid.ground - grid.hem

            def tail_shift(row):
                progress = max(0, row - grid.hem) / tail_den
                dy = pixel(hem * (1 - progress) - size * progress * pose.ribbon_lift * 0.036)
                dx = pixel(size * progress * pose.ribbon_swing * 0.08)
                return dy, dx

            _paste_shifted_rows(ink, grid, "tail", tail_shift)

        custom_legs = pose.gesture in _CUSTOM_LEG_GESTURES
        if pose.height == 0 and not custom_legs:
            _paste_part(ink, grid, "leg")
        else:
            leg_den = grid.ground - grid.hem
            for row, spans in _part_split_rows(grid, "leg"):
                progress = min(1, max(0, row - grid.hem) / leg_den * 2)
                inward = pixel(pose.height * size * 0.09 * progress)
                if custom_legs:
                    r_shift = pixel(pose.right_step * size * progress)
                    l_shift = pixel(pose.left_step * size * progress)
                    r_lift = pixel(pose.right_lift * size * progress)
                    l_lift = pixel(pose.left_lift * size * progress)
                    for left, right, sign, code in spans:
                        if sign < 0:
                            shift = inward + r_shift
                            lift = r_lift
                        else:
                            shift = -inward + l_shift
                            lift = l_lift
                        span_code(code, left + shift, right + shift, row - lift)
                else:
                    for left, right, sign, code in spans:
                        shift = -sign * inward
                        span_code(code, left + shift, right + shift, row)
    if pose.skirt:
        return

    chest = grid.at(14, 32, 63)
    collar = min(drop, max(shoulder, waist))

    def dress_offset(row):
        if row <= chest:
            return collar
        if row >= grid.hem:
            return hem
        return pixel(project(row, (chest, grid.waist, grid.hem), (collar, waist, hem)))

    def dress_shift(row):
        return dress_offset(row), 0

    arm_span_den = grid.at(18, 37, 75) - grid.chin

    def arm_progress(row):
        return min(1, max(0, (row - grid.chin) / arm_span_den))

    def arm_offset(row):
        return shoulder - pixel(max(0, reach) * arm_progress(row) / 2)

    cuffs = None
    for part in ("skirt", "arm", "collar"):
        if part == "arm":
            if (
                pose.gesture in _CUSTOM_ARM_GESTURES
                or (pose.gesture == "peek" and pose.gesture_weight == 1)
                or use_expression_arms(pose)
            ):
                if pose.gesture == "mirror_out" and pose.gesture_weight:
                    cuffs = _raised_arms(ink, grid, shoulder, pose.gesture_weight)
                continue
            if reach == 0:
                _paste_part(ink, grid, "arm", 0, shoulder)
            else:
                for row, first, target, spans in _iter_row_levels(_part_split_rows(grid, "arm"), arm_offset):
                    arm_shift = pixel(reach * arm_progress(row))
                    for level in range(first, target + 1):
                        for left, right, sign, code in spans:
                            shift = arm_shift * sign
                            span_code(code, left + shift, right + shift, level)
            continue
        if part == "collar" or stretch == 0:
            if collar == waist == hem:
                _paste_part(ink, grid, part, 0, collar, hide_bag=hide_bag)
            else:
                _paste_shifted_rows(ink, grid, part, dress_shift, hide_bag=hide_bag)
            continue
        skirt_den = grid.hem - grid.waist
        scale_stretch = stretch * 3.8 / size
        for row, first, target, spans in _iter_row_levels(
            _part_split_rows(grid, "skirt", hide_bag=hide_bag), dress_offset
        ):
            amount = max(0, (row - grid.waist) / skirt_den) * scale_stretch
            if amount == 0:
                for level in range(first, target + 1):
                    for left, right, _, code in spans:
                        span_code(code, left, right, level)
            else:
                for level in range(first, target + 1):
                    for left, right, _, code in spans:
                        first_col = pixel(left + (left - center - 0.5) * amount)
                        last_col = pixel(right + (right - center + 0.5) * amount)
                        span_code(code, first_col, last_col, level)
    return cuffs


def front_ponies(ink, grid, pose, offset):
    shift, drop = offset
    margin = grid.at(0, 5, 11)
    if pose.hair_lift == 0 and pose.hair_swing == 0:
        drift = min(margin, max(-margin, shift))
        _paste_part(ink, grid, "pony", drift, drop)
        return
    root = grid.at(14, 31, 63)
    curl = grid.at(18, 37, 73)
    span_den = curl - root
    lift_scale = pose.hair_lift * grid.size * 0.038
    swing_scale = pose.hair_swing * grid.size * 0.04

    def pony_shift(row):
        progress = min(1, max(0, (row - root) / span_den))
        dy = drop - pixel(progress * lift_scale)
        dx = min(margin, max(-margin, pixel(swing_scale * progress) + shift))
        return dy, dx

    _paste_shifted_rows(ink, grid, "pony", pony_shift)


def front_hair(ink, grid, offset):
    _paste_part(ink, grid, "hair", offset[0], offset[1])
