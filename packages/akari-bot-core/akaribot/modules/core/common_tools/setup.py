from attrs import define
from typing import Annotated

from akaribot.core.api import format_offset, parse_offset
from akaribot.core.builtins.bot import Bot
from akaribot.core.builtins.message.elements import ActionTextElement
from akaribot.core.builtins.message.internal import ActionText, ButtonFrame, I18NContext, Plain
from akaribot.core.builtins.utils import command_prefix
from akaribot.core.component import module
from akaribot.core.config.base import CoreConfig
from akaribot.core.i18n import Locale
from akaribot.core.loader import ModulesManager
from akaribot.core.types import Choice
from akaribot.core.utils.button import arrange_buttons
from akaribot.core.services.cooldown import COMMAND_COOLDOWNS_KEY


setup = module(
    "setup",
    base=True,
    desc="{I18N:core.help.setup.desc}",
    alias={
        "toggle": "setup",
        "prefix": "setup prefix",
        "locale": "setup locale",
        "lang": "setup locale",
        "alias": "setup alias",
    },
)


@setup.command("sign (true|false) {{I18N:core.help.setup.sign}}", required_admin=True, load=CoreConfig.enable_petal)
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    await msg.session_info.target_union_info.edit_target_data("petal_sign", status)
    await msg.finish(I18NContext("core.message.setup.sign.enable" if status else "core.message.setup.sign.disable"))


@setup.command("emote (true|false) {{I18N:core.help.setup.emote}}", required_admin=True, load=CoreConfig.use_emote)
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    await msg.session_info.target_union_info.edit_target_data("use_emote", status)
    await msg.finish(I18NContext("core.message.setup.emote.enable" if status else "core.message.setup.emote.disable"))


@setup.command(
    "cooldown <cd> [-m <module>] {{I18N:core.help.setup.cooldown}}",
    options_desc={"-m": "{I18N:core.help.setup.cooldown.option.m}"},
    required_admin=True,
)
async def _(msg: Bot.MessageSession, cd: str, module: str | None = None):
    target_union_info = msg.session_info.target_union_info

    module_name = None
    if module is not None:
        module_names = ModulesManager.get_module_and_alias_first_words(module)
        if not module_names:
            await msg.finish(I18NContext("core.message.setup.cooldown.command.not_found", module=module))
        module_name = module_names[0]

    existing = target_union_info.target_data.get(COMMAND_COOLDOWNS_KEY)
    overrides = dict(existing) if isinstance(existing, dict) else {}

    if cd in ("0", "off"):
        if module_name is None:
            await target_union_info.edit_target_data("cooldown_time", 0)
            await msg.finish(I18NContext("core.message.setup.cooldown.off"))
        overrides[module_name] = 0
        await target_union_info.edit_target_data(COMMAND_COOLDOWNS_KEY, overrides)
        await msg.finish(I18NContext("core.message.setup.cooldown.command.disable", module=module_name))

    if cd == "reset":
        if module_name is None:
            await target_union_info.edit_target_data(COMMAND_COOLDOWNS_KEY, None)
            await msg.finish(I18NContext("core.message.setup.cooldown.command.reset_all"))
        overrides.pop(module_name, None)
        await target_union_info.edit_target_data(COMMAND_COOLDOWNS_KEY, overrides or None)
        await msg.finish(I18NContext("core.message.setup.cooldown.command.reset", module=module_name))

    try:
        second = int(cd)
    except ValueError:
        await msg.finish(I18NContext("core.message.setup.cooldown.invalid"))
    if second <= 0:
        await msg.finish(I18NContext("core.message.setup.cooldown.invalid"))

    if module_name is None:
        await target_union_info.edit_target_data("cooldown_time", second)
        await msg.finish(I18NContext("core.message.setup.cooldown.success", time=second))

    overrides[module_name] = second
    await target_union_info.edit_target_data(COMMAND_COOLDOWNS_KEY, overrides)
    await msg.finish(I18NContext("core.message.setup.cooldown.command.success", module=module_name, time=second))


@setup.command("invalid-module-prompt (true|false) {{I18N:core.help.setup.invalid-module-prompt}}", required_admin=True)
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    await msg.session_info.target_union_info.edit_target_data("invalid_module_prompt", status)
    await msg.finish(
        I18NContext(
            "core.message.setup.invalid-module-prompt.enable"
            if status
            else "core.message.setup.invalid-module-prompt.disable"
        )
    )


@setup.command("timeoffset <offset> {{I18N:core.help.setup.timeoffset}}", required_admin=True)
async def _(msg: Bot.MessageSession, offset: str):
    if offset.strip().lower() == "reset":
        await msg.session_info.target_union_info.edit_target_data("timezone_offset", None)
        msg.session_info._tz_offset = None
        msg.session_info.timezone_offset = None
        await msg.finish(I18NContext("core.message.setup.timeoffset.reset"))
    parsed = parse_offset(offset)
    if parsed is None:
        await msg.finish(I18NContext("core.message.setup.timeoffset.invalid"))
    value = format_offset(parsed)
    await msg.session_info.target_union_info.edit_target_data("timezone_offset", value)
    msg.session_info._tz_offset = value
    msg.session_info.timezone_offset = parsed
    await msg.finish(I18NContext("core.message.setup.timeoffset.success", offset="" if value == "+0" else value))


# 框架仅支持按平台名称过滤命令，无法按会话能力过滤，此处未设置 `available_for`。
# 若按平台名称过滤，新增声明 `support_markdown_toggle` 的平台会无法使用该命令。
# 以能力标志作为唯一判断依据可避免遗漏，代价是其他平台的帮助列表中也会列出该命令。
@setup.command("markdown (true|false) {{I18N:core.help.setup.markdown}}")
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    if not msg.session_info.support_markdown_toggle:
        await msg.finish(I18NContext("core.message.setup.markdown.unsupported"))
    await msg.session_info.require_sender_union_info().edit_sender_data("use_markdown", status)
    await msg.finish(
        I18NContext("core.message.setup.markdown.enable" if status else "core.message.setup.markdown.disable")
    )


@setup.command("check (true|false) {{I18N:core.help.setup.check}}")
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    await msg.session_info.require_sender_union_info().edit_sender_data("typo_check", status)
    await msg.finish(I18NContext("core.message.setup.check.enable" if status else "core.message.setup.check.disable"))


@setup.command("dark (true|false) {{I18N:core.help.setup.dark}}")
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    await msg.session_info.require_sender_union_info().edit_sender_data("dark_mode", status)
    await msg.finish(I18NContext("core.message.setup.dark.enable" if status else "core.message.setup.dark.disable"))


@setup.command("timezone <offset> {{I18N:core.help.setup.timezone}}")
async def _(msg: Bot.MessageSession, offset: str):
    if offset.strip().lower() == "reset":
        await msg.session_info.require_sender_union_info().edit_sender_data("timezone_offset", None)
        msg.session_info._display_tz_offset = None
        msg.session_info.display_timezone_offset = None
        await msg.finish(I18NContext("core.message.setup.timezone.reset"))
    parsed = parse_offset(offset)
    if parsed is None:
        await msg.finish(I18NContext("core.message.setup.timezone.invalid"))
    value = format_offset(parsed)
    await msg.session_info.require_sender_union_info().edit_sender_data("timezone_offset", value)
    msg.session_info._display_tz_offset = value
    msg.session_info.display_timezone_offset = parsed
    await msg.finish(I18NContext("core.message.setup.timezone.success", offset="" if value == "+0" else value))


@setup.command("typing (true|false) {{I18N:core.help.setup.typing}}")
async def _(msg: Bot.MessageSession, status: Annotated[bool, Choice()]):
    await msg.session_info.require_sender_union_info().edit_sender_data("typing_prompt", status)
    await msg.finish(I18NContext("core.message.setup.typing.enable" if status else "core.message.setup.typing.disable"))


@define
class SettingRow:
    """
    面板中的一行设置。

    各字段均为已翻译的字符串。模块运行于服务端进程，此时会话语言已确定，就地翻译可使渲染阶段仅关注排版。

    配置取值若作为消息元素保留，在充当 :class:`I18NContext` 参数时会被强制转换为字符串字面量
    （参见 ``akaribot/core/builtins/message/chain.py`` 的参数翻译部分）。

    :param label: 设置名称。
    :param value: 当前取值。
    :param action: 交互入口上展示的文案。
    :param command: 不包含前缀的完整命令，尽量携带当前取值，前缀由渲染阶段补充。
    """

    label: str
    value: str
    action: str
    command: str


def _toggle_row(locale: Locale, name_key: str, enabled: bool, command: str, *, choice: bool = True) -> SettingRow:
    name = locale.t(name_key)
    if choice:
        # 开关命令要求明确的目标值，入口直接填入与当前状态相反的值。
        command = f"{command} {'false' if enabled else 'true'}"
    return SettingRow(
        label=name,
        value=locale.t("core.message.setup.list.value.on" if enabled else "core.message.setup.list.value.off"),
        # 入口文案与当前状态相反，已启用时所执行操作为停用。
        action=locale.t("core.message.setup.list.action.off" if enabled else "core.message.setup.list.action.on"),
        command=command,
    )


def build_target_rows(msg: Bot.MessageSession) -> list[SettingRow]:
    """构造场景域的设置行。

    :param msg: 消息会话。
    :return: 设置行列表。
    """
    locale = msg.session_info.locale
    target_union_info = msg.session_info.target_union_info
    target_data = target_union_info.target_data
    muted = bool(target_union_info.muted)
    prefixes = target_data.get("command_prefix") or []
    tz_offset = msg.session_info.tz_label
    cooldown = int(target_data.get("cooldown_time", 0))
    if cooldown > 0:
        cooldown_value = locale.t("core.message.setup.list.value.cooldown", time=cooldown)
        cooldown_command = f"setup cooldown {cooldown}"
    else:
        cooldown_value = locale.t("core.message.setup.list.value.off")
        cooldown_command = "setup cooldown off"
    command_cooldowns = target_data.get(COMMAND_COOLDOWNS_KEY)
    if isinstance(command_cooldowns, dict) and command_cooldowns:
        cooldown_value += locale.t("core.message.setup.list.value.cooldown.overrides", count=len(command_cooldowns))

    rows = [
        SettingRow(
            label=locale.t("core.message.setup.list.item.locale"),
            value=locale.t("language"),
            action=locale.t("core.message.setup.list.action.modify"),
            command=f"setup locale {target_union_info.locale}",
        ),
        _toggle_row(
            locale,
            "core.message.setup.list.item.mute",
            muted,
            "mute",
            choice=False,
        ),
        SettingRow(
            label=locale.t("core.message.setup.list.item.prefix"),
            value=locale.t("message.delimiter").join(prefixes) or locale.t("message.none"),
            action=locale.t("core.message.setup.list.action.add"),
            command="setup prefix add ",
        ),
    ]

    if CoreConfig.enable_petal:
        rows.append(
            _toggle_row(
                locale,
                "core.message.setup.list.item.sign",
                target_data.get("petal_sign", True),
                "setup sign",
            )
        )

    if CoreConfig.use_emote:
        rows.append(
            _toggle_row(
                locale,
                "core.message.setup.list.item.emote",
                msg.session_info.emote_enabled,
                "setup emote",
            )
        )

    rows += [
        SettingRow(
            label=locale.t("core.message.setup.list.item.timeoffset"),
            value=locale.t("core.message.setup.list.value.timeoffset", offset="" if tz_offset == "+0" else tz_offset),
            action=locale.t("core.message.setup.list.action.modify"),
            command=f"setup timeoffset {tz_offset}",
        ),
        SettingRow(
            label=locale.t("core.message.setup.list.item.cooldown"),
            value=cooldown_value,
            action=locale.t("core.message.setup.list.action.modify"),
            command=cooldown_command,
        ),
        _toggle_row(
            locale,
            "core.message.setup.list.item.invalid-module-prompt",
            msg.session_info.invalid_module_prompt_enabled,
            "setup invalid-module-prompt",
        ),
    ]
    return rows


def build_sender_rows(msg: Bot.MessageSession) -> list[SettingRow]:
    """构造个人域的设置行。

    :param msg: 消息会话。
    :return: 设置行列表。
    """
    locale = msg.session_info.locale
    sender_data = msg.session_info.require_sender_union_info().sender_data
    rows = [
        _toggle_row(
            locale,
            "core.message.setup.list.item.typing",
            sender_data.get("typing_prompt", True),
            "setup typing",
        ),
        _toggle_row(
            locale,
            "core.message.setup.list.item.check",
            sender_data.get("typo_check", True),
            "setup check",
        ),
    ]
    if msg.session_info.support_markdown_toggle:
        rows.append(
            _toggle_row(
                locale,
                "core.message.setup.list.item.markdown",
                sender_data.get("use_markdown", True),
                "setup markdown",
            ),
        )
    display_tz = msg.session_info.display_tz_label
    rows.append(
        SettingRow(
            label=locale.t("core.message.setup.list.item.timezone"),
            value=locale.t("core.message.setup.list.value.timeoffset", offset="" if display_tz == "+0" else display_tz),
            action=locale.t("core.message.setup.list.action.modify"),
            command=f"setup timezone {display_tz}",
        )
    )
    rows.append(
        _toggle_row(
            locale,
            "core.message.setup.list.item.theme",
            msg.session_info.dark_mode,
            "setup dark",
        ),
    )
    return rows


def _ends_with_inline_entry(elements: list) -> bool:
    # 适配器会将紧随行内入口之后的文本并入同一行，因此其后的元素需要包含前导换行。
    return bool(elements) and isinstance(elements[-1], ActionTextElement)


def render_rows(
    msg: Bot.MessageSession,
    title_key: str,
    rows: list[SettingRow],
    can_edit: bool,
    after_inline: bool = False,
) -> list:
    """
    将设置行渲染为消息元素。

    每一行都在行尾附加操作文本，点击后即可将命令连同当前取值填入输入框。开关统一置于行内，
    既便于与所属设置行对应，也保持面板呈现一致。

    在不支持操作文本的平台上，操作文本由消息链自动回退至纯文本，模块自身无需额外分支处理。

    换行符的处理随平台而异。在支持操作文本的平台上，操作文本作为独立元素交由适配器处理，
    适配器会将紧随其后的文本合并至上一行（参见 ``akaribot/adapters/qqbot/context.py``）。

    若交由适配器按元素换行，整个面板会合并为一行，因此该路径需要将换行符写入文本自身。
    在回退平台上，操作文本已在消息链阶段并入前一个文本元素，各行各自独立，无需额外写入换行符。

    标题同样以纯文本构建，便于在需要时直接添加前导换行符。

    :param msg: 消息会话。
    :param title_key: 分组标题的多语言键。
    :param rows: 设置行列表。
    :param can_edit: 当前发送者是否可以修改该组设置。
    :param after_inline: 该组之前是否紧接行内入口，为 ``True`` 时标题需要包含前导换行。
    :return: 消息元素列表。
    """
    session_info = msg.session_info
    locale = session_info.locale
    prefix = session_info.prefixes[0]
    manual_newline = can_edit and session_info.support_action_text

    title = locale.t(title_key)
    elements = [Plain(f"\n{title}" if after_inline and session_info.support_action_text else title, disable_joke=True)]
    if not can_edit:
        elements.append(I18NContext("core.message.setup.list.readonly"))

    for row in rows:
        text = locale.t("core.message.setup.list.row", name=row.label, value=row.value)
        # 首行位于纯文本标题之后，后续行若紧接在行内入口之后，需要补充前导换行。
        lead = "\n" if manual_newline and _ends_with_inline_entry(elements) else ""
        # 操作文本无论以元素形式并入还是回退至纯文本，均不会自动补充定界符，此处保留行尾空格。
        # `disable_joke` 不可省略，回退后的命令原文会并入当前元素，避免被文本替换破坏而无法直接复制。
        elements.append(Plain(f"{lead}{text} " if can_edit else f"{lead}{text}", disable_joke=True))
        if can_edit:
            elements.append(ActionText(f"{prefix}{row.command}", show=row.action))
    return elements


def build_jump_buttons(msg: Bot.MessageSession, show_target: bool, show_sender: bool) -> list[tuple[str, str]]:
    """构造切换至另一作用域的按钮。

    :param msg: 消息会话。
    :param show_target: 是否包含场景域设置。
    :param show_sender: 是否包含个人域设置。
    :return: ``(标签, 命令)`` 序列。
    """
    if not msg.session_info.support_button or show_target == show_sender:
        return []
    other = "sender" if show_target else "target"
    return [
        (
            msg.session_info.locale.t(f"core.message.setup.list.button.{other}"),
            f"{command_prefix[0]}setup list {other}",
        )
    ]


@setup.command(
    "list {{I18N:core.help.setup.list}}",
    "list target {{I18N:core.help.setup.list.target}}",
    "list sender {{I18N:core.help.setup.list.sender}}",
)
async def _(msg: Bot.MessageSession):
    show_target = "target" in msg.parsed_msg
    show_sender = "sender" in msg.parsed_msg
    # 省略作用域参数时同时展示场景域与个人域，1 条命令即可完整查看。
    if not show_target and not show_sender:
        show_target = show_sender = True

    # 只读模式展示默认开放，是否具备修改权限通过权限规则判定。
    is_admin = await msg.check_permission()
    elements = []

    if show_target:
        elements += render_rows(msg, "core.message.setup.list.target", build_target_rows(msg), is_admin)
    if show_sender:
        # 场景组末尾如果包含行内入口，个人组的标题会被适配器合并至该行中。
        elements += render_rows(
            msg,
            "core.message.setup.list.sender",
            build_sender_rows(msg),
            True,
            after_inline=_ends_with_inline_entry(elements),
        )

    elements.append(ButtonFrame(arrange_buttons(build_jump_buttons(msg, show_target, show_sender))))
    await msg.finish(elements)
