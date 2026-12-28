"""消息解析模块，负责处理消息的完整解析流程。"""

import functools
import inspect
import re
import time
from types import UnionType
from typing import TYPE_CHECKING, Annotated, Union, get_args, get_origin

from akaribot.core.builtins.message.internal import I18NContext
from akaribot.core.builtins.parser.command import (
    command_allows_parallel,
    command_allows_without_enable,
    command_parse_cache_scope,
    parse_command_for_message,
)
from akaribot.core.builtins.parser.hooks import (
    Continue,
    Handled,
    HookPoint,
    HookResult,
    RecoveryProposal,
    Stop,
    StopScope,
    dispatch_parser_hook,
    get_parser_hook_executor,
    has_hook_subscribers,
)
from akaribot.core.builtins.session.lock import ExecutionLockList
from akaribot.core.builtins.session.tasks import SessionTaskManager
from akaribot.core.constants.exceptions import (
    AbuseWarning,
    ExternalException,
    InvalidCommandFormatError,
    NoReportException,
    SessionFinished,
    SendMessageFailed,
    WaitCancelException,
)
from akaribot.core.builtins.bot.accessor import get_bot
from akaribot.core.loader import ModulesManager
from akaribot.core.logger import Logger
from akaribot.core.module_runtime import ModuleRuntimeManager
from akaribot.core.types import Choice, Module, Param
from akaribot.core.types.module.component_meta import CommandMeta
from akaribot.core.utils.container import ExpiringTempDict
from akaribot.core.utils.func import convert_bool, is_float, is_int, normalize_space
from akaribot.core.utils.platform_scope import platform_fields, platform_scope, scope_allows, scope_of

if TYPE_CHECKING:
    from akaribot.core.builtins.bot import Bot

# 缓存短时间内各场景已触发的正则匹配哈希，用于防止重复匹配循环。
match_hash_cache = ExpiringTempDict()

LONG_REGEX_MESSAGE_LENGTH = 75

# 记录单次触发正则已生效的模块名称、正则序号与场景 ID，已记录项跳过后续匹配。
# 仅存于进程内存，重启即清空。条目数上限受触发过的场景数与单次触发正则条数约束，容量有界。
regex_once_cache: set[tuple[str, int, str]] = set()


async def _dispatch_stage(
    point: HookPoint,
    msg: "Bot.MessageSession",
    *,
    module_name: str | None = None,
    command_first_word: str | None = None,
    data: dict | None = None,
) -> HookResult:
    # 无订阅时跳过执行，避免每条消息空轮询执行器。
    if not has_hook_subscribers(point):
        return Continue()
    outcome = await dispatch_parser_hook(
        point,
        msg,
        module_name=module_name,
        command_first_word=command_first_word,
        data=data,
    )
    result = outcome.result
    if isinstance(result, Continue):
        return result

    if isinstance(result, Stop):
        if result.message is not None:
            await msg.send_message(result.message)
        return result

    return result


async def _dispatch_execution_error(
    msg: "Bot.MessageSession",
    error: BaseException,
    *,
    module_name: str | None,
    module_type: str,
    error_kind: str | None = None,
) -> None:
    data = {"error": error, "module_type": module_type}
    if error_kind is not None:
        data["error_kind"] = error_kind
    outcome = await _dispatch_stage(
        HookPoint.EXECUTION_ERROR,
        msg,
        module_name=module_name,
        command_first_word=module_name,
        data=data,
    )
    if not isinstance(outcome, Handled):
        Logger.exception(f"Unhandled parser execution error in module {module_name or '<unknown>'}.")


async def _validate_recovery_target(
    msg: "Bot.MessageSession",
    modules,
    command_first_word: str,
    trigger_msg: str,
) -> bool:
    module = modules.get(command_first_word)
    if module is None or not module._db_load:
        return False
    has_template = any(func.command_template for func in module.command_list.get(msg.session_info.target_from))
    # 存在命令模板但当前客户端无法解析出可用命令时，视为过期建议。无模板模块允许直接通过。
    if has_template and not _command_available_for_current_session(msg, module, command_first_word):
        return False
    # 非 base 模块要求场景启用时，若确认期间被停用则放弃，无需启用的命令不受影响。
    if not module.base and msg.session_info.require_enable_modules:
        enabled_modules = msg.session_info.enabled_modules or []
        if command_first_word not in enabled_modules and not command_allows_without_enable(
            msg, module, command_first_word
        ):
            return False
    return True


async def _try_command_recovery(
    msg: "Bot.MessageSession",
    modules,
    command_first_word: str,
    identify_str: str,
    *,
    unmatched_kind: str = "module",
) -> bool:
    proposal_result = await _dispatch_stage(
        HookPoint.COMMAND_UNMATCHED,
        msg,
        command_first_word=command_first_word,
        data={"modules": dict(modules), "unmatched_kind": unmatched_kind},
    )
    if isinstance(proposal_result, Handled):
        # 扩展已处理，跳过默认提示。
        return True
    if isinstance(proposal_result, Stop):
        # message 已由 _dispatch_stage 发送。
        return True
    proposal = proposal_result if isinstance(proposal_result, RecoveryProposal) else None

    if proposal is not None:
        display = proposal.display or proposal.trigger_msg
        if display != msg.trigger_msg:
            wait_confirm = await msg.wait_confirm(
                I18NContext(
                    "parser.command.fixup.confirm",
                    command=f"{msg.session_info.prefixes[0]}{display}",
                )
            )
            if wait_confirm:
                # 确认期间可能发生热重载或权限变更，应从最新注册表获取模块并重新校验。
                fresh_modules = ModulesManager.return_modules_list(*platform_fields(msg.session_info), use_cache=False)
                msg.trigger_msg = proposal.trigger_msg
                new_word = proposal.command_first_word
                # 等待期间模块状态可能已变，刷新 Union 生成状态，
                # 同时保留本次消息已生效的前缀与 Hook 草稿修改。
                try:
                    await msg.session_info.refresh_info()
                except Exception:
                    Logger.exception("Failed to refresh session info during command recovery; aborting recovery.")
                    return True
                if not await _validate_recovery_target(msg, fresh_modules, new_word, proposal.trigger_msg):
                    await _dispatch_stage(
                        HookPoint.COMMAND_UNMATCHED,
                        msg,
                        command_first_word=new_word,
                        data={"unmatched_kind": "module", "recovery_stale": True},
                    )
                    return True
                await _execute_module(msg, fresh_modules, new_word, identify_str, allow_recovery=False)
                return True
            # 确认被拒绝后跳过语法错误提示。
            return True

    # 模板语法提示与模块不存在提示均由策略订阅处理，此处直接结束恢复流程。
    if unmatched_kind == "template":
        return True
    return True


# 避免并行等待任务将命令当作回答取走。判定标准与前缀匹配一致，且仅执行不改写会话状态的轻量检查。
def _looks_like_command(msg: "Bot.MessageSession", modules) -> bool:
    text = normalize_space(msg.as_display(text_only=True))
    if not text:
        return False
    for prefix in msg.session_info.prefixes:
        if prefix and not text.startswith(prefix):
            continue
        body = text[len(prefix) :].strip()
        if not body:
            continue
        first_word = body.split(maxsplit=1)[0]
        if first_word in modules:
            return True
        for _alias, _alias_words, _target, target_first in ModulesManager.get_aliases_for_first_word(first_word):
            if target_first in modules:
                return True
    return False


# 在常规非命令消息的早期阶段，仅当这些入口未注册其他 Hook 时才延后加载用户 Union。
_DEFERRED_SENDER_SAFE_HOOKS: dict[HookPoint, frozenset[tuple[str, str | None]]] = {
    HookPoint.SESSION_READY: frozenset({("parser_policies", "inbound_gate")}),
    HookPoint.SESSION_BEFORE_WAIT: frozenset({("retired_policy", "wait_task")}),
    HookPoint.MESSAGE_NORMALIZED: frozenset({("setup", "rewrite")}),
    HookPoint.REGEX_ROUTE: frozenset({("parser_policies", "route")}),
    HookPoint.REGEX_CANDIDATE: frozenset({("retired_policy", "regex_gate")}),
    HookPoint.FINISHED: frozenset({("telemetry", "message_parsed")}),
}


def _can_defer_sender_refresh(msg: "Bot.MessageSession") -> bool:
    info = msg.session_info
    if not getattr(info, "sender_id", None):
        return False
    if SessionTaskManager._task_list or SessionTaskManager._callback_list:
        return False
    executor = get_parser_hook_executor()
    subscriptions = getattr(executor._modules_manager, "parser_hook_subscriptions", None) or {}
    for point, allowed in _DEFERRED_SENDER_SAFE_HOOKS.items():
        for sub in subscriptions.get(point) or ():
            if (sub.module_name, getattr(sub.meta, "name", None)) not in allowed:
                return False
    return True


async def _ensure_sender_ready(msg: "Bot.MessageSession") -> bool:
    info = msg.session_info
    if not getattr(info, "sender_id", None):
        return True
    if info.sender_union_info is not None and not isinstance(info.sender_union_info, type):
        return True
    refresh_sender = getattr(info, "refresh_sender_info", None)
    if not callable(refresh_sender):
        return True
    await refresh_sender()
    ready_result = await _dispatch_stage(HookPoint.SESSION_READY, msg)
    return not (isinstance(ready_result, Stop) and ready_result.scope == StopScope.MESSAGE)


async def parser(msg: "Bot.MessageSession"):
    """消息处理的主入口函数。

    :param msg: 从监听器接收到的 MessageSession，该会话会通过此预处理器传入下游模块。
    """
    info = msg.session_info
    sender_refresh_deferred = False
    is_union_fresh = getattr(info, "is_union_fresh", None)
    if callable(is_union_fresh) and is_union_fresh():
        info.sync_derived_fields()
    elif _can_defer_sender_refresh(msg):
        # 常规非命令消息先刷新场景 Union，命中命令、等待任务或正则时再加载用户 Union。
        await info.refresh_info(include_sender=False)
        sender_refresh_deferred = True
    else:
        await info.refresh_info()

    identify_str = f"[{msg.session_info.sender_id} ({msg.session_info.target_id})]"
    with command_parse_cache_scope():
        try:
            # 入站策略（忽略发送者、互认机器人、封禁或阻断身份）在等待任务投递前统一处理。
            ready_result = await _dispatch_stage(HookPoint.SESSION_READY, msg)
            if isinstance(ready_result, Stop) and ready_result.scope == StopScope.MESSAGE:
                return

            modules = ModulesManager.return_modules_list(*platform_fields(msg.session_info))

            # 入口策略可以避让等待任务调度，使消息直接进入常规命令与正则匹配流程。
            wait_result = await _dispatch_stage(HookPoint.SESSION_BEFORE_WAIT, msg)
            if isinstance(wait_result, Stop) and wait_result.scope == StopScope.MESSAGE:
                return
            skip_wait_tasks = isinstance(wait_result, Stop) or (
                isinstance(wait_result, Continue) and wait_result.data.get("skip_wait_tasks", False)
            )
            if not skip_wait_tasks:
                # 独占等待任务或回调会直接取走消息，允许并行分发的等待任务在完成后继续进入命令与正则匹配。
                # 仅普通消息会进入并行等待，避免命令被等待任务当作回答取走或争用执行锁。
                if await SessionTaskManager.check(
                    msg,
                    allow_wait_fallthrough=True,
                    is_command_message=_looks_like_command(msg, modules),
                ):
                    return

            msg.trigger_msg = normalize_space(msg.as_display())

            normalized_result = await _dispatch_stage(HookPoint.MESSAGE_NORMALIZED, msg)
            if isinstance(normalized_result, Stop):
                return

            if len(msg.trigger_msg) == 0:
                return

            disable_prefix, in_prefix_list = _get_prefixes(msg)

            if in_prefix_list or disable_prefix:
                if sender_refresh_deferred:
                    if not await _ensure_sender_ready(msg):
                        return
                    sender_refresh_deferred = False

                # 在移除前缀前记录日志，以保留原始命令前缀。
                Logger.info(f"{identify_str} -> [Bot]: {msg.trigger_msg}")

                command_first_word = await _process_command(msg, modules, disable_prefix, in_prefix_list)

                routed_command_available = None
                routed_module_available = False
                if command_first_word in modules:
                    routed_module_available = _module_available_for_current_session(msg, modules[command_first_word])
                    routed_command_available = _command_available_for_current_session(
                        msg, modules[command_first_word], command_first_word
                    )

                route_result = await _dispatch_stage(
                    HookPoint.COMMAND_ROUTE,
                    msg,
                    module_name=command_first_word,
                    command_first_word=command_first_word,
                    data={
                        "routed_command_available": routed_command_available,
                        "routed_module_available": routed_module_available,
                    },
                )
                if isinstance(route_result, Stop):
                    return

                claim_outcome = await _dispatch_stage(
                    HookPoint.CHANNEL_CLAIM,
                    msg,
                    module_name=command_first_word,
                    command_first_word=command_first_word,
                    data={
                        "routed_command_available": routed_command_available,
                        "routed_module_available": routed_module_available,
                    },
                )
                if isinstance(claim_outcome, Stop):
                    return

                if command_first_word and not _command_declares_parallel(msg, modules, command_first_word):
                    if not await try_acquire_execution_lock(msg):
                        await _dispatch_stage(
                            HookPoint.COMMAND_BEFORE_EXECUTE,
                            msg,
                            command_first_word=command_first_word,
                            data={"locked": True},
                        )
                        return

                if command_first_word in modules:
                    if modules[command_first_word]._db_load:
                        await _execute_module(msg, modules, command_first_word, identify_str)
                    else:
                        await _dispatch_stage(
                            HookPoint.COMMAND_UNMATCHED,
                            msg,
                            command_first_word=command_first_word,
                            data={"unmatched_kind": "unloaded"},
                        )
                else:
                    await _try_command_recovery(msg, modules, command_first_word, identify_str)
                return msg

            # 存在活跃执行锁且消息提及机器人名称时，需要先加载用户 Union 以准确判定执行锁。
            if (
                sender_refresh_deferred
                and msg.session_info.use_running_mention
                and msg.session_info.bot_name
                and msg.session_info.bot_name.lower() in msg.trigger_msg.lower()
                and ExecutionLockList._list
            ):
                if not await _ensure_sender_ready(msg):
                    return msg
                sender_refresh_deferred = False

            # 正则匹配策略（禁用前缀、禁止发言、运行中提醒）由核心策略 Hook 确定。
            regex_route_result = await _dispatch_stage(HookPoint.REGEX_ROUTE, msg)
            if isinstance(regex_route_result, Stop):
                return msg

            if not await _confirm_long_regex_message(msg, modules):
                return msg

            await _execute_regex(msg, modules, identify_str)
            return msg

        except WaitCancelException:
            Logger.warning("Waiting task cancelled by user.")

        except Exception:
            Logger.exception()
        finally:
            try:
                await msg.release_execution_resources()
            finally:
                # wait_* 的回复会话共享外层命令的 ExecutionState，无最终清理所有权。
                # 当前解析流程获取过租约时由自身释放，顶层解析流程结束时清理共享状态上的残留令牌。
                if getattr(msg, "_execution_lock_token", None) is not None:
                    ExecutionLockList.remove(msg)
                elif getattr(msg, "_execution_state_owner", True):
                    ExecutionLockList.remove(msg, force=True)
                await _dispatch_stage(HookPoint.FINISHED, msg)


def _command_declares_parallel(msg: "Bot.MessageSession", modules, command_first_word: str) -> bool:
    module = modules.get(command_first_word)
    if module is None:
        return False
    if not any(getattr(meta, "parallel", False) for meta in module.command_list.set):
        return False
    return command_allows_parallel(msg, module, command_first_word)


def _command_available_without_restricted(msg: "Bot.MessageSession", module: Module, command_first_word: str) -> bool:
    try:
        parsed = parse_command_for_message(msg, module, command_first_word, include_restricted=False)
    except InvalidCommandFormatError:
        return False
    return bool(parsed and parsed[0])


def _command_available_for_current_session(msg: "Bot.MessageSession", module: Module, command_first_word: str) -> bool:
    # 优先复用包含受限命令的解析结果，仅当命中的命令需要更高权限时再以过滤模式复检回退模板。
    try:
        parsed = parse_command_for_message(msg, module, command_first_word, include_restricted=True)
    except InvalidCommandFormatError:
        return False
    if not parsed or not parsed[0]:
        return False
    command = parsed[0]
    if command.required_base_superuser and msg.session_info.sender_id not in get_bot().base_superuser_list:
        return _command_available_without_restricted(msg, module, command_first_word)
    if command.required_superuser and not msg.check_super_user():
        return _command_available_without_restricted(msg, module, command_first_word)
    return True


def _module_available_for_current_session(msg: "Bot.MessageSession", module: Module) -> bool:
    return bool(
        module.command_list.get(
            msg.session_info.target_from,
            show_required_superuser=msg.check_super_user(),
            show_required_base_superuser=msg.session_info.sender_id in get_bot().base_superuser_list,
            show_required_admin=True,
        )
    )


def _get_prefixes(msg: "Bot.MessageSession"):
    disable_prefix = False
    if msg.session_info.prefixes:
        # 前缀列表中包含空字符串表示禁用前缀检查。
        if "" in msg.session_info.prefixes:
            disable_prefix = True

    display_prefix = ""
    in_prefix_list = False

    for cp in msg.session_info.prefixes:
        if msg.trigger_msg.startswith(cp):
            display_prefix = cp
            in_prefix_list = True
            break

    if in_prefix_list or disable_prefix:
        # 排除过短消息或 Markdown 删除线格式（~~xxx~~）。
        if len(msg.trigger_msg) <= 1 or msg.trigger_msg[:2] == "~~":
            return False, False

        # 将匹配到的前缀置于列表首位，供后续回复与日志优先使用。
        if in_prefix_list:
            msg.session_info.prefixes.remove(display_prefix)
            msg.session_info.prefixes.insert(0, display_prefix)

    return disable_prefix, in_prefix_list


async def _process_command(msg: "Bot.MessageSession", modules, disable_prefix, in_prefix_list):
    if disable_prefix and not in_prefix_list:
        command = msg.trigger_msg
    else:
        command = msg.trigger_msg[len(msg.session_info.prefixes[0]) :]

    command = command.strip()
    # 任意空白字符均作为词间分隔，保留各词在原文中的位置以便还原换行。
    words = list(re.finditer(r"\S+", command))
    command_split: list = [word.group(0) for word in words]
    if not command_split:
        return ""
    # 别名改写会覆盖实际输入的首词，退役策略的白名单依赖该首词。
    msg.command_original_word = command_split[0]

    first_word = command_split[0]
    # 索引按首词分组并按别名长度降序排列，首个词序列匹配项即为最长别名。
    for _alias, alias_words, real_name, target_first in ModulesManager.get_aliases_for_first_word(first_word):
        alias_word_count = len(alias_words)
        if command_split[:alias_word_count] == alias_words:
            # 仅替换别名词，其后的原始文本与换行均原样保留。
            command = real_name + command[words[alias_word_count - 1].end() :]
            first_word = target_first
            break

    msg.trigger_msg = command

    return first_word


async def _execute_module(
    msg: "Bot.MessageSession",
    modules,
    command_first_word,
    identify_str,
    *,
    allow_recovery: bool = True,
):
    time_start = time.perf_counter()
    _typing = False
    try:
        module: Module = modules[command_first_word]

        prepare_result = await _dispatch_stage(
            HookPoint.COMMAND_PREPARE,
            msg,
            module_name=command_first_word,
            command_first_word=command_first_word,
            data={"module": module},
        )
        if isinstance(prepare_result, Stop):
            return

        before_parse_result = await _dispatch_stage(
            HookPoint.COMMAND_BEFORE_PARSE,
            msg,
            module_name=command_first_word,
            command_first_word=command_first_word,
            data={"base": module.base},
        )
        if isinstance(before_parse_result, Stop):
            return

        none_templates = True
        # 统计命令模板时遍历该模块的全部命令（包含管理员与超级用户命令）。
        for func in module.command_list.get(
            msg.session_info.target_from,
            show_required_superuser=True,
            show_required_base_superuser=True,
            show_required_admin=True,
        ):
            if func.command_template:
                none_templates = False
                break

        if not none_templates:
            command_result = await _execute_module_command(msg, module, command_first_word)
            if command_result is not False:
                # None 表示命令已被入口策略处理（例如权限拒绝或参数错误），跳过成功执行统计。
                # 正常命令在内部抛出 SessionFinished。
                return
            # 仅在模板匹配失败时进入恢复流程，参数转换失败或命令已开始执行时不得重试。
            if module.suppress_invalid_prompt:
                return
        else:
            msg.parsed_msg = {}
            for func in module.command_list.set:
                if not func.command_template:
                    if getattr(func, "parallel", False):
                        ExecutionLockList.remove(msg)
                    if msg.session_info.typing_prompt_enabled:
                        await msg.start_typing()
                        _typing = True
                    async with ModuleRuntimeManager.use(module.module_name):
                        await func.function(msg)
                    raise SessionFinished(msg.sent)

        if allow_recovery:
            await _try_command_recovery(msg, modules, command_first_word, identify_str, unmatched_kind="template")
        else:
            await _dispatch_stage(
                HookPoint.COMMAND_UNMATCHED,
                msg,
                command_first_word=command_first_word,
                data={"unmatched_kind": "syntax", "suppress_invalid_prompt": module.suppress_invalid_prompt},
            )
    except SendMessageFailed as e:
        await _dispatch_execution_error(msg, e, module_name=command_first_word, module_type="normal")

    except SessionFinished as e:
        time_used = time.perf_counter() - time_start
        Logger.success(
            f"Successfully finished session from {identify_str}, returns: {str(e)}. Times take up: {time_used:06f}s"
        )
        await _dispatch_stage(
            HookPoint.EXECUTION_FINISHED,
            msg,
            module_name=command_first_word,
            command_first_word=command_first_word,
            data={"module_name": command_first_word, "module_type": "normal"},
        )

    except ExternalException as e:
        await _dispatch_execution_error(msg, e, module_name=command_first_word, module_type="normal")

    except AbuseWarning as e:
        await _dispatch_execution_error(msg, e, module_name=command_first_word, module_type="normal")

    except NoReportException as e:
        await _dispatch_execution_error(msg, e, module_name=command_first_word, module_type="normal")

    except Exception as e:
        error_kind = "external" if "timeout" in str(e).lower().replace(" ", "") else None
        await _dispatch_execution_error(
            msg,
            e,
            module_name=command_first_word,
            module_type="normal",
            error_kind=error_kind,
        )
    finally:
        if _typing:
            await msg.end_typing()
        ExecutionLockList.remove(msg)


def regex_once_triggered(module_name: str, index: int, target_id: str) -> bool:
    """判断一条标记为单次触发的正则是否已在该场景中触发过。

    :param module_name: 所属模块名称。
    :param index: 该正则在模块 ``regex_list`` 中的序号。
    :param target_id: 场景 ID。
    :return: 是否已触发过。
    """
    return (module_name, index, target_id) in regex_once_cache


def mark_regex_once(module_name: str, index: int, target_id: str) -> None:
    """记录一条单次触发的正则已在该场景中触发过。

    :param module_name: 所属模块名称。
    :param index: 该正则在模块 ``regex_list`` 中的序号。
    :param target_id: 场景 ID。
    """
    regex_once_cache.add((module_name, index, target_id))


def regex_module_enabled(
    module: "Module", module_name: str, enabled_modules: list | None, read_all_messages: bool = True
) -> bool:
    """判断一个模块的正则处理函数是否应当参与匹配。

    base 模块无需在场景中启用即可生效，与命令路径 :func:`_execute_module` 的判定保持一致，
    base 模块注册的正则据此也能触发。

    权限判定置于启用判定之前。场景可能先启用模块，随后失去对应权限。
    此时 ``enabled_modules`` 中仍残留该模块，因此必须在每次匹配前重新校验权限。

    :param module: 待判定的模块。
    :param module_name: 模块名称。
    :param enabled_modules: 当前场景已启用的模块列表。
    :param read_all_messages: 机器人在该场景是否有权限读取全部消息。
    :return: 是否参与匹配。
    """
    if module.base:
        return True
    if module.regex and not read_all_messages:
        return False
    return bool(enabled_modules) and module_name in enabled_modules


async def try_acquire_execution_lock(msg: "Bot.MessageSession") -> bool:
    """尝试为当前会话获取执行锁。

    :param msg: 消息会话。
    :return: 是否成功获取。
    """
    return await ExecutionLockList.acquire(msg)


def regex_func_available(
    rfunc,
    target_from: str | None = None,
    client_name: str | None = None,
    platform_from: str | None = None,
    platform_name: str | None = None,
    *,
    scope: set[str] | None = None,
) -> bool:
    """判断一条正则处理函数在当前平台上是否可用。

    判定规则与 :meth:`RegexMatches.get` 一致，按 ``target_from``、``client_name``、
    ``platform_from`` 与 ``platform_name`` 的四元组匹配，使 ``available_for="Telegram"``
    对全部 Telegram 实例有效。

    正则级的平台声明同样参与匹配，确保注册时声明的 ``@module.regex(available_for=...)`` 正常生效。

    :param rfunc: 正则处理函数的元数据。
    :param target_from: 当前场景的前缀。
    :param client_name: 当前客户端名称。
    :param platform_from: 平台场景前缀。
    :param platform_name: 平台展示名称。
    :param scope: 已获取的平台判定条件。调用方持有会话对象时通过 :func:`scope_of` 传入，
        以免逐字段读取会话，会话可能是仅提供所需字段的模拟对象。
    :return: 是否可用。
    """
    if not rfunc.load:
        return False
    if scope is None:
        scope = platform_scope(target_from, client_name, platform_from, platform_name)
    return scope_allows(scope, rfunc.available_for, rfunc.exclude_from)


def _match_regex(rfunc, trigger_msg: str):
    if rfunc.mode in ("M", "MATCH"):
        matched_msg = rfunc.compiled.match(trigger_msg)
        return bool(matched_msg), matched_msg
    if rfunc.mode in ("A", "FINDALL"):
        matched_msg = tuple(set(rfunc.compiled.findall(trigger_msg)))
        return bool(matched_msg), matched_msg
    return False, None


def _regex_module_available(msg: "Bot.MessageSession", module: Module, module_name: str) -> bool:
    if not regex_module_enabled(
        module, module_name, msg.session_info.enabled_modules, msg.session_info.read_all_messages
    ):
        return False
    if not module.load:
        return False
    return scope_allows(scope_of(msg.session_info), module.available_for, module.exclude_from)


def _regex_matches_message(msg: "Bot.MessageSession", modules) -> bool:
    if len(msg.trigger_msg) <= LONG_REGEX_MESSAGE_LENGTH:
        return False

    for module_name, module in modules.items():
        if not module._db_load or not module.regex_list.set or not _regex_module_available(msg, module, module_name):
            continue
        for index, rfunc in enumerate(module.regex_list.set):
            if not regex_func_available(rfunc, scope=scope_of(msg.session_info)):
                continue
            if rfunc.trigger_once_startup and regex_once_triggered(module_name, index, msg.session_info.target_id):
                continue
            trigger_msg = msg.as_display(text_only=rfunc.text_only, element_filter=rfunc.element_filter)
            try:
                matched, _ = _match_regex(rfunc, trigger_msg)
            except Exception:
                continue
            if matched and not getattr(rfunc, "skip_long_message_confirm", False):
                return True
    return False


async def _confirm_long_regex_message(msg: "Bot.MessageSession", modules) -> bool:
    if not _regex_matches_message(msg, modules):
        return True
    if not await _ensure_sender_ready(msg):
        return False
    return await msg.wait_confirm(
        I18NContext("parser.regex.message_too_long"),
        consume_any_message=True,
        append_instruction=not msg.session_info.support_button,
    )


async def _execute_regex(msg: "Bot.MessageSession", modules, identify_str):
    # 同一条消息会被所有模块的正则轮流匹配，而渲染结果仅取决于这 2 个参数。
    # 按参数执行单次缓存，避免每条正则都将消息链重新处理一遍。
    display_cache: dict[tuple[bool, tuple], str] = {}

    def get_trigger_msg(text_only: bool, element_filter) -> str:
        cache_key = (text_only, tuple(element_filter or ()))
        if cache_key not in display_cache:
            display_cache[cache_key] = msg.as_display(text_only=text_only, element_filter=element_filter)
        return display_cache[cache_key]

    for m in modules:
        if not modules[m]._db_load:
            continue

        try:
            if (
                regex_module_enabled(
                    modules[m], m, msg.session_info.enabled_modules, msg.session_info.read_all_messages
                )
                and modules[m].regex_list.set
            ):
                regex_module: Module = modules[m]

                if not regex_module.load or not scope_allows(
                    scope_of(msg.session_info),
                    regex_module.available_for,
                    regex_module.exclude_from,
                ):
                    continue

                candidate_result = await _dispatch_stage(
                    HookPoint.REGEX_CANDIDATE,
                    msg,
                    module_name=m,
                    data={"module": regex_module},
                )
                if isinstance(candidate_result, Stop):
                    if candidate_result.scope == StopScope.MESSAGE:
                        return
                    continue

                for index, rfunc in enumerate(regex_module.regex_list.set):
                    # 上方仅校验模块级平台声明，此处继续校验正则级声明，两者互不覆盖。
                    if not regex_func_available(rfunc, scope=scope_of(msg.session_info)):
                        continue

                    # 已在该场景触发过的单次正则直接跳过，避免对后续消息重复执行通道认领查询与统计写入。
                    if rfunc.trigger_once_startup and regex_once_triggered(m, index, msg.session_info.target_id):
                        continue

                    time_start = time.perf_counter()
                    matched = False
                    _typing = False
                    try:
                        matched_hash = 0

                        trigger_msg = get_trigger_msg(rfunc.text_only, rfunc.element_filter)

                        matched, msg.matched_msg = _match_regex(rfunc, trigger_msg)
                        if matched:
                            matched_hash = hash(
                                msg.matched_msg.groups() if rfunc.mode in ("M", "MATCH") else msg.matched_msg
                            )

                        if matched:
                            if not await _ensure_sender_ready(msg):
                                return
                            if rfunc.logging:
                                Logger.info(f"{identify_str} -> [Bot]: {msg.trigger_msg}")
                            Logger.debug("Matched hash:" + str(matched_hash))

                            if rfunc.logging and matched_hash in match_hash_cache[msg.session_info.target_id]:
                                Logger.warning("Match loop detected, skipping...")
                                continue

                            match_hash_cache[msg.session_info.target_id][matched_hash] = ExpiringTempDict(
                                exp=1, root=False
                            )

                            prepare_result = await _dispatch_stage(
                                HookPoint.REGEX_PREPARE,
                                msg,
                                module_name=m,
                                data={
                                    "show_typing": rfunc.show_typing,
                                    "base": regex_module.base,
                                    "regex": rfunc,
                                },
                            )
                            if isinstance(prepare_result, Stop):
                                if prepare_result.scope == StopScope.MESSAGE:
                                    return
                                continue

                            # 策略校验通过后再认领通道，未授权的正则不会阻塞其他场景。
                            claim_outcome = await _dispatch_stage(
                                HookPoint.CHANNEL_CLAIM,
                                msg,
                                module_name=m,
                                data={"claim_key": str(matched_hash), "regex": rfunc},
                            )
                            if isinstance(claim_outcome, Stop):
                                if claim_outcome.scope == StopScope.MESSAGE:
                                    return
                                continue
                            before_exec_result = await _dispatch_stage(
                                HookPoint.REGEX_BEFORE_EXECUTE,
                                msg,
                                module_name=m,
                                data={"show_typing": rfunc.show_typing, "base": regex_module.base},
                            )
                            if isinstance(before_exec_result, Stop):
                                if before_exec_result.scope == StopScope.MESSAGE:
                                    return
                                continue

                            # 正则由消息内容隐式触发，锁被占用时静默跳过。
                            # 此处若发出提示并 return，还会中断后续模块的正则遍历。
                            if not await try_acquire_execution_lock(msg):
                                continue

                            # 标记必须在处理函数执行前设置完成，否则同场景下的下一条消息会重复触发。
                            # 抛出异常时同样保留该标记。
                            if rfunc.trigger_once_startup:
                                mark_regex_once(m, index, msg.session_info.target_id)

                            if rfunc.show_typing and msg.session_info.typing_prompt_enabled:
                                await msg.start_typing()
                                _typing = True
                                async with ModuleRuntimeManager.use(regex_module.module_name):
                                    await rfunc.function(msg)

                            else:
                                async with ModuleRuntimeManager.use(regex_module.module_name):
                                    await rfunc.function(msg)
                            ExecutionLockList.remove(msg)
                            raise SessionFinished(msg.sent)
                    except SessionFinished as e:
                        time_used = time.perf_counter() - time_start
                        if rfunc.logging:
                            Logger.success(
                                f"Successfully finished session from {identify_str}, returns: {str(e)}. "
                                f"Times take up: {time_used:06f}s"
                            )

                        await _dispatch_stage(
                            HookPoint.EXECUTION_FINISHED,
                            msg,
                            module_name=m,
                            data={"module_name": m, "module_type": "regex"},
                        )
                        continue

                    except ExternalException as e:
                        await _dispatch_execution_error(msg, e, module_name=m, module_type="regex")

                    except NoReportException as e:
                        await _dispatch_execution_error(msg, e, module_name=m, module_type="regex")

                    except AbuseWarning as e:
                        await _dispatch_execution_error(msg, e, module_name=m, module_type="regex")

                    except Exception as e:
                        error_kind = "external" if "timeout" in str(e).lower().replace(" ", "") else None
                        await _dispatch_execution_error(
                            msg, e, module_name=m, module_type="regex", error_kind=error_kind
                        )
                    finally:
                        if _typing:
                            await msg.end_typing()
                        ExecutionLockList.remove(msg)

        except SendMessageFailed as e:
            await _dispatch_execution_error(msg, e, module_name=m, module_type="regex")
            continue


@functools.lru_cache(maxsize=256)
def _get_cached_signature(func):
    return inspect.signature(func)


def _unwrap_optional(annotation):
    # 可选参数标注为 `int | None` 时仍应按 `int` 执行类型转换，
    # 否则值会以原始字符串形式传入命令函数。
    if get_origin(annotation) in (Union, UnionType):
        args = [arg for arg in get_args(annotation) if arg is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _unwrap_option_value(value):
    # 带子参数的选项（例如 `[--foo <bar>]`）解析为形如 `{"<bar>": "value"}` 的字典。
    # 仅包含单个子参数时直接解包为其值，其余情况原样返回。
    if isinstance(value, dict) and len(value) == 1:
        return next(iter(value.values()))
    return value


def _split_annotation(annotation):
    if get_origin(annotation) is Annotated:
        base, *metadata = get_args(annotation)
        return base, metadata
    return annotation, []


def _annotation_runtime_type(annotation):
    annotation = _unwrap_optional(annotation)
    origin = get_origin(annotation)
    return origin if origin is not None else annotation


def _resolve_parsed_value(param_name: str, parsed_msg: dict):
    if (key := f"<{param_name}>") in parsed_msg:
        return True, parsed_msg[key]

    if param_name in parsed_msg:
        return True, parsed_msg[param_name]

    option_name = param_name.replace("_", "-")
    for key in (f"-{option_name}", f"--{option_name}"):
        if key in parsed_msg:
            return True, _unwrap_option_value(parsed_msg[key])

    sub_key = f"<{param_name}>"
    for key, value in parsed_msg.items():
        if key.startswith("-") and isinstance(value, dict) and sub_key in value:
            return True, value[sub_key]

    return False, None


def _coerce_choice_value(value: str, annotation):
    annotation = _unwrap_optional(annotation)
    if annotation is bool:
        return convert_bool(value)
    if annotation is int:
        if not is_int(value):
            raise InvalidCommandFormatError
        return int(value)
    if annotation is float:
        if not is_float(value):
            raise InvalidCommandFormatError
        return float(value)
    return value


def _build_command_kwargs(command, msg: "Bot.MessageSession", bot) -> dict:
    # 标注为 `Param` 的参数按 `Param.name` 获取参数值，因为 `-i`、`<address:port>` 等无法作为函数参数名。
    # 选项未提供时，非 `bool` 参数使用默认值，`bool` 参数传入 `False`。
    kwargs = {}
    func_params = _get_cached_signature(command.function).parameters

    if len(func_params) > 1:
        parsed_msg_ = msg.parsed_msg or {}
        # 标注为 Choice 的形参按模板顺序接收选项组命中的字面量。
        pending_choices = list(getattr(msg, "parsed_choices", None) or [])
        no_message_session = True

        for param_name, param_obj in func_params.items():
            raw_annotation = param_obj.annotation
            if isinstance(raw_annotation, Param):
                annotation = None
                param_spec = raw_annotation
                choice_spec = None
            elif isinstance(raw_annotation, Choice):
                annotation = None
                param_spec = None
                choice_spec = raw_annotation
            else:
                annotation, metadata = _split_annotation(raw_annotation)
                param_spec = next((item for item in metadata if isinstance(item, Param)), None)
                choice_spec = next((item for item in metadata if isinstance(item, Choice)), None)

            if annotation == bot.MessageSession:
                kwargs[param_name] = msg
                no_message_session = False
                continue

            if param_spec is not None:
                expected_type = param_spec.type
                if expected_type is None and annotation is not None:
                    expected_type = _annotation_runtime_type(annotation)
                if param_spec.name in parsed_msg_:
                    if expected_type is None or isinstance(parsed_msg_[param_spec.name], expected_type):
                        kwargs[param_name] = parsed_msg_[param_spec.name]
                    else:
                        Logger.warning(f"{param_spec.name} is not a {expected_type}")
                elif param_obj.default is inspect.Parameter.empty:
                    # 已声明默认值（如可选选项缺失）时无需提示，避免每次执行均触发告警。
                    Logger.warning(f"{param_spec.name} is not in parsed_msg")
                if param_name not in kwargs:
                    if param_obj.default is not inspect.Parameter.empty:
                        kwargs[param_name] = param_obj.default
                    else:
                        kwargs[param_name] = None
                continue

            if choice_spec is not None:
                choice_type = choice_spec.type
                if choice_type is None and annotation is not None:
                    choice_type = _annotation_runtime_type(annotation)
                if pending_choices:
                    kwargs[param_name] = _coerce_choice_value(pending_choices.pop(0), choice_type)
                elif param_obj.default is not inspect.Parameter.empty:
                    kwargs[param_name] = param_obj.default
                else:
                    kwargs[param_name] = None
                continue

            found, value = _resolve_parsed_value(param_name, parsed_msg_)
            annotation = _unwrap_optional(annotation)

            # 选项或标志未提供时解析结果为 False，非 bool 参数回退至默认值。
            if found and value is False and annotation is not bool:
                found = False

            if found:
                try:
                    if annotation == int:
                        value = int(value)
                    elif annotation == float:
                        value = float(value)
                    elif annotation == bool:
                        value = bool(value)
                except (TypeError, ValueError):
                    raise InvalidCommandFormatError
                kwargs[param_name] = value
            else:
                if param_obj.default is not inspect.Parameter.empty:
                    kwargs[param_name] = param_obj.default
                else:
                    kwargs[param_name] = None

        if no_message_session:
            Logger.warning(
                f"{command.function.__name__} has no Bot.MessageSession parameter, did you forgot to add it?\n"
                "Remember: MessageSession IS NOT Bot.MessageSession"
            )
    else:
        kwargs[func_params[list(func_params.keys())[0]].name] = msg

    return kwargs


async def _execute_module_command(msg: "Bot.MessageSession", module, command_first_word):
    bot = get_bot()
    _typing = False
    try:
        # 受限命令保留在模板集合中，由 COMMAND_BEFORE_EXECUTE 策略提供权限提示，
        # 否则无权使用时会误报为语法错误。
        try:
            parsed_msg = parse_command_for_message(msg, module, command_first_word, include_restricted=True)
        except InvalidCommandFormatError:
            return False
        command: CommandMeta = parsed_msg[0]
        msg.parsed_msg = parsed_msg[1]
        Logger.trace("Parsed message: " + str(msg.parsed_msg))

        if command.parallel:
            ExecutionLockList.remove(msg)

        authorize_result = await _dispatch_stage(
            HookPoint.COMMAND_BEFORE_EXECUTE,
            msg,
            module_name=command_first_word,
            command_first_word=command_first_word,
            data={"command": command},
        )
        if isinstance(authorize_result, Stop):
            return

        kwargs = _build_command_kwargs(command, msg, bot)

        if msg.session_info.typing_prompt_enabled:
            await msg.start_typing()
            _typing = True

        async with ModuleRuntimeManager.use(module.module_name):
            await parsed_msg[0].function(**kwargs)

        raise SessionFinished(msg.sent)
    except InvalidCommandFormatError:
        # 模板已匹配后发生的转换错误仅传入 Hook，无法重新执行命令。
        await _dispatch_stage(
            HookPoint.COMMAND_UNMATCHED,
            msg,
            command_first_word=command_first_word,
            data={"unmatched_kind": "syntax", "suppress_invalid_prompt": module.suppress_invalid_prompt},
        )
    finally:
        if _typing:
            await msg.end_typing()


__all__ = ["parser"]
