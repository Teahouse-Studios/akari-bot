"""实例生命周期测试，覆盖后台启动、状态读取与跨进程停止。

验证 ``run --detach`` 后台启动并写入进程记录、``run --status`` 按锁文件推导状态，以及 ``run --stop`` 跨进程终止实例。
运行页的启动、停止、重启与启动指定适配器操作均先弹出模态确认框，确认后才调用数据源。
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from unittest.mock import patch

from typer.testing import CliRunner

from akaribot.cli import i18n
from akaribot.cli.instance import Instance, InstanceMeta
from akaribot.cli.main import app
from akaribot.testing import Tester, func_case

FRAGMENT = Path(__file__).resolve().parents[1] / "fixtures" / "i18n_fragments" / "config_run.json"

# 模拟实例进程会获取锁、写入进程记录、按参数确定是否响应 SIGTERM，然后一直等待。
FAKE_BOT = """#!/usr/bin/env python3
import fcntl, json, os, signal, sys, time

if os.environ.get("FAKE_BOT_IGNORE_TERM") == "1":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
else:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
root = os.environ["AKARI_INSTANCE_DIR"]
lock = os.path.join(root, ".bot.lock")
handle = os.fdopen(os.open(lock, os.O_RDWR | os.O_CREAT, 0o644), "r+")
fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
handle.seek(0)
handle.write(json.dumps({"pid": os.getpid(), "started_at": "2026-01-01T00:00:00+00:00", "argv": sys.argv[1:]}))
handle.truncate()
handle.flush()
while True:
    time.sleep(0.1)
"""


def _use_cli_locale() -> None:
    i18n.build_locale_snapshot(list(i18n.SUPPORTED_LOCALES), [i18n.locales_dir()], "akaribot-cli")
    i18n.connect_locale_snapshot("akaribot-cli")


def _make_instance(root: Path, bot: Path) -> Instance:
    # 非托管实例的解释器由 AKARIBOT_PYTHON 指定，测试据此将模拟实例进程作为解释器启动。
    root.mkdir(parents=True, exist_ok=True)
    Instance.create_dirs(root)
    InstanceMeta.create(root, venv="").save()
    return Instance(root, python_override=bot)


def _fake_bot(root: Path) -> Path:
    bot = root / "fake_bot.py"
    bot.write_text(FAKE_BOT, encoding="utf-8")
    bot.chmod(0o755)
    return bot


def _invoke(args, *, instance_root: Path, bot: Path):
    with patch.dict(os.environ, {"AKARIBOT_PYTHON": str(bot), "AKARI_INSTANCE_DIR": str(instance_root)}):
        return CliRunner().invoke(app, args)


def _status(instance_root: Path, bot: Path) -> dict:
    result = _invoke(["run", "--status", "--json"], instance_root=instance_root, bot=bot)
    return json.loads(result.stdout.strip().splitlines()[-1])


def _wait_lock_held(instance: Instance, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = instance.run_state()
        if state.running and state.pid is not None:
            return True
        time.sleep(0.02)
    return False


def _wait_process_exit(proc: subprocess.Popen, timeout: float = 5.0) -> bool:
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return True


def _wait_stopped(instance: Instance, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not instance.is_running():
            return True
        time.sleep(0.02)
    return False


async def _test_status_reports_stopped_without_lock():
    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        _make_instance(root, bot)
        state = _status(root, bot)
        return state["running"] is False and state["pid"] is None


async def _test_detach_records_pid_and_survives_parent():
    # 后台启动后控制器立即返回，进程记录保存在锁文件中，界面或终端退出不影响后台实例运行。
    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        instance = _make_instance(root, bot)
        try:
            result = _invoke(["run", "--detach", "--json"], instance_root=root, bot=bot)
            started = json.loads(result.stdout.strip().splitlines()[-1])
            held = _wait_lock_held(instance)
            state = _status(root, bot)
            return (
                result.exit_code == 0
                and started["started"] is True
                and held
                and state["running"] is True
                and state["pid"] == started["pid"]
                and state["started_at"]
            )
        finally:
            _invoke(["run", "--stop", "--timeout", "5"], instance_root=root, bot=bot)


async def _test_stop_takes_over_foreign_process():
    # 关键回归测试，由其他控制器（另一个 TUI、终端、systemd）启动的实例，新打开的界面同样可以停止。
    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        instance = _make_instance(root, bot)
        foreign = subprocess.Popen(  # noqa: S603 - 测试模拟对象，参数固定。
            [sys.executable, str(bot)],
            env={**os.environ, "AKARI_INSTANCE_DIR": str(root)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            if not _wait_lock_held(instance):
                return False
            before = _status(root, bot)
            result = _invoke(["run", "--stop", "--timeout", "10"], instance_root=root, bot=bot)
            return (
                before["running"] is True
                and before["pid"] == foreign.pid
                and result.exit_code == 0
                and _wait_stopped(instance)
                and _wait_process_exit(foreign)
            )
        finally:
            if foreign.poll() is None:
                foreign.kill()
                foreign.wait(timeout=10)


async def _test_stop_force_kills_unresponsive_process():
    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        instance = _make_instance(root, bot)
        foreign = subprocess.Popen(  # noqa: S603 - 测试模拟对象，参数固定。
            [sys.executable, str(bot)],
            env={**os.environ, "AKARI_INSTANCE_DIR": str(root), "FAKE_BOT_IGNORE_TERM": "1"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            if not _wait_lock_held(instance):
                return False
            result = _invoke(["run", "--stop", "--timeout", "0.15", "--json"], instance_root=root, bot=bot)
            outcome = json.loads(result.stdout.strip().splitlines()[-1])
            return outcome["stopped"] is True and outcome["forced"] is True and _wait_stopped(instance)
        finally:
            if foreign.poll() is None:
                foreign.kill()
                foreign.wait(timeout=10)


async def _test_stop_when_idle_is_success():
    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        _make_instance(root, bot)
        result = _invoke(["run", "--stop"], instance_root=root, bot=bot)
        return result.exit_code == 0


def _test_json_stop_failure_prevents_restart():
    from types import SimpleNamespace

    from akaribot.cli.commands import run as run_cmd
    from akaribot.cli.process import StopOutcome

    target = SimpleNamespace(stop_running=lambda **_: StopOutcome(False, "failed"))
    with (
        patch.object(run_cmd, "require_instance", return_value=target),
        patch.object(run_cmd, "_start_detached") as start,
    ):
        stopped = CliRunner().invoke(app, ["run", "--stop", "--json"])
        restarted = CliRunner().invoke(app, ["run", "--restart", "--json"])
    return (
        stopped.exit_code == 1
        and restarted.exit_code == 1
        and not json.loads(stopped.stdout)["stopped"]
        and not json.loads(restarted.stdout)["stopped"]
        and not start.called
    )


def _test_json_restart_emits_single_json_object():
    # `run --restart --json` 停止并重启成功时仅输出单个 JSON 对象，便于 TUI 与脚本直接解析。
    from types import SimpleNamespace

    from akaribot.cli.commands import run as run_cmd
    from akaribot.cli.process import StopOutcome

    with TemporaryDirectory(prefix="akari-restart-") as raw:
        root = Path(raw)
        log_path = root / "logs" / "console.log"
        target = SimpleNamespace(
            root=root,
            stop_running=lambda **_: StopOutcome(True, "stopped", forced=False),
            spawn_detached=lambda *_, **__: SimpleNamespace(pid=9876, log_path=log_path),
            is_running=lambda: True,
        )
        with (
            patch.object(run_cmd, "require_instance", return_value=target),
            patch.object(run_cmd, "wait_until", return_value=True),
            patch.object(run_cmd, "_remember_desired"),
        ):
            restarted = CliRunner().invoke(app, ["run", "--restart", "--json"])
    payload = json.loads(restarted.stdout)
    return (
        restarted.exit_code == 0
        and payload["stopped"] is True
        and payload["started"] is True
        and payload["pid"] == 9876
        and payload["forced"] is False
    )


async def _test_stop_refuses_without_record():
    # 锁被持有但文件中无进程记录时直接提示“无法停止”。
    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        instance = _make_instance(root, bot)
        lock = instance.lock_path()
        lock.write_text("", encoding="utf-8")
        handle = lock.open("r+")
        try:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = _invoke(["run", "--stop"], instance_root=root, bot=bot)
            return result.exit_code != 0 and instance.is_running()
        finally:
            handle.close()


async def _test_conflicting_actions_rejected():
    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        _make_instance(root, bot)
        both = _invoke(["run", "--detach", "--status"], instance_root=root, bot=bot)
        mixed = _invoke(["run", "--detach", "--foreground"], instance_root=root, bot=bot)
        return both.exit_code != 0 and mixed.exit_code != 0


async def _test_stop_process_primitive_skips_own_group():
    # 与控制器同组的实例仅能按进程号发送信号，对整组发送信号会连同控制器一起终止。
    from akaribot.cli.process import SystemProcessControl

    control = SystemProcessControl()
    if os.name == "nt":
        return control.process_group(os.getpid()) is None
    sibling = subprocess.Popen(  # noqa: S603 - 测试模拟对象，参数固定。
        [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    leader = subprocess.Popen(  # noqa: S603 - 测试模拟对象，参数固定。
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
    )
    try:
        # 同组但非组长的进程仅按进程号处理。自行创建会话首领的进程可按整组处理。
        return control.process_group(sibling.pid) is None and control.process_group(leader.pid) == leader.pid
    finally:
        for process in (sibling, leader):
            process.kill()
            process.wait(timeout=10)


async def _test_tui_source_takes_over_foreign_process():
    # 界面使用同一执行路径，状态查询与停止均通过 CLI 完成，因此新打开的界面能接管其他控制器启动的实例。
    from akaribot.cli.tui.run import SubprocessRunSource

    with TemporaryDirectory(prefix="akari-life-") as raw:
        root = Path(raw) / "instance"
        bot = _fake_bot(Path(raw))
        instance = _make_instance(root, bot)
        foreign = subprocess.Popen(  # noqa: S603 - 测试模拟对象，参数固定。
            [sys.executable, str(bot)],
            env={**os.environ, "AKARI_INSTANCE_DIR": str(root)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            if not _wait_lock_held(instance):
                return False
            with patch.dict(os.environ, {"AKARIBOT_PYTHON": str(bot)}):
                source = SubprocessRunSource(root=root, timeout=60.0, stop_timeout=10.0)
                records = source.status()
                running = [record for record in records if record.running]
                stopped = source.stop()
                idle = source.status()
            return (
                len(running) == 1
                and running[0].pid == foreign.pid
                and running[0].origin == i18n.t("cli.tui.run.origin_cli")
                and stopped.ok
                and _wait_stopped(instance)
                and not any(record.running for record in idle)
            )
        finally:
            if foreign.poll() is None:
                foreign.kill()
                foreign.wait(timeout=10)


def _running_source():
    from akaribot.cli.tui.run import STATE_RUNNING, ProcessRecord, StaticRunSource

    return StaticRunSource(
        [ProcessRecord(pid=4321, state=STATE_RUNNING, origin=i18n.t("cli.tui.run.origin_cli"), detail="recorded")]
    )


def _choice_text(app, widget_id: str) -> str:
    from akaribot.cli.tui import _compat as compat

    return str(app.screen.query_one(widget_id, compat.Static).render())


def _choice_title(app) -> str:
    return _choice_text(app, "#choice-title")


def _choice_hint(app) -> str:
    return _choice_text(app, "#choice-hint")


def _choice_labels(app) -> list[str]:
    return [str(button.label) for button in app.screen.query("#choice-actions Button")]


async def _wait_choice(app, timeout: float = 5.0) -> bool:
    # 输入框提交后确认框由回调弹出，等待其渲染完成后再校验。
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app.screen.query("#choice-0"):
            return True
        await asyncio.sleep(0.01)
    return False


async def _choose(app, pilot, index: int) -> None:
    # 按钮宽度随文案变化，按坐标点击在长文案下会落在控件范围之外，因此直接通过控件 API 触发。
    from akaribot.cli.tui import _compat as compat

    app.screen.query_one(f"#choice-{index}", compat.Button).press()
    await pilot.pause()


async def _with_run_page(body, source=None, size=(110, 32)):
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.app import TuiApp
    from akaribot.cli.tui.run import StaticRunSource

    chosen = source if source is not None else StaticRunSource()
    app = TuiApp(sources={"run": chosen}, initial_page="run", mascot_provider=None)
    async with compat.app_test(app, size=size) as pilot:
        page = app.query_one("#page-run")
        await pilot.pause()
        await page.wait_for_idle()
        await pilot.pause()
        return await body(app, page, pilot, chosen)


def _test_pending_confirm_gate():
    # 验证防抖检查逻辑本身，同一操作在防抖间隔内仅放行 1 次。
    # 超出防抖间隔、切换操作或重置状态后均立即放行。
    from akaribot.cli.tui import _compat as compat

    gate = compat.PendingConfirm()
    first = gate.accept("stop", now=100.0)
    debounced = gate.accept("stop", now=100.1)
    accepted = gate.accept("stop", now=101.0)
    other = gate.accept("restart", now=101.1)
    gate.reset()
    after_reset = gate.accept("stop", now=101.2)
    return first is True and debounced is False and accepted is True and other is True and after_reset is True


async def _test_run_page_renders_cli_state():
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.app import TuiApp
    from akaribot.cli.tui.run import STATE_RUNNING, ProcessRecord, StaticRunSource

    source = StaticRunSource(
        [ProcessRecord(pid=4321, state=STATE_RUNNING, origin=i18n.t("cli.tui.run.origin_cli"), detail="recorded")]
    )
    app = TuiApp(sources={"run": source}, initial_page="run", mascot_provider=None)
    async with compat.app_test(app, size=(110, 32)) as pilot:
        page = app.query_one("#page-run")
        await pilot.pause()
        await page.wait_for_idle()
        await pilot.pause()
        table = page.table_text
        running = page.running
        page.request_stop()
        await pilot.pause()
        asked = (source.calls["stop"], _choice_hint(app), _choice_title(app))
        await _choose(app, pilot, 0)
        await page.wait_for_idle()
        await pilot.pause()
        calls = dict(source.calls)
        await pilot.press("q")
    expected = i18n.t("cli.tui.run.choice_title", label=i18n.t("cli.tui.run.label_stop"))
    return (
        "4321" in table
        and running
        and asked == (0, i18n.t("cli.tui.run.choice_hint_stop"), expected)
        and calls["stop"] == 1
    )


async def _test_four_paths_confirm_through_modal():
    # 4 条路径均遵循“先弹出模态框，确认后才触发操作”。
    # 仅在模态框确认执行后调用数据源，展示与取消阶段均跳过。
    from akaribot.cli.tui import _compat as compat

    async def body(app, page, pilot, source):
        app.query_one("#start", compat.Button).press()
        await pilot.pause()
        start_hint = _choice_hint(app)
        asked_before = source.calls["start"]
        await pilot.press("escape")
        await pilot.pause()
        cancelled = page.status_text
        await pilot.press("m")
        await pilot.pause()
        await _choose(app, pilot, 0)
        app.screen.query_one("#prompt-input", compat.Input).value = "telegram"
        await pilot.press("enter")
        await _wait_choice(app)
        adapter = (_choice_hint(app), _choice_title(app))
        await _choose(app, pilot, 0)
        await page.wait_for_idle()
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        restart_hint = _choice_hint(app)
        await _choose(app, pilot, 0)
        await page.wait_for_idle()
        await pilot.pause()
        app.query_one("#stop", compat.Button).press()
        await pilot.pause()
        stop_hint = _choice_hint(app)
        labels = _choice_labels(app)
        await _choose(app, pilot, 0)
        await page.wait_for_idle()
        await pilot.pause()
        await pilot.press("q")
        return {
            "start_hint": start_hint,
            "asked_before": asked_before,
            "cancelled": cancelled,
            "adapter": adapter,
            "restart_hint": restart_hint,
            "stop_hint": stop_hint,
            "labels": labels,
            # 文案中不得残留未替换的占位符，二次确认统一通过模态框完成。
            "texts": (start_hint, cancelled, *adapter, restart_hint, stop_hint, *labels),
            "calls": dict(source.calls),
            "adapters": list(source.adapters),
        }

    observed = await _with_run_page(body)
    calls = observed["calls"]
    return (
        observed["start_hint"] == i18n.t("cli.tui.run.choice_hint_start")
        and observed["asked_before"] == 0
        and observed["cancelled"] == i18n.t("cli.tui.run.choice_cancelled", label=i18n.t("cli.tui.run.label_start"))
        and observed["adapter"]
        == (
            i18n.t("cli.tui.run.choice_hint_start_adapter", platform="telegram"),
            i18n.t("cli.tui.run.choice_title", label=i18n.t("cli.tui.run.label_adapter_start")),
        )
        and observed["restart_hint"] == i18n.t("cli.tui.run.choice_hint_restart")
        and observed["stop_hint"] == i18n.t("cli.tui.run.choice_hint_stop")
        and observed["labels"] == [i18n.t("cli.tui.run.choice_run"), i18n.t("cli.tui.run.choice_cancel")]
        and all("${" not in text for text in observed["texts"])
        and calls["start"] == 1
        and calls["restart"] == 1
        and calls["stop"] == 1
        and observed["adapters"] == ["telegram"]
    )


async def _test_repeat_trigger_keeps_one_modal():
    # 同一操作连续触发仅弹出 1 层模态框。切换操作会重新弹出，2 个操作均不执行。
    source = _running_source()

    async def body(app, page, pilot, source):
        page.request_stop()
        await pilot.pause()
        page.request_stop()
        await pilot.pause()
        after_repeat = len(app.screen_stack)
        page.request_restart()
        await pilot.pause()
        after_switch = len(app.screen_stack)
        for _ in range(2):
            await pilot.press("escape")
            await pilot.pause()
        await pilot.press("q")
        return (after_repeat, after_switch), dict(source.calls)

    openings, calls = await _with_run_page(body, source)
    return openings == (2, 3) and calls["stop"] == 0 and calls["restart"] == 0


async def _test_show_page_resets_confirmation():
    # 切换页面后重置待确认状态，回到运行页后同一操作会重新弹出模态框。
    source = _running_source()

    async def body(app, page, pilot, source):
        page.request_stop()
        await pilot.pause()
        before = len(app.screen_stack)
        app.show_page("misc")
        await pilot.pause()
        app.show_page("run")
        await pilot.pause()
        page.request_stop()
        await pilot.pause()
        after = len(app.screen_stack)
        for _ in range(2):
            await pilot.press("escape")
            await pilot.pause()
        await pilot.press("q")
        return before, after, dict(source.calls)

    before, after, calls = await _with_run_page(body, source)
    return before == 2 and after == 3 and calls["stop"] == 0


async def _test_refresh_invalidates_confirmation():
    # 手动刷新后状态可能变化，待确认状态随之重置，同一操作会重新弹出模态框。
    source = _running_source()

    async def body(app, page, pilot, source):
        page.request_stop()
        await pilot.pause()
        before = len(app.screen_stack)
        page.action_refresh()
        await page.wait_for_idle()
        await pilot.pause()
        page.request_stop()
        await pilot.pause()
        after = len(app.screen_stack)
        for _ in range(2):
            await pilot.press("escape")
            await pilot.pause()
        await pilot.press("q")
        return before, after, dict(source.calls)

    before, after, calls = await _with_run_page(body, source)
    return before == 2 and after == 3 and calls["stop"] == 0


async def _test_poll_keeps_confirmation():
    # 周期轮询保持待确认状态，同一操作在防抖间隔内仅保留单层模态框并正常完成确认。
    source = _running_source()

    async def body(app, page, pilot, source):
        page.request_stop()
        await pilot.pause()
        page._on_tick()
        await page.wait_for_idle()
        await pilot.pause()
        page.request_stop()
        await pilot.pause()
        depth = len(app.screen_stack)
        await _choose(app, pilot, 0)
        await page.wait_for_idle()
        await pilot.pause()
        await pilot.press("q")
        return depth, dict(source.calls)

    depth, calls = await _with_run_page(body, source)
    return depth == 2 and calls["stop"] == 1


async def _test_adapter_start_collects_platform():
    # “更多”菜单中的启动指定适配器先弹出输入框以接收平台名称。
    # 提交后弹出确认框，确认“执行”后才将平台名称传递给数据源。
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.run import StaticRunSource

    async def body(app, page, pilot, source):
        await pilot.press("m")
        await pilot.pause()
        await _choose(app, pilot, 0)
        opened = len(app.screen_stack) > 1
        app.screen.query_one("#prompt-input", compat.Input).value = "telegram"
        await pilot.press("enter")
        await _wait_choice(app)
        asked = (source.calls["start"], _choice_hint(app), _choice_title(app))
        await _choose(app, pilot, 0)
        await page.wait_for_idle()
        await pilot.pause()
        await pilot.press("q")
        return opened, asked, source.calls["start"], list(source.adapters)

    opened, asked, starts, adapters = await _with_run_page(body, StaticRunSource())
    expected = i18n.t("cli.tui.run.choice_hint_start_adapter", platform="telegram")
    title = i18n.t("cli.tui.run.choice_title", label=i18n.t("cli.tui.run.label_adapter_start"))
    return opened and asked == (0, expected, title) and starts == 1 and adapters == ["telegram"]


async def _test_foreground_only_prints_command():
    # 指定 `--foreground` 时进程会占用终端，界面仅显示命令与说明供手动运行。
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.run import StaticRunSource

    async def body(app, page, pilot, source):
        await pilot.press("m")
        await pilot.pause()
        await _choose(app, pilot, 0)
        app.screen.query_one("#prompt-input", compat.Input).value = "telegram"
        await pilot.press("enter")
        await _wait_choice(app)
        await pilot.press("escape")
        await pilot.pause()
        with mock.patch.object(compat, "notify") as notify:
            await pilot.press("m")
            await pilot.pause()
            await _choose(app, pilot, 1)
            message = notify.call_args.args[1] if notify.call_args else ""
        hint = (message, page.status_text, dict(source.calls))
        await pilot.press("q")
        return hint

    (message, status, calls) = await _with_run_page(body, StaticRunSource())
    command = "akaribot run --foreground --adapter telegram"
    return (
        message == i18n.t("cli.tui.run.foreground_hint", command=command)
        and status
        and calls["start"] == 0
        and calls["restart"] == 0
    )


async def _test_subprocess_start_passes_adapter():
    # 仅启动指定适配器时，命令参数中必须包含 `--adapter <平台>`。
    from akaribot.cli.tui.run import SubprocessRunSource

    seen: list[list[str]] = []

    def runner(argv, **kwargs):
        seen.append([str(item) for item in argv])
        payload = json.dumps({"started": True, "pid": 7, "log": "/tmp/run.log"})
        return subprocess.CompletedProcess(argv, 0, stdout=payload, stderr="")

    with TemporaryDirectory(prefix="akari-run-") as raw:
        source = SubprocessRunSource(root=Path(raw), runner=runner)
        result = source.start(adapter="telegram")
    argv = seen[0] if seen else []
    return result.ok and "--detach" in argv and "--adapter" in argv and argv[argv.index("--adapter") + 1] == "telegram"


async def _test_subprocess_restart_uses_single_cli_call():
    # `SubprocessRunSource.restart` 通过单次 `run --restart --json` 完成重启，并遵循明确指定的 root 优先级。
    from akaribot.cli.tui import context
    from akaribot.cli.tui.run import SubprocessRunSource

    seen: list[tuple[list[str], str]] = []

    def runner(argv, **kwargs):
        seen.append(([str(item) for item in argv], str(kwargs.get("cwd") or "")))
        payload = json.dumps({"stopped": True, "forced": False, "started": True, "pid": 42, "log": "/tmp/run.log"})
        return subprocess.CompletedProcess(argv, 0, stdout=payload, stderr="")

    with TemporaryDirectory(prefix="akari-run-restart-") as raw:
        explicit = (Path(raw) / "explicit").resolve()
        active = (Path(raw) / "active").resolve()
        explicit.mkdir()
        active.mkdir()
        previous = context.active_root()
        context.set_active_root(active)
        try:
            source = SubprocessRunSource(root=explicit, runner=runner)
            result = source.restart()
        finally:
            context.set_active_root(previous)
    return (
        result.ok
        and len(seen) == 1
        and "--restart" in seen[0][0]
        and "--json" in seen[0][0]
        and seen[0][1] == str(explicit)
    )


async def _test_low_frequency_bindings_stay_out_of_footer():
    # 操作行已有按钮的功能隐藏于页脚，确保 80 列宽度下可容纳全局快捷键。
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.run import RunPage

    async def body(app, page, pilot, source):
        footer = app.query_one(compat.Footer)
        actions = {"start", "stop", "restart", "more", "refresh"}
        keys = []
        # 高并发下页脚依赖刷新后重建子控件，先等待目标键位挂载完成再核对数量与宽度。
        for _ in range(20):
            keys = [child for child in footer.children if getattr(child, "action", "") in actions]
            if len(keys) >= 3 and all(compat.widget_cells(child)[0] > 0 for child in keys):
                break
            await pilot.pause(0.05)
        width = sum(compat.widget_cells(child)[0] for child in keys)
        await pilot.press("q")
        return len(keys), width

    count, width = await _with_run_page(body, size=(80, 24))
    visible = tuple(binding.key for binding in RunPage.BINDINGS if binding.show)
    hidden = tuple(binding.key for binding in RunPage.BINDINGS if not binding.show)
    return count == 3 and width <= 80 and visible == ("s", "x", "r") and hidden == ("ctrl+r", "m", "l")


@func_case
async def test_run_lifecycle(tester: Tester):
    """cli.run 实例生命周期（后台启动、状态、跨进程停止）测试"""
    from akaribot.cli.tui import _compat as compat

    _use_cli_locale()
    if os.name == "nt":
        # 模拟实例进程依赖 fcntl 获取锁，Windows 环境下跳过该用例。
        return tester
    await tester.test(_test_status_reports_stopped_without_lock, "未运行时状态为空")
    await tester.test(_test_detach_records_pid_and_survives_parent, "后台启动写入进程记录并可正常读取")
    await tester.test(_test_stop_takes_over_foreign_process, "可停止由其他控制器启动的实例")
    await tester.test(_test_stop_force_kills_unresponsive_process, "忽略 SIGTERM 信号的实例会被强制终止")
    await tester.test(_test_stop_when_idle_is_success, "未运行时停止视为成功")
    await tester.test(_test_json_stop_failure_prevents_restart, "JSON 模式停止失败时返回非零退出码并中止重启")
    await tester.test(_test_json_restart_emits_single_json_object, "JSON 重启成功仅输出单个 JSON 对象")
    await tester.test(_test_stop_refuses_without_record, "缺少进程记录时拒绝停止")
    await tester.test(_test_conflicting_actions_rejected, "互斥操作选项被拒绝")
    await tester.test(_test_stop_process_primitive_skips_own_group, "同组进程仅按进程号处理")
    await tester.test(_test_tui_source_takes_over_foreign_process, "界面数据源可接管其他控制器启动的实例")
    await tester.test(_test_subprocess_start_passes_adapter, "仅启动指定适配器时命令参数包含 --adapter")
    await tester.test(
        _test_subprocess_restart_uses_single_cli_call, "重启仅调用 1 次 run --restart 且明确指定的目录优先"
    )
    await tester.test(_test_pending_confirm_gate, "待确认检查的防抖与状态重置")
    # 放大防抖间隔，使“连续触发同一操作”与“刷新后重新确认”不依赖 2 次调用之间的真实耗时。
    with mock.patch.object(compat.PendingConfirm, "debounce", 60.0):
        await tester.test(_test_repeat_trigger_keeps_one_modal, "连续触发同一操作仅保留单层模态框，切换操作后重新弹出")
        await tester.test(_test_show_page_resets_confirmation, "切换页面后重置待确认状态")
        await tester.test(_test_refresh_invalidates_confirmation, "手动刷新后重置待确认状态")
        await tester.test(_test_poll_keeps_confirmation, "周期轮询保留待确认状态")
    # 用例中的 2 次按键几乎同时发生，缩短防抖间隔以避免每条确认均等待 0.4 秒。
    with mock.patch.object(compat.PendingConfirm, "debounce", 0.0):
        await tester.test(_test_run_page_renders_cli_state, "运行页展示 CLI 记录并在模态框确认后停止实例")
        await tester.test(_test_four_paths_confirm_through_modal, "4 条启动与停止路径均先弹出模态确认框")
        await tester.test(_test_adapter_start_collects_platform, "仅启动指定适配器")
        await tester.test(_test_foreground_only_prints_command, "前台运行仅显示命令供手动执行")
        await tester.test(_test_low_frequency_bindings_stay_out_of_footer, "低频快捷键未显示在页脚中")
    return tester
