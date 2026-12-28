"""模块公开 API 的实现模块。

公开接口模块将模块可依赖的接口与内部实现位置分开。模块包仅导入 ``akaribot.core.api``，其导入路径不受 core 内部模块移动或重命名的影响。

全部公开导出清单集中在该模块，由 ``akaribot/core/api/__init__.py`` 负责转发。

所有导出名称均记录在 ``LAZY_MODULES`` 中，运行时仅由 ``__getattr__`` 在首次访问时按需导入并缓存。``__all__`` 与 ``LAZY_MODULES`` 保持一致。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

# 公开接口导出的全部名称，新增导出需要同时更新 `__all__` 与 `LAZY_MODULES`。
__all__ = [
    "AbuseWarning",
    "ActionText",
    "ActionTextElement",
    "Alive",
    "AnalyticsData",
    "AndTrigger",
    "ArgumentPattern",
    "Audio",
    "AudioElement",
    "BaseConfig",
    "BaseElement",
    "Bind",
    "Bot",
    "Button",
    "ButtonElement",
    "ButtonFrame",
    "ButtonFrameElement",
    "Card",
    "ButtonPayload",
    "ButtonPermission",
    "ButtonRows",
    "CardElement",
    "CFGManager",
    "Chainable",
    "Choice",
    "CommandMeta",
    "CommandParser",
    "ConfigValueError",
    "CoolDown",
    "CoreConfig",
    "CoreSecretConfig",
    "CronTrigger",
    "DBModel",
    "DateTrigger",
    "ElementScreenshotOptions",
    "Embed",
    "EmbedElement",
    "EmbedField",
    "EmbedFieldElement",
    "EventInfo",
    "ExecutionLockList",
    "ExpiringTempDict",
    "Features",
    "ExternalException",
    "FetchedMessageSession",
    "FinishedSession",
    "FontNotFoundError",
    "FormattedTime",
    "FormattedTimeElement",
    "GAME_EXPIRED",
    "GlobalURLAllowlist",
    "GlobalURLBlocklist",
    "Handled",
    "HookPoint",
    "I18NContext",
    "I18NContextElement",
    "I18NMessageChain",
    "Image",
    "ImageElement",
    "ImageTable",
    "Info",
    "InlineMention",
    "IntervalTrigger",
    "InvalidHelpDocTypeError",
    "JobQueuesTable",
    "LegacyScreenshotOptions",
    "Locale",
    "Logger",
    "MaliciousLoginRecords",
    "Markdown",
    "MarkdownElement",
    "Mention",
    "MentionElement",
    "MessageChain",
    "MessageElement",
    "MessageNodes",
    "MessageSession",
    "MigrationContext",
    "Module",
    "ModuleRuntimeManager",
    "ModuleStatus",
    "ModulesManager",
    "NoReportException",
    "OrTrigger",
    "PageScreenshotOptions",
    "Param",
    "Plain",
    "PlainElement",
    "PlatformMessageChain",
    "PlayState",
    "PrivateIPBlockedError",
    "platform_name_of",
    "RETIRED_SOURCES",
    "RETIRED_TARGETS",
    "Random",
    "Raw",
    "RawElement",
    "RawOptions",
    "RecoveryProposal",
    "ReplaceElementScreenshotOptions",
    "RpcError",
    "Secret",
    "SectionScreenshotOptions",
    "SecureRandom",
    "SendMessageFailed",
    "SenderUnionBind",
    "SenderUnionInfo",
    "StoredData",
    "ServerAPI",
    "SessionContextUnavailable",
    "SessionFinished",
    "SessionInfo",
    "SessionTaskManager",
    "SourceOptions",
    "Stop",
    "StopScope",
    "TargetUnionBind",
    "TargetUnionInfo",
    "Template",
    "TestException",
    "TokenBucket",
    "UNION_SCOPE_SENDER",
    "UNION_SCOPE_TARGET",
    "URLElement",
    "URLRule",
    "URLRuleError",
    "UnfriendlyActionRecords",
    "UnionDeleteBlocked",
    "Url",
    "Video",
    "VideoElement",
    "WaitCancelException",
    "arrange_buttons",
    "attach_public_ip_guard",
    "build_button_rows",
    "cache_path",
    "cb64imglst",
    "check",
    "check_bool",
    "check_web_render_status",
    "chunk_list",
    "close_web_render",
    "collect_locale_paths",
    "command_prefix",
    "config_filename",
    "confirm_command",
    "confirm_command_default",
    "find_brand_asset",
    "confirm_prompt_key",
    "contain_badwords",
    "converter",
    "core_midnight",
    "core_now",
    "core_offset",
    "core_offset_text",
    "core_today",
    "core_tz",
    "cost_petal",
    "delete_url",
    "dev_mode",
    "dirty_check_enabled",
    "download",
    "enqueue_notice",
    "escape_special_char",
    "escape_table_cell",
    "evaluate_url_policy",
    "fetch_module_db",
    "find_font",
    "format_offset",
    "format_table_code",
    "gained_petal",
    "get_available_locales",
    "get_fontsize",
    "get_message_chain",
    "get_model_fields",
    "get_model_names",
    "get_stored_list",
    "email_report_enabled",
    "get_url",
    "image_table_render",
    "init_web_render",
    "is_float",
    "is_int",
    "is_merge_route_allowed",
    "is_module_allowed_when_retired",
    "is_restart_requested",
    "is_retired_client",
    "is_retired_target",
    "iter_at_code",
    "lang_list",
    "lost_petal",
    "markdown_to_plain_text",
    "match_kecode",
    "matrix_homeserver_default",
    "matrix_user_default",
    "module",
    "msgchain2image",
    "normalize_button_click_limit",
    "on_bot_config",
    "on_module_config",
    "package_assets",
    "package_data",
    "parse_argv",
    "parse_offset",
    "parse_template",
    "patch_url",
    "post_url",
    "private_ip_check",
    "proxy",
    "put_url",
    "qq_host_default",
    "random_cache_path",
    "render_at_code",
    "request_url",
    "resolve_table_columns",
    "restart",
    "rickroll",
    "run_sys_command",
    "send_report",
    "send_email",
    "reset_petals_if_due",
    "should_yield_channel",
    "sign_get_petal",
    "split_command",
    "ssl_verify",
    "svg_render",
    "templates_to_str",
    "truncate_text",
    "union_mutation",
    "update_stored_list",
    "url_pattern",
    "web_render",
    "weblate_lang_codes",
    "wiki_allowlist_url_default",
    "wrap_sender_id",
]

if TYPE_CHECKING:
    # 独立于配置系统的符号，CLI 与发现层在配置就绪之前即可使用。
    from akaribot.core.builtins.message.mention import InlineMention, iter_at_code, render_at_code, wrap_sender_id
    from akaribot.core.builtins.parser.args import (
        ArgumentPattern,
        Template,
        parse_argv,
        parse_template,
        templates_to_str,
    )
    from akaribot.core.constants import config_filename, dev_mode
    from akaribot.core.constants.path import cache_path
    from akaribot.core.registry import package_assets, package_data
    from akaribot.core.constants.default import (
        confirm_command_default,
        lang_list,
        matrix_homeserver_default,
        matrix_user_default,
        qq_host_default,
        weblate_lang_codes,
        wiki_allowlist_url_default,
    )
    from akaribot.core.constants.exceptions import (
        AbuseWarning,
        ConfigValueError,
        ExternalException,
        InvalidHelpDocTypeError,
        NoReportException,
        SendMessageFailed,
        SessionContextUnavailable,
        SessionFinished,
        TestException,
        WaitCancelException,
    )
    from akaribot.core.constants.info import Info, Secret
    from akaribot.core.i18n import Locale, collect_locale_paths, get_available_locales
    from akaribot.core.queue.errors import RpcError
    from akaribot.core.utils.bash import run_sys_command
    from akaribot.core.utils.cache import random_cache_path
    from akaribot.core.utils.container import ExpiringTempDict, TokenBucket
    from akaribot.core.utils.func import chunk_list, is_float, is_int, truncate_text
    from akaribot.core.utils.table import escape_table_cell, format_table_code, resolve_table_columns
    from akaribot.core.utils.timezone import (
        core_midnight,
        core_now,
        core_offset,
        core_offset_text,
        core_today,
        core_tz,
        format_offset,
        parse_offset,
    )

    # 机器人与会话，即模块函数的输入参数与运行环境。
    from akaribot.core.alive import Alive
    from akaribot.core.builtins.bot import Bot
    from akaribot.core.builtins.session.features import Features
    from akaribot.core.builtins.session.info import EventInfo, SessionInfo
    from akaribot.core.builtins.session.internal import (
        FetchedMessageSession,
        FinishedSession,
        MessageSession,
        confirm_prompt_key,
    )
    from akaribot.core.builtins.session.lock import ExecutionLockList
    from akaribot.core.builtins.session.tasks import SessionTaskManager
    from akaribot.core.builtins.utils import command_prefix, confirm_command

    # 消息元素与消息链，即模块回复给用户的内容构造块。
    from akaribot.core.builtins.message.chain import (
        Chainable,
        I18NMessageChain,
        MessageChain,
        MessageNodes,
        PlatformMessageChain,
        escape_special_char,
        get_message_chain,
        match_kecode,
    )
    from akaribot.core.builtins.types import MessageElement
    from akaribot.core.builtins.message.elements import (
        ActionTextElement,
        AudioElement,
        BaseElement,
        ButtonElement,
        ButtonFrameElement,
        ButtonPayload,
        ButtonPermission,
        ButtonRows,
        CardElement,
        EmbedElement,
        EmbedFieldElement,
        FormattedTimeElement,
        I18NContextElement,
        ImageElement,
        MarkdownElement,
        MentionElement,
        PlainElement,
        RawElement,
        URLElement,
        VideoElement,
        markdown_to_plain_text,
        normalize_button_click_limit,
    )
    from akaribot.core.builtins.message.internal import (
        ActionText,
        Audio,
        Button,
        ButtonFrame,
        Card,
        Embed,
        EmbedField,
        FormattedTime,
        I18NContext,
        Image,
        Markdown,
        Mention,
        Plain,
        Raw,
        Url,
        Video,
    )

    # 模块注册与解析，用于声明模块、命令模板与解析 Hook。
    from akaribot.core.builtins.parser.command import CommandParser, split_command
    from akaribot.core.builtins.parser.hooks import Handled, HookPoint, RecoveryProposal, Stop, StopScope
    from akaribot.core.component import Bind, module
    from akaribot.core.loader import ModulesManager
    from akaribot.core.module_runtime import ModuleRuntimeManager
    from akaribot.core.types import Choice, Module, Param
    from akaribot.core.types.module.component_meta import CommandMeta

    # 配置相关接口，用于读取核心配置、声明模块自身配置项。
    from akaribot.core.builtins.converter import converter
    from akaribot.core.config import CFGManager
    from akaribot.core.config.base import BaseConfig, CoreConfig, CoreSecretConfig
    from akaribot.core.config.decorator import on_bot_config, on_module_config
    from akaribot.core.config.network import proxy, ssl_verify

    # 数据库相关接口，用于定义模块模型、声明包内迁移、使用核心数据表。
    from akaribot.core.database import fetch_module_db, get_model_fields, get_model_names
    from akaribot.core.database.base import DBModel
    from akaribot.core.database.migration import MigrationContext
    from akaribot.core.database.models import (
        UNION_SCOPE_SENDER,
        UNION_SCOPE_TARGET,
        AnalyticsData,
        JobQueuesTable,
        MaliciousLoginRecords,
        ModuleStatus,
        SenderUnionBind,
        SenderUnionInfo,
        StoredData,
        TargetUnionBind,
        TargetUnionInfo,
        UnfriendlyActionRecords,
        UnionDeleteBlocked,
        union_mutation,
    )

    # 日志与调度接口，用于记录运行信息、注册定时任务。
    from akaribot.core.logger import Logger
    from akaribot.core.scheduler import AndTrigger, CronTrigger, DateTrigger, IntervalTrigger, OrTrigger

    # 进程与队列接口，用于跨进程调用服务端操作、上报错误、重启进程。
    from akaribot.core.queue.contracts import ServerAPI
    from akaribot.core.server.terminate import is_restart_requested, restart
    from akaribot.core.smtp import email_report_enabled, send_email, send_report

    # 工具集合，涵盖网络、随机、缓存、图像、表格、按钮、游戏、经济与 URL 审核。
    from akaribot.core.builtins.filter import contain_badwords
    from akaribot.core.services.cooldown import CoolDown
    from akaribot.core.services.dirty_check import check, check_bool, dirty_check_enabled, rickroll
    from akaribot.core.services.game import GAME_EXPIRED, PlayState
    from akaribot.core.services.image import cb64imglst, get_fontsize, msgchain2image, svg_render
    from akaribot.core.services.image_table import ImageTable, image_table_render
    from akaribot.core.services.petal import cost_petal, gained_petal, lost_petal, reset_petals_if_due, sign_get_petal
    from akaribot.core.services.retired import (
        RETIRED_SOURCES,
        RETIRED_TARGETS,
        enqueue_notice,
        is_merge_route_allowed,
        is_module_allowed_when_retired,
        is_retired_client,
        is_retired_target,
        should_yield_channel,
    )
    from akaribot.core.services.storedata import get_stored_list, update_stored_list
    from akaribot.core.utils.brand import find_brand_asset
    from akaribot.core.utils.button import arrange_buttons, build_button_rows
    from akaribot.core.utils.font import FontNotFoundError, find_font
    from akaribot.core.utils.http import (
        PrivateIPBlockedError,
        attach_public_ip_guard,
        delete_url,
        download,
        get_url,
        patch_url,
        post_url,
        private_ip_check,
        put_url,
        request_url,
        url_pattern,
    )
    from akaribot.core.utils.platform_scope import platform_name_of
    from akaribot.core.utils.random import Random, SecureRandom
    from akaribot.core.utils.url_audit import (
        GlobalURLAllowlist,
        GlobalURLBlocklist,
        URLRule,
        URLRuleError,
        evaluate_url_policy,
    )
    from akaribot.core.utils.web_render import (
        ElementScreenshotOptions,
        LegacyScreenshotOptions,
        PageScreenshotOptions,
        RawOptions,
        ReplaceElementScreenshotOptions,
        SectionScreenshotOptions,
        SourceOptions,
        check_web_render_status,
        close_web_render,
        init_web_render,
        web_render,
    )
# 名称到来源模块的映射，运行时由 `__getattr__` 按需导入。
LAZY_MODULES: dict[str, tuple[str, ...]] = {
    "akaribot.core.alive": ("Alive",),
    "akaribot.core.builtins.bot": ("Bot",),
    "akaribot.core.builtins.converter": ("converter",),
    "akaribot.core.builtins.filter": ("contain_badwords",),
    "akaribot.core.builtins.types": ("MessageElement",),
    "akaribot.core.builtins.message.chain": (
        "Chainable",
        "I18NMessageChain",
        "MessageChain",
        "MessageNodes",
        "PlatformMessageChain",
        "escape_special_char",
        "get_message_chain",
        "match_kecode",
    ),
    "akaribot.core.builtins.message.elements": (
        "ActionTextElement",
        "AudioElement",
        "BaseElement",
        "ButtonElement",
        "ButtonFrameElement",
        "ButtonPayload",
        "ButtonPermission",
        "ButtonRows",
        "CardElement",
        "EmbedElement",
        "EmbedFieldElement",
        "FormattedTimeElement",
        "I18NContextElement",
        "ImageElement",
        "MarkdownElement",
        "MentionElement",
        "PlainElement",
        "RawElement",
        "URLElement",
        "VideoElement",
        "markdown_to_plain_text",
        "normalize_button_click_limit",
    ),
    "akaribot.core.builtins.message.internal": (
        "ActionText",
        "Audio",
        "Button",
        "ButtonFrame",
        "Card",
        "Embed",
        "EmbedField",
        "FormattedTime",
        "I18NContext",
        "Image",
        "Markdown",
        "Mention",
        "Plain",
        "Raw",
        "Url",
        "Video",
    ),
    "akaribot.core.builtins.message.mention": ("InlineMention", "iter_at_code", "render_at_code", "wrap_sender_id"),
    "akaribot.core.builtins.parser.args": (
        "ArgumentPattern",
        "Template",
        "parse_argv",
        "parse_template",
        "templates_to_str",
    ),
    "akaribot.core.builtins.parser.command": ("CommandParser", "split_command"),
    "akaribot.core.builtins.parser.hooks": ("Handled", "HookPoint", "RecoveryProposal", "Stop", "StopScope"),
    "akaribot.core.builtins.session.features": ("Features",),
    "akaribot.core.builtins.session.info": ("EventInfo", "SessionInfo"),
    "akaribot.core.builtins.session.internal": (
        "FetchedMessageSession",
        "FinishedSession",
        "MessageSession",
        "confirm_prompt_key",
    ),
    "akaribot.core.builtins.session.lock": ("ExecutionLockList",),
    "akaribot.core.builtins.session.tasks": ("SessionTaskManager",),
    "akaribot.core.builtins.utils": ("command_prefix", "confirm_command"),
    "akaribot.core.component": ("Bind", "module"),
    "akaribot.core.config": ("CFGManager",),
    "akaribot.core.config.base": ("BaseConfig", "CoreConfig", "CoreSecretConfig"),
    "akaribot.core.config.decorator": ("on_bot_config", "on_module_config"),
    "akaribot.core.config.network": ("proxy", "ssl_verify"),
    "akaribot.core.constants": ("config_filename", "dev_mode"),
    "akaribot.core.constants.default": (
        "confirm_command_default",
        "lang_list",
        "matrix_homeserver_default",
        "matrix_user_default",
        "qq_host_default",
        "weblate_lang_codes",
        "wiki_allowlist_url_default",
    ),
    "akaribot.core.constants.exceptions": (
        "AbuseWarning",
        "ConfigValueError",
        "ExternalException",
        "InvalidHelpDocTypeError",
        "NoReportException",
        "SendMessageFailed",
        "SessionContextUnavailable",
        "SessionFinished",
        "TestException",
        "WaitCancelException",
    ),
    "akaribot.core.constants.info": ("Info", "Secret"),
    "akaribot.core.constants.path": ("cache_path",),
    "akaribot.core.database": ("fetch_module_db", "get_model_fields", "get_model_names"),
    "akaribot.core.database.base": ("DBModel",),
    "akaribot.core.database.migration": ("MigrationContext",),
    "akaribot.core.database.models": (
        "AnalyticsData",
        "JobQueuesTable",
        "MaliciousLoginRecords",
        "ModuleStatus",
        "SenderUnionBind",
        "SenderUnionInfo",
        "StoredData",
        "TargetUnionBind",
        "TargetUnionInfo",
        "UNION_SCOPE_SENDER",
        "UNION_SCOPE_TARGET",
        "UnfriendlyActionRecords",
        "UnionDeleteBlocked",
        "union_mutation",
    ),
    "akaribot.core.i18n": ("Locale", "collect_locale_paths", "get_available_locales"),
    "akaribot.core.loader": ("ModulesManager",),
    "akaribot.core.logger": ("Logger",),
    "akaribot.core.module_runtime": ("ModuleRuntimeManager",),
    "akaribot.core.queue.contracts": ("ServerAPI",),
    "akaribot.core.queue.errors": ("RpcError",),
    "akaribot.core.registry": ("package_assets", "package_data"),
    "akaribot.core.scheduler": ("AndTrigger", "CronTrigger", "DateTrigger", "IntervalTrigger", "OrTrigger"),
    "akaribot.core.server.terminate": ("is_restart_requested", "restart"),
    "akaribot.core.smtp": ("email_report_enabled", "send_email", "send_report"),
    "akaribot.core.types": ("Choice", "Module", "Param"),
    "akaribot.core.types.module.component_meta": ("CommandMeta",),
    "akaribot.core.services.cooldown": ("CoolDown",),
    "akaribot.core.services.dirty_check": ("check", "check_bool", "dirty_check_enabled", "rickroll"),
    "akaribot.core.services.game": ("GAME_EXPIRED", "PlayState"),
    "akaribot.core.services.image": ("cb64imglst", "get_fontsize", "msgchain2image", "svg_render"),
    "akaribot.core.services.image_table": ("ImageTable", "image_table_render"),
    "akaribot.core.services.petal": (
        "cost_petal",
        "gained_petal",
        "lost_petal",
        "reset_petals_if_due",
        "sign_get_petal",
    ),
    "akaribot.core.services.retired": (
        "RETIRED_SOURCES",
        "RETIRED_TARGETS",
        "enqueue_notice",
        "is_merge_route_allowed",
        "is_module_allowed_when_retired",
        "is_retired_client",
        "is_retired_target",
        "should_yield_channel",
    ),
    "akaribot.core.services.storedata": ("get_stored_list", "update_stored_list"),
    "akaribot.core.utils.bash": ("run_sys_command",),
    "akaribot.core.utils.button": ("arrange_buttons", "build_button_rows"),
    "akaribot.core.utils.brand": ("find_brand_asset",),
    "akaribot.core.utils.cache": ("random_cache_path",),
    "akaribot.core.utils.container": ("ExpiringTempDict", "TokenBucket"),
    "akaribot.core.utils.font": ("FontNotFoundError", "find_font"),
    "akaribot.core.utils.func": ("chunk_list", "is_float", "is_int", "truncate_text"),
    "akaribot.core.utils.http": (
        "PrivateIPBlockedError",
        "attach_public_ip_guard",
        "delete_url",
        "download",
        "get_url",
        "patch_url",
        "post_url",
        "private_ip_check",
        "put_url",
        "request_url",
        "url_pattern",
    ),
    "akaribot.core.utils.platform_scope": ("platform_name_of",),
    "akaribot.core.utils.random": ("Random", "SecureRandom"),
    "akaribot.core.utils.table": ("escape_table_cell", "format_table_code", "resolve_table_columns"),
    "akaribot.core.utils.timezone": (
        "core_midnight",
        "core_now",
        "core_offset",
        "core_offset_text",
        "core_today",
        "core_tz",
        "format_offset",
        "parse_offset",
    ),
    "akaribot.core.utils.url_audit": (
        "GlobalURLAllowlist",
        "GlobalURLBlocklist",
        "URLRule",
        "URLRuleError",
        "evaluate_url_policy",
    ),
    "akaribot.core.utils.web_render": (
        "ElementScreenshotOptions",
        "LegacyScreenshotOptions",
        "PageScreenshotOptions",
        "RawOptions",
        "ReplaceElementScreenshotOptions",
        "SectionScreenshotOptions",
        "SourceOptions",
        "check_web_render_status",
        "close_web_render",
        "init_web_render",
        "web_render",
    ),
}

_LAZY_INDEX: dict[str, str] = {name: path for path, names in LAZY_MODULES.items() for name in names}


def __getattr__(name: str) -> Any:
    """按来源索引延迟导入单个公开接口名称。

    导入失败时原样抛出来源异常，便于调用方定位真实原因。解析结果写回模块命名空间，后续访问直接命中缓存。

    :param name: 公开接口名称。
    :return: 名称对应的对象。
    :raises AttributeError: 该名称不在公开接口导出的清单中。
    """
    module_path = _LAZY_INDEX.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_path), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """返回公开接口导出的全部名称。"""
    return sorted(__all__)
