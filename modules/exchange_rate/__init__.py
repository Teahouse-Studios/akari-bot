import re
import time

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.component import module
from modules.exchange_rate.config import ExchangeRateConfig
from core.constants.exceptions import ConfigValueError
from core.utils.func import is_float
from core.utils.http import get_url

api_key = ExchangeRateConfig.exchange_rate_api_key

excr = module(
    "exchange-rate",
    desc="{I18N:exchange_rate.help.desc}",
    doc=True,
    alias=["exchange_rate", "exchangerate", "exchange", "excr"],
    developers=["DoroWolf"],
    regex=True,
)


@excr.command("<base> <target> {{I18N:exchange_rate.help}}")
async def _(msg: Bot.MessageSession, base: str, target: str):
    base = base.upper()
    target = target.upper()

    amount = base[:-3]
    base_currency = base[-3:]

    if not api_key:
        raise ConfigValueError("{I18N:error.config.secret.not_found}")

    try:
        amount = amount if amount else 1
        if float(amount) <= 0:
            await msg.finish(I18NContext("exchange_rate.message.invalid.non_positive"))
    except ValueError:
        await msg.finish(I18NContext("exchange_rate.message.invalid.non_digital"))
    await exchange(msg, base_currency, target, amount)


async def exchange(msg: Bot.MessageSession, base_currency, target_currency, amount):
    url = f"https://v6.exchangerate-api.com/v6/{api_key}/codes"
    data = await get_url(url, 200, fmt="json")
    if not data or data.get("result") != "success":
        await msg.finish(I18NContext("exchange_rate.message.invalid.unit", unit=base_currency))
        return
    supported_currencies = data.get("supported_codes", [])
    unsupported_currencies = []
    for currencie_names in supported_currencies:
        if base_currency in currencie_names:
            break
    else:
        unsupported_currencies.append(base_currency)
    for currencie_names in supported_currencies:
        if target_currency in currencie_names:
            break
    else:
        unsupported_currencies.append(target_currency)
    if unsupported_currencies:
        await msg.finish(I18NContext("exchange_rate.message.invalid.unit", unit=", ".join(unsupported_currencies)))

    url = f"https://v6.exchangerate-api.com/v6/{api_key}/pair/{base_currency}/{target_currency}/{amount}"
    data = await get_url(url, 200, fmt="json")
    time_ = msg.format_time(time.time(), time=False, timezone=False)
    if data and data.get("result") == "success":
        exchange_rate = data.get("conversion_result", 0)
        await msg.finish(
            I18NContext(
                "exchange_rate.message",
                amount=float(amount),
                base=base_currency,
                exchange_rate=exchange_rate,
                target=target_currency,
                time=time_,
            )
        )


@excr.regex(
    r"(\d+(?:\.\d+)?)?\s?([a-zA-Z]{3})\s?[兑换兌換]\s?([a-zA-Z]{3})",
    mode="M",
    flags=re.I,
    desc="{I18N:exchange_rate.help.regex.desc}",
)
async def _(msg: Bot.MessageSession):
    matched_msg = msg.matched_msg
    if not isinstance(matched_msg, re.Match):
        return
    amount = matched_msg.group(1) if matched_msg.group(1) and is_float(matched_msg.group(1)) else 1
    base = matched_msg.group(2).upper()
    target = matched_msg.group(3).upper()
    if base != target:
        await exchange(msg, base, target, amount)
