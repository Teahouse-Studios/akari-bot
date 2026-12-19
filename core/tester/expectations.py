from __future__ import annotations

import inspect
import re
from typing import Callable, cast

from core.builtins.message.chain import MessageChain
from core.builtins.session.info import SessionInfo
from core.builtins.types import MessageElement, MultimediaElement


def _searchable_texts(result: dict) -> tuple[str, ...]:
    output = result.get("output")
    text_only = MessageChain.assign(output).to_str()
    full = MessageChain.assign(output).to_str(text_only=False)
    return (text_only,) if text_only == full else (text_only, full)


class Expectation:
    """所有断言器的基类。"""

    async def match(self, result: dict) -> bool:
        raise NotImplementedError

    def __repr__(self) -> str:
        # 失败日志与 JUnit 报告直接展示期望对象，缺少 __repr__ 时只能看到内存地址。
        return self.__str__()

    def __and__(self, other: "Expectation") -> "Expectation":
        return All(self, other)

    def __or__(self, other: "Expectation") -> "Expectation":
        return Any(self, other)

    def __invert__(self) -> "Expectation":
        return Not(self)


class All(Expectation):
    """
    满足所有断言器。

    :param expects: 断言器
    """

    def __init__(self, *expects: Expectation):
        self.expects = expects

    async def match(self, result):
        for e in self.expects:  # skipcq
            if not await e.match(result):
                return False
        return True

    def __str__(self):
        return f"({' AND '.join(str(e) for e in self.expects)})"


class Any(Expectation):
    """
    满足任意断言器。

    :param expects: 断言器
    """

    def __init__(self, *expects: Expectation):
        self.expects = expects

    async def match(self, result):
        for e in self.expects:  # skipcq
            if await e.match(result):
                return True
        return False

    def __str__(self):
        return f"({' OR '.join(str(e) for e in self.expects)})"


class Not(Expectation):
    """
    不允许满足某一断言器。

    :param expect: 断言器
    """

    def __init__(self, expect: Expectation):
        self.expect = expect

    async def match(self, result):
        r = await self.expect.match(result)
        return not r

    def __str__(self):
        return f"NOT {self.expect}"


class Empty(Expectation):
    """是否无输出。"""

    async def match(self, result):
        return not bool(result.get("output"))

    def __str__(self):
        return "Empty()"


class Equal(Expectation):
    def __init__(
        self, msg_chain: str | MessageChain | list[MessageElement] | tuple[MessageElement, ...] | MessageElement
    ):
        self.expected = msg_chain

    async def match(self, result):
        session_info = await SessionInfo.assign(
            target_id="TEST|Console|0",
            client_name="TEST",
            target_from="TEST",
            sender_id="TEST|0",
            sender_from="TEST",
        )

        expected = MessageChain.assign(self.expected).as_sendable(session_info)
        actual = MessageChain.assign(result.get("output")).as_sendable(session_info)
        return expected == actual

    def __str__(self):
        return f"Equal({MessageChain.assign(self.expected).to_str(text_only=False, connector=' ')!r})"


class Match(Expectation):
    """
    消息文本是否匹配。

    :param msg_chain: 期望消息链
    :param case_sensitive: 是否大小写敏感，默认 False
    """

    def __init__(
        self,
        msg_chain: str | MessageChain | list[MessageElement] | tuple[MessageElement, ...] | MessageElement,
        case_sensitive: bool = False,
    ):
        self.expected = msg_chain
        self.case_sensitive = case_sensitive

    async def match(self, result):
        expected = MessageChain.assign(self.expected).to_str()
        actual = MessageChain.assign(result.get("output")).to_str()
        if not self.case_sensitive:
            expected = expected.lower()
            actual = actual.lower()
        return expected == actual

    def __str__(self):
        return (
            f"Match({MessageChain.assign(self.expected).to_str(connector=' ')!r}, case_sensitive={self.case_sensitive})"
        )


class Contains(Expectation):
    """
    消息文本中是否包含特定字符串。

    :param text: 期望字符串
    :param case_sensitive: 是否大小写敏感，默认 False
    """

    def __init__(self, text: str, case_sensitive: bool = False):
        self.text = text
        self.case_sensitive = case_sensitive

    async def match(self, result):
        text = self.text if self.case_sensitive else self.text.lower()
        for output in _searchable_texts(result):
            if not self.case_sensitive:
                output = output.lower()
            if text in output:
                return True
        return False

    def __str__(self):
        return f"Contains({self.text!r}, case_sensitive={self.case_sensitive})"


class StartsWith(Expectation):
    """
    消息文本开头是否包含特定字符串。

    :param text: 期望字符串
    :param case_sensitive: 是否大小写敏感，默认 False
    """

    def __init__(self, text: str, case_sensitive: bool = False):
        self.text = text
        self.case_sensitive = case_sensitive

    async def match(self, result):
        text = self.text
        output = MessageChain.assign(result.get("output")).to_str()
        if not self.case_sensitive:
            text = text.lower()
            output = output.lower()
        return output.startswith(text)

    def __str__(self):
        return f"StartsWith({self.text!r}, case_sensitive={self.case_sensitive})"


class EndsWith(Expectation):
    """
    消息文本结尾是否包含特定字符串。

    :param text: 期望字符串
    :param case_sensitive: 是否大小写敏感，默认 False
    """

    def __init__(self, text: str, case_sensitive: bool = False):
        self.text = text
        self.case_sensitive = case_sensitive

    async def match(self, result):
        text = self.text
        output = MessageChain.assign(result.get("output")).to_str()
        if not self.case_sensitive:
            text = text.lower()
            output = output.lower()
        return output.endswith(text)

    def __str__(self):
        return f"EndsWith({self.text!r}, case_sensitive={self.case_sensitive})"


class Regex(Expectation):
    """
    消息文本中是否满足正则表达式。

    :param pattern: 正则表达式
    :param flags: 匹配方式
    """

    def __init__(self, pattern: str | re.Pattern, flags: re.RegexFlag = re.NOFLAG):
        self.pattern = re.compile(pattern, flags) if isinstance(pattern, str) else pattern

    async def match(self, result):
        return any(self.pattern.search(output) for output in _searchable_texts(result))

    def __str__(self):
        return f"Regex({self.pattern.pattern!r})"


class Length(Expectation):
    """
    消息链长度是否符合预期。

    :param eq: 预期消息链精确长度
    :param ge: 预期消息链最小长度
    :param le: 预期消息链最大长度
    """

    def __init__(self, eq: int | None = None, ge: int | None = None, le: int | None = None):
        self.eq = eq
        self.ge = ge
        self.le = le

    async def match(self, result):
        output = result.get("output") or []

        if self.eq is not None and len(output) != self.eq:
            return False
        if self.ge is not None and len(output) < self.ge:
            return False
        if self.le is not None and len(output) > self.le:
            return False
        return True

    def __str__(self):
        parts = []
        if self.eq is not None:
            parts.append(f"eq={self.eq}")
        if self.ge is not None:
            parts.append(f"ge={self.ge}")
        if self.le is not None:
            parts.append(f"le={self.le}")
        return f"Length({', '.join(parts)})"


class Exist(Expectation):
    """
    消息链中是否含有对应消息元素类型。

    :param element: 消息元素类型
    :param func: 自定义函数
    """

    def __init__(self, element: type[MultimediaElement], func: Callable | None = None):
        self.element = element
        self.func = func

    async def match(self, result):
        output = result.get("output") or []

        for e in output:
            if isinstance(e, self.element):
                if self.func:
                    if inspect.iscoroutinefunction(self.func):
                        if not await self.func(e):
                            return False
                    else:
                        if not self.func(e):
                            return False
                return True
        return False

    def __str__(self):
        parts = [f"{self.element.__name__}"]
        if self.func is not None:
            parts.append(f"func={getattr(self.func, '__name__', type(self.func).__name__)}")
        return f"Exist({', '.join(parts)})"


class Count(Expectation):
    """
    匹配消息链中消息元素的数量。

    :param element: 消息元素类型
    :param eq: 预期匹配精确数量
    :param ge: 预期匹配最小数量
    :param le: 预期匹配最大数量
    """

    def __init__(
        self, element: type[MultimediaElement], eq: int | None = None, ge: int | None = None, le: int | None = None
    ):
        self.element = element
        self.eq = eq
        self.ge = ge
        self.le = le

    async def match(self, result):
        output = result.get("output") or []
        count = 0

        for e in output:
            if isinstance(e, self.element):
                count += 1

        if self.eq is not None and count != self.eq:
            return False
        if self.ge is not None and count < self.ge:
            return False
        if self.le is not None and count > self.le:
            return False
        return True

    def __str__(self):
        parts = [f"{self.element.__name__}"]
        if self.eq is not None:
            parts.append(f"eq={self.eq}")
        if self.ge is not None:
            parts.append(f"ge={self.ge}")
        if self.le is not None:
            parts.append(f"le={self.le}")
        return f"Count({', '.join(parts)})"


class InOrder(Expectation):
    def __init__(
        self,
        *elements: type[MultimediaElement] | list[type[MultimediaElement]] | tuple[type[MultimediaElement], ...],
        consecutive: bool = False,
    ):
        if len(elements) == 1 and isinstance(elements[0], (list, tuple)):
            self.elements: tuple[type[MultimediaElement], ...] = tuple(elements[0])
        else:
            self.elements = cast(tuple[type[MultimediaElement], ...], tuple(elements))
        self.consecutive = consecutive

    async def match(self, result):
        output = result.get("output") or []

        if not self.consecutive:
            last_index = -1
            for e in self.elements:
                matched = False
                for i in range(last_index + 1, len(output)):
                    if isinstance(output[i], e):
                        last_index = i
                        matched = True
                        break
                if not matched:
                    return False
            return True

        n = len(self.elements)
        m = len(output)

        if n == 0:
            return True
        if n > m:
            return False

        for start in range(m - n + 1):
            all_match = True
            for offset, e in enumerate(self.elements):
                if not isinstance(output[start + offset], e):
                    all_match = False
                    break
            if all_match:
                return True
        return False

    def __str__(self):
        return f"InOrder([{', '.join(e.__name__ for e in self.elements)}], consecutive={self.consecutive})"


class StructureEqual(Expectation):
    def __init__(
        self, *elements: type[MultimediaElement] | list[type[MultimediaElement]] | tuple[type[MultimediaElement], ...]
    ):
        if len(elements) == 1 and isinstance(elements[0], (list, tuple)):
            self.elements: tuple[type[MultimediaElement], ...] = tuple(elements[0])
        else:
            self.elements = cast(tuple[type[MultimediaElement], ...], tuple(elements))

    async def match(self, result):
        output = result.get("output") or []

        if len(output) != len(self.elements):
            return False

        for e, item in zip(self.elements, output):
            if not isinstance(item, e):
                return False
        return True

    def __str__(self):
        return f"StructureEqual([{', '.join(e.__name__ for e in self.elements)}])"


class Raise(Expectation):
    """
    检查抛出的异常。

    :param exc: 异常类型
    :param message_contain: 期望异常消息包含的字符串
    :param case_sensitive: 是否大小写敏感，默认 False
    """

    def __init__(self, exc: type[Exception], message_contain: str | None = None, case_sensitive: bool = False):
        self.exc_type: type[Exception] = exc
        self.message_contain = message_contain
        self.case_sensitive = case_sensitive

    async def match(self, result):
        exc_instance = result.get("exception")
        if not exc_instance:
            return False

        if not isinstance(exc_instance, self.exc_type):
            return False

        if self.message_contain is not None:
            message_contain = self.message_contain
            exception_message = result.get("exception_message", "")
            if not self.case_sensitive:
                message_contain = message_contain.lower()
                exception_message = exception_message.lower()
            if message_contain not in exception_message:
                return False

        return True

    def __str__(self):
        if self.message_contain is not None:
            return f"Raise({self.exc_type.__name__}, message_contain={self.message_contain!r}, case_sensitive={
                self.case_sensitive
            })"
        return f"Raise({self.exc_type.__name__})"


class AnyOutput(Expectation):
    """是否有任意输出（非空）。"""

    # 错误信息关键词列表
    ERROR_KEYWORDS = ["执行命令时发生错误"]

    async def match(self, result):
        output = result.get("output")
        if not output:
            return False

        # 检查是否包含错误信息
        output_str = MessageChain.assign(output).to_str()
        for keyword in self.ERROR_KEYWORDS:
            if keyword in output_str:
                return False

        return True

    def __str__(self):
        return "AnyOutput()"


class OutputCount(Expectation):
    def __init__(self, eq: int | None = None, ge: int | None = None, le: int | None = None):
        self.eq = eq
        self.ge = ge
        self.le = le

    async def match(self, result):
        action = result.get("action") or []
        count = len(action)

        if self.eq is not None and count != self.eq:
            return False
        if self.ge is not None and count < self.ge:
            return False
        if self.le is not None and count > self.le:
            return False
        return True

    def __str__(self):
        parts = []
        if self.eq is not None:
            parts.append(f"eq={self.eq}")
        if self.ge is not None:
            parts.append(f"ge={self.ge}")
        if self.le is not None:
            parts.append(f"le={self.le}")
        return f"OutputCount({', '.join(parts)})"


class ContainsAll(Expectation):
    """
    输出中包含所有指定文本。

    :param texts: 需要全部包含的文本列表
    :param case_sensitive: 是否大小写敏感，默认 False
    """

    def __init__(self, *texts: str, case_sensitive: bool = False):
        self.texts = texts
        self.case_sensitive = case_sensitive

    async def match(self, result):
        candidates = _searchable_texts(result)
        for text in self.texts:
            t = text if self.case_sensitive else text.lower()
            if not any(t in (o if self.case_sensitive else o.lower()) for o in candidates):
                return False
        return True

    def __str__(self):
        return f"ContainsAll({', '.join(repr(t) for t in self.texts)}, case_sensitive={self.case_sensitive})"


class ContainsAny(Expectation):
    """
    输出中包含任一指定文本。

    :param texts: 需要至少包含一个的文本列表
    :param case_sensitive: 是否大小写敏感，默认 False
    """

    def __init__(self, *texts: str, case_sensitive: bool = False):
        self.texts = texts
        self.case_sensitive = case_sensitive

    async def match(self, result):
        candidates = _searchable_texts(result)
        for text in self.texts:
            t = text if self.case_sensitive else text.lower()
            if any(t in (o if self.case_sensitive else o.lower()) for o in candidates):
                return True
        return False

    def __str__(self):
        return f"ContainsAny({', '.join(repr(t) for t in self.texts)}, case_sensitive={self.case_sensitive})"


class NoException(Expectation):
    """执行过程中无异常。"""

    # 错误信息关键词列表
    ERROR_KEYWORDS = ["执行命令时发生错误"]

    async def match(self, result):
        # 检查是否有异常
        if "exception" in result:
            return False

        # 检查是否有 traceback
        if "traceback" in result:
            return False

        # 检查输出是否包含错误信息
        output = result.get("output")
        if output:
            output_str = MessageChain.assign(output).to_str()
            for keyword in self.ERROR_KEYWORDS:
                if keyword in output_str:
                    return False

        return True

    def __str__(self):
        return "NoException()"


class ActionContains(Expectation):
    def __init__(self, text: str, case_sensitive: bool = False):
        self.text = text
        self.case_sensitive = case_sensitive

    async def match(self, result):
        action = result.get("action") or []
        for item in action:
            a = str(item)
            t = self.text
            if not self.case_sensitive:
                a = a.lower()
                t = t.lower()
            if t in a:
                return True
        return False

    def __str__(self):
        return f"ActionContains({self.text!r}, case_sensitive={self.case_sensitive})"


class Predicate(Expectation):
    """
    自定义断言器。

    :param func: 自定义函数
    """

    def __init__(self, func: Callable):
        self.func = func

    async def match(self, result):
        if inspect.iscoroutinefunction(self.func):
            return bool(await self.func(result))
        return bool(self.func(result))

    def __str__(self):
        return f"Predicate({getattr(self.func, '__name__', type(self.func).__name__)})"
