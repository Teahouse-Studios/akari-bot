import asyncio
import base64
import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any

from core.builtins.config.manager import ConfigManager
from core.logger import Logger
from core.utils.http import get_url, post_url

from .config import MCVSecretConfig


GDK_CLIENT_ID = "00000000402b5328"
GDK_REDIRECT_URI = "https://login.live.com/oauth20_desktop.srf"
GDK_SCOPE = "service::user.auth.xboxlive.com::MBI_SSL"
GDK_RELEASE_CONTENT_ID = "7792d9ce-355a-493c-afbd-768f4a77c3b0"
GDK_PREVIEW_CONTENT_ID = "98bd2335-9b01-4e4c-bd05-ccc01614078b"
GDK_DEVICE_CODE_ENDPOINT = "https://login.live.com/oauth20_connect.srf"
GDK_TOKEN_ENDPOINT = "https://login.live.com/oauth20_token.srf"


@dataclass
class _GDKAuthState:
    xsts: dict[str, Any] | None = None
    xsts_expires_at: float = 0.0
    xsts_refresh_token_hash: str | None = None
    generation: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_gdk_auth = _GDKAuthState()


def _clear_gdk_xsts_cache() -> None:
    _gdk_auth.xsts = None
    _gdk_auth.xsts_expires_at = 0.0
    _gdk_auth.xsts_refresh_token_hash = None


def _decode_refresh_token(value: str | None) -> str:
    if not isinstance(value, str):
        return ""

    value = value.strip()

    if not value:
        return ""

    try:
        data = json.loads(value)
    except json.JSONDecodeError:
        try:
            data = json.loads(
                base64.b64decode(value).decode("utf-8")
            )
        except Exception:
            return value

    if isinstance(data, dict):
        return str(data.get("refresh_token", "") or "")

    return ""


def _build_xbl_auth_payload(access_token: str) -> dict[str, Any]:
    return {
        "RelyingParty": "http://auth.xboxlive.com",
        "TokenType": "JWT",
        "Properties": {
            "AuthMethod": "RPS",
            "SiteName": "user.auth.xboxlive.com",
            "RpsTicket": f"t={access_token}",
        },
    }


async def login_gdk_device_code() -> tuple[str, str, int, str] | None:
    try:
        data = await post_url(
            GDK_DEVICE_CODE_ENDPOINT,
            data={
                "client_id": GDK_CLIENT_ID,
                "scope": GDK_SCOPE,
                "response_type": "device_code",
            },
            fmt="json",
            logging_err_resp=False,
        )
    except Exception:
        Logger.exception("Failed to request GDK device code.")
        return None

    try:
        return (
            str(data["user_code"]),
            str(data["verification_uri"]),
            int(data["expires_in"]),
            str(data["device_code"]),
        )
    except (KeyError, TypeError, ValueError):
        Logger.error("Invalid Microsoft device-code response.")
        return None


async def logout_gdk() -> None:
    async with _gdk_auth.lock:
        _gdk_auth.generation += 1

        ConfigManager.edit_write(
            "gdk_refresh_token",
            "",
            str,
            True,
            "module_mcv",
        )

        _clear_gdk_xsts_cache()


async def complete_gdk_device_code(
    device_code: str,
    expires_in: int,
    interval: int = 5,
) -> str:
    generation = _gdk_auth.generation
    deadline = time.monotonic() + expires_in

    while time.monotonic() < deadline:
        try:
            data = await post_url(
                GDK_TOKEN_ENDPOINT,
                data={
                    "grant_type": (
                        "urn:ietf:params:oauth:grant-type:"
                        "device_code"
                    ),
                    "client_id": GDK_CLIENT_ID,
                    "device_code": device_code,
                },
                fmt="json",
                status_code=None,
                logging_err_resp=False,
            )
        except Exception:
            Logger.exception(
                "Failed to poll Microsoft device authorization."
            )
            return "failed"

        error = data.get("error")

        if not error:
            refresh_token = data.get("refresh_token")

            if not refresh_token:
                return "failed"

            async with _gdk_auth.lock:
                if generation != _gdk_auth.generation:
                    return "invalidated"

                ConfigManager.edit_write(
                    "gdk_refresh_token",
                    str(refresh_token),
                    str,
                    True,
                    "module_mcv",
                )

                _clear_gdk_xsts_cache()

            return "success"

        if error in {"authorization_pending", "slow_down"}:
            delay = max(
                int(data.get("interval", interval)),
                5,
            )

            if error == "slow_down":
                interval = delay + 5

            await asyncio.sleep(interval)
            continue

        Logger.warning(
            f"Microsoft GDK device authorization failed: {error}"
        )
        return "failed"

    return "failed"


async def _request_xsts_token() -> dict[str, Any] | None:
    async with _gdk_auth.lock:
        refresh_token = _decode_refresh_token(
            MCVSecretConfig.gdk_refresh_token
        )

        if not refresh_token:
            _clear_gdk_xsts_cache()
            return None

        refresh_token_hash = hashlib.sha256(
            refresh_token.encode("utf-8")
        ).hexdigest()

        if (
            _gdk_auth.xsts
            and _gdk_auth.xsts_refresh_token_hash
            == refresh_token_hash
            and time.time()
            < _gdk_auth.xsts_expires_at - 300
        ):
            return _gdk_auth.xsts

        try:
            token = await post_url(
                GDK_TOKEN_ENDPOINT,
                data={
                    "client_id": GDK_CLIENT_ID,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                    "redirect_uri": GDK_REDIRECT_URI,
                    "scope": GDK_SCOPE,
                },
                fmt="json",
                logging_err_resp=False,
            )

            access_token = token.get("access_token")

            if not access_token:
                _clear_gdk_xsts_cache()
                return None

            new_refresh_token = token.get("refresh_token")

            if new_refresh_token:
                refresh_token = str(new_refresh_token)
                refresh_token_hash = hashlib.sha256(
                    refresh_token.encode("utf-8")
                ).hexdigest()

                ConfigManager.edit_write(
                    "gdk_refresh_token",
                    refresh_token,
                    str,
                    True,
                    "module_mcv",
                )

            xbl = await post_url(
                "https://user.auth.xboxlive.com/user/authenticate",
                data=json.dumps(
                    _build_xbl_auth_payload(access_token)
                ),
                headers={
                    "Content-Type": "application/json",
                    "x-xbl-contract-version": "1",
                },
                fmt="json",
                logging_err_resp=False,
            )

            user_token = xbl.get("Token")

            if not user_token:
                _clear_gdk_xsts_cache()
                return None

            xsts = await post_url(
                "https://xsts.auth.xboxlive.com/xsts/authorize",
                data=json.dumps(
                    {
                        "RelyingParty": "http://update.xboxlive.com",
                        "TokenType": "JWT",
                        "Properties": {
                            "UserTokens": [user_token],
                            "SandboxId": "RETAIL",
                        },
                    }
                ),
                headers={
                    "Content-Type": "application/json",
                    "x-xbl-contract-version": "1",
                },
                fmt="json",
                logging_err_resp=False,
            )

            uhs = xsts["DisplayClaims"]["xui"][0]["uhs"]
            xsts_token = xsts["Token"]

            _gdk_auth.xsts = {
                "authorization": f"XBL3.0 x={uhs};{xsts_token}"
            }
            _gdk_auth.xsts_expires_at = time.time() + 3600
            _gdk_auth.xsts_refresh_token_hash = refresh_token_hash

            return _gdk_auth.xsts

        except (
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            ValueError,
        ):
            _clear_gdk_xsts_cache()
            return None
        except Exception:
            _clear_gdk_xsts_cache()
            Logger.exception(
                "Failed to authenticate Microsoft GDK account."
            )
            return None


def _format_gdk_version(version: str) -> str:
    parts = version.split(".")

    if len(parts) != 4:
        return version

    if parts[3] == "70":
        third = parts[2]

        if len(third) <= 2:
            parts[2] = "0"
            parts[3] = str(int(third))
        else:
            parts[2] = str(int(third[:-2]))
            parts[3] = third[-2:]

    elif parts[3] == "0":
        third = parts[2]

        if len(third) <= 2:
            parts[2] = "0"
            parts[3] = str(int(third))
        else:
            parts[2] = str(int(third[:-2]))
            parts[3] = str(int(third[-2:]))

    parts = [
        str(int(part)) if part.isdigit() else part
        for part in parts
    ]

    return ".".join(parts)


def _parse_gdk_filename(file_name: str) -> str | None:
    file_name = file_name.rsplit("/", 1)[-1]

    if not file_name.lower().endswith(".msixvc"):
        return None

    parts = [
        part
        for part in file_name[:-7].split("_")
        if part
    ]

    if len(parts) < 4:
        return None

    return _format_gdk_version(parts[1])


def _get_latest_gdk_version(
    package_files: list[dict[str, Any]],
) -> str | None:
    versions = set()

    for package in package_files:
        if not isinstance(package, dict):
            continue

        version = _parse_gdk_filename(
            str(package.get("FileName", "") or "")
        )

        if version:
            versions.add(version)

    if not versions:
        return None

    return max(
        versions,
        key=lambda version: tuple(
            int(part)
            for part in version.split(".")
        ),
    )


async def get_gdk_version(
    release_type: str = "release",
) -> str | None:
    content_ids = {
        "release": GDK_RELEASE_CONTENT_ID,
        "preview": GDK_PREVIEW_CONTENT_ID,
    }

    content_id = content_ids.get(release_type)

    if not content_id:
        return None

    auth = await _request_xsts_token()

    if not auth:
        return None

    try:
        data = await get_url(
            f"https://packagespc.xboxlive.com/GetBasePackage/{content_id}",
            headers={
                "Authorization": auth["authorization"]
            },
            fmt="json",
            logging_err_resp=False,
        )

        return _get_latest_gdk_version(
            data.get("PackageFiles", [])
        )

    except Exception:
        if MCVSecretConfig.gdk_refresh_token:
            Logger.exception()

    return None
