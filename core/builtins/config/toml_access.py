"""tomlkit 访问辅助。

tomlkit 的下标操作在类型标注上返回 ``Item | Container``，而运行期的表项是同时实现
两者接口的 ``Table``；``add`` 的标注只接受 ``Item``，运行期也接受纯 Python 值。
本模块按运行期实际类型收窄下标结果，避免在各调用点重复断言。
"""

from __future__ import annotations

from typing import Any, cast

from tomlkit import document as toml_document
from tomlkit.container import Container
from tomlkit.items import Item, Table


def as_table(value: Any) -> Table:
    return cast(Table, value)


def as_int(value: Any) -> int:
    return cast(int, value)


def add_item(container: Container, key: str, value: Any) -> None:
    container.add(key, cast(Item, value))


def add_table(container: Container, key: str) -> None:
    container.add(key, cast(Item, toml_document()))
