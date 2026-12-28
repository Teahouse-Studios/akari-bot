from typing import Any

from PIL import Image, ImageDraw, ImageFont

from akaribot.core.api import find_font, Bot, truncate_text
from .lxns_apidata import get_record_lx
from .maimaidx_apidata import get_record
from .maimaidx_mapping import (
    mai_cover_path,
    rate_mapping,
    combo_mapping,
    sync_mapping,
)
from .maimaidx_music import TotalList
from .maimaidx_utils import compute_rating, calc_dxstar

total_list = TotalList()

# 绘制画面上标注的数据源名称。
SOURCE_NAME_DIVING_FISH = "Diving-Fish"
SOURCE_NAME_LXNS = "Lxns"


class ChartInfo:
    def __init__(
        self,
        song_id: str,
        diff: int,
        chart_type: str,
        achievement: float,
        dx_score: int,
        dx_score_max: int,
        combo: str,
        sync: str,
        rate: str,
        title: str,
        ds: float,
        level: str,
    ):
        self.song_id = song_id
        self.diff = diff
        self.chart_type = chart_type
        self.rating = compute_rating(ds, achievement) + (1 if combo in {"AP", "AP+"} else 0)
        self.achievement = achievement
        self.dx_score = dx_score
        self.dx_score_max = dx_score_max
        self.combo = combo
        self.sync = sync
        self.rate = rate
        self.title = title
        self.ds = ds
        self.level = level

    def __eq__(self, other):
        return self.rating == other.rating

    def __lt__(self, other):
        return self.rating < other.rating

    def __hash__(self):
        return hash(self.rating)

    @classmethod
    async def from_json(cls, data):
        music = (await total_list.get()).by_id(str(data.get("song_id", "")))
        level_index = data.get("level_index", 0)
        charts = music.get("charts", [])
        dx_score_max = sum(charts[level_index].get("notes", [0])) * 3 if level_index < len(charts) else 0
        return cls(
            song_id=data.get("song_id", ""),
            title=data.get("title", ""),
            diff=level_index,
            ds=data.get("ds", 0),
            dx_score=data.get("dxScore", 0),
            dx_score_max=dx_score_max,
            combo=combo_mapping.get(data.get("fc", ""), ""),
            sync=sync_mapping.get(data.get("fs", ""), ""),
            rate=rate_mapping.get(data.get("rate", ""), ""),
            level=data.get("level", ""),
            achievement=data.get("achievements", 0),
            chart_type=data.get("type", ""),
        )


class BestList:
    def __init__(self, size: int):
        self._data = []
        self._size = size

    def push(self, chart: ChartInfo):
        if len(self._data) >= self._size and chart < self._data[-1]:
            return
        self._data.append(chart)
        self._data.sort(reverse=True)
        self._data = self._data[: self._size]

    def pop(self):
        if self._data:
            self._data.pop()

    def __len__(self):
        return len(self._data)

    def __getitem__(self, index):
        return self._data[index]

    def __str__(self):
        return "[\n\t" + ", \n\t".join(map(str, self._data)) + "\n]"


class DrawBest:
    def __init__(
        self,
        sd_best: BestList,
        dx_best: BestList,
        username: str,
        source: str = SOURCE_NAME_DIVING_FISH,
    ):
        self.sd_best = sd_best
        self.dx_best = dx_best
        self.username = self._fullwidth_to_halfwidth(username)
        self.source = source
        self.sd_rating = sum(c.rating for c in sd_best)
        self.dx_rating = sum(c.rating for c in dx_best)
        self.player_rating = self.sd_rating + self.dx_rating

        self.img = Image.new("RGBA", (860, 1300), color=(211, 211, 211, 255))
        self.rows_image = [140 + 110 * i for i in range(7)] + [940 + 110 * i for i in range(3)]
        self.columns_image = [30] + [30 + 160 * i for i in range(5)]

        self.draw()

    @staticmethod
    def _fullwidth_to_halfwidth(text: str) -> str:
        return "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in text)

    @staticmethod
    def _resize_image(img: Image.Image, scale: float) -> Image.Image:
        return img.resize((int(img.width * scale), int(img.height * scale)))

    @staticmethod
    def _draw_rating(img, draw, position, rating, font):
        x, y = position
        padding = 8
        text = f"RATING    {rating}"

        bbox = draw.textbbox((0, 0), text, font=font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]

        star_count, star_color = DrawBest._get_rating_star_info(rating)

        star_size = max(1, int((text_height + padding * 2 - 4) * 0.4))
        star_gap = 8 if star_count else 0

        rect = [
            x,
            y,
            x + text_width + padding * 2,
            y + text_height + padding * 2,
        ]

        star_count, star_color = DrawBest._get_rating_star_info(rating)
        star_size = max(1, int((text_height + padding * 2 - 4) * 0.4))
        star_gap = 8 if star_count else 0

        if rating >= 12000:
            gradient_colors = DrawBest._get_rating_color(rating)
            gradient = Image.new("RGB", (rect[2] - rect[0], rect[3] - rect[1]))
            grad_draw = ImageDraw.Draw(gradient)
            width = gradient.width

            for i, color in enumerate(gradient_colors[:-1]):
                next_color = gradient_colors[i + 1]
                for x_pos in range(
                    int(i * width / (len(gradient_colors) - 1)), int((i + 1) * width / (len(gradient_colors) - 1))
                ):
                    r = int(
                        color[0]
                        + (next_color[0] - color[0])
                        * (x_pos - i * width / (len(gradient_colors) - 1))
                        / (width / (len(gradient_colors) - 1))
                    )
                    g = int(
                        color[1]
                        + (next_color[1] - color[1])
                        * (x_pos - i * width / (len(gradient_colors) - 1))
                        / (width / (len(gradient_colors) - 1))
                    )
                    b = int(
                        color[2]
                        + (next_color[2] - color[2])
                        * (x_pos - i * width / (len(gradient_colors) - 1))
                        / (width / (len(gradient_colors) - 1))
                    )
                    grad_draw.line([(x_pos, 0), (x_pos, gradient.height)], fill=(r, g, b))

            mask = Image.new("L", gradient.size, 0)
            mask_draw = ImageDraw.Draw(mask)
            mask_draw.rounded_rectangle([0, 0, gradient.width, gradient.height], radius=10, fill=255)
            img.paste(gradient, (rect[0], rect[1]), mask)
        else:
            color = DrawBest._get_rating_color(rating)
            draw.rounded_rectangle(rect, radius=10, fill=color)

        text_color = (255, 255, 255) if rating >= 1000 else (0, 0, 0)
        draw.text((x + padding, y + padding - 2), text, fill=text_color, font=font)

        if star_count:
            star_font = ImageFont.truetype(
                find_font("Noto Sans Symbols2 Regular.ttf"),
                star_size,
                encoding="utf-8",
            )

            symbol = "✦"
            bbox = draw.textbbox((0, 0), symbol, font=star_font)
            w = bbox[2] - bbox[0]
            h = bbox[3] - bbox[1]

            step_x = w
            step_y = h

            layouts = {
                1: [(0, 0)],
                2: [(0, -1), (0, 1)],
                3: [(0, -1), (-1, 1), (1, 1)],
                4: [(0, -1), (1, 0), (0, 1), (-1, 0)],
            }

            layout = layouts[star_count]

            max_dx = max(abs(sx) for item in layouts.values() for sx, _ in item)
            slot_width = (max_dx * 2 + 1) * step_x

            center_x = rect[2] + star_gap + slot_width / 2
            center_y = y + padding + text_height / 2

            for sx, sy in layout:
                draw.text(
                    (
                        center_x + sx * step_x - w / 2 - bbox[0],
                        center_y + sy * step_y - h / 2 - bbox[1],
                    ),
                    symbol,
                    fill=star_color,
                    font=star_font,
                )

    @staticmethod
    def _get_rating_color(rating: int):
        if rating >= 16000:
            color = [(255, 235, 0), (255, 56, 56), (186, 82, 255), (50, 90, 200), (69, 174, 255)]  # 彩极。
        elif rating >= 15000:
            color = [(255, 56, 56), (255, 235, 0), (129, 217, 85), (69, 174, 255), (186, 82, 255)]  # 彩。
        elif rating >= 14500:
            color = [(248, 225, 67), (255, 250, 160), (248, 225, 67)]  # 白金。
        elif rating >= 14000:
            color = [(210, 130, 16), (248, 225, 67), (210, 130, 16)]  # 金。
        elif rating >= 13000:
            color = [(136, 144, 190), (182, 201, 241), (136, 144, 190)]  # 银。
        elif rating >= 12000:
            color = [(206, 100, 30), (182, 201, 241), (206, 100, 30)]  # 铜。
        elif rating >= 10000:
            color = (186, 82, 255)  # 紫。
        elif rating >= 7000:
            color = (255, 56, 56)  # 红。
        elif rating >= 4000:
            color = (255, 235, 0)  # 黄。
        elif rating >= 2000:
            color = (129, 217, 85)  # 绿。
        elif rating >= 1000:
            color = (69, 174, 255)  # 蓝。
        else:
            color = (255, 255, 255)  # 白。
        return color

    @staticmethod
    def _get_rating_star_info(rating: int):
        if rating >= 16750:
            count = 4
        elif rating >= 16500:
            count = 3
        elif rating >= 16250:
            count = 2
        elif rating >= 16000:
            count = 1
        elif rating >= 15750:
            count = 4
        elif rating >= 15500:
            count = 3
        elif rating >= 15250:
            count = 2
        elif rating >= 15000:
            count = 1
        elif rating >= 14750:
            count = 2
        elif rating >= 14500:
            count = 1
        elif rating >= 14250:
            count = 2
        elif rating >= 14000:
            count = 1
        else:
            count = 0

        colors = [
            (69, 193, 36),
            (255, 186, 1),
            (255, 90, 102),
            (134, 49, 200),
        ]

        return count, colors[count - 1] if count else None

    @staticmethod
    def _get_goal_color(goal: str):
        match goal:
            case "C" | "D":
                color = (206, 196, 204)
            case "B" | "BB" | "BBB":
                color = (69, 174, 255)
            case "A" | "AA" | "AAA":
                color = (255, 129, 141)
            case "S" | "S+" | "SS" | "SS+":
                color = (239, 243, 13)
            case "SSS":
                color = [(239, 243, 13), (69, 174, 255), (255, 129, 141)]
            case "SSS+":
                color = [(239, 243, 13), (69, 174, 255), (255, 129, 141), (239, 243, 13)]
            case "FC" | "FC+":
                color = (129, 217, 85)
            case "AP" | "AP+":
                color = (249, 128, 4)
            case "SYNC":
                color = (49, 195, 246)
            case "FS" | "FS+":
                color = (69, 174, 255)
            case "FDX" | "FDX+":
                color = (249, 128, 4)
            case "✦" | "✦✦":
                color = (129, 217, 85)
            case "✦✦✦" | "✦✦✦✦":
                color = (249, 128, 4)
            case "✦✦✦✦✦":
                color = (239, 243, 13)
            case _:
                color = (255, 255, 255)
        return color

    def _draw_best_list(self, img: Image.Image, sd_best: BestList, dx_best: BestList):
        item_width = 150
        item_height = 100
        color = [
            (69, 193, 36),
            (255, 186, 1),
            (255, 90, 102),
            (134, 49, 200),
            (217, 197, 233),
        ]
        level_triangle = [(item_width, 0), (item_width - 27, 0), (item_width, 27)]

        for num in range(min(len(self.sd_best), 35)):
            i = num // 5
            j = num % 5
            chart_info: ChartInfo = sd_best[num]
            cover_path = mai_cover_path / f"{chart_info.song_id}.png"
            if not cover_path.exists():
                cover_path = mai_cover_path / "0.png"

            if cover_path.exists():
                temp = Image.open(cover_path).convert("RGBA")
                temp = self._resize_image(temp, item_width / temp.size[0])
                temp = temp.crop((0, (temp.size[1] - item_height) / 2, item_width, (temp.size[1] + item_height) / 2))
                overlay = Image.new("RGBA", temp.size, (0, 0, 0, 100))
                temp = Image.alpha_composite(temp, overlay)
            else:
                temp = Image.new("RGBA", (item_width, item_height), (111, 111, 111, 255))

            temp_draw = ImageDraw.Draw(temp)
            temp_draw.polygon(level_triangle, color[chart_info.diff])
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 18, encoding="utf-8")
            title = truncate_text(chart_info.title, 12)
            temp_draw.text((6, 7), title, "white", font)
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 10, encoding="utf-8")
            temp_draw.text((7, 29), f"ID: {chart_info.song_id}", "white", font)
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 16, encoding="utf-8")
            temp_draw.text((6, 42), f"{chart_info.achievement:.4f}%", "white", font)
            font = ImageFont.truetype(find_font("Noto Sans CJK Bold.otf"), 18, encoding="utf-8")
            if chart_info.rate in ("SSS", "SSS+"):
                x_ = 96
                for k, char in enumerate(chart_info.rate):
                    temp_draw.text((x_, 42), char, self._get_goal_color(chart_info.rate)[k], font)
                    x_ += font.getbbox(char)[2]
            else:
                temp_draw.text((96, 42), chart_info.rate, self._get_goal_color(chart_info.rate), font)
            font = ImageFont.truetype(find_font("Noto Sans CJK Bold.otf"), 12, encoding="utf-8")
            if chart_info.combo:
                temp_draw.text((80, 27), chart_info.combo, self._get_goal_color(chart_info.combo), font)
            if chart_info.sync:
                temp_draw.text((110, 27), chart_info.sync, self._get_goal_color(chart_info.sync), font)
            if chart_info.dx_score:
                font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 12, encoding="utf-8")
                temp_draw.text(
                    (7, 63),
                    f"{chart_info.dx_score}/{chart_info.dx_score_max}",
                    "white",
                    font,
                )
                font = ImageFont.truetype(find_font("Noto Sans Symbols2 Regular.ttf"), 12, encoding="utf-8")
                dx_star = calc_dxstar(chart_info.dx_score, chart_info.dx_score_max)
                temp_draw.text(
                    (90, 61),
                    dx_star,
                    self._get_goal_color(dx_star),
                    font,
                )
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 12, encoding="utf-8")
            ap_bonus = " (+1)" if chart_info.combo in {"AP", "AP+"} else ""
            temp_draw.text(
                (7, 80),
                f"{chart_info.ds} -> {compute_rating(chart_info.ds, chart_info.achievement)}{ap_bonus}",
                "white",
                font,
            )
            temp_draw.text((120, 80), f"#{num + 1}", "white", font)

            rec_base = Image.new("RGBA", (item_width, item_height), "black")
            rec_base = rec_base.point(lambda p: int(p * 0.8))
            self.img.paste(rec_base, (self.columns_image[j + 1] + 5, self.rows_image[i] + 5))
            self.img.paste(temp, (self.columns_image[j + 1] + 4, self.rows_image[i] + 4))

        for num in range(min(len(self.dx_best), 15)):
            i = num // 5
            j = num % 5
            chart_info: ChartInfo = dx_best[num]
            cover_path = mai_cover_path / f"{chart_info.song_id}.png"
            if not cover_path.exists():
                cover_path = mai_cover_path / "0.png"

            if cover_path.exists():
                temp = Image.open(cover_path).convert("RGBA")
                temp = self._resize_image(temp, item_width / temp.size[0])
                temp = temp.crop((0, (temp.size[1] - item_height) / 2, item_width, (temp.size[1] + item_height) / 2))
                overlay = Image.new("RGBA", temp.size, (0, 0, 0, 100))
                temp = Image.alpha_composite(temp, overlay)
            else:
                temp = Image.new("RGBA", (item_width, item_height), (111, 111, 111, 255))

            temp_draw = ImageDraw.Draw(temp)
            temp_draw.polygon(level_triangle, color[chart_info.diff])
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 18, encoding="utf-8")
            title = truncate_text(chart_info.title, 12)
            temp_draw.text((6, 7), title, "white", font)
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 10, encoding="utf-8")
            temp_draw.text((7, 29), f"ID: {chart_info.song_id}", "white", font)
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 16, encoding="utf-8")
            temp_draw.text((6, 42), f"{chart_info.achievement:.4f}%", "white", font)
            font = ImageFont.truetype(find_font("Noto Sans CJK Bold.otf"), 18, encoding="utf-8")
            if chart_info.rate in ("SSS", "SSS+"):
                x_ = 96
                for k, char in enumerate(chart_info.rate):
                    temp_draw.text((x_, 42), char, self._get_goal_color(chart_info.rate)[k], font)
                    x_ += font.getbbox(char)[2]
            else:
                temp_draw.text((96, 42), chart_info.rate, self._get_goal_color(chart_info.rate), font)
            font = ImageFont.truetype(find_font("Noto Sans CJK Bold.otf"), 12, encoding="utf-8")
            if chart_info.combo:
                temp_draw.text((80, 27), chart_info.combo, self._get_goal_color(chart_info.combo), font)
            if chart_info.sync:
                temp_draw.text((110, 27), chart_info.sync, self._get_goal_color(chart_info.sync), font)
            if chart_info.dx_score:
                font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 12, encoding="utf-8")
                temp_draw.text(
                    (7, 63),
                    f"{chart_info.dx_score}/{chart_info.dx_score_max}",
                    "white",
                    font,
                )
                font = ImageFont.truetype(find_font("Noto Sans Symbols2 Regular.ttf"), 12, encoding="utf-8")
                dx_star = calc_dxstar(chart_info.dx_score, chart_info.dx_score_max)
                temp_draw.text(
                    (90, 61),
                    dx_star,
                    self._get_goal_color(dx_star),
                    font,
                )
            font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 12, encoding="utf-8")
            ap_bonus = " (+1)" if chart_info.combo in {"AP", "AP+"} else ""
            temp_draw.text(
                (7, 80),
                f"{chart_info.ds} -> {compute_rating(chart_info.ds, chart_info.achievement)}{ap_bonus}",
                "white",
                font,
            )
            temp_draw.text((120, 80), f"#{num + 1}", "white", font)

            rec_base = Image.new("RGBA", (item_width, item_height), "black")
            rec_base = rec_base.point(lambda p: int(p * 0.8))
            self.img.paste(rec_base, (self.columns_image[j + 1] + 5, self.rows_image[i + 7] + 5))
            self.img.paste(temp, (self.columns_image[j + 1] + 4, self.rows_image[i + 7] + 4))

    def draw(self):
        img_draw = ImageDraw.Draw(self.img)
        font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 30, encoding="utf-8")
        img_draw.text((34, 24), " ".join(self.username), fill="black", font=font)
        font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 24, encoding="utf-8")
        img_draw.text((512, 60), f"API Source: {self.source}", fill="black", font=font)
        font = ImageFont.truetype(find_font("Noto Sans CJK Bold.otf"), 16, encoding="utf-8")
        self._draw_rating(self.img, img_draw, (34, 64), self.player_rating, font)
        font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 20, encoding="utf-8")
        img_draw.text((34, 114), f"PAST ({self.sd_rating})", fill="black", font=font)
        img_draw.text((34, 914), f"NEW ({self.dx_rating})", fill="black", font=font)
        self._draw_best_list(self.img, self.sd_best, self.dx_best)

        font = ImageFont.truetype(find_font("Noto Sans CJK DemiLight.otf"), 10, encoding="utf-8")
        img_draw.text((5, 1285), 'Generated by Teahouse Studios "AkariBot"', "black", font=font)

    def get_dir(self):
        return self.img


async def generate(
    msg: Bot.MessageSession,
    payload: dict | None = None,
    token: Any = None,
    source: str = SOURCE_NAME_DIVING_FISH,
    friend_code: str = "",
    use_cache: bool = True,
) -> Image.Image | None:
    """绘制 B50 成绩图片。

    :param msg: 消息会话。
    :param payload: 水鱼查询参数，包含 `qq` 或 `username`。
    :param token: 该用户的落雪绑定记录。
    :param source: 数据源名称，用于选择对应的数据获取流程。
    :param friend_code: 落雪好友码。查询他人时由调用方提供。
    :param use_cache: 是否读写本机缓存。
    :return: 绘制所得的成绩图片。无数据时返回 None。
    """
    if source == SOURCE_NAME_LXNS:
        resp = await get_record_lx(msg, token, friend_code, use_cache)
    else:
        resp = await get_record(msg, payload, friend_code, use_cache)
    if not resp:
        return None
    sd_best = BestList(35)
    dx_best = BestList(15)
    charts = resp.get("charts", {})
    dx: list[dict] = charts.get("dx", [])
    sd: list[dict] = charts.get("sd", [])
    for c in sd:
        sd_best.push(await ChartInfo.from_json(c))
    for c in dx:
        dx_best.push(await ChartInfo.from_json(c))
    pic = DrawBest(sd_best, dx_best, resp.get("nickname", ""), source).get_dir()
    return pic
