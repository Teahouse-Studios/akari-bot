import re
import time

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import I18NContext, Image, Plain
from core.builtins.types import MessageElement
from core.component import module
from core.utils.http import get_url

API = "https://bd.bangbang93.com/openbmclapi"
TOP_LIMIT = 10

oba = module("oba", desc="{I18N:oba.help.desc}", developers="WorldHim")


def size_convert(value):
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    size = 1024.0
    for _, unit in enumerate(units):
        if (value / size) < 1:
            return f"{value:.2f} {unit}"
        value /= size


async def latest_version():
    try:
        version = await get_url(f"{API}/metric/version", fmt="json")
        resolved = version.get("_resolved", "")
        commit = resolved.split("#")[1][:7] if "#" in resolved else ""
        return f"{version.get('version', '')}@{commit}"
    except Exception:
        return None


def search_cluster(clusterList: dict, key: str, value: str):
    result = []
    regex = re.compile(value, re.IGNORECASE)

    for rank, node in enumerate(clusterList, 1):
        node_name = node.get(key, "")
        if node_name and regex.search(node_name):
            result.append((rank, node))
        elif "sponsor" in node:
            sponsor_name = node.get("sponsor", {}).get(key, "")
            if sponsor_name and regex.search(sponsor_name):
                result.append((rank, node))

    return result


@oba.command("status {{I18N:oba.help.status}}")
async def _(msg: Bot.MessageSession):
    dashboard = await get_url(f"{API}/metric/dashboard", fmt="json")

    current_nodes = dashboard.get("currentNodes")
    load = f"{round(dashboard.get('load') * 100, 2)}%"
    bandwidth = dashboard.get("bandwidth")
    current_bandwidth = round(dashboard.get("currentBandwidth"), 2)
    hits = dashboard.get("hits")
    size = size_convert(dashboard.get("bytes"))
    version = await latest_version()

    msg_chain = MessageChain.assign(
        I18NContext(
            "oba.message.status.detail",
            current_nodes=current_nodes,
            load=load,
            bandwidth=bandwidth,
            current_bandwidth=current_bandwidth,
            hits=hits,
            size=size,
        )
    )
    if version:
        msg_chain.append(I18NContext("oba.message.status.version", version=version))
    msg_chain.append(I18NContext("oba.message.query_time", query_time=msg.format_time(time.time(), timezone=False)))
    await msg.finish(msg_chain)


@oba.command("node [<rank>] {{I18N:oba.help.rank}}")
async def _(msg: Bot.MessageSession, rank: int = 1):
    if rank < 1:
        await msg.finish(I18NContext("oba.message.node.invalid"))
    rank_list = await get_url(f"{API}/metric/rank", fmt="json")
    if rank - 1 >= len(rank_list):
        await msg.finish(I18NContext("oba.message.node.invalid"))
        return
    node = rank_list[rank - 1]
    status = "🟩" if node.get("isEnabled") else "🟥"
    name = node.get("name", "")
    _id = node.get("_id", "")
    metric = node.get("metric", {})
    hits = metric.get("hits", 0)
    size = size_convert(metric.get("bytes", 0))

    msg_chain = MessageChain.assign(
        [Plain(status), I18NContext("oba.message.node", name=name, id=_id, hits=hits, size=size)]
    )
    msg_chain.append(I18NContext("oba.message.query_time", query_time=msg.format_time(time.time(), timezone=False)))

    if "sponsor" not in node:
        await msg.finish(msg_chain)
    else:
        await msg.send_message(msg_chain)

        sponsor = node.get("sponsor")
        name = sponsor.get("name")
        url = sponsor.get("url")
        banner = sponsor.get("banner")

        send_msg = I18NContext("oba.message.sponsor", name=name, url=url)
        try:
            await msg.finish([send_msg, Image(banner)])
        except Exception:
            await msg.finish(send_msg)


@oba.command("top [<rank>] {{I18N:oba.help.top}}")
async def _(msg: Bot.MessageSession, rank: int = 1):
    rank_list = await get_url(f"{API}/metric/rank", fmt="json")
    rank = 1 if rank <= 0 else rank

    node_list: list[MessageElement] = []
    for i in range(rank - 1, min(rank - 1 + TOP_LIMIT, len(rank_list))):
        node = rank_list[i]
        sponsor = node.get("sponsor")
        try:
            sponsor_name = sponsor.get("name", "") if sponsor else str(I18NContext("message.unknown"))
        except AttributeError:
            sponsor_name = str(I18NContext("message.unknown"))

        try:
            status = "🟩" if node.get("isEnabled") else "🟥"
            name = node.get("name", "")
            _id = node.get("_id", "")
            metric = node.get("metric", {})
            hits = metric.get("hits", 0)
            size = size_convert(metric.get("bytes", 0))
            node_list.append(
                Plain(
                    f"{status} | {
                        str(
                            I18NContext(
                                'oba.message.top',
                                rank=i + 1,
                                name=name,
                                id=_id,
                                hits=hits,
                                size=size,
                                sponsor_name=sponsor_name,
                            )
                        )
                    }"
                )
            )
        except KeyError:
            break

    node_list.append(I18NContext("message.collapse", amount=TOP_LIMIT))
    await msg.finish(node_list)


@oba.command("search <keyword> {{I18N:oba.help.search}}")
async def _(msg: Bot.MessageSession, keyword: str):
    rank_list = await get_url(f"{API}/metric/rank", fmt="json")

    match_list = search_cluster(rank_list, "name", keyword)

    node_list: list[MessageElement] = []
    for rank, node in match_list:
        sponsor = node.get("sponsor")
        try:
            sponsor_name = sponsor.get("name", "") if sponsor else str(I18NContext("message.unknown"))
        except AttributeError:
            sponsor_name = str(I18NContext("message.unknown"))

        try:
            status = "🟩" if node.get("isEnabled") else "🟥"
            name = node.get("name", "")
            _id = node.get("_id", "")
            metric = node.get("metric", {})
            hits = metric.get("hits", 0)
            size = size_convert(metric.get("bytes", 0))
            node_list.append(
                Plain(
                    f"{status} | {
                        str(
                            I18NContext(
                                'oba.message.top',
                                rank=rank,
                                name=name,
                                id=_id,
                                hits=hits,
                                size=size,
                                sponsor_name=sponsor_name,
                            )
                        )
                    }"
                )
            )
        except KeyError:
            break

    if node_list:
        if len(node_list) > TOP_LIMIT:
            node_list = node_list[:TOP_LIMIT]
            node_list.append(I18NContext("message.collapse", amount=TOP_LIMIT))
        await msg.finish(node_list)
    else:
        await msg.finish(I18NContext("oba.message.search.not_found"))


@oba.command("sponsor {{I18N:oba.help.sponsor}}")
async def _(msg: Bot.MessageSession):
    sponsor = await get_url(f"{API}/sponsor", fmt="json")
    cluster = await get_url(f"{API}/sponsor/{str(sponsor.get('_id', ''))}", fmt="json")
    name = cluster.get("name", "")
    url = cluster.get("url", "")
    banner = cluster.get("banner")
    send_msg = I18NContext("oba.message.sponsor", name=name, url=url)
    try:
        await msg.finish([send_msg, Image(banner)])
    except Exception:
        await msg.finish(send_msg)
