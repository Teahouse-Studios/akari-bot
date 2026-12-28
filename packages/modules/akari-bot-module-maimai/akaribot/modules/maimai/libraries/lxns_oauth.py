"""落雪咖啡屋（LXNS）OAuth 授权模块。"""

import asyncio
import re
import time
from typing import Any
from urllib.parse import unquote, urlencode

import orjson

from akaribot.core.api import MessageChain, I18NContext, Url, ConfigValueError, Logger, get_url, post_url
from akaribot.modules.maimai.config import MaimaiConfig, MaimaiSecretConfig
from ..database.models import LxnsProberBindInfo

LXNS_AUTH_SERVER = "https://maimai.lxns.net"
LXNS_AUTHORIZE_URL = f"{LXNS_AUTH_SERVER}/oauth/authorize"
LXNS_TOKEN_URL = f"{LXNS_AUTH_SERVER}/api/v0/oauth/token"
LXNS_API_BASE = f"{LXNS_AUTH_SERVER}/api/v0"
LXNS_MAIMAI_PLAYER_URL = f"{LXNS_API_BASE}/user/maimai/player"
LXNS_CHUNITHM_PLAYER_URL = f"{LXNS_API_BASE}/user/chunithm/player"

LXNS_SCOPE = "read_player"

LXNS_CLIENT_ID = MaimaiConfig.lxns_client_id
LXNS_CLIENT_SECRET = MaimaiSecretConfig.lxns_client_secret
LXNS_OAUTH_ENABLED = bool(LXNS_CLIENT_ID)

# 应用级开发者令牌，配置后可按好友码查询任意玩家的成绩。
LXNS_DEVELOPER_TOKEN = MaimaiSecretConfig.lxns_developer_token
LXNS_DEVELOPER_ENABLED = bool(LXNS_DEVELOPER_TOKEN)

# 应用设置为“无回调地址”时，授权页面在自身页面中展示授权码。OAuth 规范将此类用法记作 oob。
LXNS_OOB_REDIRECT_URI = "urn:ietf:wg:oauth:2.0:oob"

_TOKEN_EXPIRE_MARGIN = 30

_access_token_cache: dict[str, tuple[str, float]] = {}
_refresh_locks: dict[str, asyncio.Lock] = {}


class LxnsOAuthError(Exception):
    pass


class LxnsCodeInvalid(LxnsOAuthError):
    pass


class LxnsTokenRevoked(LxnsOAuthError):
    """refresh token 已失效，可能是用户撤销了授权，或令牌链因并发刷新被吊销。"""


def build_authorize_url() -> str:
    """拼接授权链接。

    :return: 授权链接。
    """
    query = {
        "response_type": "code",
        "client_id": LXNS_CLIENT_ID,
        "scope": LXNS_SCOPE,
        "redirect_uri": LXNS_OOB_REDIRECT_URI,
    }
    return f"{LXNS_AUTHORIZE_URL}?{urlencode(query)}"


def _extract_bind_code(text: str) -> str:
    # 用户可能直接粘贴授权码，也可能将完整回调地址复制提交。对于后者需要从中提取 `code` 参数。
    text = text.strip().strip("\"'“”‘’`")
    match = re.search(r"[?&#]code=([^&\s]+)", text)
    if match:
        return unquote(match.group(1)).strip()
    # 若粘贴内容为完整链接但缺少 code 参数，直接判定为无效输入，避免向令牌端点发起无效请求。
    if "://" in text:
        return ""
    return text


def unwrap(resp: Any) -> Any:
    """提取落雪接口响应中被 `data` 包裹的结果。

    :param resp: 响应体。
    :return: `data` 字段的内容。响应未被包裹时原样返回。
    """
    if isinstance(resp, dict) and "data" in resp:
        return resp["data"]
    return resp


def _expires_in(resp: dict, default: float = 900.0) -> float:
    try:
        return float(resp.get("expires_in", default))
    except (TypeError, ValueError):
        return default


async def _token_request(payload: dict) -> dict:
    # 令牌端点仅接受一次性授权码或 refresh token，禁用重试以免使首个已签发的令牌失效。
    # 错误信息通过响应体中的 `error` 字段体现，因此传入 `status_code=None` 以读取 4xx 响应体。
    try:
        resp = await post_url(
            LXNS_TOKEN_URL,
            data=orjson.dumps(payload),
            status_code=None,
            headers={"Content-Type": "application/json", "accept": "application/json"},
            fmt="json",
            attempt=1,
        )
    except Exception as e:
        raise LxnsOAuthError(str(e)) from e
    if not isinstance(resp, dict):
        raise LxnsOAuthError(f"Unexpected response: {resp!r}")
    return resp


def _check_client_config() -> None:
    if not LXNS_OAUTH_ENABLED:
        raise LxnsOAuthError("The LXNS OAuth client_id is not configured.")


async def exchange_code(code: str) -> dict:
    _check_client_config()
    payload = {
        "client_id": LXNS_CLIENT_ID,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": LXNS_OOB_REDIRECT_URI,
    }
    if LXNS_CLIENT_SECRET:
        payload["client_secret"] = LXNS_CLIENT_SECRET
    resp = await _token_request(payload)
    error = resp.get("error")
    if error:
        if error == "invalid_grant":
            raise LxnsCodeInvalid(f"Authorization code is no longer valid: {resp.get('error_description', '')}")
        raise LxnsOAuthError(f"Authorization code exchange failed: {error}")
    if not resp.get("access_token") or not resp.get("refresh_token"):
        raise LxnsOAuthError(f"Authorization code exchange returned no token: {resp!r}")
    return resp


async def refresh_access_token(refresh_token: str) -> dict:
    """使用 refresh token 换取新的 access token。

    :param refresh_token: 当前持有的 refresh token。
    :return: 令牌响应，包含轮换后的 `refresh_token`。
    :raises LxnsTokenRevoked: 该 refresh token 已失效，用户需要重新绑定。
    :raises LxnsOAuthError: 其他刷新错误。
    """
    _check_client_config()
    payload = {
        "client_id": LXNS_CLIENT_ID,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }
    if LXNS_CLIENT_SECRET:
        payload["client_secret"] = LXNS_CLIENT_SECRET
    resp = await _token_request(payload)
    error = resp.get("error")
    if error:
        if error == "invalid_grant":
            raise LxnsTokenRevoked(f"Refresh token is no longer valid: {resp.get('error_description', '')}")
        raise LxnsOAuthError(f"Token refresh failed: {error}")
    if not resp.get("access_token"):
        raise LxnsOAuthError(f"Token refresh returned no access token: {resp!r}")
    return resp


def _cache_token(union_id: str, token: str, expires_in: float) -> None:
    _access_token_cache[union_id] = (token, time.monotonic() + max(0.0, expires_in - _TOKEN_EXPIRE_MARGIN))


def drop_access_token(union_id: str) -> None:
    """丢弃缓存的 access token，供资源服务器判定令牌失效后重新刷新。

    :param union_id: 用户 Union ID。
    """
    _access_token_cache.pop(union_id, None)


async def get_access_token(bind_info: LxnsProberBindInfo) -> str:
    """获取代表该绑定用户的 access token，未过期时复用进程内缓存。

    :param bind_info: 该用户的绑定记录。
    :return: access token。
    :raises LxnsTokenRevoked: refresh token 已失效，用户需要重新绑定。
    :raises LxnsOAuthError: 其他刷新错误。
    """
    union_id = bind_info.union_id
    cached = _access_token_cache.get(union_id)
    if cached and cached[1] > time.monotonic():
        return cached[0]

    lock = _refresh_locks.setdefault(union_id, asyncio.Lock())
    async with lock:
        # 等待期间可能已有刷新操作完成，复查缓存以避免重复轮换令牌。
        cached = _access_token_cache.get(union_id)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        refresh_token = bind_info.refresh_token
        if not refresh_token:
            raise LxnsTokenRevoked("No refresh token stored for this user.")
        resp = await refresh_access_token(refresh_token)
        rotated = str(resp.get("refresh_token") or refresh_token)
        await LxnsProberBindInfo.update_refresh_token(union_id, rotated)
        bind_info.refresh_token = rotated
        token = str(resp["access_token"])
        _cache_token(union_id, token, _expires_in(resp))
        return token


async def request_player_data(
    bind_info: LxnsProberBindInfo,
    url: str,
    *,
    method: str = "GET",
    data: Any = None,
    params: dict[str, Any] | None = None,
) -> Any:
    """携带代表该用户的 Bearer 令牌请求落雪端点。

    :param bind_info: 该用户的绑定记录。
    :param url: 端点地址。
    :param method: 请求方法，`GET` 或 `POST`。
    :param data: `POST` 请求体，序列化为 JSON 后发送。
    :param params: `GET` 查询参数。
    :return: 响应体解析所得的 JSON。
    """

    async def _send(token: str):
        headers = {
            "Content-Type": "application/json",
            "accept": "*/*",
            "Authorization": f"Bearer {token}",
        }
        if method == "POST":
            return await post_url(url, data=orjson.dumps(data), status_code=200, headers=headers, fmt="json")
        return await get_url(url, status_code=200, params=params, headers=headers, fmt="json")

    token = await get_access_token(bind_info)
    try:
        return await _send(token)
    except Exception as e:
        # 401 表示令牌无效、已过期或 Authorization 请求标头格式有误，刷新一次后重试。
        if not str(e).startswith("401"):
            raise
    drop_access_token(bind_info.union_id)
    token = await get_access_token(bind_info)
    return await _send(token)


async def request_developer_data(url: str, params: dict[str, Any] | None = None) -> Any:
    """使用开发者令牌请求落雪的开发者端点。

    :param url: 端点地址。
    :param params: 查询参数。
    :return: 响应体解析所得的 JSON。
    :raises ConfigValueError: 未配置开发者令牌。
    """
    if not LXNS_DEVELOPER_ENABLED:
        raise ConfigValueError("{I18N:error.config.secret.not_found}")
    resp = await get_url(
        url,
        status_code=200,
        params=params,
        headers={"accept": "*/*", "Authorization": LXNS_DEVELOPER_TOKEN},
        fmt="json",
    )
    return unwrap(resp)


async def fetch_player_field(bind_info: LxnsProberBindInfo, field: str, url: str = LXNS_MAIMAI_PLAYER_URL) -> str:
    """获取该账号在落雪个人资料中的指定字段。

    :param bind_info: 该用户的绑定记录。
    :param field: 字段名称，例如 `name`、`friend_code`。
    :param url: 舞萌 DX 或 CHUNITHM 的玩家信息端点。
    :return: 字段值的字符串形式。获取失败或字段缺失时返回空字符串。
    """
    try:
        profile = unwrap(await request_player_data(bind_info, url))
    except Exception:
        Logger.exception()
        return ""
    if not isinstance(profile, dict):
        return ""
    value = profile.get(field)
    return str(value) if value is not None else ""


async def fetch_player_name(bind_info: LxnsProberBindInfo, url: str = LXNS_MAIMAI_PLAYER_URL) -> str:
    return await fetch_player_field(bind_info, "name", url)


async def bind_account(msg, code: str | None = None, cmd=None) -> None:
    """通过授权码流程完成落雪账号绑定。

    :param msg: 消息会话。
    :param code: 用户提交的授权码，或包含授权码的回调地址。为空时仅返回授权链接。
    :param cmd: 提交授权码所用的命令（`ActionText`），用于提示用户。
    """
    if not LXNS_OAUTH_ENABLED:
        await msg.finish(I18NContext("maimai.message.oauth.lx.not_configured"))
        return
    if not code:
        await msg.finish(
            MessageChain.assign(
                [
                    I18NContext("maimai.message.oauth.lx.prompt", cmd=cmd),
                    Url(build_authorize_url(), trusted=True),
                ]
            )
        )
        return
    code = _extract_bind_code(code)
    if not code:
        await msg.finish(I18NContext("maimai.message.oauth.lx.code_invalid"))
    try:
        token = await exchange_code(code)
    except LxnsCodeInvalid:
        await msg.finish(I18NContext("maimai.message.oauth.lx.code_invalid"))
    except LxnsOAuthError:
        Logger.exception()
        await msg.finish(I18NContext("maimai.message.oauth.failed"))

    union_id = msg.session_info.sender_union_id
    # 令牌中的 `sub` 仅作为展示账号的备用来源，落雪绑定记录无需保存该字段（通过 refresh token 自行轮换）。
    subject = token.get("sub")
    # 令牌已成功获取，且同一授权码无法重复使用，必须先写入数据库再继续后续操作。
    if not await LxnsProberBindInfo.set_bind_info(
        union_id=union_id,
        refresh_token=str(token["refresh_token"]),
    ):
        await msg.finish(I18NContext("maimai.message.oauth.failed"))
    _cache_token(union_id, str(token["access_token"]), _expires_in(token))
    bind_info = await LxnsProberBindInfo.get_by_sender_id(msg, create=False)
    nickname = await fetch_player_name(bind_info) if bind_info else ""
    await msg.finish(I18NContext("maimai.message.bind.success", username=nickname or str(subject or "")))


async def unbind_account(msg) -> None:
    """删除数据库中的绑定记录。

    :param msg: 消息会话。
    """
    bind_info = await LxnsProberBindInfo.get_by_sender_id(msg, create=False)
    if bind_info:
        drop_access_token(bind_info.union_id)
    await LxnsProberBindInfo.remove_bind_info(union_id=msg.session_info.sender_union_id)
    await msg.finish(I18NContext("maimai.message.unbind.success"))
