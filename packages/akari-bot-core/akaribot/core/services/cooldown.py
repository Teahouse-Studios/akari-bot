import time

from akaribot.core.builtins.session.internal import MessageSession
from akaribot.core.utils.container import ExpiringTempDict

_cd_dict = ExpiringTempDict()

# 场景可为单个命令单独设置冷却时间，保存在 TargetUnionInfo.target_data 中。
# 键为模块规范名称，值为秒数，0 表示停用该命令冷却（由 setup cooldown off 写入）。
COMMAND_COOLDOWNS_KEY = "command_cooldowns"


def get_command_cooldown(msg: MessageSession, command: str) -> float | None:
    """读取场景为指定命令单独设置的冷却时间。

    :param msg: 消息会话。
    :param command: 命令所属模块名称。
    :return: 冷却时间（单位为秒）。未单独设置或数据无效时返回 None，跟随场景全局设置。
    """
    target_union_info = msg.session_info.target_union_info
    overrides = target_union_info.target_data.get(COMMAND_COOLDOWNS_KEY) if target_union_info else None
    if not isinstance(overrides, dict) or command not in overrides:
        return None
    try:
        return max(0.0, float(overrides[command]))
    except (TypeError, ValueError):
        return None


def resolve_command_cooldown(msg: MessageSession, command: str, default: float = 0.0) -> float:
    """解析命令生效的冷却时间，优先采用场景单独设置，未设置时返回默认值。

    :param msg: 消息会话。
    :param command: 命令所属模块名称。
    :param default: 未单独设置时的默认冷却时间（单位为秒）。
    :return: 最终生效的冷却时间（单位为秒）。
    """
    configured = get_command_cooldown(msg, command)
    return default if configured is None else configured


class CoolDown:
    """冷却事件构建器。

    :param key: 冷却事件名称。
    :param msg: 消息会话。
    :param delay: 冷却时间（单位为秒）。
    :param whole_target: 是否应用至整个场景，默认为 False。
    """

    def __init__(self, key: str, msg: MessageSession, delay: float, whole_target: bool = False):
        self.key = key
        self.msg = msg
        self.delay = delay
        self.whole_target = whole_target
        # 场景冷却按消息通道划分，因为仅共享 Union 而通道编号不同的场景属于不同的现实场景，
        # 需要各自维护冷却。个人冷却仅按 Union 划分，同一发送者更换平台账号仍受同一份冷却约束。
        self.channel_key = self.msg.session_info.channel_key
        self.sender_union_id = self.msg.session_info.sender_union_id

    @classmethod
    def for_command(
        cls, command: str, msg: MessageSession, default: float = 0.0, whole_target: bool = False
    ) -> "CoolDown":
        """按场景为命令单独设置的冷却时间构造冷却事件，未单独设置时使用默认值。

        :param command: 命令所属模块名称。
        :param msg: 消息会话。
        :param default: 未单独设置时的默认冷却时间（单位为秒）。
        :param whole_target: 是否应用至整个场景，默认为 False。
        :return: 构造完成的冷却事件对象。
        """
        return cls(command, msg, resolve_command_cooldown(msg, command, default), whole_target=whole_target)

    def _get_cd_dict(self) -> ExpiringTempDict:
        # 单个发送者使用 channel_key -> sender_union_id -> key 层级，whole_target 使用 channel_key -> key 层级。
        target_dict = _cd_dict[self.channel_key]

        # 上述容器嵌套在 `_cd_dict` 之下，清理操作由根容器递归执行，无需单独注册为根项。
        if self.whole_target:
            if self.key not in target_dict:
                target_dict[self.key] = ExpiringTempDict(exp=self.delay, root=False)
            return target_dict[self.key]

        sender_dict = target_dict[self.sender_union_id]
        if self.key not in sender_dict:
            sender_dict[self.key] = ExpiringTempDict(exp=self.delay, root=False)
        return sender_dict[self.key]

    def _find_cd_dict(self) -> ExpiringTempDict | None:
        # 仅读取现有层级以区分“从未使用”与“冷却已结束”，同时直接访问底层字典，避免代理方法在过期后刷新时间戳。
        target_dict = _cd_dict.data.get(self.channel_key)
        if not isinstance(target_dict, ExpiringTempDict):
            return None

        if self.whole_target:
            cd_instance = target_dict.data.get(self.key)
        else:
            sender_dict = target_dict.data.get(self.sender_union_id)
            if not isinstance(sender_dict, ExpiringTempDict):
                return None
            cd_instance = sender_dict.data.get(self.key)

        if not isinstance(cd_instance, ExpiringTempDict) or cd_instance.is_expired():
            return None
        return cd_instance

    def check(self) -> float:
        """检查冷却事件剩余时间。

        :return: 剩余冷却时间（单位为秒），返回 0 表示已可用。
        """
        cd_instance = self._find_cd_dict()
        if cd_instance is None:
            return 0
        # 记录仅在 reset() 时创建，其 exp 即冷却时长、ts 即上次重置时刻。
        remaining = cd_instance.exp - (time.time() - cd_instance.ts)
        return remaining if remaining > 0 else 0

    def reset(self):
        """重置冷却事件。"""
        cd_instance = self._get_cd_dict()
        cd_instance.refresh()
