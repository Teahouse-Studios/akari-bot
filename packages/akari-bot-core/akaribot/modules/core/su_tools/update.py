"""自更新模块，通过 CLI 子进程执行更新，当前进程保持只读。

机器人与 Server 均以只读配置运行（``AKARI_CONFIG_READONLY``），而更新需要写入新配置项并迁移数据库，
因此更新操作由 CLI 子进程承担。

该模块负责查找 CLI、运行 ``akaribot module update --all --non-interactive --defer-runtime --json``
并整理反馈结果。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from akaribot.core.api import BaseConfig, Bot, I18NContext, Locale, Plain, module

upd = module("update", required_superuser=True, base=True)

# CLI 可执行文件的查找顺序依次为环境变量、解释器同目录与 PATH。
CLI_PATH_ENV = "AKARIBOT_CLI_PATH"
CLI_NAMES = ("akaribot", "akaribot.exe", "akari.exe")

# 控制只读模式与实例根目录的环境变量名，直接以常量定义。
CONFIG_READONLY_ENV = "AKARI_CONFIG_READONLY"
INSTANCE_DIR_ENV = "AKARI_INSTANCE_DIR"

# 传递给 CLI 的参数固定为只读常量，`--all` 覆盖全部已安装包，`--json` 确保输出结果可解析。
UPDATE_ARGV = ("module", "update", "--all", "--non-interactive", "--defer-runtime", "--json")

# 单次更新子进程最长等待 1800 秒，包含 uv 下载、配置补全与数据库迁移。
UPDATE_TIMEOUT_SECONDS = 1800

# 返回结果附带的错误输出行数上限，避免将 CLI 的完整日志输出至会话中。
OUTPUT_TAIL_LINES = 6


@dataclass
class CliLocation:
    """CLI 可执行文件的查找结果。

    :param path: 查找到的可执行文件路径。3 条途径均未找到时为 ``None``。
    :param attempts: 逐条途径的查找记录，用于在失败反馈中标明具体受阻步骤。
    """

    path: str | None
    attempts: list[str] = field(default_factory=list)


@dataclass
class UpdateOutcome:
    """单次通过 CLI 执行更新的结果。

    :param location: CLI 查找结果。
    :param returncode: CLI 退出码。未运行时为 ``None``。
    :param payload: CLI 返回的 JSON 主体。未返回或无法解析时为 ``None``。
    :param stderr: CLI 的标准错误。
    :param error: 过程性失败说明（未找到可执行文件、超时或未返回 JSON）。
    """

    location: CliLocation
    returncode: int | None = None
    payload: dict | None = None
    stderr: str = ""
    error: str = ""


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _resolve_locale(locale: Locale | None = None) -> Locale:
    return locale if locale is not None else Locale(BaseConfig.default_locale, term_candidates=None)


def locate_cli(locale: Locale | None = None) -> CliLocation:
    """按顺序查找 CLI 可执行文件。

    查找顺序依次为 ``AKARIBOT_CLI_PATH``、与当前解释器同目录的 ``akaribot``、``akaribot.exe``
    或 ``akari.exe``，以及 ``shutil.which("akaribot")``。无论是否找到，均会记录每一步的查找结果。

    :param locale: 用于生成查找记录的语言环境，省略时使用默认语言。
    :return: 查找到的路径与逐条查找记录。
    """
    loc = _resolve_locale(locale)
    attempts: list[str] = []
    override = os.environ.get(CLI_PATH_ENV, "").strip()
    if not override:
        attempts.append(loc.t("core.message.update.cli_locate.env_unset", env=CLI_PATH_ENV))
    else:
        candidate = Path(override).expanduser()
        if _executable(candidate):
            return CliLocation(
                str(candidate),
                [*attempts, loc.t("core.message.update.cli_locate.env_found", env=CLI_PATH_ENV, path=override)],
            )
        attempts.append(loc.t("core.message.update.cli_locate.env_not_executable", env=CLI_PATH_ENV, path=override))

    interpreter_dir = Path(sys.executable).parent
    for name in CLI_NAMES:
        candidate = interpreter_dir / name
        if _executable(candidate):
            return CliLocation(
                str(candidate),
                [*attempts, loc.t("core.message.update.cli_locate.interpreter_found", path=candidate)],
            )
    attempts.append(
        loc.t(
            "core.message.update.cli_locate.interpreter_missing",
            dir=interpreter_dir,
            names=" / ".join(CLI_NAMES),
        )
    )

    found = shutil.which("akaribot")
    if found:
        return CliLocation(found, [*attempts, loc.t("core.message.update.cli_locate.path_found", path=found)])
    attempts.append(loc.t("core.message.update.cli_locate.path_missing"))
    return CliLocation(None, attempts)


async def _run_cli(path: str, argv: list[str], *, locale: Locale | None = None) -> tuple[int, str, str, bool]:
    loc = _resolve_locale(locale)
    env = dict(os.environ)
    # 只读标记仅约束 Server 自身，更新过程需要写入配置，因此移除该标记以按宿主机 CLI 权限运行子进程。
    env.pop(CONFIG_READONLY_ENV, None)
    env["PYTHONIOENCODING"] = "utf-8"
    instance_dir = env.get(INSTANCE_DIR_ENV, "").strip()
    cwd = instance_dir if instance_dir and Path(instance_dir).is_dir() else None
    try:
        process = await asyncio.create_subprocess_exec(
            path, *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=cwd
        )
    except OSError as exc:
        return -1, "", loc.t("core.message.update.cli_exec_failed", path=path, error=exc), False
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=UPDATE_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        await asyncio.shield(_stop_cli(process))
        raise
    except asyncio.TimeoutError:
        await _stop_cli(process)
        return -1, "", loc.t("core.message.update.cli_timeout", seconds=UPDATE_TIMEOUT_SECONDS), True
    return (
        process.returncode if process.returncode is not None else -1,
        stdout.decode("utf-8", errors="replace").strip(),
        stderr.decode("utf-8", errors="replace").strip(),
        False,
    )


async def _stop_cli(process) -> None:
    try:
        descendants = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        descendants = []
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    for child in reversed(descendants):
        try:
            child.kill()
        except psutil.Error:
            pass
    await process.wait()
    if descendants:
        await asyncio.to_thread(psutil.wait_procs, descendants, 5.0)


def extract_update_payload(stdout: str) -> dict | None:
    """从 CLI 输出中提取更新结果 JSON 主体。

    与 CLI 的 ``extract_json`` 采用相同策略，从每个 ``{`` 位置尝试解码，容忍日志混入标准输出。

    :param stdout: CLI 的标准输出。
    :return: 解析所得的 JSON 对象。无法解析时返回 ``None``。
    """
    decoder = json.JSONDecoder()
    for index, char in enumerate(stdout):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(stdout[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


async def delegate_update(*, force: bool = False, locale: Locale | None = None) -> UpdateOutcome:
    """查找 CLI 并通过子进程执行更新。

    :param force: 为 ``True`` 时追加 ``--force``，已是最新版本的包也会重新安装。
    :param locale: 用于生成提示文案的语言环境，省略时使用默认语言。
    :return: 更新结果。所有失败均会捕获并记录在结果对象中，供调用方读取。
    """
    loc = _resolve_locale(locale)
    location = locate_cli(loc) if locale is not None else locate_cli()
    if location.path is None:
        return UpdateOutcome(location=location, error=loc.t("core.message.update.cli_not_found_error"))
    argv = [*UPDATE_ARGV, *(("--force",) if force else ())]
    returncode, stdout, stderr, timed_out = (
        await _run_cli(location.path, argv, locale=loc) if locale is not None else await _run_cli(location.path, argv)
    )
    outcome = UpdateOutcome(location=location, returncode=returncode, stderr=stderr)
    if timed_out:
        outcome.error = stderr
        return outcome
    outcome.payload = extract_update_payload(stdout)
    if outcome.payload is None:
        outcome.error = loc.t("core.message.update.cli_invalid_json")
    return outcome


def _names(payload: dict, key: str) -> list[str]:
    value = payload.get(key)
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item).strip()]


def _details(payload: dict, key: str, names: list[str], locale: Locale) -> list[str]:
    reasons: dict[str, str] = {}
    for item in payload.get(key) or []:
        if isinstance(item, dict) and item.get("dist"):
            reasons[str(item["dist"])] = str(item.get("reason", "")).strip()
    return [f"{name}{locale.t('message.brackets', msg=reasons[name])}" if reasons.get(name) else name for name in names]


def _tail(text: str, lines: int = OUTPUT_TAIL_LINES) -> str:
    return "\n".join([line for line in text.splitlines() if line.strip()][-lines:])


def _reload_pending(payload: dict, updated: list[str]) -> list[str]:
    # 优先读取 `reload_pending`，缺失时按 `notified` 明细推导，均缺失时按全部已更新包处理。
    if isinstance(payload.get("reload_pending"), list):
        return _names(payload, "reload_pending")
    notified = payload.get("notified")
    if isinstance(notified, list):
        delivered = {str(item.get("dist")) for item in notified if isinstance(item, dict) and item.get("delivered")}
        return [dist for dist in updated if dist not in delivered]
    return list(updated)


def format_update_report(outcome: UpdateOutcome, *, locale: Locale | None = None) -> str:
    """将更新结果格式化为面向会话的反馈文本。

    成功、部分成功、全部失败、超时与未找到 CLI 均有对应文案，所有结果均会完整展示。

    :param outcome: 更新结果对象。
    :param locale: 用于渲染文案的语言环境，省略时使用默认语言。
    :return: 可直接发送至会话的文本。
    """
    loc = _resolve_locale(locale)
    delimiter = loc.t("message.delimiter")

    if outcome.location.path is None:
        return "\n".join(
            [
                loc.t("core.message.update.report.cli_not_found", env=CLI_PATH_ENV),
                loc.t("core.message.update.report.locate_attempts", attempts=delimiter.join(outcome.location.attempts)),
            ]
        )

    source = loc.t("core.message.update.report.source", path=outcome.location.path, returncode=outcome.returncode)
    if outcome.payload is None:
        reason = outcome.error or loc.t("core.message.update.report.unknown_reason")
        lines = [loc.t("core.message.update.report.delegate_failed", source=source, reason=reason)]
        if outcome.stderr:
            lines.append(loc.t("core.message.update.report.stderr", output=_tail(outcome.stderr)))
        lines.append(loc.t("core.message.update.report.manual_check"))
        return "\n".join(lines)

    payload = outcome.payload
    updated = _names(payload, "updated")
    failed = _names(payload, "failed")
    skipped = _names(payload, "skipped")
    planned = _names(payload, "planned")
    if payload.get("dry_run"):
        planned_text = delimiter.join(planned) or loc.t("message.none")
        lines = [loc.t("core.message.update.report.dry_run", planned=planned_text)]
    elif not updated and failed:
        lines = [loc.t("core.message.update.report.all_failed", failed=len(failed), source=source)]
    elif failed:
        lines = [loc.t("core.message.update.report.partial", updated=len(updated), failed=len(failed), source=source)]
    elif updated:
        lines = [loc.t("core.message.update.report.success", updated=len(updated), source=source)]
    else:
        lines = [loc.t("core.message.update.report.up_to_date", source=source)]

    if updated:
        lines.append(loc.t("core.message.update.report.line_updated", items=delimiter.join(updated)))
    if failed:
        lines.append(
            loc.t(
                "core.message.update.report.line_failed",
                items=delimiter.join(_details(payload, "failed_details", failed, loc)),
            )
        )
    if skipped:
        lines.append(
            loc.t(
                "core.message.update.report.line_skipped",
                items=delimiter.join(_details(payload, "skipped_details", skipped, loc)),
            )
        )

    # 缺少 `reload_pending` 字段说明 CLI 版本较旧，此时保守提示重启以使更新生效。
    pending = _reload_pending(payload, updated)
    if pending:
        lines.append(loc.t("core.message.update.report.reload_pending", items=delimiter.join(pending)))
    elif updated:
        lines.append(loc.t("core.message.update.report.reloaded"))
    return "\n".join(lines)


@upd.command("[--force] {{I18N:core.help.update}}", options_desc={"--force": "{I18N:core.help.update.option.force}"})
async def _(msg: Bot.MessageSession, force: bool = False):
    if Bot.Info.binary_mode:
        await msg.finish(I18NContext("core.message.update.binary_mode"))
    outcome = await delegate_update(force=force, locale=msg.session_info.locale)
    await msg.finish(Plain(format_update_report(outcome, locale=msg.session_info.locale), disable_joke=True))
