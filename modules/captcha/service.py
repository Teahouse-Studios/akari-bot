import hashlib
import math
from datetime import UTC, datetime

from tortoise.transactions import in_transaction

from core.builtins.bot import Bot
from core.builtins.message.internal import I18NContext, Mention
from core.database.models import SenderUnionInfo, TargetUnionInfo, union_mutation
from core.logger import Logger
from core.utils.random import SecureRandom
from modules.captcha.database.models import CaptchaChallenge, CaptchaTrust

CAPTCHA_KICK_KEY = "captcha_kick"
CAPTCHA_TIMEOUT_KEY = "captcha_timeout_minutes"
CAPTCHA_DEFAULT_TIMEOUT_MINUTES = 60
CAPTCHA_TIMEOUT_MINUTES_MIN = 1
CAPTCHA_TIMEOUT_MINUTES_MAX = 7 * 24 * 60
# 提醒节点按各场景的超时时长折算，分别在 10%、50%、90% 处提醒一次。
CAPTCHA_REMINDER_PERCENTS = (10, 50, 90)
# 移出前留出时间让被移出的成员看到失败提示，否则消息会随成员离群一起消失。
CAPTCHA_KICK_DELAY_SECONDS = 5
KICK_REMOVED = "removed"
KICK_FAILED = "failed"
KICK_DISABLED = "disabled"


def verification_id(target_union_id: str, sender_union_id: str) -> str:
    """为一个场景与用户组合生成稳定主键。"""
    return hashlib.sha256(f"{target_union_id}\0{sender_union_id}".encode()).hexdigest()


async def get_origin_session(challenge: CaptchaChallenge):
    fetched = await Bot.fetch_target(challenge.target_id, sender_id=challenge.sender_id, create=False)
    if not fetched:
        return None
    return await Bot.FetchedMessageSession.from_session_info(fetched)


async def notify_origin(challenge: CaptchaChallenge, message_key: str) -> None:
    session = await get_origin_session(challenge)
    if session:
        await session.send_message([Mention(challenge.sender_id), I18NContext(message_key)], quote=False)


async def trust_challenge(challenge: CaptchaChallenge) -> bool:
    try:
        async with union_mutation():
            # 平台解禁等待期间账号或场景可能解绑。锁内按平台 ID 重解析并重新读取挑战，
            # 避免旧 ORM 实例把信任写给旧 Union，或用整行 save 撤销解绑 hook 的改挂。
            # Trust 与 Challenge 状态必须属于同一事务；否则后一步失败会留下“已信任但仍待验证”的半状态。
            async with in_transaction("default"):
                fresh = await CaptchaChallenge.get_or_none(challenge_id=challenge.challenge_id)
                if not fresh or fresh.status != "pending":
                    return False
                # 事务内复用的是同一数据库连接，查询必须串行执行，不能用 gather 并发占用连接。
                target = await TargetUnionInfo.resolve_union(fresh.target_id, create=False)
                sender = await SenderUnionInfo.resolve_union(fresh.sender_id, create=False)
                if not target or not sender:
                    return False

                fresh.target_union_id = target.union_id
                fresh.sender_union_id = sender.union_id
                await CaptchaTrust.get_or_create(
                    trust_id=verification_id(target.union_id, sender.union_id),
                    defaults={
                        "target_union_id": target.union_id,
                        "sender_union_id": sender.union_id,
                    },
                )
                fresh.status = "verified"
                fresh.verified_at = datetime.now(UTC)
                await fresh.save(update_fields=["target_union_id", "sender_union_id", "status", "verified_at"])

        # 只在事务成功提交后更新调用方持有的旧实例；提交失败时它仍应反映可重试的原状态。
        challenge.target_union_id = fresh.target_union_id
        challenge.sender_union_id = fresh.sender_union_id
        challenge.status = fresh.status
        challenge.verified_at = fresh.verified_at
        return True
    except Exception:
        Logger.exception(f"Failed to persist captcha trust for {challenge.challenge_id}: ")
        return False


def new_token() -> str:
    return SecureRandom.token_urlsafe(18)


def timeout_minutes(target_data: dict | None) -> int:
    """读取场景的验证超时时长，缺失或越界时回落到默认值。"""
    value = (target_data or {}).get(CAPTCHA_TIMEOUT_KEY)
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and CAPTCHA_TIMEOUT_MINUTES_MIN <= value <= CAPTCHA_TIMEOUT_MINUTES_MAX
    ):
        return value
    return CAPTCHA_DEFAULT_TIMEOUT_MINUTES


def kick_enabled_from(target_data: dict | None) -> bool:
    return bool((target_data or {}).get(CAPTCHA_KICK_KEY, False))


async def kick_enabled(target_union_id: str) -> bool:
    target = await TargetUnionInfo.get_or_none(union_id=target_union_id)
    if not target:
        return False
    return kick_enabled_from(target.target_data)


async def _target_settings(union_ids: set[str]) -> dict[str, tuple[int, bool]]:
    rows = await TargetUnionInfo.filter(union_id__in=list(union_ids)).values_list("union_id", "target_data")
    return {union_id: (timeout_minutes(target_data), kick_enabled_from(target_data)) for union_id, target_data in rows}


async def _kick_member(session: Bot.MessageSession, challenge: CaptchaChallenge) -> bool:
    try:
        await session.kick_member(challenge.sender_id, wait=True)
    except Exception:
        # 平台没有查询群成员管理权限的接口，只能发起请求后看是否报错，因此这里统一兜底。
        Logger.exception(
            f"Failed to remove captcha member {challenge.sender_id} from {challenge.target_id}, "
            f"the bot may lack member management permission: "
        )
        return False
    return True


async def _send_notice(session: Bot.MessageSession, message_key: str) -> None:
    try:
        await session.send_message(I18NContext(message_key), quote=False)
    except Exception:
        Logger.exception(f"Failed to send captcha notice {message_key} to {session.session_info.target_id}: ")


async def kick_challenge_member(challenge: CaptchaChallenge) -> str:
    """按场景设置尝试移出未通过验证的成员，返回 removed、failed 或 disabled。"""
    if not await kick_enabled(challenge.target_union_id):
        return KICK_DISABLED
    session = await get_origin_session(challenge)
    if not session:
        Logger.warning(f"Captcha session unavailable for {challenge.target_id}, member removal skipped.")
        return KICK_FAILED
    return KICK_REMOVED if await _kick_member(session, challenge) else KICK_FAILED


async def expire_challenge(challenge: CaptchaChallenge, kick: bool) -> bool:
    """把超时未完成的验证置为超时；场景开启移出设置时再移出成员。"""
    # 先以条件更新抢占 pending 状态：与同时发生的验证请求只能有一方成功，
    # 避免成员刚验证通过又被当作超时处理。抢占失败说明状态已被改写，直接放弃。
    claimed = await CaptchaChallenge.filter(challenge_id=challenge.challenge_id, status="pending").update(
        status="timeout"
    )
    if not claimed:
        return False
    if not kick:
        return True

    session = await get_origin_session(challenge)
    if not session:
        Logger.warning(f"Captcha session unavailable for {challenge.target_id}, timeout left for manual cleanup.")
        return True
    if not await _kick_member(session, challenge):
        await _send_notice(session, "captcha.message.timeout_kick_failed")
        return True

    await CaptchaChallenge.filter(challenge_id=challenge.challenge_id).update(status="kicked")
    await _send_notice(session, "captcha.message.timeout_kicked")
    return True


def _as_utc(value: datetime) -> datetime:
    """数据库读回的时间可能不带时区（MySQL 的 DATETIME），按 UTC 补齐后再做差。"""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _remind(challenge: CaptchaChallenge, remaining_minutes: int, kick: bool) -> None:
    session = await get_origin_session(challenge)
    if not session:
        return
    message_key = "captcha.message.reminder_kick" if kick else "captcha.message.reminder"
    try:
        await session.send_message(
            [Mention(challenge.sender_id), I18NContext(message_key, minutes=remaining_minutes)], quote=False
        )
    except Exception:
        Logger.exception(f"Failed to send captcha reminder to {challenge.sender_id} in {challenge.target_id}: ")


async def process_pending_challenges() -> None:
    """按各场景的超时时长处理待验证挑战：分阶段提醒，超时后按设置移出成员。"""
    challenges = await CaptchaChallenge.filter(status="pending")
    if not challenges:
        return

    settings = await _target_settings({challenge.target_union_id for challenge in challenges})
    now = datetime.now(UTC)
    for challenge in challenges:
        minutes, kick = settings.get(challenge.target_union_id, (CAPTCHA_DEFAULT_TIMEOUT_MINUTES, False))
        timeout_seconds = minutes * 60
        # 超时以投递时间为准：挑战可能因投递失败被复用，created_at 不能代表本次提醒的开始时间。
        elapsed = (now - _as_utc(challenge.updated_at)).total_seconds()
        if elapsed >= timeout_seconds:
            await expire_challenge(challenge, kick)
            continue

        stage = sum(1 for percent in CAPTCHA_REMINDER_PERCENTS if elapsed * 100 >= timeout_seconds * percent)
        if stage <= challenge.reminder_stage:
            continue
        remaining_minutes = max(1, math.ceil((timeout_seconds - elapsed) / 60))
        await _remind(challenge, remaining_minutes, kick)
        # updated_at 是超时计算的基准，update() 会刷新 auto_now 字段，这里显式写回原值。
        await CaptchaChallenge.filter(challenge_id=challenge.challenge_id).update(
            reminder_stage=stage,
            updated_at=challenge.updated_at,
        )


__all__ = [
    "CAPTCHA_DEFAULT_TIMEOUT_MINUTES",
    "CAPTCHA_KICK_DELAY_SECONDS",
    "CAPTCHA_KICK_KEY",
    "CAPTCHA_REMINDER_PERCENTS",
    "CAPTCHA_TIMEOUT_KEY",
    "CAPTCHA_TIMEOUT_MINUTES_MAX",
    "CAPTCHA_TIMEOUT_MINUTES_MIN",
    "KICK_DISABLED",
    "KICK_FAILED",
    "KICK_REMOVED",
    "expire_challenge",
    "get_origin_session",
    "kick_challenge_member",
    "kick_enabled",
    "kick_enabled_from",
    "new_token",
    "notify_origin",
    "process_pending_challenges",
    "timeout_minutes",
    "trust_challenge",
    "verification_id",
]
