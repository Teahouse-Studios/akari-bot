"""JobQueue 数据库后端的任务队列与节点租约表模型。"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import ClassVar
import uuid

from tortoise import fields

from akaribot.core.queue.transport import DEFAULT_TIMEOUT_SECONDS
from ..logger import Logger
from .base import DBModel


class JobQueuesTable(DBModel):
    """任务队列表。

    :param task_id: 任务 ID。
    :param target_peer: 目标节点进程实例或服务。
    :param expects_response: 调用方是否等待已完成任务的结果。
    :param action: 操作类型。
    :param args: 参数。
    :param status: 任务状态。
    :param result: 任务结果。
    :param timestamp: 时间戳。
    """

    ACTIVE_TIMEOUT_SECONDS: ClassVar[int] = DEFAULT_TIMEOUT_SECONDS

    task_id = fields.UUIDField(primary_key=True)
    correlation_id = fields.UUIDField(null=True, db_index=True)
    source_peer_id = fields.CharField(max_length=128, null=True, db_index=True)
    target_peer = fields.CharField(max_length=512)
    message_kind = fields.CharField(max_length=16, default="rpc")
    expects_response = fields.BooleanField(default=True)
    action = fields.CharField(max_length=512)
    args = fields.JSONField(default={})
    status = fields.CharField(max_length=32, default="pending")
    claimed_by = fields.CharField(max_length=128, null=True, db_index=True)
    result = fields.JSONField(default={})
    timestamp = fields.DatetimeField(auto_now_add=True)

    class Meta(DBModel.Meta):
        abstract = False
        table = "job_queues"
        # 每个进程每 100 ms 依据这 2 列轮询一次，缺少索引时开销会随表内行数线性增长。
        # status 与 timestamp 索引用于低成本回收调用方异常退出后遗留的已结束任务记录。
        indexes = (("target_peer", "status"), ("status", "timestamp"))

    @classmethod
    async def add_task(cls, target_peer: str, action: str, args: dict) -> str:
        """向任务队列表添加任务。"""
        task_id = str(uuid.uuid4())
        await cls.create(task_id=task_id, target_peer=target_peer, action=action, args=args)
        return task_id

    async def set_val(self, value, status) -> bool:
        """更新任务的执行结果与关联属性。"""
        self.result = value
        self.status = status
        await self.save()
        return True

    async def set_status(self, status):
        """设置任务状态。"""
        self.status = status
        await self.save()
        return True

    async def claim(self, peer_id: str | None = None) -> bool:
        """以原子操作将 pending 状态的任务认领为 processing 状态。"""
        updated = (
            await type(self)
            .filter(task_id=self.task_id, status="pending")
            .update(status="processing", claimed_by=peer_id)
        )
        if updated:
            self.status = "processing"
            self.claimed_by = peer_id
            return True
        return False

    @classmethod
    async def claim_batch(
        cls,
        task_ids: Iterable[str | uuid.UUID],
        peer_id: str | None = None,
        lease_seconds: float | None = None,
    ) -> list[JobQueuesTable]:
        """以单条原子更新语句批量认领处于 pending 状态的任务。

        :param task_ids: 候选任务 ID 集合。
        :param peer_id: 认领节点标识。
        :param lease_seconds: 预留租约时长参数，任务活跃状态由节点租约统一管理。
        :return: 当前节点成功认领的任务记录列表，按传入顺序排列。
        """
        _ = lease_seconds
        unique_ids = list(dict.fromkeys(task_ids))
        if not unique_ids:
            return []

        if peer_id is not None:
            updated = await cls.filter(task_id__in=unique_ids, status="pending").update(
                status="processing",
                claimed_by=peer_id,
            )
            if not updated:
                return []
            rows = await cls.filter(
                task_id__in=unique_ids,
                status="processing",
                claimed_by=peer_id,
            ).all()
        else:
            # 未传入 peer_id 时使用临时认领标识隔离并发节点，读取完成后清空该列。
            claim_token = f"__anon_claim__:{uuid.uuid4().hex}"
            updated = await cls.filter(task_id__in=unique_ids, status="pending").update(
                status="processing",
                claimed_by=claim_token,
            )
            if not updated:
                return []
            rows = await cls.filter(
                task_id__in=unique_ids,
                status="processing",
                claimed_by=claim_token,
            ).all()
            if rows:
                await cls.filter(
                    task_id__in=[row.task_id for row in rows],
                    status="processing",
                    claimed_by=claim_token,
                ).update(claimed_by=None)
                for row in rows:
                    row.claimed_by = None

        order = {str(task_id): index for index, task_id in enumerate(unique_ids)}
        rows.sort(key=lambda row: order.get(str(row.task_id), len(order)))
        return rows

    @classmethod
    async def clear_task(cls, time=3600, include_active=False) -> bool:
        """清理或删除任务记录。"""
        now = datetime.now(UTC)
        timestamp = now - timedelta(seconds=time)
        Logger.debug(f"Clearing tasks older than {timestamp}...")

        if include_active:
            await cls.filter(timestamp__lt=timestamp).delete()
            return True

        # 定时清理仅删除已执行完毕且超过保留时长的任务。pending 与 processing 状态最长可执行 2 小时，
        # 若无条件删除，对应任务会在等待方与执行方超时机制生效前被提前清理。
        await cls.filter(timestamp__lt=timestamp, status__in=["done", "failed", "timeout"]).delete()

        # 超过全局执行上限的活跃任务已无法正常完成，无响应需求的任务直接删除。
        # 等待型任务先标记为 timeout 供轮询机制获取完成状态。已完成记录的清理必须在该步骤之前完成。
        active_timeout = now - timedelta(seconds=cls.ACTIVE_TIMEOUT_SECONDS)
        stale_active = cls.filter(timestamp__lt=active_timeout, status__in=["pending", "processing"])
        await stale_active.filter(expects_response=False).delete()
        await stale_active.filter(expects_response=True).update(status="timeout", result={})
        return True

    @classmethod
    async def get_first(cls, target_peers: str | list[str]):
        """获取队列表中的首个任务。"""
        if isinstance(target_peers, str):
            target_peers = [target_peers]
        return await cls.filter(target_peer__in=target_peers, status="pending").first()

    @classmethod
    async def get_all(cls, target_peers: str | list[str], limit: int | None = None):
        """获取全部任务记录。"""
        if isinstance(target_peers, str):
            target_peers = [target_peers]
        # 队列按批次投递且无需排序，直接利用 (target_peer, status) 索引读取 limit 条即返回，避免触发排序开销。
        query = cls.filter(target_peer__in=target_peers, status="pending")
        if limit is not None:
            query = query.limit(limit)
        return await query.all()


class JobQueuePeersTable(DBModel):
    """JobQueue 节点注册表。租约是在线状态的唯一来源。"""

    peer_id = fields.CharField(max_length=128, primary_key=True)
    node_id = fields.CharField(max_length=128, null=True, db_index=True)
    role = fields.CharField(max_length=32, db_index=True)
    service = fields.CharField(max_length=128, db_index=True)
    state = fields.CharField(max_length=16, default="starting", db_index=True)
    capabilities = fields.JSONField(default=list)
    metadata = fields.JSONField(default=dict)
    started_at = fields.DatetimeField(auto_now_add=True)
    heartbeat_at = fields.DatetimeField(auto_now=True)
    lease_until = fields.DatetimeField(db_index=True)

    class Meta(DBModel.Meta):
        abstract = False
        table = "job_queue_peers"
        indexes = (("role", "service", "state"), ("state", "lease_until"))

    @classmethod
    async def active(cls):
        return await cls.filter(state="ready", lease_until__gt=datetime.now(UTC)).all()
