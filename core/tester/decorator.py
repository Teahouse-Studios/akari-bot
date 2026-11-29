import inspect
from types import FunctionType
from typing import Callable, TypedDict

from .expectations import Expectation
from .mock.environment import MockEnvironment


class CaseEntry(TypedDict):
    """由 :func:`case` 注册的测试项。"""

    func: FunctionType
    input: str | list[str] | tuple[str, ...]
    expected: Expectation | None
    note: str | None
    timeout: float | None
    environment: MockEnvironment
    file: str | None
    line: int


_REGISTRY: list[CaseEntry] = []


def case(
    input_: str | list[str] | tuple[str, ...],
    expected: Expectation | None = None,
    note: str | None = None,
    timeout: float | None = None,
    *,
    platform: str | None = None,
    require_enable: bool = False,
    superuser: bool = True,
    admin: bool = True,
):
    """在命令定义上挂一个临时案例，免去单独写集成入口。

    案例由 ``tester.py`` 统一收集执行，函数本身仍是生产代码。
    ``platform`` / ``require_enable`` / ``superuser`` / ``admin`` 与
    :meth:`core.tester.Tester.integrate` 的同名参数一致。
    """

    environment = MockEnvironment(
        platform=platform,
        require_enable=require_enable,
        superuser=superuser,
        admin=admin,
    )

    def _decorator(fn: FunctionType):
        entry: CaseEntry = {
            "func": fn,
            "input": input_,
            "expected": expected,
            "note": note,
            "timeout": timeout,
            "environment": environment,
            "file": inspect.getsourcefile(fn),
            "line": inspect.getsourcelines(fn)[1],
        }
        _REGISTRY.append(entry)

        setattr(fn, "_casetest_meta", entry)

        return fn

    return _decorator


def get_registry() -> list[CaseEntry]:
    return list(_REGISTRY)


def func_case(fn: Callable):
    """标记函数为整合测试入口（tester.py 收集后逐个调用）。"""
    setattr(fn, "_func_case", True)
    return fn


__all__ = ["case", "func_case", "get_registry", "CaseEntry"]
