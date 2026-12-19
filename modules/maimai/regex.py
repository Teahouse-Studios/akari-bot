import re
from typing import Any

import orjson

from core.builtins.bot import Bot
from core.builtins.message.chain import MessageChain
from core.builtins.message.internal import I18NContext, Plain
from core.component import module
from .libraries.maimaidx_apidata import get_info, search_by_alias
from .libraries.maimaidx_mapping import *
from .libraries.maimaidx_music import TotalList
from .libraries.maimaidx_utils import get_diff, get_grade_info
from .maimaidx import query_alias, query_plate, query_song_score, query_process

total_list = TotalList()


def _matched_groups(msg: Bot.MessageSession) -> tuple[Any, ...]:
    matched = msg.matched_msg
    if isinstance(matched, re.Match):
        return matched.groups()
    if isinstance(matched, tuple):
        return matched
    return ()


mai_regex = module(
    "maimai-regex",
    desc="{I18N:maimai.help.maimai-regex.desc}",
    doc=True,
    recommend_modules=["maimai"],
    alias=["maimai_regex", "mai_regex"],
    developers=["DoroWolf"],
    support_languages=["zh_cn", "zh_tw"],
    regex=True,
)


@mai_regex.regex(r"(.+)\s?是什[么麼]歌", desc="{I18N:maimai.help.maimai-regex.song}")
async def _(msg: Bot.MessageSession):
    name = _matched_groups(msg)[0]
    if name[:2].lower() == "id":
        sid = name[2:]
    else:
        sid_list = await search_by_alias(name)
        if len(sid_list) == 0:
            await msg.finish(I18NContext("maimai.message.music_not_found"))
        elif len(sid_list) > 1:
            msg_chain = MessageChain.assign()
            msg_chain.append(I18NContext("maimai.message.disambiguation"))
            for sid in sorted(sid_list, key=int):
                s = (await total_list.get()).by_id(sid)
                if s:
                    msg_chain.append(Plain(f"{s['id']} - {s['title']}{' (DX)' if s['type'] == 'DX' else ''}"))
            await msg.finish(msg_chain)
        else:
            sid = str(sid_list[0])
    music = (await total_list.get()).by_id(sid)
    if not music:
        await msg.finish(I18NContext("maimai.message.music_not_found"))

    msg_chain = MessageChain.assign()
    if int(sid) > 100000:
        with open(mai_utage_info_path, "rb") as file:
            utage_data = orjson.loads(file.read())
        if utage_data:
            try:
                msg_chain.append(Plain(f"「{utage_data[sid]['comment']}」"))
            except KeyError:
                msg_chain.append(Plain("「Let's party!」"))

        msg_chain.append(
            I18NContext(
                "maimai.message.song",
                artist=music["basic_info"]["artist"],
                genre="宴會場",
                bpm=music["basic_info"]["bpm"],
                version=music["basic_info"]["from"],
                level=music["level"][0],
            )
        )
    else:
        msg_chain.append(
            I18NContext(
                "maimai.message.song",
                artist=music["basic_info"]["artist"],
                genre=genre_i18n_mapping.get(music["basic_info"]["genre"], music["basic_info"]["genre"]),
                bpm=music["basic_info"]["bpm"],
                version=version_fixup_mapping.get(music["basic_info"]["from"], music["basic_info"]["from"]),
                level="/".join((str(ds) for ds in music["ds"])),
            )
        )

    await msg.finish(await get_info(music, msg_chain))


@mai_regex.regex(r"(?:id)?(\d+)\s?有什(?:么别|麼別)[名称稱]", flags=re.I, desc="{I18N:maimai.help.maimai-regex.alias}")
async def _(msg: Bot.MessageSession):
    sid = _matched_groups(msg)[0]
    await query_alias(msg, sid)


@mai_regex.regex(r"(.+)\s?有什[么麼]分", desc="{I18N:maimai.help.maimai-regex.score}")
async def _(msg: Bot.MessageSession):
    songname = _matched_groups(msg)[0]
    await query_song_score(msg, songname)


@mai_regex.regex(r"(\d+\+?)\s?([a-zA-Z]+\+?)\s?[进進]度", desc="{I18N:maimai.help.maimai-regex.process}")
async def _(msg: Bot.MessageSession):
    level = _matched_groups(msg)[0]
    goal = _matched_groups(msg)[1]
    await query_process(msg, level, goal, get_list=False)


@mai_regex.regex(r"(\d+\+?)\s?([a-zA-Z]+\+?)\s?完成表", desc="{I18N:maimai.help.maimai-regex.process.list}")
async def _(msg: Bot.MessageSession):
    level = _matched_groups(msg)[0]
    goal = _matched_groups(msg)[1]
    await query_process(msg, level, goal, get_list=True)


@mai_regex.regex(r"(.?)([極极将將舞神者]舞?)[进進]度", desc="{I18N:maimai.help.maimai-regex.plate}")
async def _(msg: Bot.MessageSession):
    version = _matched_groups(msg)[0]
    goal = _matched_groups(msg)[1]
    if version and goal:
        plate = version + goal
        await query_plate(msg, plate, get_list=False)


@mai_regex.regex(r"(.?)([極极将將舞神者]舞?)完成表", desc="{I18N:maimai.help.maimai-regex.plate.list}")
async def _(msg: Bot.MessageSession):
    version = _matched_groups(msg)[0]
    goal = _matched_groups(msg)[1]
    if version and goal:
        plate = version + goal
        await query_plate(msg, plate, get_list=True)


@mai_regex.regex(
    r"(?:随个|隨個)\s?((?:dx|DX|sd|SD|标准|標準)\s?)?([绿綠黄黃红紅紫白]?)\s?([0-9]+\+?)",
    desc="{I18N:maimai.help.maimai-regex.random}",
)
async def _(msg: Bot.MessageSession):
    res = _matched_groups(msg)
    if res:
        try:
            if res[0] in ["dx", "DX"]:
                tp = ["DX"]
            elif res[0] in ["sd", "SD", "标准", "標準"]:
                tp = ["SD"]
            else:
                tp = ["SD", "DX"]
            level = res[2]
            if res[1] == "":
                music_data = (await total_list.get()).filter(level=level, type=tp)
            else:
                music_data = (await total_list.get()).filter(level=level, diff=[get_diff(res[1])], type=tp)
            if len(music_data) == 0:
                await msg.finish(I18NContext("maimai.message.music_not_found"))
            else:
                music = music_data.random()
                diffs = MessageChain.assign(Plain(f"{'/'.join(str(ds) for ds in music.ds)}"))
                await msg.finish(await get_info(music, diffs))
        except ValueError:
            await msg.finish(I18NContext("maimai.message.random.failed"))


@mai_regex.regex(r"(.+)\s?段位(?:[认認]定)?列?表", desc="{I18N:maimai.help.maimai-regex.grade}")
async def _(msg: Bot.MessageSession):
    grade = _matched_groups(msg)[0]
    await get_grade_info(msg, grade)
