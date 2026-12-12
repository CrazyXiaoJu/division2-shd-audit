"""
Discord OAuth2 單群驗證登入與簽章 HttpOnly Session Cookie 管理模組
"""

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx

from src.config import get_discord_oauth_config, get_public_base_url, get_session_secret

logger = logging.getLogger("shd_audit.discord_auth")

DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_OAUTH_AUTHORIZE_URL = "https://discord.com/api/oauth2/authorize"
DISCORD_OAUTH_TOKEN_URL = f"{DISCORD_API_BASE}/oauth2/token"

DISCORD_SESSION_COOKIE_NAME = "shd_discord_session"
SESSION_COOKIE_NAME = DISCORD_SESSION_COOKIE_NAME
OAUTH_STATE_COOKIE_NAME = "shd_discord_oauth_state"
SESSION_MAX_AGE_SECONDS = 7 * 86400
OAUTH_STATE_MAX_AGE_SECONDS = 600

_EPHEMERAL_SESSION_SECRET: Optional[str] = None


def _get_effective_session_secret() -> str:
    """取得 Cookie 簽章密鑰（若未設定 SESSION_SECRET，則於本行程產生隨機臨時密鑰並記錄警告）"""
    global _EPHEMERAL_SESSION_SECRET
    configured = get_session_secret()
    if configured:
        return configured
    if _EPHEMERAL_SESSION_SECRET is None:
        _EPHEMERAL_SESSION_SECRET = secrets.token_hex(32)
        logger.warning("未設定 SESSION_SECRET，已產生行程臨時簽章密鑰（重啟後既有登入 Cookie 將失效）。")
    return _EPHEMERAL_SESSION_SECRET


def is_https_public_url() -> bool:
    """判斷公開網址是否為 HTTPS（決定 Cookie Secure 屬性）"""
    return get_public_base_url().lower().startswith("https://")


def sign_payload(payload: Dict[str, Any], ttl_seconds: int) -> str:
    """將 dict 序列化並以 HMAC-SHA256 簽章"""
    body = dict(payload)
    body["exp"] = int(time.time()) + max(1, int(ttl_seconds))
    raw_bytes = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
    secret = _get_effective_session_secret().encode("utf-8")
    sig = hmac.new(secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_signed_payload(token: Optional[str]) -> Optional[Dict[str, Any]]:
    """驗證簽章與效期，無效或過期回傳 None"""
    raw = (token or "").strip()
    if not raw or "." not in raw:
        return None
    b64, sig = raw.rsplit(".", 1)
    if not b64 or not sig:
        return None
    secret = _get_effective_session_secret().encode("utf-8")
    expected_sig = hmac.new(secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(data, dict):
            return None
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def build_discord_authorize_url(state: str) -> str:
    """組合 Discord OAuth2 授權跳轉網址（有設定允許群組時請求 identify guilds.members.read，否則僅請求 identify）"""
    cfg = get_discord_oauth_config()
    client_id = str(cfg["client_id"])
    redirect_uri = str(cfg["redirect_uri"])
    allowed_guilds = [str(g).strip() for g in (cfg.get("allowed_guild_ids") or []) if str(g).strip()]
    if not client_id:
        raise ValueError("尚未設定 DISCORD_CLIENT_ID")
    scope = "identify guilds.members.read" if allowed_guilds else "identify"
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scope,
        "state": state,
        "prompt": "consent",
    }
    return f"{DISCORD_OAUTH_AUTHORIZE_URL}?{urlencode(params)}"


async def exchange_code_for_token(code: str) -> Dict[str, Any]:
    """使用授權碼向 Discord 交換 access_token"""
    cfg = get_discord_oauth_config()
    client_id = str(cfg["client_id"])
    client_secret = str(cfg["client_secret"])
    redirect_uri = str(cfg["redirect_uri"])
    if not client_id or not client_secret:
        raise ValueError("尚未完整設定 DISCORD_CLIENT_ID / DISCORD_CLIENT_SECRET")

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            DISCORD_OAUTH_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if resp.status_code != 200:
        raise RuntimeError(f"Discord token exchange failed (HTTP {resp.status_code})")
    return resp.json()


async def fetch_discord_user(access_token: str) -> Dict[str, Any]:
    """呼叫 /users/@me 取得 Discord 使用者基本資料"""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{DISCORD_API_BASE}/users/@me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code != 200:
        raise RuntimeError(f"Discord /users/@me failed (HTTP {resp.status_code})")
    return resp.json()


async def check_allowed_guild_membership(
    access_token: str,
    allowed_guild_ids: List[str],
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """
    依序檢查使用者是否為 DISCORD_ALLOWED_GUILD_IDS 指定群組之成員。
    - 若 allowed_guild_ids 為空或未設定，跳過群組限制並直接回傳 (True, "", None)
    - 任一群組回傳 200 即通過，回傳 (True, guild_id, member_json)
    - 全數回傳 404 或非 200，回傳 (False, "", None)
    """
    clean_guilds = [gid.strip() for gid in (allowed_guild_ids or []) if gid and gid.strip()]
    if not clean_guilds:
        return (True, "", None)

    async with httpx.AsyncClient(timeout=15.0) as client:
        for clean_gid in clean_guilds:
            resp = await client.get(
                f"{DISCORD_API_BASE}/users/@me/guilds/{clean_gid}/member",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code == 200:
                return (True, clean_gid, resp.json())
            if resp.status_code == 404:
                continue
            logger.warning("Discord guild member check returned HTTP %s for guild %s", resp.status_code, clean_gid)
    return (False, "", None)
