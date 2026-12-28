import re

from core.constants.exceptions import AbuseWarning

MAX_QUERY_TITLES = 15


def build_title_query_task(
    titles: str | list | tuple,
    *,
    start_wiki: str,
    interwiki_list: dict[str, str],
    prefix: str = "",
    use_prefix: bool = True,
    dedupe: bool = False,
    max_titles: int | None = None,
    invocations: dict[str, str] | None = None,
) -> dict[str, dict]:
    """把标题按查询站点分组，返回到该站点的查询列表与 interwiki 前缀。"""
    if isinstance(titles, str):
        titles = [titles]
    if dedupe:
        titles = list(dict.fromkeys(titles))
    if max_titles is not None and len(titles) > max_titles:
        raise AbuseWarning("{I18N:tos.message.reason.wiki_abuse}")
    query_task: dict[str, dict] = {start_wiki: {"query": [], "iw_prefix": ""}}
    for raw_title in titles:
        invocation_source = (invocations or {}).get(raw_title)
        title = f"{prefix}{raw_title}" if prefix and use_prefix else raw_title
        if not title:
            continue
        if title[0] == ":":
            if len(title) > 1:
                query_task[start_wiki]["query"].append(title[1:])
                if invocation_source:
                    query_task[start_wiki].setdefault("invocations", {})[title[1:]] = invocation_source
            continue
        matched = False
        match_interwiki = re.match(r"^(.*?):(.*)", title)
        if match_interwiki:
            g1 = match_interwiki.group(1)
            g2 = match_interwiki.group(2)
            if g1 in interwiki_list:
                interwiki_url = interwiki_list[g1]
                if interwiki_url not in query_task:
                    query_task[interwiki_url] = {"query": [], "iw_prefix": g1}
                query_task[interwiki_url]["query"].append(g2)
                if invocation_source:
                    query_task[interwiki_url].setdefault("invocations", {})[g2] = invocation_source
                matched = True
        if not matched:
            query_task[start_wiki]["query"].append(title)
            if invocation_source:
                query_task[start_wiki].setdefault("invocations", {})[title] = invocation_source
    return query_task
