from attrs import define

from core.builtins.bot import Bot
from core.builtins.message.elements import ActionTextElement
from core.builtins.message.internal import ActionText, ButtonFrame, I18NContext, Plain
from core.builtins.utils import command_prefix
from core.component import module
from core.config.core import CoreConfig
from core.i18n import Locale
from core.loader import ModulesManager
from core.utils.button import arrange_buttons
from core.utils.cooldown import COMMAND_COOLDOWNS_KEY
from core.utils.timezone import format_offset, parse_offset

setup = module(
    "setup",
    base=True,
    desc="{I18N:core.help.setup.desc}",
    doc=True,
    alias={
        "toggle": "setup",
        "prefix": "setup prefix",
        "locale": "setup locale",
        "lang": "setup locale",
        "alias": "setup alias",
    },
)


@setup.command("sign {{I18N:core.help.setup.sign}}", required_admin=True, load=CoreConfig.enable_petal)
async def _(msg: Bot.MessageSession):
    if not msg.session_info.target_union_info.target_data.get("petal_sign", True):
        await msg.session_info.target_union_info.edit_target_data("petal_sign", True)
        await msg.finish(I18NContext("core.message.setup.sign.enable"))
    else:
        await msg.session_info.target_union_info.edit_target_data("petal_sign", False)
        await msg.finish(I18NContext("core.message.setup.sign.disable"))


@setup.command("emote {{I18N:core.help.setup.emote}}", required_admin=True, load=CoreConfig.use_emote)
async def _(msg: Bot.MessageSession):
    enabled = msg.session_info.emote_enabled
    await msg.session_info.target_union_info.edit_target_data("use_emote", not enabled)
    await msg.finish(
        I18NContext("core.message.setup.emote.enable" if not enabled else "core.message.setup.emote.disable")
    )


@setup.command(
    "cooldown [<option>] [-m <module>] {{I18N:core.help.setup.cooldown}}",
    options_desc={"-m": "{I18N:core.help.setup.cooldown.option.m}"},
    required_admin=True,
)
async def _(msg: Bot.MessageSession, option: str | None = None, module: str | None = None):
    target_union_info = msg.session_info.target_union_info
    action = option.lower() if option is not None else None
    if action is None:
        await msg.finish(I18NContext("core.message.setup.cooldown.missing"))

    module_name = None
    if module is not None:
        module_names = ModulesManager.get_module_and_alias_first_words(module)
        if not module_names:
            await msg.finish(I18NContext("core.message.setup.cooldown.command.not_found", module=module))
        module_name = module_names[0]

    existing = target_union_info.target_data.get(COMMAND_COOLDOWNS_KEY)
    overrides = dict(existing) if isinstance(existing, dict) else {}

    if action == "off":
        if module_name is None:
            await target_union_info.edit_target_data("cooldown_time", 0)
            await msg.finish(I18NContext("core.message.setup.cooldown.off"))
        overrides[module_name] = 0
        await target_union_info.edit_target_data(COMMAND_COOLDOWNS_KEY, overrides)
        await msg.finish(I18NContext("core.message.setup.cooldown.command.disable", module=module_name))

    if action == "reset":
        if module_name is None:
            await target_union_info.edit_target_data(COMMAND_COOLDOWNS_KEY, None)
            await msg.finish(I18NContext("core.message.setup.cooldown.command.reset_all"))
        overrides.pop(module_name, None)
        await target_union_info.edit_target_data(COMMAND_COOLDOWNS_KEY, overrides or None)
        await msg.finish(I18NContext("core.message.setup.cooldown.command.reset", module=module_name))

    try:
        second = int(action)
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


@setup.command("invalid-module-prompt {{I18N:core.help.setup.invalid-module-prompt}}", required_admin=True)
async def _(msg: Bot.MessageSession):
    if not msg.session_info.invalid_module_prompt_enabled:
        await msg.session_info.target_union_info.edit_target_data("invalid_module_prompt", True)
        await msg.finish(I18NContext("core.message.setup.invalid-module-prompt.enable"))
    else:
        await msg.session_info.target_union_info.edit_target_data("invalid_module_prompt", False)
        await msg.finish(I18NContext("core.message.setup.invalid-module-prompt.disable"))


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


# 不加 available_for：框架只能按平台名过滤命令，无法按会话特性过滤。若改用平台名，
# 将来其他平台声明了 support_markdown_toggle，面板会出现「有此行、命令却不可用」的死行。
# 以能力标志作唯一判据可避免该情形，代价是其他平台的帮助列表中仍会列出这条命令。
@setup.command("markdown {{I18N:core.help.setup.markdown}}")
async def _(msg: Bot.MessageSession):
    if not msg.session_info.support_markdown_toggle:
        await msg.finish(I18NContext("core.message.setup.markdown.unsupported"))
    if not msg.session_info.sender_union_info.sender_data.get("use_markdown", True):
        await msg.session_info.sender_union_info.edit_sender_data("use_markdown", True)
        await msg.finish(I18NContext("core.message.setup.markdown.enable"))
    else:
        await msg.session_info.sender_union_info.edit_sender_data("use_markdown", False)
        await msg.finish(I18NContext("core.message.setup.markdown.disable"))


@setup.command("check {{I18N:core.help.setup.check}}")
async def _(msg: Bot.MessageSession):
    if not msg.session_info.sender_union_info.sender_data.get("typo_check", True):
        await msg.session_info.sender_union_info.edit_sender_data("typo_check", True)
        await msg.finish(I18NContext("core.message.setup.check.enable"))
    else:
        await msg.session_info.sender_union_info.edit_sender_data("typo_check", False)
        await msg.finish(I18NContext("core.message.setup.check.disable"))


@setup.command("dark {{I18N:core.help.setup.dark}}")
async def _(msg: Bot.MessageSession):
    if msg.session_info.dark_mode:
        await msg.session_info.sender_union_info.edit_sender_data("dark_mode", False)
        await msg.finish(I18NContext("core.message.setup.dark.disable"))
    await msg.session_info.sender_union_info.edit_sender_data("dark_mode", True)
    await msg.finish(I18NContext("core.message.setup.dark.enable"))


@setup.command("timezone <offset> {{I18N:core.help.setup.timezone}}")
async def _(msg: Bot.MessageSession, offset: str):
    if offset.strip().lower() == "reset":
        await msg.session_info.sender_union_info.edit_sender_data("timezone_offset", None)
        msg.session_info._display_tz_offset = None
        msg.session_info.display_timezone_offset = None
        await msg.finish(I18NContext("core.message.setup.timezone.reset"))
    parsed = parse_offset(offset)
    if parsed is None:
        await msg.finish(I18NContext("core.message.setup.timezone.invalid"))
    value = format_offset(parsed)
    await msg.session_info.sender_union_info.edit_sender_data("timezone_offset", value)
    msg.session_info._display_tz_offset = value
    msg.session_info.display_timezone_offset = parsed
    await msg.finish(I18NContext("core.message.setup.timezone.success", offset="" if value == "+0" else value))


@setup.command("typing {{I18N:core.help.setup.typing}}")
async def _(msg: Bot.MessageSession):
    if not msg.session_info.sender_union_info.sender_data.get("typing_prompt", True):
        await msg.session_info.sender_union_info.edit_sender_data("typing_prompt", True)
        await msg.finish(I18NContext("core.message.setup.typing.enable"))
    else:
        await msg.session_info.sender_union_info.edit_sender_data("typing_prompt", False)
        await msg.finish(I18NContext("core.message.setup.typing.disable"))


@define
class SettingRow:
    label: str
    value: str
    action: str
    command: str


def _toggle_row(locale: Locale, name_key: str, enabled: bool, command: str) -> SettingRow:
    name = locale.t(name_key)
    return SettingRow(
        label=name,
        value=locale.t("core.message.setup.list.value.on" if enabled else "core.message.setup.list.value.off"),
        # 入口文案取当前状态之反：已开启时能做的是关闭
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
    sender_data = msg.session_info.sender_union_info.sender_data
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
    return bool(elements) and isinstance(elements[-1], ActionTextElement)


def render_rows(
    msg: Bot.MessageSession,
    title_key: str,
    rows: list[SettingRow],
    can_edit: bool,
    after_inline: bool = False,
) -> list:
    """将设置行渲染为消息元素。

    :param msg: 消息会话。
    :param title_key: 分组标题的多语言键。
    :param rows: 设置行列表。
    :param can_edit: 当前用户是否可以修改这一组设置。
    :param after_inline: 本组之前是否紧跟着一个行内入口，为真时标题须自带换行。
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
        # 首行紧随标题，标题不是行内入口，不会被并行；其后各行才需要自带换行
        lead = "\n" if manual_newline and _ends_with_inline_entry(elements) else ""
        # 行尾空格：指令操作无论以元素形态并入还是降级为纯文本，都不会自行补分隔符。
        # disable_joke 亦不可省：降级后的命令原文会并入本元素，被替换后就无法照抄了。
        elements.append(Plain(f"{lead}{text} " if can_edit else f"{lead}{text}", disable_joke=True))
        if can_edit:
            elements.append(ActionText(f"{prefix}{row.command}", show=row.action))
    return elements


def build_jump_buttons(msg: Bot.MessageSession, show_target: bool, show_sender: bool) -> list[tuple[str, str]]:
    """构造跳往另一个域的按钮。

    :param msg: 消息会话。
    :param show_target: 本次是否列出了场景域。
    :param show_sender: 本次是否列出了个人域。
    :return: （标签, 命令）序列。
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
    # 不指定域时两域同列，一条命令即可看全
    if not show_target and not show_sender:
        show_target = show_sender = True

    # 只读展示对所有人开放，能否修改才看权限
    is_admin = await msg.check_permission()
    elements = []

    if show_target:
        elements += render_rows(msg, "core.message.setup.list.target", build_target_rows(msg), is_admin)
    if show_sender:
        # 场景组末尾若留有行内入口，个人组的标题会被适配器并入那一行
        elements += render_rows(
            msg,
            "core.message.setup.list.sender",
            build_sender_rows(msg),
            True,
            after_inline=_ends_with_inline_entry(elements),
        )

    elements.append(ButtonFrame(arrange_buttons(build_jump_buttons(msg, show_target, show_sender))))
    await msg.finish(elements)
