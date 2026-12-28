"""TUI 自检与无界面基本检查实现。

提供 ``--self-check`` 诊断与 ``--headless`` 无界面基本检查，运行期间统一使用静态数据源或真实子进程。
"""

from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import dataclass
from typing import Any

from akaribot.cli import i18n

LEVEL_OK = "ok"
LEVEL_WARN = "warn"
LEVEL_SKIP = "skip"
LEVEL_FAIL = "fail"

# 检查未执行或失败时，自检均判定为失败并返回非零退出码。
BLOCKING_LEVELS = (LEVEL_SKIP, LEVEL_FAIL)

DASHBOARD_PAGE = "dashboard"
MODULES_PAGE = "modules"
# 首屏必须检查的控件缺失表明页面未完成初始化。
FIRST_SCREEN_WIDGETS = ("#setup", "#instance-list", "#fields")


def echo(message: object = "", *, err: bool = False, file: Any = None) -> None:
    """向标准输出或指定文本流写入单行诊断消息。

    :param message: 输出内容。
    :param err: 未指定 ``file`` 时是否写入标准错误流。
    :param file: 可选目标文本流。
    """
    stream = file if file is not None else (sys.stderr if err else sys.stdout)
    print(message, file=stream)


@dataclass(frozen=True)
class CheckResult:
    """一条诊断结果。

    :param level: ``ok``、``warn``、``skip`` 或 ``fail``。``warn`` 表示环境提示，``skip`` 表示检查未执行。
    :param name: 检查项名称。
    :param detail: 实测结果说明。
    """

    level: str
    name: str
    detail: str

    def render(self) -> str:
        """返回单行输出文本。"""
        return i18n.t("cli.tui_cmd.result_line", level=f"{self.level:>4}", name=self.name, detail=self.detail)


def self_check_sources() -> dict[str, Any]:
    """构造自检与无界面截图使用的静态数据源集合。"""
    from akaribot.cli.tui.adapters import StaticAdapterSource
    from akaribot.cli.tui.config import StaticConfigSource
    from akaribot.cli.tui.dashboard import (
        StaticDashboardSource,
        StaticInstanceListSource,
        StaticServiceControl,
        StaticSetupSummarySource,
    )
    from akaribot.cli.tui.database import StaticDatabaseSource
    from akaribot.cli.tui.dev import StaticDevSource
    from akaribot.cli.tui.docs import StaticDocsSource
    from akaribot.cli.tui.doctor import StaticDoctorSource
    from akaribot.cli.tui.environment import StaticEnvironmentSource
    from akaribot.cli.tui.logs import StaticLogSource
    from akaribot.cli.tui.misc import StaticMiscSource
    from akaribot.cli.tui.run import StaticRunSource

    return {
        "dashboard": StaticDashboardSource(),
        "dashboard_instances": StaticInstanceListSource(),
        "dashboard_service": StaticServiceControl(),
        "dashboard_setup": StaticSetupSummarySource(),
        "environment": StaticEnvironmentSource(),
        "database": StaticDatabaseSource(),
        "adapters": StaticAdapterSource(),
        "config": StaticConfigSource(),
        "logs": StaticLogSource(),
        "run": StaticRunSource(),
        "dev": StaticDevSource(),
        "docs": StaticDocsSource(),
        "doctor": StaticDoctorSource(),
        "misc": StaticMiscSource(),
    }


def run_headless(*, mouse: bool = False) -> int:
    """在无终端环境中检查默认首屏与模块页。

    :param mouse: 与交互入口保持一致的鼠标追踪选项，在无终端环境中忽略。
    :return: 2 项检查均通过时为 0，否则为 1。
    """
    from akaribot.cli.tui.app import TuiApp, stylesheet_summary
    from akaribot.cli.tui.modules import SubprocessModuleSource

    del mouse
    started = time.monotonic()
    first_screen = TuiApp(boot_started_at=started)
    first_failure = _smoke_first_screen(first_screen)
    # 隐藏页面采用按需加载，因此使用独立应用实例检查模块页的数据读取。
    modules = TuiApp(source=SubprocessModuleSource(), initial_page=MODULES_PAGE, boot_started_at=time.monotonic())
    modules_failure, rows = _smoke_modules(modules)
    calls = _source_calls(modules)

    if first_failure:
        echo(i18n.t("cli.tui_cmd.headless_failed", error=first_failure), err=True)
    else:
        echo(
            i18n.t(
                "cli.tui_cmd.headless_first_ok",
                page=first_screen.active_page,
                widgets=i18n.t("cli.common.list_separator").join(FIRST_SCREEN_WIDGETS),
            )
        )
    if modules_failure:
        echo(i18n.t("cli.tui_cmd.headless_failed", error=modules_failure), err=True)
    elif rows:
        echo(i18n.t("cli.tui_cmd.headless_modules_ok", rows=rows, calls=calls))
    else:
        echo(i18n.t("cli.tui_cmd.headless_modules_empty", calls=calls))
    sheet = stylesheet_summary()
    echo(
        i18n.t(
            "cli.tui_cmd.headless_summary",
            origin=sheet["origin"],
            lines=sheet["lines"],
            sha256=sheet["sha256"],
            startup=f"{first_screen.startup_ms:.0f}",
            first_paint=f"{first_screen.first_paint_ms:.0f}",
            ms=f"{(time.monotonic() - started) * 1000.0:.0f}",
        )
    )
    return 1 if first_failure or modules_failure else 0


def _smoke_first_screen(app_instance: Any) -> str:
    from akaribot.cli.tui import _compat as compat

    async def probe() -> str:
        async with compat.app_test(app_instance, size=(80, 24)) as pilot:
            failure = await _first_screen_failure(app_instance, app_instance.page(DASHBOARD_PAGE), pilot)
            await pilot.press("q")
            return failure

    try:
        return asyncio.run(probe())
    except Exception as error:  # noqa: BLE001 - 检查失败必须转换为非零退出码。
        return f"{type(error).__name__}: {error}"


def _smoke_modules(app_instance: Any) -> tuple[str, int]:
    from akaribot.cli.tui import _compat as compat

    async def probe() -> tuple[str, int]:
        async with compat.app_test(app_instance, size=(80, 24)) as pilot:
            page = app_instance.modules_page()
            failure = await _modules_failure(app_instance, page, pilot)
            rows = len(page.visible_records)
            await pilot.press("q")
            return failure, rows

    try:
        return asyncio.run(probe())
    except Exception as error:  # noqa: BLE001 - 检查失败必须转换为非零退出码。
        return f"{type(error).__name__}: {error}", 0


async def _first_screen_failure(app_instance: Any, page: Any, pilot: Any) -> str:
    # run_worker 在下一轮消息循环中注册任务，需要等待后再读取页面状态。
    await pilot.pause()
    failure = await _page_failure(page, pilot)
    if failure:
        return failure
    if app_instance.active_page != DASHBOARD_PAGE:
        return i18n.t("cli.tui_cmd.headless_page_bad", page=app_instance.active_page, expected=DASHBOARD_PAGE)
    missing = _missing_widgets(app_instance, FIRST_SCREEN_WIDGETS)
    if missing:
        return i18n.t(
            "cli.tui_cmd.headless_first_widgets_bad", missing=i18n.t("cli.common.list_separator").join(missing)
        )
    if app_instance.focused is None:
        return i18n.t("cli.tui_cmd.headless_first_focus_bad")
    return ""


async def _modules_failure(app_instance: Any, page: Any, pilot: Any) -> str:
    await pilot.pause()
    failure = await _page_failure(page, pilot)
    if failure:
        return failure
    if app_instance.active_page != MODULES_PAGE:
        return i18n.t("cli.tui_cmd.headless_page_bad", page=app_instance.active_page, expected=MODULES_PAGE)
    calls = _source_calls(app_instance)
    if calls < 1:
        return i18n.t("cli.tui_cmd.headless_modules_uncalled", calls=calls)
    return ""


def _missing_widgets(app_instance: Any, selectors: tuple[str, ...]) -> list[str]:
    missing: list[str] = []
    for selector in selectors:
        try:
            app_instance.query_one(selector)
        except Exception:  # noqa: BLE001 - 未挂载与选择器不存在均按控件缺失处理。
            missing.append(selector)
    return missing


def _source_calls(app_instance: object) -> int:
    source = getattr(app_instance, "module_source", None)
    calls = getattr(source, "calls", None)
    if isinstance(calls, dict):
        return int(calls.get("list", 0))
    return -1


def run_self_check() -> int:
    """运行界面诊断并返回进程退出码。

    :return: 0 表示全部检查通过或仅有警告。1 表示存在 ``fail`` 项或 ``skip`` 项。
    """
    results: list[CheckResult] = []
    results.extend(_check_environment())
    results.extend(_check_stylesheet())
    results.extend(_check_resources())
    results.extend(_check_width())
    results.append(_check_boot())
    results.append(_check_available_and_progress())
    results.append(_check_page_navigation())
    results.append(_check_multi_select())
    results.append(_check_adapter_install())
    results.append(_check_theme())
    results.append(_check_mascot_slot())
    return _report_self_check(results)


def _report_self_check(results: list[CheckResult]) -> int:
    for result in results:
        stream = sys.stderr if result.level in BLOCKING_LEVELS else sys.stdout
        echo(result.render(), file=stream)
    failures = [result for result in results if result.level == LEVEL_FAIL]
    skipped = [result for result in results if result.level == LEVEL_SKIP]
    warnings = [result for result in results if result.level == LEVEL_WARN]
    if skipped:
        echo(
            i18n.t(
                "cli.tui_cmd.self_check_blocked",
                failures=len(failures),
                skipped=len(skipped),
                warnings=len(warnings),
            ),
            err=True,
        )
        return 1
    if failures:
        echo(i18n.t("cli.tui_cmd.self_check_failed", failures=len(failures), warnings=len(warnings)), err=True)
        return 1
    echo(i18n.t("cli.tui_cmd.self_check_ok", passed=len(results) - len(warnings), warnings=len(warnings)))
    return 0


def _check_multi_select() -> CheckResult:
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.app import TuiApp
    from akaribot.cli.tui.modules import ModuleRecord, StaticModuleSource

    records = [
        ModuleRecord(name="alpha", dist="akari-bot-module-alpha", version="1.0.0", state="installed"),
        ModuleRecord(name="bravo", dist="akari-bot-module-bravo", version="0.9.0", state="available"),
        ModuleRecord(name="charlie", dist="akari-bot-module-charlie", version="0.9.0", state="available"),
    ]
    source = StaticModuleSource(
        records=records, available=records, stream_lines=["Resolved 1 package", "Installed 1 package"]
    )
    app_instance = TuiApp(
        source=source,
        sources=self_check_sources(),
        initial_page="modules",
        boot_started_at=time.monotonic(),
        mascot_provider=None,
        persist_prefs=False,
    )

    async def probe() -> tuple[int, int, list[str]]:
        async with compat.app_test(app_instance, size=(100, 30)) as pilot:
            page = app_instance.modules_page()
            await page.wait_for_idle()
            await pilot.pause()
            await pilot.press("space")
            await pilot.pause()
            await pilot.press("shift+down")
            await pilot.pause()
            await pilot.press("shift+down")
            await pilot.pause()
            selected = len(page._selected)
            # 安装前弹出确认框，焦点位于确认按钮上。
            page.request_install()
            await pilot.pause()
            await pilot.press("enter")
            await page.wait_for_idle()
            await pilot.pause()
            await pilot.press("q")
            return selected, len(page.visible_records), list(source.installed)

    try:
        selected, total, installed = asyncio.run(probe())
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留异常详情。
        return CheckResult(LEVEL_FAIL, i18n.t("cli.tui_cmd.check_multi_select"), f"{type(error).__name__}: {error}")
    if selected != 3 or installed != ["akari-bot-module-bravo", "akari-bot-module-charlie"]:
        return CheckResult(
            LEVEL_FAIL,
            i18n.t("cli.tui_cmd.check_multi_select"),
            i18n.t(
                "cli.tui_cmd.check_multi_select_bad",
                selected=selected,
                total=total,
                installed=i18n.t("cli.common.list_separator").join(installed) or "-",
            ),
        )
    return CheckResult(
        LEVEL_OK,
        i18n.t("cli.tui_cmd.check_multi_select"),
        i18n.t("cli.tui_cmd.check_multi_select_detail", total=total, installed=len(installed)),
    )


def _check_page_navigation(sources: dict[str, Any] | None = None) -> CheckResult:
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.app import PAGES, TuiApp
    from akaribot.cli.tui.modules import ModuleRecord, StaticModuleSource

    source = StaticModuleSource(
        [ModuleRecord(name="dice", dist="akari-bot-module-dice", version="1.0.0", summary="骰子", state="installed")]
    )
    app_instance = TuiApp(
        source=source,
        sources=sources if sources is not None else self_check_sources(),
        initial_page="modules",
        boot_started_at=time.monotonic(),
        mascot_provider=None,
        persist_prefs=False,
    )

    async def probe() -> tuple[list[str], list[str], list[str]]:
        mismatched: list[str] = []
        unfocused: list[str] = []
        broken: list[str] = []
        async with compat.app_test(app_instance, size=(100, 30)) as pilot:
            await pilot.pause()
            for key, title_key, _ in PAGES:
                app_instance.show_page(key)
                await pilot.pause()
                failure = await _page_failure(app_instance.page(key), pilot)
                if failure:
                    broken.append(i18n.t("cli.tui_cmd.check_page_failure", title=i18n.t(title_key), error=failure))
                nav = app_instance.query_one("#nav", compat.ListView)
                visible = app_instance.query_one(f"#page-{key}").display
                # 侧边栏包含分组标题，且默认折叠的分组高亮位于标题行上。
                if (
                    app_instance.active_page != key
                    or compat.highlighted_index(nav) != app_instance.nav_highlight_position(key)
                    or not visible
                ):
                    mismatched.append(key)
                if app_instance.focused is None:
                    unfocused.append(key)
            await pilot.press("q")
        return mismatched, unfocused, broken

    try:
        mismatched, unfocused, broken = asyncio.run(probe())
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留异常详情。
        return CheckResult(LEVEL_FAIL, i18n.t("cli.tui_cmd.check_navigation"), f"{type(error).__name__}: {error}")
    problems: list[str] = []
    if mismatched or unfocused:
        problems.append(
            i18n.t(
                "cli.tui_cmd.check_navigation_bad",
                count=len(PAGES),
                mismatched=i18n.t("cli.common.list_separator").join(mismatched) or "-",
                unfocused=i18n.t("cli.common.list_separator").join(unfocused) or "-",
            )
        )
    if broken:
        problems.append(i18n.t("cli.common.list_separator").join(broken))
    if problems:
        return CheckResult(
            LEVEL_FAIL,
            i18n.t("cli.tui_cmd.check_navigation"),
            i18n.t("cli.tui.common.error_separator").join(problems),
        )
    return CheckResult(
        LEVEL_OK,
        i18n.t("cli.tui_cmd.check_navigation"),
        i18n.t("cli.tui_cmd.check_navigation_detail", count=len(PAGES)),
    )


async def _page_failure(page: Any, pilot: Any) -> str:
    # 已完成的后台任务会从 app.workers 移除，需要提前保留任务对象以读取错误状态。
    workers = list(page.app.workers)
    failure = ""
    try:
        await page.wait_for_idle()
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留异常详情。
        failure = f"{type(error).__name__}: {error}"
    await pilot.pause()
    if not failure:
        for worker in workers:
            if worker.error is not None:
                failure = f"{type(worker.error).__name__}: {worker.error}"
                break
    if not failure:
        failure = str(getattr(page, "last_error", ""))
    # 子进程错误可能包含多行输出，合并为单行以维持每项诊断占 1 行的输出格式。
    return " ".join(failure.split())


async def _settle(pilot: Any, done: Any, timeout: float = 5.0) -> bool:
    # 单次 pause 仅推进 1 帧，低速平台上后台任务可能尚未写入结果，立即检查条件会误判定为失败。
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await pilot.pause()
        if done():
            return True
        await asyncio.sleep(0.02)
    return done()


def _check_available_and_progress() -> CheckResult:
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.app import TuiApp
    from akaribot.cli.tui.modules import ModuleRecord, StaticModuleSource

    installed = ModuleRecord(
        name="dice", dist="akari-bot-module-dice", version="1.0.0", summary="骰子", state="installed"
    )
    candidate = ModuleRecord(
        name="wiki", dist="akari-bot-module-wiki", version="0.2.0", summary="维基", state="available"
    )
    source = StaticModuleSource(
        records=[installed],
        available=[installed, candidate],
        stream_lines=["Resolved 2 packages", "Installed 2 packages"],
    )
    app_instance = TuiApp(
        source=source,
        sources=self_check_sources(),
        initial_page="modules",
        boot_started_at=time.monotonic(),
        mascot_provider=None,
        persist_prefs=False,
    )

    async def probe() -> tuple[int, int, tuple[str, ...], str]:
        async with compat.app_test(app_instance, size=(100, 30)) as pilot:
            page = app_instance.modules_page()
            await page.wait_for_idle()
            await _settle(pilot, lambda: len(page.visible_records) == 2)
            before = len(page.visible_records)
            list_view = page.query_one("#module-list", compat.ListView)
            list_view.index = next(index for index, record in enumerate(page.visible_records) if not record.installed)
            await pilot.pause()
            page.request_install()
            await pilot.pause()
            await pilot.press("enter")
            await page.wait_for_idle()
            await _settle(pilot, lambda: len(page.stream_lines) >= 2)
            lines = page.stream_lines
            status = page.status_text
            page.query_one("#installed-only", compat.Checkbox).value = True
            await page.wait_for_idle()
            await _settle(pilot, lambda: len(page.visible_records) < before)
            after = len(page.visible_records)
            await pilot.press("q")
            return before, after, lines, status

    try:
        before, after, lines, status = asyncio.run(probe())
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留异常详情。
        return CheckResult(LEVEL_FAIL, i18n.t("cli.tui_cmd.check_available"), f"{type(error).__name__}: {error}")
    if after >= before or len(lines) < 2:
        return CheckResult(
            LEVEL_FAIL,
            i18n.t("cli.tui_cmd.check_available"),
            i18n.t("cli.tui_cmd.check_available_bad", before=before, after=after, lines=len(lines)),
        )
    return CheckResult(
        LEVEL_OK,
        i18n.t("cli.tui_cmd.check_available"),
        i18n.t(
            "cli.tui_cmd.check_available_detail",
            before=before,
            after=after,
            lines=len(lines),
            last=lines[-1],
            status=status,
        ),
    )


def _check_theme() -> CheckResult:
    from akaribot.cli.tui import _compat as compat

    try:
        app_instance = compat.App()
        compat.install_akari_themes(app_instance)
        variables = app_instance.get_css_variables()
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留异常详情。
        return CheckResult(LEVEL_FAIL, i18n.t("cli.tui_cmd.check_theme"), f"{type(error).__name__}: {error}")
    primary = str(variables.get("primary", "")).lower()
    expected = compat.AKARI_DARK_PALETTE["primary"].lower()
    if app_instance.theme != compat.AKARI_THEME_DARK or primary != expected:
        return CheckResult(
            LEVEL_FAIL,
            i18n.t("cli.tui_cmd.check_theme"),
            i18n.t("cli.tui_cmd.check_theme_bad", name=app_instance.theme, primary=primary),
        )
    return CheckResult(
        LEVEL_OK,
        i18n.t("cli.tui_cmd.check_theme"),
        i18n.t("cli.tui_cmd.check_theme_detail", name=app_instance.theme, primary=primary),
    )


def _check_mascot_slot() -> CheckResult:
    from akaribot.cli.tui import slots

    title = i18n.t("cli.tui_cmd.check_mascot_slot")
    report = slots.probe_mascot_slot()
    if report.provider is not None:
        descriptor = report.provider.descriptor
        return CheckResult(
            LEVEL_OK,
            title,
            i18n.t(
                "cli.tui_cmd.check_mascot_slot_ok",
                title=report.title,
                min_size=int(getattr(descriptor, "min_size", 25)),
                max_size=int(getattr(descriptor, "max_size", 100)),
            ),
        )
    if not report.discovered:
        return CheckResult(LEVEL_OK, title, i18n.t("cli.tui_cmd.check_mascot_slot_absent"))
    discovered = i18n.t("cli.common.list_separator").join(report.discovered)
    return CheckResult(
        LEVEL_WARN,
        title,
        i18n.t("cli.tui_cmd.check_mascot_slot_error", discovered=discovered, reason=report.reason),
    )


def _check_adapter_install() -> CheckResult:
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.adapters import AdapterRecord, AdapterSnapshot, StaticAdapterSource
    from akaribot.cli.tui.app import TuiApp

    installed = AdapterRecord(
        platform="telegram",
        client_name="Telegram",
        table="bot_telegram",
        enable=True,
        enabled=True,
        installed=True,
    )
    source = StaticAdapterSource(
        snapshot=AdapterSnapshot(instances=(installed,), instance_root="/tmp/inst"),
        available=(
            AdapterRecord(platform="discord", installed=False),
            AdapterRecord(platform="telegram", installed=True),
        ),
        install_lines=["Resolved 1 package", "Installed 1 package"],
    )
    app_instance = TuiApp(
        sources={**self_check_sources(), "adapters": source},
        initial_page="adapters",
        boot_started_at=time.monotonic(),
        mascot_provider=None,
        persist_prefs=False,
    )

    async def probe() -> tuple[list[str], str, list[str]]:
        async with compat.app_test(app_instance, size=(120, 34)) as pilot:
            page = app_instance.page("adapters")
            await page.wait_for_idle()
            await pilot.pause()
            order = page._records_in_row_order()
            label = str(page.query_one("#install", compat.Button).label)
            # 实例列表仅显示已安装或已启用的平台，未安装平台通过安装对话框选择后安装。
            await pilot.press("i")
            await pilot.pause()
            await pilot.press("enter")
            await page.wait_for_idle()
            await pilot.pause()
            await pilot.press("q")
            return [record.platform for record in order], label, list(source.installed)

    try:
        platforms, label, installed_now = asyncio.run(probe())
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留异常详情。
        return CheckResult(LEVEL_FAIL, i18n.t("cli.tui_cmd.check_adapter_install"), f"{type(error).__name__}: {error}")
    if platforms != ["telegram"] or installed_now != ["discord"]:
        return CheckResult(
            LEVEL_FAIL,
            i18n.t("cli.tui_cmd.check_adapter_install"),
            i18n.t(
                "cli.tui_cmd.check_adapter_install_bad",
                platforms=i18n.t("cli.common.list_separator").join(platforms) or "-",
                label=label,
                installed=i18n.t("cli.common.list_separator").join(installed_now) or "-",
            ),
        )
    return CheckResult(
        LEVEL_OK,
        i18n.t("cli.tui_cmd.check_adapter_install"),
        i18n.t("cli.tui_cmd.check_adapter_install_detail", count=len(platforms), installed=len(installed_now)),
    )


def _check_environment() -> list[CheckResult]:
    from akaribot.cli.tui import _compat as compat

    results: list[CheckResult] = []
    pinned, message = compat.check_textual_version()
    name = i18n.t("cli.tui_cmd.check_textual_version")
    # compat 消息已包含检查项名称，需要去除前缀以避免重复输出。
    detail = message.removeprefix(f"{name}：").removeprefix(f"{name}: ")
    results.append(
        CheckResult(
            LEVEL_OK if pinned else LEVEL_FAIL,
            name,
            i18n.t("cli.tui_cmd.check_textual_version_detail", message=detail, pin=compat.TEXTUAL_PIN),
        )
    )
    for capability in compat.terminal_capabilities():
        results.append(
            CheckResult(LEVEL_OK if capability.available else LEVEL_WARN, capability.name, capability.detail)
        )
    return results


def _check_stylesheet() -> list[CheckResult]:
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.app import STYLESHEET, stylesheet_summary

    sheet = stylesheet_summary()
    results = [
        CheckResult(
            LEVEL_OK,
            i18n.t("cli.tui_cmd.check_stylesheet_source"),
            i18n.t(
                "cli.tui_cmd.check_stylesheet_source_detail",
                origin=sheet["origin"],
                lines=sheet["lines"],
                size=sheet["bytes"],
                sha256=sheet["sha256"],
            ),
        )
    ]
    try:
        probe = compat.App()
        compat.install_akari_themes(probe)
        compat.parse_stylesheet(STYLESHEET, "<akaribot-tui>", app=probe)
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留解析异常详情。
        results.append(
            CheckResult(LEVEL_FAIL, i18n.t("cli.tui_cmd.check_stylesheet_parse"), f"{type(error).__name__}: {error}")
        )
    else:
        results.append(
            CheckResult(
                LEVEL_OK,
                i18n.t("cli.tui_cmd.check_stylesheet_parse"),
                i18n.t("cli.tui_cmd.check_stylesheet_parse_ok"),
            )
        )
    return results


def _check_resources() -> list[CheckResult]:
    from akaribot.cli.tui import _compat as compat

    results: list[CheckResult] = []
    package = "akaribot.cli.tui"
    inventory = compat.resource_inventory(package)
    if inventory:
        items = i18n.t("cli.common.list_separator").join(inventory)
        results.append(
            CheckResult(
                LEVEL_OK,
                i18n.t("cli.tui_cmd.check_resources"),
                i18n.t("cli.tui_cmd.check_resources_detail", package=package, items=items),
            )
        )
    else:
        # 缺少可读资源时无法完成检查，需要标记为未执行。打包产物必须包含包数据。
        results.append(
            CheckResult(
                LEVEL_SKIP,
                i18n.t("cli.tui_cmd.check_resources"),
                i18n.t("cli.tui_cmd.check_resources_missing", package=package),
            )
        )
    probe = compat.read_resource_text(package, "app.tcss")
    results.append(
        CheckResult(
            LEVEL_OK if probe is not None else LEVEL_WARN,
            i18n.t("cli.tui_cmd.check_stylesheet_resource"),
            i18n.t("cli.tui_cmd.check_stylesheet_read", count=len(probe))
            if probe is not None
            else i18n.t("cli.tui_cmd.check_stylesheet_absent"),
        )
    )
    return results


def _check_width() -> list[CheckResult]:
    from akaribot.cli.tui import _compat as compat

    sample = "安装骰子"
    computed = compat.display_width(sample)
    truncated = compat.truncate_cells("安装骰子模块", 7)
    detail = i18n.t(
        "cli.tui_cmd.check_cjk_width_detail",
        sample=repr(sample),
        computed=computed,
        length=len(sample),
        truncated=repr(truncated),
        width=compat.display_width(truncated),
    )
    level = LEVEL_OK if computed == 8 and compat.display_width(truncated) <= 7 else LEVEL_FAIL
    return [CheckResult(level, i18n.t("cli.tui_cmd.check_cjk_width"), detail)]


def _check_boot() -> CheckResult:
    from akaribot.cli.tui import _compat as compat
    from akaribot.cli.tui.app import TuiApp
    from akaribot.cli.tui.modules import ModuleRecord, StaticModuleSource

    source = StaticModuleSource(
        [
            ModuleRecord(name="dice", dist="akari-bot-module-dice", version="1.0.0", summary="骰子", state="installed"),
            ModuleRecord(name="wiki", dist="akari-bot-module-wiki", version="0.2.0", summary="维基查询"),
        ]
    )
    app_instance = TuiApp(
        source=source,
        sources=self_check_sources(),
        initial_page="modules",
        boot_started_at=time.monotonic(),
        mascot_provider=None,
        persist_prefs=False,
    )

    async def boot() -> tuple[int, str, tuple[int, int], float]:
        async with compat.app_test(app_instance, size=(80, 24)) as pilot:
            page = app_instance.modules_page()
            await page.wait_for_idle()
            await pilot.pause()
            width, height = compat.widget_cells(page)
            detail = page.detail_text.splitlines()[0] if page.detail_text else ""
            rows = len(page.visible_records)
            first_paint = app_instance.first_paint_ms
            await pilot.press("q")
            return rows, detail, (width, height), first_paint

    try:
        rows, detail, size, first_paint = asyncio.run(boot())
    except Exception as error:  # noqa: BLE001 - 诊断结果需要保留启动异常详情。
        return CheckResult(LEVEL_FAIL, i18n.t("cli.tui_cmd.check_boot"), f"{type(error).__name__}: {error}")
    return CheckResult(
        LEVEL_OK,
        i18n.t("cli.tui_cmd.check_boot"),
        i18n.t(
            "cli.tui_cmd.check_boot_detail",
            rows=rows,
            detail=repr(detail),
            width=size[0],
            height=size[1],
            startup=f"{app_instance.startup_ms:.0f}",
            first_paint=f"{first_paint:.0f}",
        ),
    )
