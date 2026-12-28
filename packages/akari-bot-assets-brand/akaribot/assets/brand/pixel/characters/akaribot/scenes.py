from dataclasses import dataclass, replace
from random import Random

from PIL import Image

from pixel_actor.export import Clip, Sample
from pixel_actor.layout import layout, pixel
from pixel_actor.model import Event
from pixel_actor.motion import Animator
from pixel_actor.render import Renderer

from . import akaribot
from .expressions_active import SCENE_DURATIONS_ACTIVE
from .expressions_comedy import SCENE_DURATIONS_COMEDY
from .expressions_creative import SCENE_DURATIONS_CREATIVE
from .expressions_kinetic import SCENE_DURATIONS_KINETIC
from .stories import STORIES
from .stories_comedy import COMEDY_SCENE_SPECS
from .stories_entrances import ENTRANCE_SCENE_SPECS
from .stories_playful import PLAYFUL_SCENE_SPECS
from .stories_poetic import POETIC_SCENE_SPECS
from .stories_portals import PORTAL_SCENE_SPECS


@dataclass(frozen=True)
class Scene:
    duration: int
    commands: tuple = ()
    walking: str = ""
    loop: bool = False
    entry: str = "front"
    exit: str = "front"

    def poses(self, step=40, *, start_ms=0):
        actor = Animator(
            akaribot, seed=7, automatic=False, direction=self.walking or "front", walking=bool(self.walking)
        )
        commands = iter(self.commands)
        command = next(commands, None)
        for time in range(start_ms, self.duration, step):
            events = ()
            while command and command[0] <= time:
                moment, method, *args = command
                events += actor.advance_to(moment)[1]
                getattr(actor, method)(*args)
                command = next(commands, None)
            pose, emitted = actor.advance_to(time)
            if self.loop and self.walking and time == 0:
                events += (Event(0, "contact", "right"),)
            yield pose, min(step, self.duration - time), events + emitted

    def clip(self, size):
        renderer = Renderer(akaribot)
        samples = tuple(
            Sample(renderer.render(pose, size), duration, events) for pose, duration, events in self.poses()
        )
        entry = self.walking + "_contact" if self.walking else self.entry
        travel = samples[-1].frame.offset
        if self.loop and self.walking:
            travel = (pixel(size * akaribot.stride * (1 if self.walking == "right" else -1)), 0)
        return Clip(samples, entry, entry if self.loop else self.exit, self.loop, travel)


_EXPRESSION_SCENES = {
    "angry": 1920,
    "sleepy": 2240,
    "question": 1920,
    "cry": 1920,
    "love": 1920,
    "sparkle": 1920,
    "dizzy": 1920,
    "think": 1920,
    "eureka": 1920,
    "glitch": 1920,
    "revive": 2240,
    "proud": 1920,
    "flustered": 1920,
    "bloom": 1920,
    "panic": 1920,
    "hum": 1920,
    **SCENE_DURATIONS_COMEDY,
    **SCENE_DURATIONS_ACTIVE,
    **{name: duration for name, duration in SCENE_DURATIONS_KINETIC.items() if name != "twirl"},
    **SCENE_DURATIONS_CREATIVE,
}

SCENES = {
    "walk_jump": Scene(1600, ((240, "stop"), (240, "jump")), "right"),
    "idle": Scene(3200, loop=True),
    "blink": Scene(480, ((120, "blink"),)),
    "breathe_blink": Scene(3200, ((1520, "blink"),), loop=True),
    "smile": Scene(960, ((0, "express", "happy", 440),)),
    "read": Scene(3200, ((0, "gesture", "read", 3120), (1640, "blink"))),
    "peek": Scene(3360, ((0, "gesture", "peek", 3280), (1200, "blink"))),
    "water": Scene(
        4800,
        (
            (0, "gesture", "water", 4720),
            (840, "blink"),
            (2480, "express", "surprise", 520),
            (3160, "express", "happy", 800),
        ),
    ),
    "mirror_in": Scene(2080, ((0, "gesture", "mirror_in", 2080), (120, "blink")), exit="empty"),
    "mirror_out": Scene(
        3840,
        (
            (0, "gesture", "mirror_out", 3760),
            (800, "express", "surprise", 600),
            (1520, "blink"),
            (1800, "express", "laugh", 640),
            (2840, "express", "wink", 280),
        ),
        entry="empty",
    ),
    "swing": Scene(
        4800,
        (
            (0, "gesture", "swing", 4720),
            (600, "blink"),
            (1040, "express", "happy", 600),
            (2240, "blink"),
            (2800, "express", "laugh", 840),
            (4040, "blink"),
        ),
    ),
    "summon": Scene(
        4800,
        (
            (0, "gesture", "summon", 4720),
            (760, "blink"),
            (1960, "express", "surprise", 640),
            (2640, "express", "sparkle", 1120),
            (4080, "blink"),
        ),
    ),
    "sip_tea": Scene(
        4400,
        (
            (0, "gesture", "sip_tea", 4320),
            (640, "blink"),
            (2720, "express", "happy", 560),
            (3280, "express", "bloom", 560),
            (3960, "blink"),
        ),
    ),
    "cheer": Scene(
        4000,
        (
            (0, "gesture", "cheer", 3920),
            (480, "express", "sparkle", 880),
            (1360, "express", "laugh", 1000),
            (2400, "express", "wink", 280),
            (2720, "express", "happy", 640),
            (3440, "blink"),
        ),
    ),
    "reminisce": Scene(
        5200,
        (
            (0, "gesture", "reminisce", 5120),
            (920, "blink"),
            (3600, "express", "bloom", 800),
            (4560, "blink"),
        ),
    ),
    **{name: Scene(**spec) for name, spec in ENTRANCE_SCENE_SPECS.items()},
    **{name: Scene(**spec) for name, spec in PLAYFUL_SCENE_SPECS.items()},
    **{name: Scene(**spec) for name, spec in COMEDY_SCENE_SPECS.items()},
    **{name: Scene(**spec) for name, spec in POETIC_SCENE_SPECS.items()},
    **{name: Scene(**spec) for name, spec in PORTAL_SCENE_SPECS.items()},
    **{
        name: Scene(duration, ((80, "express", name, duration - 440),)) for name, duration in _EXPRESSION_SCENES.items()
    },
    "twirl": Scene(
        SCENE_DURATIONS_KINETIC["twirl"],
        (
            (80, "express", "twirl", SCENE_DURATIONS_KINETIC["twirl"] - 440),
            (280, "turn", "right"),
            (520, "turn", "back"),
            (760, "turn", "left"),
            (1000, "turn", "front"),
            (1360, "jump"),
        ),
    ),
    "jump": Scene(1040, ((0, "jump"),)),
    "double_jump": Scene(1720, ((0, "jump"), (360, "jump"))),
    "turn": Scene(
        3200, ((280, "turn", "right"), (1080, "turn", "back"), (1880, "turn", "left"), (2680, "turn", "front"))
    ),
    "back": Scene(3200, ((160, "turn", "back"), (2560, "turn", "front"))),
    "walk_right": Scene(640, walking="right", loop=True),
    "walk_left": Scene(640, walking="left", loop=True),
    "reverse": Scene(3440, ((0, "move", "right"), (1000, "move", "left"), (2480, "stop"))),
    "redirect": Scene(2480, ((0, "jump"), (320, "move", "left"), (1680, "stop"))),
    "interrupt": Scene(
        1760,
        (
            (120, "express", "surprise"),
            (220, "express", "shy"),
            (640, "express", "laugh", 520),
            (1280, "express", "wink", 240, "left"),
        ),
    ),
    "expressions": Scene(
        1200 * len(akaribot.expressions),
        tuple(
            (index * 1200, "express", name, 880 if name != "wink" else 280)
            for index, name in enumerate(akaribot.expressions)
        ),
    ),
}


def clips(size):
    return {name: scene.clip(size) for name, scene in SCENES.items()}


_WINK_DELAYS = {
    "mirror_out": 1160,
    "book_portal_in": 1160,
    "petal_drop_in": 2000,
    "clockwork_in": 1960,
    "parasol_rain": 1160,
    "bubble_float_in": 1200,
}


def preview_scene(name, face="auto", seed=0):
    if name != "random":
        scene = SCENES[name]
        if face != "auto":
            duration = 280 if face == "wink" else scene.duration - 200
            delay = _WINK_DELAYS.get(name, 0) if face == "wink" else 0
            commands = [(delay, "express", face, duration)]
            commands.extend(item for item in scene.commands if item[1] != "express")
            scene = replace(scene, commands=tuple(sorted(commands, key=lambda item: item[0])))
        return scene, ()

    moves = [key for key in SCENES if key not in akaribot.expressions and key != "expressions"]
    faces = list(akaribot.expressions)
    series, rotation = divmod(seed, len(faces))
    random = Random(series)
    random.shuffle(moves)
    random.shuffle(faces)
    stationary = [
        key
        for key in moves
        if not SCENES[key].walking
        and key not in ("reverse", "redirect")
        and SCENES[key].entry == "front"
        and SCENES[key].exit == "front"
    ]
    total = max(len(moves), len(faces))
    sequence = list(moves)
    while len(sequence) < total:
        sequence.append(stationary[(len(sequence) - len(moves)) % len(stationary)])
    pairs = [(sequence[index], faces[(index + rotation) % len(faces)]) for index in range(total)]
    Random(seed).shuffle(pairs)
    commands = []
    markers = []
    start = 0
    previous = "front"
    for move, expression in pairs:
        scene = SCENES[move]
        if previous != scene.entry:
            commands.append((start, "gesture", "appear" if previous == "empty" else "vanish", 400))
            start += 400
        markers.append((start if markers else 0, move, expression))
        lead = 0
        if scene.walking:
            commands.append((start, "move", scene.walking))
            lead = 200 if scene.loop else 200 + SCENES["walk_right"].duration - scene.commands[0][0]
        if move == "interrupt":
            lead = 960
        end = start + lead + scene.duration
        if scene.walking and scene.loop:
            commands.append((end, "stop"))
            end += 640
        end = max(end, start + 1200)
        hold = 280 if expression == "wink" else end - start - 240
        delay = _WINK_DELAYS.get(move, 40) if expression == "wink" else 40
        commands.append((start + delay, "express", expression, hold))
        commands.extend(
            (start + lead + time, *args)
            for time, *args in scene.commands
            if move not in STORIES or args[0] != "express"
        )
        start = end
        previous = scene.exit
    if previous == "empty":
        commands.append((start, "gesture", "appear", 400))
        start += 400
    commands.sort(key=lambda item: item[0])
    cycle = SCENES["idle"].duration
    return Scene((start + cycle - 1) // cycle * cycle, tuple(commands), loop=True), tuple(markers)


def compact_jump(size):
    layout(size)
    renderer = Renderer(akaribot)
    peak = pixel(size * akaribot.peak)
    local = max(25, size - peak)
    skipped = max(0, local - size + peak)
    for pose, duration, _ in SCENES["jump"].poses():
        frame = renderer.render(pose, local)
        image = Image.new("RGBA", (size, size))
        column = (size - local) // 2
        level = size - local + skipped - pixel(size * pose.height)
        if skipped:
            shift = pixel(pose.crouch * 0.95)
            omit = (5 + shift, 16 + shift, 19 + shift)[:skipped]
            for row in range(local):
                if row not in omit:
                    image.paste(frame.image.crop((0, row, local, row + 1)), (column, level))
                    level += 1
        else:
            image.paste(frame.image, (column, level))
        yield image, duration
