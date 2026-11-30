from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from .gdk import complete_gdk_device_code, login_gdk_device_code, logout_gdk
from core.component import module
from .mcv import mcjv, mcbv

m = module(
    "mcv",
    developers=["OasisAkari", "Dianliang233"],
    alias={
        "mcbv": "mcv mcbv",
        "mcev": "mcv mcev",
    },
    doc=True,
)


@m.command("{{I18N:mcv.help.mcv}}")
async def _(msg: Bot.MessageSession):
    await msg.finish(await mcjv(msg))


@m.command("gdk login {{I18N:mcv.help.gdk-login}}", required_superuser=True, parallel=True)
async def _(msg: Bot.MessageSession):
    if not msg.session_info.is_private:
        await msg.finish(I18NContext("mcv.message.gdk-login.private-only"))
    login = await login_gdk_device_code()
    if not login:
        await msg.finish(I18NContext("mcv.message.gdk-login.failed"))
    user_code, verification_uri, expires_in, device_code = login
    await msg.send_message(
        I18NContext("mcv.message.gdk-login.pending", code=user_code, url=verification_uri, expires=expires_in),
        quote=False,
    )
    if await complete_gdk_device_code(device_code, expires_in):
        await msg.finish(I18NContext("mcv.message.gdk-login.success"))
    await msg.finish(I18NContext("mcv.message.gdk-login.failed"))


@m.command("gdk logout {{I18N:mcv.help.gdk-logout}}", required_superuser=True, parallel=True)
async def _(msg: Bot.MessageSession):
    if not msg.session_info.is_private:
        await msg.finish(I18NContext("mcv.message.gdk-login.private-only"))
    await logout_gdk()
    await msg.finish(I18NContext("mcv.message.gdk-logout.success"))


@m.command("mcbv {{I18N:mcv.help.mcbv}}")
async def _(msg: Bot.MessageSession):
    await msg.finish(await mcbv(msg))


# @m.command("mcev {{I18N:mcv.help.mcev}}")
# async def mcev_loader(msg: Bot.MessageSession):
#     await msg.finish(await mcev(msg))
