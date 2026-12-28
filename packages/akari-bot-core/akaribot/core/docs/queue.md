---
title: JobQueue
order: 110
tab_group: queue
tab_label: 基础
---

# JobQueue

跨进程通信通过 JobQueue 完成，本页覆盖常用 RPC 接口、广播信号与传输后端选型。阅读前建议先通过[架构](architecture.md)了解平台进程与 Server 的多进程关系。

不同角色的阅读重点如下：

- **模块开发者**：通常无需直接调用 JobQueue，通过 `MessageSession` 收发消息时框架会自动完成跨进程通信。
- **适配器开发者**：重点阅读“常用通信接口”与“后端选型”，了解 `PlatformAPI` 与 `ServerAPI` 的调用约定。
- **框架维护者**：重点关注 `@signal` 广播信号与 [JobQueue（进阶）](queue-advanced.md)中的底层节点生命周期。

## 常用通信接口

### RPC 调用

共享 RPC 接口约定声明在 `akaribot/core/queue/contracts.py`。

示例：

```python
from akaribot.core.queue.contracts import PlatformAPI, ServerAPI

message_ids = await PlatformAPI.send_message(session_info, message, quote=False)
modules = await ServerAPI.get_modules_list()
task_id = await PlatformAPI.post_message.submit(session_info, message, module_name)
```

说明：

- **调用方式**：直接 `await` 会等待远程执行结果，调用 `.submit()` 仅等待后端接收任务。 <DocHint label="方法绑定" kind="detail" text="`ContextManager` 上的平台方法由 `context_method()` 自动绑定，参数签名与原方法一致。" />
- **默认超时**：常规调用 120 秒、信号 30 秒、消息处理与发送最长 7200 秒，每个请求独立计时。
- **投递保证**：RPC 保证至少投递一次，带副作用的操作超时后由调用方控制重试。 <DocHint label="备用会话" kind="detail" text="`PlatformAPI.post_message` 失败时会沿 `SessionInfo.next_hops` 依次请求备用会话，全部不可用时返回空列表。" />
- **异常类型**：远程业务异常会在调用端重新抛出，通信或协议层失败则抛出以下 `RpcError` 子类：
  - `RpcUnavailableError`：目标服务离线或连接不可用。
  - `RpcTimeoutError`：等待远程响应超时。
  - `RpcCancelledError`：请求在执行前或执行中被取消。
  - `RpcMethodNotFoundError`：远程未注册对应的 RPC 方法。
  - `RpcProtocolError`：请求数据格式或协议帧无效。

### 广播信号

信号按发送时刻的在线实例逐条投递，各接收端独立确认。

示例：

```python
from akaribot.core.queue.peer import PeerSelector
from akaribot.core.queue.rpc import signal


@signal("cache.invalidate", timeout=30)
async def invalidate_cache(version: int) -> None: ...


@invalidate_cache.bind(JobQueueServer)
async def invalidate_server_cache(version: int) -> None: ...


receipt = await invalidate_cache.emit(PeerSelector.role("server"), version=8)
report = await invalidate_cache.gather(PeerSelector.service("Server"), version=8)
```

说明：

- `.emit()` 仅发送信号，`.gather()` 等待各在线实例确认。
- 信号处理函数必须具备幂等性，重复接收时保持结果一致。带有版本号的数据以持久化状态为准。

## 后端选型

通过 `jobqueue_backend` 选择 `websocket` 或 `database`。同一集群内全部进程必须使用相同后端，切换后需要重启进程才能生效。

| 比较项 | `websocket`（默认） | `database` |
| --- | --- | --- |
| 传输方式 | Hub 内实时路由 | 轮询 `job_queues` 数据表 |
| 离线任务 | 目标离线时直接返回不可用 | 保留待认领记录 |
| 额外组件 | 内置或外部 Hub | 无 |
| 适用场景 | SQLite 与高频 RPC | 支持并发写入的共享数据库 |

## 下一步

队列配置、节点身份、消息路由、数据表、维护时段与正常退出参见 [JobQueue（进阶）](queue-advanced.md)。
