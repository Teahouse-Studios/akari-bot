from pathlib import Path

from PIL import Image, ImageColor, ImageDraw

OUTPUT = Path(__file__).parent
PALETTE = {
    "#": "8c4769",
    "x": "c35f83",
    "d": "e97595",
    "cs": "ff98b1",
    "bo": "ffb6c9",
    "aAS": "ffd2de",
    "hT": "ffe8f1",
    "WN": "ffffff",
    "R": "d45591",
    "rE": "ed76ad",
    "p": "ff9bca",
    "Pe": "ffc4e2",
    "t": "ffdaee",
    "U": "985ece",
    "VQ": "b884f1",
    "v": "d3a9ff",
    "lq": "ebceff",
    "Ln": "f5eaff",
    "fF": "fff3f5",
    "Yy": "ffe2bd",
    "m": "ae5071",
    "i": "c93275",
    "j": "ed5092",
    "k": "ff83b2",
    "g": "5486c5",
    "u": "78d8ff",
    "w": "c4f5ff",
    "O": "e69451",
    "G": "ffdf75",
    "M": "6db88c",
    "C": "b6edd0",
}
COLORS = {key: ImageColor.getrgb("#" + value) for keys, value in PALETTE.items() for key in keys}


def flat_pixels(image):
    """读取图像的扁平像素序列，兼容 Pillow 11 与 12+。"""
    reader = getattr(image, "get_flattened_data", None)
    return reader() if reader is not None else image.getdata()


class Sprite:
    def __init__(self, size):
        self.image = Image.new("RGBA", (size, size))
        self.draw = ImageDraw.Draw(self.image)
        self.colors = COLORS

    def fill(self, color, *vertices):
        self.draw.polygon(vertices, self.colors[color])

    def line(self, color, *vertices):
        self.draw.line(vertices, self.colors[color])

    def stamp(self, left, top, pattern):
        for offset, row in enumerate(pattern.strip().splitlines()):
            for column, color in enumerate(row.replace(" ", "")):
                if color != ".":
                    self.image.putpixel((left + column, top + offset), self.colors[color])

    def mirror(self, recolor=""):
        other = self.image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if recolor:
            replacements = {self.colors[src] + (255,): self.colors[dst] + (255,) for src, dst in recolor.split()}
            other.putdata([replacements.get(pixel, pixel) for pixel in flat_pixels(other)])
        self.image.alpha_composite(other)

    def outline(self):
        edge = Image.new("RGBA", self.image.size)
        mask = self.image.getchannel("A")
        for position in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            edge.paste(self.colors["#"], position, mask)
        edge.alpha_composite(self.image)
        return edge


def _ponytails():
    hair = Sprite(100)
    hair.fill("d", 26, 44, 30, 47, 27, 54, 22, 62, 21, 65, 22, 67, 20, 66, 18, 62, 20, 54)
    hair.fill("b", 24, 49, 27, 50, 22, 59, 20, 64, 20, 58)
    hair.fill("c", 23, 44, 28, 48, 20, 62, 17, 69, 19, 76, 15, 73, 13, 68, 13, 60, 16, 53)
    hair.fill("d", 14, 69, 17, 69, 19, 73, 21, 73, 23, 70, 23, 74, 21, 77, 17, 77, 14, 73)
    hair.fill("c", 14, 67, 17, 69, 19, 73, 22, 74, 20, 76, 17, 75, 15, 73)
    hair.fill("b", 22, 46, 26, 48, 18, 61, 15, 69, 18, 74, 16, 73, 13, 67, 13, 60, 17, 53)
    hair.fill("a", 21, 48, 24, 49, 17, 57, 14, 67, 13, 63, 14, 58, 17, 53)
    hair.fill("h", 19, 51, 22, 50, 17, 57, 14, 63, 15, 57)
    hair.line("W", 17, 54, 16, 56)
    hair.line("h", 14, 67, 15, 71, 17, 73)
    hair.line("b", 17, 74, 20, 75)
    hair.line("d", 26, 51, 20, 61, 17, 67, 17, 70, 19, 73)
    hair.mirror()
    return hair.image


def _ties():
    ties = Sprite(100)
    ties.fill("x", 21, 47, 26, 48, 27, 59, 23, 59, 22, 55, 18, 59, 14, 55)
    ties.fill("r", 21, 48, 25, 48, 26, 58, 24, 58, 23, 53, 18, 58, 15, 55)
    ties.fill("p", 21, 48, 23, 50, 18, 57, 15, 55)
    ties.line("W", 17, 56, 22, 50)
    ties.line("P", 24, 52, 25, 58)
    ties.fill("x", 23, 48, 21, 52, 14, 52, 12, 51, 12, 46, 14, 42, 16, 40, 18, 40)
    ties.fill("p", 22, 48, 20, 51, 14, 51, 13, 50, 13, 46, 15, 42, 17, 41, 18, 41)
    ties.fill("P", 14, 44, 16, 41, 18, 41, 21, 46)
    ties.fill("r", 14, 48, 16, 46, 22, 49, 15, 49)
    ties.line("W", 14, 44, 17, 45, 21, 48)
    ties.line("W", 13, 50, 16, 50, 20, 49)
    ties.line("R", 14, 51, 21, 51)
    ties.stamp(
        16,
        45,
        """
        .xx.....xx.
        xWWx...xWWx
        xWNWx.xWNWx
        .xhWWxWWhx.
        ..xWWhWWx..
        .xxWYYY Wxx.
        xNW WWyWW WNx
        xhW WWhWW Whx
        .xxxWNWxxx.
        ...xWNWx...
        ....xWx....
        ....xxx....
    """,
    )
    ties.mirror("xU RV rv pl PL hL")
    return ties.image


FLOWER = """
....xx....
...xWWx...
.xxWWhxxx.
xWWWWWWWWx
xhWWYYWWhx
.xxWyWWxx.
..xWWWWx..
.xWWxxWWx.
.xWhxxhWx.
..xx..xx..
"""


def _face(sprite):
    face = Sprite(100)
    face.stamp(
        30,
        30,
        """
        ..... AAfAA AAAAA AAAAA
        ..... AAfAA AAAAA AAAAA
        ..... AffAA AAAAA AAAAA
        ....A fffAA AAAAA AAAAA
        ...oA fffff AAAAA AAAAA
        ..xAf fffff fAAAA AAAAA
        .xoff fffff fffff fAAAA
        .xAff fffff fffff fffff
        .xAff fffff fffff fffff
        .xoff fffff fffff fffff
        .xoff fffff fffff fffff
        .xdAf fffff fffff fffff
        .cxAf fffff fffff fffff
        .bxAf fffff fffff fffff
        .cxAf fffff fffff fffff
        .cxAf fffff fffff fffff
        .bcxo AAAAA AAfff fffff
        ..xoA ooooo oAfff fffff
        ...xo Aoooo AAfff fffff
        ....x oAAff fffff fffff
        ..... xoAff fffff fffff
        ..... .xxoA Affff fffff
        ..... ...xx oAAff fffff
        ..... ..... .xxoA AAfff
        ..... ..... ...xx xxAAA
        ..... ..... ..... ...xx
    """,
    )
    face.mirror()
    sprite.image.alpha_composite(face.image)


LARGE_SMILE = (47, 48, "x....x\n.xmmx.")
MEDIUM_SMILE = (23, 25, "d..d\n.xx.")


def _expression(sprite):
    eyes = Sprite(100)
    eyes.stamp(
        31,
        34,
        """
        ....A fmmmm mxf..
        ..Afm ##### ##mf.
        .Axm# ##mmm ###mf
        ..m## #mmmm mm##x
        ..m## Wiiim miiWx
        ..m#W Wiiim miiWf
        ..m#W Wiiim miiWf
        ...mW Wiiim miiWf
        ...mW Wjjjj jjjWf
        ...fW Wkkkk kkkWf
        ....f Wffff fffWf
        ....f fWfff ffWff
    """,
    )
    eyes.mirror()
    sprite.image.alpha_composite(eyes.image)
    for left in (34, 55):
        sprite.stamp(
            left,
            37,
            """
            ...miiim...
            ..miiiiim..
            .iWWWiiiij.
            .iWWWiiiij.
            ijWWiiiijjj
            ijjji iijjkj
            jjjjj kjkWWk
            .jkkk kkkkj.
            ..kpp PPpk..
            ...kPPPk...
        """,
        )
    sprite.stamp(*LARGE_SMILE)


def _bob(sprite):
    base = Sprite(100)
    base.fill("x", 49, 5, 31, 8, 25, 14, 21, 23, 20, 34, 21, 44, 25, 51, 31, 55, 39, 56, 49, 50)
    base.fill("c", 49, 3, 38, 4, 30, 10, 24, 18, 21, 29, 22, 41, 26, 50, 32, 54, 39, 55, 49, 49)
    base.fill("d", 22, 39, 33, 37, 40, 47, 46, 52, 37, 55, 29, 52, 25, 48)
    base.fill("b", 49, 3, 38, 4, 32, 7, 24, 13, 21, 20, 19, 28, 20, 36, 26, 42, 49, 39)
    base.fill("a", 49, 5, 37, 5, 31, 9, 25, 14, 22, 25, 23, 36, 29, 35, 49, 32)
    base.mirror()
    sprite.image.alpha_composite(base.image)
    sprite.image.alpha_composite(_ties())
    sides = Sprite(100)
    sides.fill("x", 22, 34, 32, 35, 33, 46, 37, 51, 43, 54, 38, 56, 32, 55, 34, 57, 29, 56, 24, 52, 22, 47)
    sides.fill("c", 23, 34, 31, 36, 33, 47, 37, 52, 41, 54, 37, 55, 30, 53, 32, 56, 27, 53, 24, 49)
    sides.fill("b", 23, 36, 31, 38, 34, 50, 39, 54, 33, 53, 28, 49, 29, 53, 25, 49)
    sides.fill("a", 24, 38, 30, 39, 32, 49, 36, 53, 30, 50, 26, 46)
    sides.line("h", 24, 42, 26, 48, 29, 51)
    sides.line("d", 27, 46, 30, 51, 34, 54, 38, 55)
    sides.fill("d", 22, 19, 19, 25, 17, 30, 13, 34, 17, 33, 21, 30, 25, 25)
    sides.fill("b", 23, 19, 19, 26, 17, 30, 15, 33, 20, 30, 23, 26)
    sides.fill("a", 23, 19, 20, 26, 17, 31, 21, 28)
    sides.mirror()
    sprite.image.alpha_composite(sides.image)


def _sidelocks():
    locks = Sprite(100)
    locks.fill("x", 24, 21, 31, 24, 30, 39, 32, 45, 37, 49, 32, 49, 26, 47, 22, 43, 19, 37, 19, 32, 20, 28)
    locks.fill("c", 24, 20, 31, 25, 29, 39, 32, 45, 35, 48, 31, 48, 26, 46, 22, 41, 20, 36, 20, 29)
    locks.fill("b", 24, 19, 32, 22, 28, 34, 29, 42, 33, 47, 27, 45, 23, 41, 20, 35, 20, 30)
    locks.fill("a", 24, 20, 31, 22, 27, 33, 28, 40, 30, 44, 25, 40, 22, 34, 22, 26)
    locks.line("h", 26, 24, 24, 30, 24, 35, 26, 39)
    locks.line("W", 24, 28, 23, 30)
    locks.line("d", 36, 14, 32, 19, 29, 26, 27, 33, 27, 39, 29, 44, 32, 47)
    locks.fill("d", 34, 23, 31, 30, 30, 35, 31, 42, 33, 46, 37, 49, 32, 48, 29, 44, 28, 39, 28, 33, 30, 27)
    locks.fill("b", 34, 22, 30, 31, 29, 37, 30, 43, 34, 48, 30, 45, 28, 40, 28, 33, 30, 26)
    locks.fill("a", 34, 20, 32, 26, 29, 33, 29, 41, 28, 37, 29, 29)
    locks.line("h", 32, 22, 29, 29, 28, 35)
    locks.mirror()
    return locks.image


def _fringe(sprite):
    sprite.fill("c", 18, 27, 21, 18, 25, 12, 31, 7, 37, 4, 40, 3, 44, 3, 47, 4, 49, 6, 49, 19, 28, 28)
    sprite.fill("b", 19, 27, 22, 18, 26, 12, 31, 8, 37, 5, 40, 4, 44, 4, 47, 5, 49, 7, 49, 18, 27, 28)
    sprite.fill("a", 21, 27, 23, 19, 27, 13, 32, 9, 37, 6, 41, 5, 44, 5, 47, 6, 49, 8, 49, 19, 27, 28)
    sprite.line("h", 24, 19, 28, 13, 33, 9, 39, 6, 43, 6)
    sprite.line("W", 34, 9, 38, 7, 40, 7)
    sprite.line("b", 22, 25, 26, 18, 31, 13, 36, 10)
    sprite.stamp(
        26,
        10,
        """
        ...... ...... ...... ...baa
        ...... ...... ...... .bbaaa
        ...... ...... ...aaa bbaaaa
        ...... ...... .aaaab haaaaa
        ...... .....a aaaabh aaaaaa
        ...... ....aa aaacha aaaaaa
        ...... ...aaa aabcha aaaaaa
        ...... .aaaaa abchaa aaaaah
        ...... aaaaaa abchaa aahhhh
        .....a aaaaaa bchahh hWWWhW
        .....a aaaaah bchhWW aWWWaW
        ....aa aaaahh bdhhWW ahWhah
        ...aaa aaahWW bdhhWh aaaaaa
        ..aaaa aahhWW bdbaaa aaaaaa
        ..aaaa aahhha bdbaaa aaaaaa
        .aaaaa aaaaab bdbaaa aaaaaa
        .aaaaa aaaabb bdbaaa aaaaaa
        .aaaaa aabbbb cdbaaa aaaaaa
        ..aaaa bbbcbb cdbaaa aaaaaa
        ..aWaa bbbcbb ddcbaa aaaaaa
        ..Waab bbccbd AAdbaa aaaaaa
        ..Wabb bbccdA AAdcba aaaaaa
        ..aabb bbcdA. AAAdcb baaaaa
        ...bbb bcdA.. AAAAdd cbaaaa
        ..baab bdd... ...... dcbaaa
        ...abb bd.... ...... Adcbba
        ..dbbb d..... ...... .Addcb
        .dbddd ...... ...... ...Add
        d..... ...... ...... ....AA
    """,
    )
    sprite.fill("b", 49, 5, 45, 6, 40, 9, 36, 13, 33, 19, 38, 15, 43, 13, 47, 10, 49, 9)
    sprite.fill("c", 49, 6, 45, 7, 40, 10, 36, 14, 34, 18, 39, 13, 44, 11, 49, 8)
    sprite.fill("d", 49, 6, 46, 8, 42, 10, 46, 9, 49, 7)
    sprite.line("b", 49, 10, 46, 11, 42, 14, 40, 15)
    sprite.line("h", 49, 11, 46, 12, 42, 15, 40, 17)
    sprite.line("h", 34, 14, 30, 19, 27, 25)
    sprite.mirror()
    sprite.line("b", 44, 28, 45, 31, 48, 34)
    sprite.line("h", 49, 29, 50, 32)
    sprite.line("c", 54, 26, 53, 29, 53, 32, 54, 34)


def _hair_clips(sprite):
    sprite.stamp(
        62,
        27,
        """
        ....RR..
        ..RRppR.
        .RppRR..
        ..RR.RR.
        ...RRppR
        ..RppRR.
        ...RR...
    """,
    )
    sprite.stamp(66, 25, FLOWER.replace("x", "d"))
    sprite.stamp(
        69,
        33,
        """
        ..dWdd..
        .dWWdWWd
        .WYW.Wd.
        dWWd....
        .dd.....
    """,
    )


def _head_bow(sprite):
    sprite.fill("x", 27, 14, 31, 9, 43, 8, 46, 12, 43, 15, 37, 17, 32, 17, 32, 22, 29, 27, 23, 26, 20, 23)
    sprite.fill("r", 29, 14, 42, 9, 45, 12, 40, 15, 31, 16, 30, 22, 28, 26, 22, 24)
    sprite.line("p", 31, 16, 29, 23, 28, 24)
    sprite.line("p", 36, 15, 42, 13, 43, 12)
    sprite.fill(
        "x",
        28,
        12,
        29,
        7,
        32,
        2,
        35,
        2,
        40,
        5,
        44,
        9,
        42,
        12,
        36,
        15,
        29,
        16,
        28,
        21,
        24,
        26,
        21,
        26,
        16,
        22,
        15,
        19,
        19,
        15,
        24,
        13,
    )
    sprite.fill(
        "p",
        29,
        12,
        30,
        7,
        32,
        3,
        35,
        3,
        40,
        6,
        43,
        9,
        41,
        12,
        35,
        14,
        29,
        15,
        27,
        21,
        24,
        25,
        21,
        25,
        17,
        22,
        16,
        19,
        20,
        15,
        24,
        14,
    )
    sprite.fill("r", 30, 13, 34, 8, 37, 8, 37, 10, 33, 13)
    sprite.fill("r", 27, 15, 22, 18, 21, 21, 23, 21, 26, 18)
    sprite.fill("P", 30, 12, 31, 7, 33, 3, 36, 4)
    sprite.fill("P", 16, 19, 20, 15, 25, 14, 20, 18, 17, 21)
    sprite.fill("W", 30, 12, 33, 4, 35, 4)
    sprite.fill("W", 31, 14, 40, 7, 42, 9, 37, 12)
    sprite.fill("W", 17, 19, 22, 16, 27, 14, 18, 21)
    sprite.fill("W", 21, 24, 27, 16, 24, 23, 23, 25)
    sprite.line("R", 26, 22, 24, 25, 21, 25)
    sprite.line("R", 34, 14, 40, 12, 42, 10)
    sprite.stamp(
        25,
        11,
        """
        ..xxx..
        .xWPPx.
        xWPpppx
        xPppprx
        .xpprrx
        ..xrrx.
        ...xx..
    """,
    )


def _legs():
    legs = Sprite(100)
    legs.fill("x", 35, 79, 43, 80, 40, 89, 37, 87, 34, 87)
    legs.fill("v", 36, 80, 42, 80, 40, 88, 38, 86, 35, 86)
    legs.fill("l", 37, 80, 41, 82, 35, 86)
    legs.line("W", 36, 86, 38, 82)
    legs.fill("p", 39, 82, 41, 84, 40, 88)
    legs.stamp(
        38,
        80,
        """
        ...x xxxx xxxx
        ...x QQQQ QQQx
        ...x qqqq qqQx
        ...x qqqq qqQx
        ...x qnnn nqqx
        ...x nNNN nnqx
        ...x nNNN Nnqx
        ...x nNNN Nnqx
        .... xnNN Nnqx
        .xx. xnNN Nnqx
        xpPx xnNN Nnqx
        xPpr prpp pprx
        .xxr pNNN nnrx
        ..xp PpnN npRx
        .xrP PPPp pprx
        .xpW PPPp prrx
        ..xp pprr rRx.
        ...x RRRR Rx..
    """,
    )
    legs.stamp(
        39,
        93,
        """
        ..W..
        .WWW.
        WWYWW
        .W.W.
    """,
    )
    legs.mirror()
    legs.line("Q", 50, 82, 50, 90)
    legs.stamp(
        40,
        83,
        """
        .xsS SSSs sx
        .xSF FFFF Sx
        .QqF FFFF Qx
        QnNn NNNn NQ
        .xPp pppp Px
        .xqn NNNn qx
    """,
    )
    legs.fill("p", 59, 82, 63, 82, 64, 86, 61, 85)
    legs.line("W", 62, 83, 63, 86)
    legs.line("v", 59, 84, 59, 88)
    return legs.image


def _sleeves():
    sleeve = Sprite(100)
    sleeve.fill("x", 40, 50, 44, 52, 37, 60, 35, 66, 33, 68, 28, 65, 28, 62, 34, 56, 37, 52)
    sleeve.fill("e", 40, 51, 43, 52, 36, 60, 34, 66, 33, 67, 29, 64, 29, 62, 35, 56, 38, 52)
    sleeve.fill("T", 40, 51, 41, 52, 35, 59, 34, 63, 32, 65, 29, 64, 29, 62, 35, 56, 38, 52)
    sleeve.fill("t", 35, 56, 39, 55, 35, 63, 33, 65, 34, 61, 33, 60)
    sleeve.line("W", 30, 63, 30, 62, 33, 59)
    sleeve.line("E", 35, 57, 37, 58, 37, 59)
    sleeve.stamp(
        35,
        54,
        """
        .UU....
        UlWU.UU
        UWlvWlU
        .UlvvU.
        .UvUU..
        .UU....
    """,
    )
    sleeve.stamp(
        27,
        63,
        """
        ..xW......
        ..xTWpe...
        .xetWppEx.
        .xsETWWex.
        xFFSxetx..
        xFSFFxx...
        .xFFSx....
        ..xxx.....
    """,
    )
    sleeve.mirror("UR Vr vp lP")
    return sleeve.image


def _skirt():
    skirt = Sprite(100)
    skirt.fill("x", 43, 62, 49, 62, 49, 80, 35, 80, 26, 79, 25, 77, 27, 75, 29, 71, 33, 68, 38, 65)
    skirt.fill("e", 43, 63, 49, 63, 49, 79, 36, 79, 26, 78, 26, 77, 28, 75, 30, 71, 34, 68, 39, 65)
    skirt.fill("t", 44, 63, 49, 63, 49, 78, 37, 77, 28, 76, 31, 71, 36, 67)
    skirt.fill("P", 38, 66, 43, 65, 35, 74, 33, 77, 29, 76)
    skirt.fill("T", 38, 67, 41, 66, 34, 73, 32, 76, 30, 76)
    skirt.fill("W", 42, 69, 49, 70, 49, 78, 44, 77, 39, 77, 33, 76)
    skirt.line("p", 32, 76, 39, 72, 49, 71)
    skirt.line("v", 30, 73, 41, 75, 49, 76)
    skirt.stamp(
        23,
        76,
        """
        ...xEe... ..... ..... ..... ...
        ..xWTeeee eeeee eeeee eeeee eee
        .xTTWWWWW eWWWW WeWWW WeWWW WWe
        ..xxTTWWW eWWWW WeWWW WeWWW WWe
        ....xxxxx xeTTx xTeWW TxxeT TTe
        ......... .xxx. .xxxx x..xx xxx
    """,
    )
    skirt.fill("E", 42, 62, 49, 62, 49, 72, 43, 72, 37, 71, 33, 70, 37, 66)
    skirt.fill("W", 43, 63, 49, 63, 49, 71, 44, 71, 40, 70, 37, 70, 34, 69, 39, 65)
    skirt.fill("T", 48, 64, 49, 64, 49, 69, 41, 69)
    skirt.line("e", 49, 70, 42, 69, 39, 68)
    skirt.fill("E", 42, 63, 49, 63, 46, 66, 40, 69, 35, 69)
    skirt.fill("t", 42, 64, 48, 63, 45, 66, 40, 68, 36, 68)
    skirt.line("W", 47, 64, 44, 66, 40, 68)
    skirt.fill("e", 42, 64, 45, 64, 41, 67, 39, 67)
    skirt.line("W", 42, 64, 43, 65, 40, 66, 41, 67)
    skirt.stamp(
        34,
        70,
        """
        WWWWW WWWWW WWWWW W
        .EEWW WWeWW WWeWW W
        ...EE EEeTW WWeWW W
        ...... .EEEE EEEEE
    """,
    )
    skirt.stamp(
        28,
        71,
        """
        ...xx....
        ..xPpxxx.
        ..xpWWPpx
        ..xWWYWpx
        ...rWWxx.
        ..rp.px..
        .rp..rp..
        .r....r..
    """,
    )
    skirt.stamp(
        38,
        74,
        """
        ....U....
        ..UVvlUU.
        .UlWvvlVU
        UvlVvUUU.
        .UUvU....
        ..UvU....
        .UlvU....
        .UlU.....
        .UU......
    """,
    )
    skirt.mirror()
    skirt.stamp(
        47,
        75,
        """
        ..dd..
        .dWWd.
        dWYYWd
        .dWWd.
        .dPPd.
        dpddpd
        dd..dd
    """,
    )
    return skirt.image


def _bodice(sprite, include_bag=True):
    sprite.fill("x", 39, 49, 60, 49, 57, 60, 57, 62, 42, 62, 42, 60)
    sprite.fill("e", 40, 50, 59, 50, 56, 61, 43, 61)
    sprite.fill("T", 41, 52, 58, 52, 55, 61, 44, 61)
    sprite.stamp(
        43,
        57,
        """
        dWdt tttttt tdWd
        dWdr rPttPr rdWd
        dWee eprrpe eeWd
        dWet prrrrp teWd
        dWdr pttttp rdWd
        dWdt tttttt tdWd
        deeW WWWWWW Weed
    """,
    )
    collar = Sprite(100)
    collar.fill("x", 38, 49, 49, 48, 49, 58, 43, 58, 40, 56, 38, 53)
    collar.fill("l", 39, 49, 49, 49, 49, 57, 43, 57, 40, 55, 39, 52)
    collar.fill("W", 39, 49, 49, 49, 49, 56, 44, 56, 41, 55, 39, 52)
    collar.line("e", 41, 54, 42, 53)
    collar.fill("d", 49, 53, 46, 60, 41, 58, 44, 52)
    collar.fill("p", 49, 53, 45, 59, 42, 58, 45, 52)
    collar.fill("P", 48, 54, 45, 59, 43, 58, 45, 56)
    collar.line("W", 44, 58, 46, 55)
    collar.stamp(
        40,
        49,
        """
        ..UUU.....
        .UWWlUU...
        .UWllllUU.
        UlllvvvvlU
        UlvvVVUvvU
        UvvvVvvlvU
        UvllllvVU.
        .UvvvVUU..
        ..UUU.....
    """,
    )
    collar.mirror()
    sprite.image.alpha_composite(collar.image)
    sprite.stamp(
        47,
        50,
        """
        ..xx..
        .xWWx.
        xWhttx
        xhttPx
        .xtPx.
        ..xx..
    """,
    )
    if include_bag:
        sprite.fill("U", 41, 67, 41, 64, 56, 60, 58, 60, 58, 62, 55, 63)
        sprite.line("l", 41, 65, 57, 61)
        sprite.line("v", 41, 66, 56, 62)
        sprite.stamp(
            36,
            61,
            """
            ....UUUU...
            ..UULLllUU.
            ..UlllllvU.
            .UllvvvvvU.
            .UllUWUvU..
            .UlvWYWvU..
            UlvvUWUvU..
            UvvvVVVVU..
            .UUvvvVU...
            ...UUUU....
        """,
        )
    sprite.stamp(
        54,
        56,
        """
        ..EWW....
        .W.WW.W..
        .WWWYWW..
        ..W.WW...
        .UVW.W...
        .UvU.....
        .UvU.V...
        ..UVvV...
        ...UV....
    """,
    )


def _large_layers(include_bag=True):
    yield "leg", _legs(), 0
    yield "pony", _ponytails(), 3
    yield "skirt", _skirt(), 3
    yield "arm", _sleeves(), 5
    torso = Sprite(100)
    _bodice(torso, include_bag=include_bag)
    yield "collar", torso.image, 7
    sprite = Sprite(100)
    _bob(sprite)
    sprite.stamp(
        38,
        1,
        """
        .... ..... ..UU.. ..... ....
        .... .VVVV VUvvUV VVVV. ....
        ..VV vllll UWllvU llllv VV..
        .Vvl llvvv UvVVVU vvvll lvV.
        .... ..... .VUUV. ..... ....
    """,
    )
    _face(sprite)
    fringe = Sprite(100)
    _fringe(fringe)
    sprite.image.alpha_composite(fringe.image)
    _expression(sprite)
    sprite.image.alpha_composite(_sidelocks())
    character = Sprite(100)
    character.image.alpha_composite(sprite.image, (0, 3))
    _hair_clips(character)
    bow = Sprite(100)
    _head_bow(bow)
    character.image.alpha_composite(bow.image, (0, 2))
    yield "hair", character.image, 0


def _large():
    character = Sprite(100)
    for _, layer, offset in _large_layers():
        character.image.alpha_composite(layer, (0, offset))
    return character.outline()


def _medium(include_bag=True):
    sprite = Sprite(50)
    sprite.stamp(
        5,
        1,
        """
        ..... ..... ....# #####
        ..... ..... ..##b vlllU
        ..... ..... .#bcb bccvV
        ..... ....# #baah haccc
        ..... ...#b baahW Wbcdd
        ..... ..#ba aahaa ccbaa
        ..... .#baa haabc bhaaa
        ..... .#baa aaabc haaaa
        ..... #baab aabdc haaaa
        ..... #baah aabdc haahh
        ..... #baah aabdc hWWaW
        ..... #baah aaWhd WWaaa
        ..... #aahb caWWd baaaa
        ....# baahb daabd baaaa
        ....# baahc aabbd baaaa
        ...#b aahac aabda dbaaa
        ..#ba ahabc ahdAf Adbaa
        ..#cc baabd ahdmm mAdba
        ...## baabd abm## ##mdc
        ....# baabd hm#ii iimfd
        ....x caabd hmiii iijff
        ..... xbaab cdiii ijkff
        ..... xcbaa bdWjj jkkff
        ..... .xcba abfff fffff
        ..... .xbcb bcxoo Affff
        ..... ..xba adxAf fffff
        ..... ..xcb habxx Affff
        ..... ...xb baabc xxAff
        ..... ..##x cddxx UWlUx
        ..#ab cx### xxUWx lvVxW
        ..#ha cc##. .#lvU UvlUt
        .#hab cd#.. #TtUU xUUpx
        .#hab cd#.. #WTtx Wpdrp
        .#aab x#..# Wttx# EtWtt
        .#bah #...# TPpxW TWWtW
        .#caa #...# ffxtE WWeWW
        .#cab #.x.# xxpWt WWWWW
        ..#cb bcd.# prWWp xtEEE
        ..#dc cx..# xtpYW pUvUW
        ...## #.#Wt WrppW lvUWd
        ..... ...#x WWtWW lvUWe
        ..... ....# ##xlv UxWWq
        ..... ..... ..#Uv xWnnq
        ..... ..... ...## xWWnq
        ..... ..... ....# ppprr
        ..... ..... ....# pnWWx
        ..... ..... ....# WWPpx
        ..... ..... ..... #prr#
        ..... ..... ..... .###.
    """,
    )
    sprite.mirror()
    ties = Sprite(50)
    ties.stamp(
        5,
        21,
        """
        ...## ....
        ..#PP ....
        .#pWP ....
        .#ppW x...
        #prxW x...
        #WWWY WW..
        .#rxW Wx..
        ..#pW Wxr.
        ..#Wp xpr.
        ...#r xpr#
        ..... .##.
    """,
    )
    ties.mirror("xU rV pv Pl")
    sprite.image.alpha_composite(ties.image)
    sprite.stamp(
        7,
        1,
        """
        ..... ....# #.... .
        ..... ...#p p##.. .
        ..... ...#W pppx. .
        ..... ..#pW pprWx .
        ..... ..#WW rrWWp x
        ..... .#xWp rWWpx x
        ....# #WPpx WWxrr x
        ..##P Wpppr xxxrx .
        .#PWW rxrrx xxxx. .
        #PWpr Wpxpx ..... .
        #pprW Wpxrx ..... .
        .#pWW prxx. ..... .
        ..#Wp prx.. ..... .
        ...xx xx... ..... .
    """,
    )
    sprite.line("b", 22, 15, 23, 17)
    sprite.line("c", 27, 14, 27, 16)
    sprite.stamp(
        31,
        12,
        """
        ....d...
        ...dWd..
        .rWWWWWd
        r.dWYWd.
        .rWWdWW.
        r..d.Wd.
        ....dWd.
        """,
    )
    for left in (17, 27):
        sprite.stamp(
            left,
            21,
            """
            iWWiij
            iWiijk
            WjjkWk
            .kPPk.
        """,
        )
    sprite.stamp(*MEDIUM_SMILE)
    sprite.stamp(24, 30, "Wh\ntP")
    sprite.stamp(30, 30, "xWP\nRPp\nRr.")
    if include_bag:
        sprite.line("U", 20, 34, 29, 32)
        sprite.line("v", 20, 35, 29, 33)
        sprite.stamp(
            18,
            34,
            """
            ..UUU
            .UllvU
            UlvWvU
            UvWYvU
            .UvvU.
            ..UU..
        """,
        )
    sprite.stamp(28, 31, ".W..\nWYW.\n.WU.\n.UvU")
    sprite.stamp(23, 39, "WddW\ndYYd\nWppW")
    sprite.stamp(21, 42, "xFSx\nWWnx\nxPPx\npppx\nWnWx\nPppx")
    sprite.stamp(29, 42, "UpP\nrp.")
    return sprite.image


def _small(include_bag=True):
    sprite = Sprite(25)
    sprite.stamp(
        0,
        0,
        """
        ..... ...## .#### #.... .....
        ..... ..#PW #vUvb b#... .....
        ..... ..#pW Rcdch hb##. .....
        ..... ##WrR xaaac aabb# .....
        ....# Pprxx hWWWh caab# .....
        ...#W prxaa baaab brWab #....
        ....# Wxaba caaac pWWWb #....
        ....# xabcF cbbbc FcWab #....
        ...#b aac## #FFF# ##caa b#...
        ..##x bacFi WFFFi WFcab x##..
        .#pP# xbbFj kFFFk jFbbx #ll#.
        .#rWW Wxbbc FFxFF cbbxW WWv#.
        ..#Wp rx#xx FFFFF xx#xv lW#..
        ..#pr #TWlU UxxxU UlWT# vl#..
        .#abx v#Wvl lUWUl lvW#p xba#.
        .#bc# xTtxU UrPrU UxtTx #cb#.
        #aab# TTeUl vUtvU UetTT #baa#
        #ab#x FexvY Uvllt texeF x#ba#
        #bc#. #xUvv UTWTT TWEx# .#cb#
        #bc#. #pWEe eetee eEWp# .#cb#
        .#bc# #tWPv lWlWl vPWt# #cb#.
        ..##. .##v# ##### #p##. .##..
        ..... ...#W WnxnW W#... .....
        ..... ...#p PpxpP p#... .....
        ..... ....# ##.## #.... .....
    """,
    )
    if not include_bag:
        sprite.stamp(
            7,
            16,
            """
            etUU
            ettt
            EWTT
        """,
        )
    return sprite.image


def _preview(sprites):
    sheet = Image.new("RGB", (1080, 512), "#f3f2fc")
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 370, 1079, 511), fill="#372e51")
    for index, image in enumerate(sprites):
        center = index * 360 + 180
        scaled = image.resize((300, 300), Image.Resampling.NEAREST)
        sheet.paste(scaled, (center - 150, 20), scaled)
        sheet.paste(image, (center - image.width // 2, 441 - image.height // 2), image)
        draw.text((center, 342), f"{image.width} x {image.height}", fill="#56486e", anchor="mm", font_size=20)
    return sheet


if __name__ == "__main__":
    sprites = [_large(), _medium(), _small()]
    for size, image in zip((100, 50, 25), sprites, strict=True):
        assert image.size == (size, size)
        assert set(image.getchannel("A").get_flattened_data()) == {0, 255}
        image.save(OUTPUT / f"akaribot_{size}.png")
    _preview(sprites).save(OUTPUT / "preview.png")
