"""平台匹配的四元组判断条件。

模块、命令、正则与 Hook 的 ``available_for`` 和 ``exclude_from`` 按 4 段条件匹配，
依次为 ``target_from``（场景前缀）、``client_name``（客户端身份，包含实例后缀）、``platform_from``
（平台级场景前缀）与 ``platform_name``（平台展示名称）。

默认实例下后 2 段分别等于前 2 段，等同于仅检查前 2 段。``target_from`` 为空表示平台未知，
此时默认放行，即平台未知时跳过平台检查。
"""

from typing import Iterable

from akaribot.core.constants.info import Info


def platform_name_of(session_info) -> str:
    """读取会话的平台名称，缺少平台字段时使用客户端名称。

    :param session_info: 会话信息对象。
    :return: 平台名称，身份未知时为空字符串。
    """
    return getattr(session_info, "platform_name", "") or getattr(session_info, "client_name", "") or ""


def resolve_platform_identity(
    target_from: str | None,
    client_name: str | None = None,
    platform_name: str | None = None,
    platform_from: str | None = None,
) -> tuple[str, str]:
    """补充会话的平台级字段（``platform_name`` 与 ``platform_from``）。

    入站会话在平台进程内构造，此时 ``Info.platform_name`` 由 ``bot.py`` 的 ``go()`` 设置。
    出站会话与跨进程反序列化的旧消息无法获取该字段，回退至 ``client_name`` / ``target_from``，
    即仅检查前 2 段，避免因缺少字段而误判定。

    :param target_from: 场景前缀。
    :param client_name: 客户端身份。
    :param platform_name: 已有的平台展示名称，未提供时按上述规则推导。
    :param platform_from: 已有的平台场景前缀，未提供时由 ``target_from`` 的客户端段替换而来。
    :return: ``(platform_name, platform_from)``。
    """
    if not client_name and target_from:
        client_name = target_from.split("|", 1)[0]
    if not platform_name:
        platform_name = Info.platform_name or client_name or ""
    if not platform_from and target_from:
        if (
            client_name
            and target_from.startswith(client_name)
            and (len(target_from) == len(client_name) or target_from[len(client_name)] == "|")
        ):
            platform_from = f"{platform_name}{target_from[len(client_name) :]}"
        else:
            platform_from = target_from
    return platform_name, platform_from or ""


def platform_fields(session_info) -> tuple[str | None, str | None, str | None, str | None]:
    """按 ``(target_from, client_name, platform_from, platform_name)`` 提取会话字段。

    部分会话对象（例如测试模拟对象或精简反序列化结构）可能缺少平台字段。缺失字段按 ``None`` 处理，由
    :func:`platform_scope` 与 :func:`scope_allows` 放行，与目标未知时跳过平台检查的行为一致。

    :param session_info: 会话信息对象。
    :return: 4 段字段，缺失者为 None。
    """
    return (
        getattr(session_info, "target_from", None),
        getattr(session_info, "client_name", None),
        getattr(session_info, "platform_from", None),
        getattr(session_info, "platform_name", None),
    )


def scope_of(session_info) -> set[str]:
    """从会话信息提取平台判断条件，缺少字段时集合为空，即平台未知。

    :param session_info: 会话信息对象。
    :return: 判断条件集合。
    """
    return platform_scope(*platform_fields(session_info))


def platform_scope(
    target_from: str | None,
    client_name: str | None = None,
    platform_from: str | None = None,
    platform_name: str | None = None,
) -> set[str]:
    """构造平台匹配的判断条件集合。

    :param target_from: 场景前缀。
    :param client_name: 客户端身份，未提供时提取 ``target_from`` 的首段。
    :param platform_from: 平台场景前缀。
    :param platform_name: 平台展示名称。
    :return: 判断条件集合，已剔除空值。
    """
    scope = {value for value in (target_from, client_name, platform_from, platform_name) if value}
    if not client_name and target_from:
        scope.add(target_from.split("|", 1)[0])
    return scope


def scope_allows(scope: set[str], available_for: Iterable[str], exclude_from: Iterable[str]) -> bool:
    """按判断条件集合匹配一组 ``available_for`` / ``exclude_from`` 声明。

    排除优先于包含，``exclude_from`` 匹配即拒绝，随后再检查 ``available_for`` 是否匹配或为 ``*``。
    判断条件为空表示平台未知，此时返回 ``True``，参见模块 docstring。

    :param scope: 由 :func:`platform_scope` 构造的判断条件集合。
    :param available_for: 允许的平台声明。
    :param exclude_from: 排除的平台声明。
    :return: 是否允许。
    """
    if not scope:
        return True
    if scope & set(exclude_from):
        return False
    return "*" in available_for or bool(scope & set(available_for))
