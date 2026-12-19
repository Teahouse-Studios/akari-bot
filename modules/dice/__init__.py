from typing import Annotated

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.component import module
from core.types import Choice
from .process import process_expression

dice = module(
    "dice",
    alias=["rd", "roll"],
    developers=["Light-Beacon", "DoroWolf"],
    desc="{I18N:dice.help.desc}",
    doc=True,
)


@dice.command()
async def _(msg: Bot.MessageSession):
    await msg.finish(await process_expression(msg, "D", None))


@dice.command("<dices> [<dc>] {{I18N:dice.help}}")
async def _(msg: Bot.MessageSession, dices: str, dc: int | None = None):
    await msg.finish(await process_expression(msg, dices, dc))


@dice.command("set <sides> {{I18N:dice.help.set}}", required_admin=True)
async def _(msg: Bot.MessageSession, sides: int):
    if sides > 1:
        try:
            await msg.session_info.target_union_info.edit_target_data("dice_default_sides", sides)
        except TypeError:
            await msg.finish(I18NContext("dice.message.error.value.sides.invalid"))
        await msg.finish(I18NContext("dice.message.set.success", sides=sides))
    elif sides == 0:
        await msg.session_info.target_union_info.edit_target_data("dice_default_sides", None)
        await msg.finish(I18NContext("dice.message.set.clear"))
    else:
        await msg.finish(I18NContext("dice.message.error.value.sides.invalid"))


@dice.command("rule (forward|reverse) {{I18N:dice.help.rule}}", required_admin=True)
async def _(msg: Bot.MessageSession, status: Annotated[str, Choice()]):
    target = msg.session_info.target_union_info
    if status == "reverse":
        await target.edit_target_data("dice_dc_reversed", True)
        await msg.finish(I18NContext("dice.message.rule.reverse"))
    await target.edit_target_data("dice_dc_reversed", False)
    await msg.finish(I18NContext("dice.message.rule.forward"))
