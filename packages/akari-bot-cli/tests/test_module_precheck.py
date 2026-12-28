"""``module add`` 的兼容性检查测试。

``uv pip install`` 求解时不考虑其他已安装包的依赖，因此兼容性检查按 uv 的安装计划（``--dry-run``）核对全部已安装包。

待安装包的依赖版本仅需调整时放行并提示，安装计划会破坏已安装包或 uv 无解时拦截。
用例为安装计划与环境探测注入模拟对象，离线验证放行提示与拦截逻辑。
"""

import io
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from rich.console import Console
from typer import Exit

from akaribot.cli import i18n, module_ops
from akaribot.cli import venv as engine
from akaribot.testing import Tester, func_case

DICE = engine.InstallTarget(
    dist="akari-bot-module-dice", specs=("akari-bot-module-dice",), dependencies=("numpy<2.5.3",)
)
WEB = engine.InstallTarget(dist="akari-bot-adapter-web", specs=("akari-bot-adapter-web",), dependencies=("pillow",))


def _use_cli_locale() -> None:
    i18n.build_locale_snapshot(list(i18n.SUPPORTED_LOCALES), [i18n.locales_dir()], "akaribot-cli")
    i18n.connect_locale_snapshot("akaribot-cli")


def _dist(name: str, version: str, *requires: str) -> engine.InstalledDist:
    return engine.InstalledDist(dist=name, version=version, requires=requires)


def _environment(*dists: engine.InstalledDist) -> dict[str, engine.InstalledDist]:
    return {engine.canonical(item.dist): item for item in dists}


def _precheck(target: engine.InstallTarget, installed, plan: str, *, returncode: int = 0) -> tuple[bool, str]:
    buffer = io.StringIO()
    instance = SimpleNamespace(python=Path("/instance/python"), api_version=lambda: 1)
    completed = subprocess.CompletedProcess([], returncode, stdout="", stderr=plan)
    with (
        patch.object(module_ops, "console", Console(file=buffer, width=400)),
        patch.object(engine, "uv_binary", return_value="uv"),
        patch.object(engine, "probe_environment", return_value=installed),
        patch.object(engine.CommandRunner, "run", return_value=completed),
    ):
        try:
            module_ops.precheck(instance, target, force=False)
        except Exit:
            return False, buffer.getvalue()
    return True, buffer.getvalue()


def _test_adjustable_dependency_passes_with_notice():
    # 已安装包对 numpy 的要求在新版本下仍满足，此处仅检查默认依赖（忽略 extra 专属依赖）。
    installed = _environment(
        _dist("numpy", "2.5.3"),
        _dist("matplotlib", "3.10.0", "numpy>=1.25"),
        _dist("pint", "0.24", "numpy>=2.5.3; extra == 'numpy'"),
    )
    passed, output = _precheck(DICE, installed, " - numpy==2.5.3\n + numpy==2.5.2\n")
    notice = i18n.t(
        "cli.module.precheck.adjust",
        dist=DICE.dist,
        requirement="numpy",
        specifier="<2.5.3",
        current="2.5.3",
        version="2.5.2",
    )
    return passed and notice in output


def _test_editable_packages_are_judged_by_source():
    # 可编辑安装的元数据固定于安装时的状态。源码已放宽的约束不应再拦截依赖升级。
    with TemporaryDirectory(prefix="akari-precheck-") as raw:
        source = Path(raw)
        (source / "pyproject.toml").write_text(
            '[project]\nname = "akari-bot-module-wiki"\ndependencies = ["attrs>=26.1.0"]\n', encoding="utf-8"
        )
        wiki = engine.InstalledDist(
            dist="akari-bot-module-wiki",
            version="0.1.0",
            path=source,
            editable=True,
            requires=("pillow<13.0.0,>=12.0.0",),
        )
        installed = _environment(_dist("pillow", "12.3.0"), wiki)
        passed, _ = _precheck(WEB, installed, " - pillow==12.3.0\n + pillow==13.0.0\n")
    return passed


def _test_plan_that_breaks_installed_packages_is_blocked():
    # 直接依赖与间接依赖的调整均需要核对。uv 无法求解时同样拦截并记录原因。
    cases = [
        (
            DICE,
            _environment(_dist("numpy", "2.5.3"), _dist("needs-new-numpy", "0.1", "numpy>=2.5.3")),
            " - numpy==2.5.3\n + numpy==2.5.2\n",
            0,
            i18n.t(
                "cli.venv_engine.conflict_change_breaks",
                installed="needs-new-numpy",
                requirement="numpy",
                specifier=">=2.5.3",
                version="2.5.2",
            ),
        ),
        (
            WEB,
            _environment(_dist("pillow", "12.3.0"), _dist("akari-bot-module-wiki", "0.1.0", "pillow<13.0.0,>=12.0.0")),
            " - pillow==12.3.0\n + pillow==13.0.0\n + akari-bot-adapter-web==0.1.0\n",
            0,
            i18n.t(
                "cli.venv_engine.conflict_change_breaks",
                installed="akari-bot-module-wiki",
                requirement="pillow",
                specifier="<13.0.0,>=12.0.0",
                version="13.0.0",
            ),
        ),
        (
            DICE,
            _environment(_dist("numpy", "2.5.3")),
            "Because numpy<2.5.3 is unavailable, we can conclude that the requirements are unsatisfiable.\n",
            1,
            "Because numpy<2.5.3 is unavailable",
        ),
    ]
    for target, installed, plan, returncode, expected in cases:
        passed, output = _precheck(target, installed, plan, returncode=returncode)
        if passed or expected not in output:
            return False
    return True


def _test_api_version_probe_reads_core_constant():
    # 兼容性检查据此判断 requires_core_api。读取位置错误时恒为 None，检查会被隐式跳过。
    return isinstance(engine.probe_api_version(Path(sys.executable)), int)


@func_case
async def test_module_precheck(tester: Tester):
    """cli.commands.module 安装前兼容性检查测试"""
    _use_cli_locale()
    await tester.test(_test_adjustable_dependency_passes_with_notice, "可调整的依赖版本放行并提示")
    await tester.test(_test_editable_packages_are_judged_by_source, "可编辑安装按源码声明的依赖核对")
    await tester.test(_test_plan_that_breaks_installed_packages_is_blocked, "安装计划破坏已安装包或无解时拦截")
    await tester.test(_test_api_version_probe_reads_core_constant, "core API 版本检查读取整数版本")
    return tester
