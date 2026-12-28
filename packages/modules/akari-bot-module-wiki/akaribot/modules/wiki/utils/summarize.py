"""Wikitext 离线摘要提取。"""

import re

import orjson
import wikitextparser as wtp

from akaribot.core.api import Logger

# 摘要提取前需要清除的辅助标签（引用来源、图库、代码块等），
# 因为 wikitextparser 的 plain_text() 会保留标签内部文本。
NOISE_TAGS = frozenset(
    {
        "div",
        "gallery",
        "imagemap",
        "maplink",
        "ref",
        "references",
        "score",
        "syntaxhighlight",
        "table",
        "timeline",
    }
)

# 章节标题行，形如 `== 标题 ==` 或 `=== 子标题 ===`。
_HEADING = re.compile(r"^={2,6}.*?={2,6}$")

# MediaWiki 行为开关，例如 `__TOC__`、`__NOTOC__`、`__NOEDITSECTION__`。
# 行为开关仅用于控制页面渲染，plain_text() 会将其原样保留，提取摘要前需要清除。
_BEHAVIOR_SWITCH = re.compile(r"__[A-Z][A-Z_]*__")

# 分类链接与跨语言链接的目标前缀，例如 `Category:`、`分类:`、`de:`、`zh-hans:`。
# 这 2 类链接属于页面元信息，但 plain_text() 会将其还原为链接目标文本。
_HIDDEN_LINK = re.compile(
    r"^\s*:?\s*(?:category|分类|分類|カテゴリ|kategorie|categoría|catégorie|категория"
    r"|[a-z]{2,3}(?:-[a-z0-9-]+)?)\s*:",
    re.I,
)

# 语义属性链接 `[[属性::值]]` 在页面上渲染为其值。值中可能包含嵌套的内外链接，因此允许单层嵌套。
# 将 WikiLink.string 修改为非链接文本会使节点失效，导致 plain_text() 遍历时抛出 AttributeError，
# 因此必须在解析前直接替换文本。
_SEMANTIC_LINK = re.compile(r"\[\[[^\[\]|]*?::((?:[^\[\]]|\[\[[^\[\]]*?\]\]|\[[^\[\]]*?\])*?)\]\]")

# 未被 wikitextparser 识别的扩展标签，例如 Translate 扩展的 `<translate>`。
# 这类标签包裹的是正文本身，仅去除标签并保留内容。
_RESIDUAL_TAG = re.compile(r"</?[a-zA-Z][a-zA-Z0-9_:-]*(?:\s[^>]*?)?/?>")

# 若语法结构未闭合或无法识别，此类标记会残留于输出中。
# 此处直接舍弃对应行，避免在正文缺失时生成包含残缺源码的摘要。
_UNPARSED_MARKUP = re.compile(r"\{\{|\}\}|\{\||\|\}|\[\[|\]\]")

# TemplateData 扩展的标签，其内容为描述模板用法的 JSON。
_TEMPLATEDATA = re.compile(r"<templatedata\s*>(.*?)</templatedata\s*>", re.I | re.S)

# 句末标点包括中英文的句号、问号、叹号。英文标点必须后随空白，避免将小数点与缩写误判定为句末标点。
_SENTENCE_END = r"(.*?(?:!\s|\?\s|\.\s|！|？|。)).*"
# 首句包含左括号时改用该模式，获取右括号之后的句末标点，避免在括号内部截断。
_SENTENCE_END_AFTER_BRACKET = r"(.*?[)}\]>\"\'》】’”」）].*?(?:!\s|\?\s|\.\s|！|？|。)).*"
_OPEN_BRACKET = r"[({\[>\"\'《【‘“「（]"

# 首句短于此长度时追加第二句。“石头（Stone）是在主世界中大量存在的方块。”为 23 个字符，
# 属于应当补充的范围。首句达到或超过此长度的条目仅保留首句。
MIN_FIRST_SENTENCE_LENGTH = 40
MAX_SUMMARY_LENGTH = 250
MAX_SUMMARY_LINES = 5


def _strip_braced(text: str) -> str:
    # 若结构内部存在未配对的花括号，wikitextparser 匹配会产生偏差，使残缺文本混入 plain_text() 输出。
    # 因此在解析前自行扫描，并且仅移除成对结构，防止贪婪匹配截断正文。
    spans = []
    stack = []
    i = 0
    length = len(text)
    while i < length:
        if text.startswith("{{", i):
            stack.append(i)
            i += 2
            continue
        if text.startswith("}}", i):
            if stack:
                start = stack.pop()
                if not stack:  # 最外层构造闭合，移除整段内容。
                    spans.append((start, i + 2))
            i += 2
            continue
        i += 1
    if not spans:
        return text
    out = []
    prev = 0
    for start, end in spans:
        out.append(text[prev:start])
        prev = end
    out.append(text[prev:])
    return "".join(out)


def _normalize_section(title: str) -> str:
    # 章节锚点中的下划线与标题中的空格等价，wikilib 传入的章节名称已将空格替换为下划线。
    return title.strip().replace("_", " ")


def _select_section(parsed: wtp.WikiText, section: str | None):
    sections = parsed.sections
    if not sections:
        return None
    if not section:
        # wikitextparser 的首个章节即引言段，其 title 为 None。
        return sections[0]
    normalized = _normalize_section(section)
    for sec in sections:
        if sec.title is not None and _normalize_section(sec.title) == normalized:
            return sec
    return None


def _templatedata_description(wikitext: str) -> str:
    # 模板文档页的说明通常记录于 `<templatedata>` 的 description 字段中，外层
    # `{{TemplateData|...}}` 会被作为模板剥离，导致无法获取正文。提取的说明仍为 Wikitext，
    # 需要由调用方进一步清理。
    match = _TEMPLATEDATA.search(wikitext)
    if not match:
        return ""
    try:
        data = orjson.loads(match.group(1))
    except orjson.JSONDecodeError:
        # 页面中的 TemplateData 可能无效，解析失败时按照空值处理。
        return ""
    if not isinstance(data, dict):
        return ""
    description = data.get("description")
    return description if isinstance(description, str) else ""


def _extract_section_text(wikitext: str, section: str | None) -> str:
    # 行为开关、模板类构造与语义属性链接必须在解析前以文本处理，因为行为开关缺少对应节点，
    # 模板类构造遇到未配对花括号时会识别失败，直接修改链接节点则会使其失效。
    cleaned = _BEHAVIOR_SWITCH.sub("", wikitext)
    cleaned = _strip_braced(cleaned)
    cleaned = _SEMANTIC_LINK.sub(r"\1", cleaned)
    parsed = wtp.parse(cleaned)
    # 按逆序清除，防止靠前节点置空后使后续节点的 span 发生偏移。
    for tag in reversed(parsed.get_tags()):
        if tag.name in NOISE_TAGS:
            tag.string = ""
    for table in reversed(parsed.get_tables()):
        table.string = ""
    for link in reversed(parsed.wikilinks):
        # 包含展示文本的内容为正文行内链接，plain_text() 能够正确还原。
        if link.text is None and _HIDDEN_LINK.match(link.title):
            link.string = ""

    target = _select_section(parsed, section)
    if target is None:
        return ""
    # 过滤章节标题行与仍包含结构标记的残留行，前者同时覆盖目标章节自身的标题
    # 与其下的子章节标题。
    lines = [
        line.strip()
        for line in _RESIDUAL_TAG.sub("", target.plain_text()).split("\n")
        if line.strip() and not _HEADING.match(line.strip()) and not _UNPARSED_MARKUP.search(line)
    ]
    return "\n".join(lines)


def extract_summary(wikitext: str, section: str | None = None) -> str:
    """离线解析 Wikitext，提取指定章节的正文纯文本。

    :param wikitext: 页面的原始 Wikitext。
    :param section: 章节名称，为 None 时提取引言段。
    :return: 清理后的纯文本。解析失败或未匹配到章节时返回空字符串。
    """
    if not wikitext:
        return ""
    try:
        text = _extract_section_text(wikitext, section)
        if not text and not section:
            # TemplateData 仅作为补充，引言已有正文时以引言为准，指定章节时也不覆盖正文。
            description = _templatedata_description(wikitext)
            if description:
                text = _extract_section_text(description, None)
        return text
    except Exception:
        Logger.exception()
        return ""


def _take_sentence(text: str) -> str | None:
    matched = re.findall(_SENTENCE_END, text, re.S | re.M)
    if not matched:
        return None
    if re.findall(_OPEN_BRACKET, matched[0]):
        after_bracket = re.findall(_SENTENCE_END_AFTER_BRACKET, text, re.S | re.M)
        # 括号未闭合时回退选取首个匹配结果，防止访问空列表抛出 IndexError。
        if after_bracket:
            return after_bracket[0]
    return matched[0]


def truncate_summary(text: str) -> str:
    """将正文截断为摘要。

    :param text: 待截断的正文纯文本。
    :return: 截断后的摘要。
    """
    try:
        desc = "\n".join([line for line in text.split("\n") if line != ""])
        first = _take_sentence(desc)
        if first:
            summary = first
            if len(summary) < MIN_FIRST_SENTENCE_LENGTH:
                # 第二句必须与首句同处一段。句末标点匹配会跨换行，限制在同段内可防止
                # TextExtracts 输出中的章节标题或子章节正文混入摘要。
                remainder = desc[len(first) :].split("\n", 1)[0]
                second = _take_sentence(remainder)
                if second:
                    summary += second
            desc = summary
    except Exception:
        Logger.exception()
        desc = ""
    if desc in ["...", "…"]:
        desc = ""
    ellipsis = False
    if len(desc) > MAX_SUMMARY_LENGTH:
        desc = desc[0:MAX_SUMMARY_LENGTH]
        ellipsis = True
    lines = desc.split("\n")
    if len(lines) > MAX_SUMMARY_LINES:
        lines = lines[0:MAX_SUMMARY_LINES]
        ellipsis = True
    return "\n".join(lines) + ("..." if ellipsis else "")
