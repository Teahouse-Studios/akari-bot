from math import cos, radians, sin

from PIL import Image

from draw import PALETTE
from pixel_actor.layout import pixel
from pixel_actor.model import CharacterSpec, Frame

from .arms import expression_arms, use_expression_arms
from .costume import costume, direction, legs
from .expressions_creative import apply_creative_transform
from .expressions_kinetic import apply_liquid_melt
from .features import EXPRESSIONS, FACE_DURATIONS, NO_BLINK_FACES, animate_face, front_face
from .front import front_body, front_hair, front_ponies
from .gestures import accents, behind_wall, book, gesture_pose
from .ink import PAD, Ink
from .stories import STORIES, stage_transition
from .views import CHIN_UP_DEGREES, head_layers


def _has_face_transform(face) -> bool:
    return (
        abs(face.body_scale - 1.0) > 1e-3
        or abs(face.body_angle) > 0.25
        or abs(face.head_angle) > 0.25
        or abs(face.squash) > 1e-3
    )


def _rotate_indexed(layer_img: Image.Image, angle: float, cx: float, cy: float) -> Image.Image:
    return layer_img.rotate(
        angle,
        resample=Image.Resampling.NEAREST,
        center=(cx, cy),
        fillcolor=0,
    )


def _apply_body_transform(ink: Ink, grid, pose) -> None:
    face = pose.face
    scale = max(0.65, min(1.26, float(face.body_scale)))
    squash = max(-0.22, min(0.32, float(face.squash)))
    angle = max(-24.0, min(24.0, float(face.body_angle)))
    if abs(scale - 1.0) <= 1e-3 and abs(squash) <= 1e-3 and abs(angle) <= 0.25:
        return

    size = grid.size
    if size < 34:
        # 极小画布下缩小倾角幅度，避免 1 px 五官出现锯齿抖动。
        angle *= 0.72
    crop = ink.image.crop((PAD, PAD, PAD + size, PAD + size))
    src_box = crop.getbbox()
    if src_box is None:
        return

    creative = apply_creative_transform(crop, grid, pose)
    if creative is not None:
        transformed = creative
    elif face.accent == "melt_drops" and squash > 0.01:
        raw_melt = min(1.0, squash / 0.30)
        # 仅在正面待机时完全化为地面粉色液洼，转身或跳跃组合下限制为轻度软化下沉。
        melt = raw_melt if pose.action == "idle" and pose.head == 0 else min(0.32, raw_melt)
        transformed = apply_liquid_melt(crop, grid, melt, face.eye_phase, angle)
    else:
        sx = max(0.60, min(1.32, scale * (1.0 + squash)))
        sy = max(0.60, min(1.32, scale * (1.0 - squash * 0.88)))
        cx = grid.axis2 / 2.0
        # 拉近放大时以胸部至眼部偏上位置作为变换基准，避免裁切头顶蝴蝶结。其余缩放与旋转以脚底线为基准。
        if scale > 1.02 and squash <= 0.02:
            zoom_t = min(1.0, (scale - 1.0) / 0.18)
            cy = grid.ground - zoom_t * (grid.ground - grid.eye_top) * 0.62
        else:
            cy = float(grid.ground)

        # 逆向仿射矩阵将目标坐标映射回源坐标，按平移、缩放、旋转的逆序合成。
        rad = radians(angle)
        ca, sa = cos(rad), sin(rad)
        inv_sx, inv_sy = 1.0 / sx, 1.0 / sy
        a = ca * inv_sx
        b = -sa * inv_sy
        d = sa * inv_sx
        e = ca * inv_sy
        c = cx - a * cx - b * cy
        f = cy - d * cx - e * cy
        transformed = crop.transform(
            (size, size),
            Image.Transform.AFFINE,
            (a, b, c, d, e, f),
            resample=Image.Resampling.NEAREST,
            fillcolor=0,
        )

    if grid.ground + 1 < size:
        transformed.paste(0, (0, grid.ground + 1, size, size))

    box = transformed.getbbox()
    if box is not None and box[3] != grid.ground + 1:
        shift_y = (grid.ground + 1) - box[3]
        if box[1] + shift_y < 0:
            shift_y = -box[1]
        if shift_y != 0:
            aligned = Image.new("L", (size, size), 0)
            aligned.paste(transformed, (0, shift_y))
            if grid.ground + 1 < size:
                aligned.paste(0, (0, grid.ground + 1, size, size))
            transformed = aligned

    ink.image.paste(0, (0, 0, ink.image.width, ink.image.height))
    ink.image.paste(transformed, (PAD, PAD))


def _figure_ink(
    grid,
    pose,
    *,
    pitch=-CHIN_UP_DEGREES,
    head_lift=1,
    left_margin=0,
    hide_bag=False,
    apply_transform=True,
):
    size = grid.size
    ink = Ink(size)
    if pose.gesture:
        pose = gesture_pose(pose)
    body = (pose.crouch * 0.038 - pose.bob * 0.02) * size
    waist = pixel(body * 0.75)
    hem = pixel(body * 0.52 + pose.hem_swing * size * 0.011)
    shoulder = pixel(body - pose.breath * max(1, size * 0.02))
    drop = max(-grid.crown, pixel(body - pose.inhale * min(1, size * 0.02) - pose.face.lift * size * 0.018))
    shift = pixel(pose.face.lean * size * 0.021)
    level = drop
    if pose.head in (1, 2, 6, 7):
        lift = grid.at(0, 1, 2)
        shift -= direction(pose.head) * (grid.at(1, 1, 2) + lift)
        level -= pixel(lift * head_lift)
        if pose.head in (2, 6):
            level = max(-grid.crown, level)
    offset = shift, level
    head_tilt = (
        float(pose.face.head_angle)
        if apply_transform and not pose.head and not pose.gesture and abs(pose.face.head_angle) > 0.25
        else 0.0
    )
    if head_tilt and size < 34:
        head_tilt *= 0.68
    neck_x = PAD + grid.axis2 / 2.0 + shift
    neck_y = PAD + grid.chin + drop

    if pose.head:
        head, offset = head_layers(ink, grid, pose, offset, pitch, left_margin)
    elif head_tilt:
        pony_ink = Ink(size)
        front_ponies(pony_ink, grid, pose, offset)
        pony_ink.image = _rotate_indexed(pony_ink.image, head_tilt, neck_x, neck_y)
        pony_ink.image.paste(0, (0, 0, pony_ink.image.width, PAD))
        pony_ink.image.paste(0, (0, 0, PAD, pony_ink.image.height))
        pony_ink.image.paste(0, (PAD + size, 0, pony_ink.image.width, pony_ink.image.height))
        pony_ink.image.paste(0, (0, PAD + grid.ground + 1, pony_ink.image.width, pony_ink.image.height))
        ink.paste(pony_ink)
    else:
        front_ponies(ink, grid, pose, offset)
    if not pose.feet:
        soles = tuple((column, grid.ground) for column in grid.pair(grid.at(10, 22, 44), 1))
    else:
        soles = legs(ink, grid, pose)
    cuffs = None
    if not pose.feet or not pose.skirt:
        cuffs = front_body(ink, grid, pose, shoulder, waist, hem, drop, hide_bag=hide_bag)
    if pose.skirt:
        costume(ink, grid, pose, shoulder, waist, hem)
    if pose.head:
        ink.paste(head, offset, outline=True)
    elif head_tilt:
        head_ink = Ink(size)
        front_hair(head_ink, grid, offset)
        front_face(head_ink, grid, pose.face, offset)
        head_ink.image = _rotate_indexed(head_ink.image, head_tilt, neck_x, neck_y)
        head_ink.image.paste(0, (0, 0, head_ink.image.width, PAD))
        head_ink.image.paste(0, (0, 0, PAD, head_ink.image.height))
        head_ink.image.paste(0, (PAD + size, 0, head_ink.image.width, head_ink.image.height))
        head_ink.image.paste(0, (0, PAD + grid.ground + 1, head_ink.image.width, head_ink.image.height))
        ink.paste(head_ink)
    else:
        front_hair(ink, grid, offset)
        front_face(ink, grid, pose.face, offset)
    if cuffs is not None:
        ink.paste(cuffs)
    if use_expression_arms(pose):
        expression_arms(ink, grid, pose, shoulder)
    if pose.gesture == "read":
        book(ink, grid, pose, shoulder)
    if apply_transform and not pose.gesture and pose.action in ("idle", "turn", "jump"):
        _apply_body_transform(ink, grid, pose)
    if pose.gesture != "peek" and pose.head in (0, 1, 2, 6, 7):
        accents(ink, grid, pose)
    return ink, soles


def _figure(grid, pose, *, pitch=-CHIN_UP_DEGREES, head_lift=1, left_margin=0, hide_bag=False, apply_transform=True):
    ink, soles = _figure_ink(
        grid,
        pose,
        pitch=pitch,
        head_lift=head_lift,
        left_margin=left_margin,
        hide_bag=hide_bag,
        apply_transform=apply_transform,
    )
    image, overflow = ink.finish()
    if pose.gesture == "peek":
        image = behind_wall(image, grid, pose)
    return image, overflow, soles


def paint_indexed(grid, pose, trans_table):
    if pose.gesture in STORIES or pose.gesture in ("peek", "vanish", "appear"):
        return None
    size = grid.size
    across, down = pixel(pose.position * size), -pixel(pose.height * size)
    ink, soles = _figure_ink(grid, pose)
    pixels, overflow = ink.finish_indexed(trans_table)
    return pixels, (grid.axis2, grid.ground * 2), (across, down), overflow, soles


def _paint(grid, pose):
    size = grid.size
    across, down = pixel(pose.position * size), -pixel(pose.height * size)
    if pose.gesture in STORIES:
        image, overflow, soles, (shift, drop) = STORIES[pose.gesture](grid, pose, _figure)
        across += shift
        down += drop
    else:
        image, overflow, soles = _figure(grid, pose)
        if pose.gesture in ("vanish", "appear"):
            stage_transition(grid, pose, image)
            soles = ()
    return Frame(image, (grid.axis2, grid.ground * 2), (across, down), overflow, soles)


akaribot = CharacterSpec(
    PALETTE,
    EXPRESSIONS,
    _paint,
    animate_face=animate_face,
    face_durations=FACE_DURATIONS,
    no_blink_faces=NO_BLINK_FACES,
)
