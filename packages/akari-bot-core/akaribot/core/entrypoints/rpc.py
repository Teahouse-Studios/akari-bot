"""模块包热加载与热卸载的 RPC 入口。

供 CLI 以子进程调用，命令格式为 ``python -m akaribot.core.entrypoints.rpc <remote> <dist>``。
``remote`` 仅接受 ``server.post_package_install`` 与 ``server.post_package_remove``，即 ``ServerAPI`` 上已有的 2 个固定接口。
方法名称严格受该模块白名单限定，拒绝调用方拼接任意 RPC 名称。

热加载与热卸载均必须在运行中的 Server 内执行。独立进程不包含模块索引、调度器与数据库上下文，因此该进程仅发送一次 RPC 并等待确认。标准输出仅输出一行结果 JSON，说明与日志输出至标准错误。

退出码含义如下：

- 0：成功
- 1：投递或后端失败
- 2：用法错误
- 3：实例未运行
- 4：远端拒绝
- 5：超时
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass

from akaribot.core.i18n import t_core

# 等待 Server 确认包变更的最长时间（单位为秒）。
# 接口约定为 7200 秒，此处缩短上限以避免 Server 离线且租约未过期时 CLI 长时间阻塞。
RPC_TIMEOUT_SECONDS = 300

# 节点注册与就绪的最长等待时间（单位为秒）。超时表明实例的 JobQueue 不可用。
PEER_READY_TIMEOUT_SECONDS = 15

# 白名单记录 `remote` 到固定接口的对应关系。新增包变更操作时必须在此记录，禁止调用方拼接方法名称。
REMOTE_METHODS = {
    "server.post_package_install": "install",
    "server.post_package_remove": "remove",
}

STATUS_DELIVERED = "delivered"
STATUS_REJECTED = "rejected"
STATUS_NOT_RUNNING = "not_running"
STATUS_TIMEOUT = "timeout"
STATUS_USAGE = "usage"
STATUS_ERROR = "error"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_NOT_RUNNING = 3
EXIT_REJECTED = 4
EXIT_TIMEOUT = 5

_EXIT_CODES = {
    STATUS_DELIVERED: EXIT_OK,
    STATUS_REJECTED: EXIT_REJECTED,
    STATUS_NOT_RUNNING: EXIT_NOT_RUNNING,
    STATUS_TIMEOUT: EXIT_TIMEOUT,
    STATUS_USAGE: EXIT_USAGE,
    STATUS_ERROR: EXIT_FAILED,
}


class InstanceUnreachable(RuntimeError):
    """无法连接运行中的 Server 实例。"""


@dataclass(frozen=True, slots=True)
class Outcome:
    """一次包变更 RPC 的结果，同时确定 JSON 数据与退出码。

    :param remote: 接口名称。
    :param dist: 包名。
    :param status: :data:`STATUS_DELIVERED` 等状态之一。
    :param result: 远端返回值，未获取到结果时为 ``None``。
    :param detail: 面向调用方的原因说明。
    """

    remote: str
    dist: str
    status: str
    result: bool | None
    detail: str

    @property
    def exit_code(self) -> int:
        """该结果对应的进程退出码。"""
        return _EXIT_CODES[self.status]

    def payload(self) -> dict:
        """结果 JSON 数据。"""
        return {
            "ok": self.status == STATUS_DELIVERED,
            "status": self.status,
            "remote": self.remote,
            "dist": self.dist,
            "result": self.result,
            "detail": self.detail,
        }


async def _connect_database_if_needed() -> bool:
    from akaribot.core.config.jobqueue import JobQueueConfig

    if JobQueueConfig.jobqueue_backend.strip().lower() != "database":
        return False
    from akaribot.core.database import init_db

    await init_db(load_module_db=False, generate_schemas=False)
    return True


async def _deliver(remote: str, dist: str, timeout: float) -> bool:
    from akaribot.core.queue.backend import create_jobqueue_backend
    from akaribot.core.queue.base import JobQueueBase
    from akaribot.core.queue.contracts import ServerAPI
    from akaribot.core.queue.peer import PeerSelector

    endpoints = {
        "server.post_package_install": ServerAPI.post_package_install,
        "server.post_package_remove": ServerAPI.post_package_remove,
    }

    class CliPeer(JobQueueBase):
        POLL_INTERVAL_SECONDS = 0.02

    poller = None
    database_connected = False
    try:
        try:
            # 后端与节点初始化失败在表现上与连接失败一致，均表明实例的 JobQueue 不可用。
            database_connected = await _connect_database_if_needed()
            CliPeer.configure_backend(create_jobqueue_backend())
            CliPeer.configure_peer(role="cli", service="CLI", capabilities=["rpc"])
        except Exception as exc:  # noqa: BLE001 - 配置未生成或后端不可用，均视为实例不可用。
            raise InstanceUnreachable(t_core("entrypoint.jobqueue.unavailable", error=exc)) from exc
        poller = asyncio.create_task(CliPeer.check_job_queue())
        try:
            await CliPeer.wait_ready(timeout=PEER_READY_TIMEOUT_SECONDS)
            servers = await CliPeer.registry.resolve(PeerSelector.service("Server"))
        except Exception as exc:  # noqa: BLE001 - 无法连接 JobQueue 与实例未运行在表现上一致。
            raise InstanceUnreachable(str(exc) or exc.__class__.__name__) from exc
        if not servers:
            raise InstanceUnreachable(t_core("entrypoint.jobqueue.no_online_server"))
        return bool(await endpoints[remote].using(CliPeer).with_timeout(timeout)(dist=dist))
    finally:
        if poller is not None:
            poller.cancel()
            await asyncio.gather(poller, return_exceptions=True)
        if database_connected:
            from akaribot.core.database import close_db

            await close_db()


async def _run(remote: str, dist: str, *, timeout: float = RPC_TIMEOUT_SECONDS) -> Outcome:
    if remote not in REMOTE_METHODS:
        return Outcome(
            remote,
            dist,
            STATUS_USAGE,
            None,
            t_core("entrypoint.rpc.error.unknown_remote_whitelist", remote=repr(remote)),
        )

    from akaribot.core.queue.errors import RpcError, RpcTimeoutError

    try:
        result = await _deliver(remote, dist, timeout)
    except InstanceUnreachable as exc:
        return Outcome(remote, dist, STATUS_NOT_RUNNING, None, t_core("entrypoint.rpc.error.not_running", error=exc))
    except RpcTimeoutError as exc:
        # 超时表示结果未知，远程节点可能已完成状态修改，此处返回超时状态交由调用方处理。
        return Outcome(
            remote,
            dist,
            STATUS_TIMEOUT,
            None,
            t_core("entrypoint.rpc.error.timeout", seconds=f"{timeout:g}", error=exc),
        )
    except RpcError as exc:
        return Outcome(remote, dist, STATUS_ERROR, None, t_core("entrypoint.rpc.error.delivery_failed", error=exc))
    except Exception as exc:  # noqa: BLE001 - 入口层捕获全部异常，错误信息面向调用方展示。
        return Outcome(
            remote,
            dist,
            STATUS_ERROR,
            None,
            t_core("entrypoint.rpc.error.delivery_failed", error=f"{exc.__class__.__name__}: {exc}"),
        )

    if not result:
        return Outcome(remote, dist, STATUS_REJECTED, False, t_core("entrypoint.rpc.error.rejected"))
    return Outcome(remote, dist, STATUS_DELIVERED, True, t_core("entrypoint.rpc.delivered"))


def _emit(outcome: Outcome) -> int:
    json.dump(outcome.payload(), sys.stdout, ensure_ascii=False, default=str)
    sys.stdout.write("\n")
    print(outcome.detail, file=sys.stderr)
    return outcome.exit_code


def main(argv: list[str] | None = None) -> int:
    """入口。

    :param argv: 命令行参数，默认使用 ``sys.argv[1:]``。
    :return: 进程退出码。
    """
    parser = argparse.ArgumentParser(
        prog="python -m akaribot.core.entrypoints.rpc",
        description=t_core("entrypoint.rpc.help.desc"),
    )
    parser.add_argument("remote", help=t_core("entrypoint.rpc.help.remote"))
    parser.add_argument("dist", help=t_core("entrypoint.rpc.help.dist"))
    args = parser.parse_args(argv)

    # 在导入 core 之前校验白名单，防止误用触发运行时初始化或动态拼接方法名称。
    if args.remote not in REMOTE_METHODS:
        accepted = t_core("message.delimiter").join(sorted(REMOTE_METHODS))
        print(
            t_core("entrypoint.rpc.error.unknown_remote", remote=repr(args.remote), accepted=accepted), file=sys.stderr
        )
        return EXIT_USAGE

    return _emit(asyncio.run(_run(args.remote, args.dist)))


if __name__ == "__main__":
    sys.exit(main())
