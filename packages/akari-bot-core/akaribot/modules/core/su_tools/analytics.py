from datetime import timedelta, UTC
from typing import Any, cast

from dateutil.relativedelta import relativedelta
from tortoise.exceptions import DoesNotExist

from akaribot.core.api import FontNotFoundError, core_midnight, find_font
from akaribot.core.builtins.bot import Bot
from akaribot.core.builtins.message.internal import Image, I18NContext, FormattedTime
from akaribot.core.component import module
from akaribot.core.config.base import CoreConfig
from akaribot.core.database.models import AnalyticsData
from akaribot.core.logger import Logger
from akaribot.core.utils.cache import random_cache_path

enable_analytics = CoreConfig.enable_analytics


async def get_first_record():
    try:
        first_record = await AnalyticsData.get(id=1)
        ts = first_record.timestamp.replace(tzinfo=UTC).timestamp()
        return str(FormattedTime(ts, simple=True))
    except DoesNotExist:
        return None
    except Exception:
        Logger.exception()


def _pyplot():
    # `matplotlib` 属于 `image` 可选依赖组，默认不安装。缺少该依赖时，绘图命令直接提示安装。
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    return plt


def _axis_font():
    # `matplotlib` 默认字体缺少中文字形，加载可用 CJK 字体可避免坐标轴中文标签显示为方框。
    try:
        from matplotlib.font_manager import FontProperties

        return FontProperties(fname=str(find_font("Noto Sans CJK DemiLight.otf")))
    except (FontNotFoundError, ImportError, OSError):
        return None


def _axis_label(msg: Bot.MessageSession, key: str, font_prop) -> tuple[str, dict]:
    text = msg.t(key)
    if font_prop is not None:
        return text, {"fontproperties": font_prop}
    if text.isascii():
        return text, {}
    return msg.session_info.locale.with_locale("en_us").t(key), {}


def annotate_points(plt, data_x: list[str], data_y: list[int]) -> None:
    """
    在折线的各数据点上方标注数值，并按需提高 y 轴上限。

    标注按相对数据点的像素偏移放置，独立于坐标轴自动缩放。默认 5% 的上边距无法容纳最高点的标注，
    导致标注超出坐标区。

    绘制后测算标注实际向上占用的像素高度，再据此推算 y 轴上限目标，计算结果与数据量级及图幅大小均无关。

    :param plt: ``matplotlib.pyplot`` 模块。
    :param data_x: 横轴刻度。
    :param data_y: 纵轴数值。
    """
    ax = plt.gca()
    annotations = [
        ax.annotate(str(y), cast(Any, (x, y)), textcoords="offset points", xytext=(0, 10), ha="center")
        for x, y in zip(data_x, data_y)
    ]
    figure = ax.get_figure()
    if figure is None:
        return
    figure.canvas.draw()

    axes_height = ax.get_window_extent().height
    # 标注相对其数据点向上占用的像素高度，额外预留 4 磅间距避免标注紧贴顶部边框。
    headroom = (
        max(
            annotation.get_window_extent().y1 - ax.transData.transform((0, y))[1]
            for annotation, y in zip(annotations, data_y)
        )
        + 4 * figure.dpi / 72
    )
    if headroom >= axes_height:
        return

    bottom, top = ax.get_ylim()
    # 将最高点放置于“坐标区顶端向下 `headroom` 像素”处，取较大值确保仅提高上限。
    needed_top = bottom + (max(data_y) - bottom) * axes_height / (axes_height - headroom)
    ax.set_ylim(bottom, max(top, needed_top))


ana = module("analytics", alias="ana", required_superuser=True, base=True)


@ana.command("{{I18N:core.help.analytics}}")
async def _(msg: Bot.MessageSession):
    if enable_analytics:
        first_record = await get_first_record()
        if not first_record:
            await msg.finish(I18NContext("core.message.analytics.none"))
        get_counts = await AnalyticsData.all().count()

        old = core_midnight()
        new = old + timedelta(days=1)
        get_counts_today = await AnalyticsData.get_count_by_times(new, old)

        await msg.finish(
            I18NContext(
                "core.message.analytics.counts",
                first_record=first_record,
                counts=get_counts,
                counts_today=get_counts_today,
            )
        )
    else:
        await msg.finish(I18NContext("core.message.analytics.disabled"))


@ana.command("days [<module>] {{I18N:core.help.analytics.days}}")
async def _(msg: Bot.MessageSession, module: str | None = None):
    if enable_analytics:
        plt = _pyplot()
        if plt is None:
            await msg.finish(I18NContext("core.message.analytics.missing_matplotlib"))
        first_record = await get_first_record()
        if not first_record:
            await msg.finish(I18NContext("core.message.analytics.none"))
        if not module:
            result = I18NContext("core.message.analytics.days.total", first_record=first_record)
        else:
            result = I18NContext(
                "core.message.analytics.days",
                module=module,
                first_record=first_record,
            )
        data_ = {}
        # 零点在循环外部获取 1 次，避免循环跨越零点时将前后 2 天的边界混合。
        midnight = core_midnight()
        for d in range(30):
            old = midnight - timedelta(days=29 - d)
            new = old + timedelta(days=1)
            get_ = await AnalyticsData.get_count_by_times(new, old, module)
            data_[old.day] = get_
        data_x = []
        data_y = []
        for x in data_:
            data_x.append(str(x))
            data_y.append(data_[x])
        plt.plot(data_x, data_y, "-o")
        plt.plot(data_x[-1], data_y[-1], "-ro")
        font_prop = _axis_font()
        xlabel, xlabel_kwargs = _axis_label(msg, "core.message.analytics.axis.days", font_prop)
        ylabel, ylabel_kwargs = _axis_label(msg, "core.message.analytics.axis.counts", font_prop)
        plt.xlabel(xlabel, **xlabel_kwargs)
        plt.ylabel(ylabel, **ylabel_kwargs)
        plt.tick_params(axis="x", labelrotation=45, which="major", labelsize=10)

        cast(Any, plt.gca().yaxis.get_major_locator()).set_params(integer=True)
        annotate_points(plt, data_x, data_y)
        path = f"{random_cache_path()}.png"
        plt.savefig(path)
        plt.close()
        await msg.finish([result, Image(path)])
    else:
        await msg.finish(I18NContext("core.message.analytics.disabled"))


@ana.command("year [<module>] {{I18N:core.help.analytics.year}}")
async def _(msg: Bot.MessageSession, module: str | None = None):
    if enable_analytics:
        plt = _pyplot()
        if plt is None:
            await msg.finish(I18NContext("core.message.analytics.missing_matplotlib"))
        first_record = await get_first_record()

        if not first_record:
            await msg.finish(I18NContext("core.message.analytics.none"))
        if not module:
            result = I18NContext("core.message.analytics.year.total", first_record=first_record)
        else:
            result = I18NContext(
                "core.message.analytics.year",
                module=module,
                first_record=first_record,
            )
        data_ = {}
        # 当月 1 日在循环外部获取 1 次，避免循环跨越零点时将前后 2 个月的边界混合。
        first_day = core_midnight().replace(day=1)
        for m in range(12):
            old = first_day - relativedelta(months=11 - m)
            new = old + relativedelta(months=1)
            get_ = await AnalyticsData.get_count_by_times(new, old, module)
            data_[old.month] = get_
        data_x = []
        data_y = []
        for x in data_:
            data_x.append(str(x))
            data_y.append(data_[x])
        plt.plot(data_x, data_y, "-o")
        plt.plot(data_x[-1], data_y[-1], "-ro")
        font_prop = _axis_font()
        xlabel, xlabel_kwargs = _axis_label(msg, "core.message.analytics.axis.months", font_prop)
        ylabel, ylabel_kwargs = _axis_label(msg, "core.message.analytics.axis.counts", font_prop)
        plt.xlabel(xlabel, **xlabel_kwargs)
        plt.ylabel(ylabel, **ylabel_kwargs)
        plt.tick_params(axis="x", labelrotation=45, which="major", labelsize=10)

        cast(Any, plt.gca().yaxis.get_major_locator()).set_params(integer=True)
        annotate_points(plt, data_x, data_y)
        path = f"{random_cache_path()}.png"
        plt.savefig(path)
        plt.close()
        await msg.finish([result, Image(path)])
    else:
        await msg.finish(I18NContext("core.message.analytics.disabled"))


@ana.command("modules [<rank>] {{I18N:core.help.analytics.modules}}")
async def _(msg: Bot.MessageSession, rank: int | None = None):
    rank = rank if rank and rank > 0 else 30
    if enable_analytics:
        plt = _pyplot()
        if plt is None:
            await msg.finish(I18NContext("core.message.analytics.missing_matplotlib"))
        try:
            module_counts = await AnalyticsData.get_modules_count()
            top_modules = sorted(module_counts.items(), key=lambda x: x[1], reverse=True)[:rank]

            module_names = [item[0] for item in top_modules]
            module_counts = [item[1] for item in top_modules]
            plt.figure(figsize=(10, max(6, len(module_names) * 0.5)))
            plt.barh(module_names, module_counts, color="skyblue")
            font_prop = _axis_font()
            xlabel, xlabel_kwargs = _axis_label(msg, "core.message.analytics.axis.counts", font_prop)
            ylabel, ylabel_kwargs = _axis_label(msg, "core.message.analytics.axis.modules", font_prop)
            plt.xlabel(xlabel, **xlabel_kwargs)
            plt.ylabel(ylabel, **ylabel_kwargs)
            plt.gca().invert_yaxis()

            for i, v in enumerate(module_counts):
                plt.text(v, i, str(v), color="black", va="center")

            path = f"{random_cache_path()}.png"
            plt.savefig(path, bbox_inches="tight")
            plt.close()

            await msg.finish([Image(path)])
        except AttributeError as e:
            if str(e).find("NoneType") != -1:
                await msg.finish(I18NContext("core.message.analytics.none"))
            else:
                Logger.exception()
    else:
        await msg.finish(I18NContext("core.message.analytics.disabled"))
