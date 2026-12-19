import asyncio
import re
from typing import Annotated

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext
from core.component import module
from core.types import Param
from core.utils.dirty_check import check
from .server import query_java_server, query_bedrock_server

s = module(
    "mcserver",
    alias="server",
    developers=["_LittleC_", "OasisAkari", "DoroWolf"],
    doc=True,
)


@s.command(
    "<address:port> [-r] [-p] {{I18N:server.help}}",
    options_desc={"-r": "{I18N:server.help.option.r}", "-p": "{I18N:server.help.option.p}"},
)
async def _(
    msg: Bot.MessageSession,
    server_address: Annotated[str, Param("<address:port>")],
    raw: Annotated[bool, Param("-r")] = False,
    showplayer: Annotated[bool, Param("-p")] = False,
):
    if check_local_address(server_address):
        await msg.finish(I18NContext("server.message.local_address"))

    java_task = asyncio.create_task(query_java_server(server_address, raw, showplayer))
    bedrock_task = asyncio.create_task(query_bedrock_server(server_address, raw))

    sent = False
    for coro in asyncio.as_completed([java_task, bedrock_task]):
        result = await coro
        if result:
            checked = await check(result.split("\n"), session=msg)
            content = "\n".join(x["content"] for x in checked)
            await msg.send_message(content.strip())
            sent = True

    if not sent:
        await msg.finish(I18NContext("server.message.not_found"))


def check_local_address(server_address):
    if "localhost" in server_address.lower():
        return True

    match_serip = re.match(r"(.*?)\.(.*?)\.(.*?)\.(.*?)", server_address)
    if match_serip:
        if match_serip.group(1) == "192":
            if match_serip.group(2) == "168":
                return True
        if match_serip.group(1) == "172":
            if 16 <= int(match_serip.group(2)) <= 31:
                return True
        if match_serip.group(1) == "10":
            if 0 <= int(match_serip.group(2)) <= 255:
                return True
        if match_serip.group(1) == "127":
            return True
        if match_serip.group(1) == "0":
            if match_serip.group(2) == "0":
                if match_serip.group(3) == "0":
                    return True
    return False
