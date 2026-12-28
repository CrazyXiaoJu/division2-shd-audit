"""
FastAPI 路由模組 (web/routes.py)
支援本機 (DEPLOY_MODE=local) 與 Oracle Cloud 24/7 公開免登入 (DEPLOY_MODE=cloud) 雙模式架構
"""

import asyncio
import base64
from collections import OrderedDict, deque
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import Any, Deque, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, unquote, urlparse

import aiosqlite
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import yaml

from src.analyzer.engine import AnalysisEngine
from src.config import (
    get_admin_sync_key,
    get_batch_max_ids_cloud,
    get_deploy_mode,
    get_discord_oauth_config,
    get_force_refresh_cooldown_seconds,
    get_ip_rate_limit_per_minute,
    get_owner_display_name,
    get_public_base_url,
    get_recruit_config_path,
    get_test_review_key,
    get_test_review_key_role,
    get_ubi_verify_config,
    is_cloud_mode,
    is_recruit_enabled,
    is_recruit_open,
    is_recruit_show_nav,
    verify_bot_api_key,
)
from src.core.alerts import get_owner_alert_notifier
from src.core.benchmarks import detect_playstyle_tags, get_population_benchmark_cache
from src.core.delta_monitor import compute_public_timeline_summary
from src.storage.cache_db import parse_utc_iso
from src.core.browser_auth import get_browser_auth_manager
from src.core.card_renderer import (
    CARD_TEMPLATE_VERSION,
    clear_share_card_cache,
    fetch_avatar_bytes,
    render_fallback_card_png,
    render_share_card_png,
)
from src.core.discord_auth import (
    DISCORD_SESSION_COOKIE_NAME,
    OAUTH_STATE_COOKIE_NAME,
    OAUTH_STATE_MAX_AGE_SECONDS,
    SESSION_MAX_AGE_SECONDS,
    build_discord_authorize_url,
    check_allowed_guild_membership,
    exchange_code_for_token,
    fetch_discord_user,
    is_https_public_url,
    sign_payload,
    verify_signed_payload,
)
from src.core.ubi_verify import get_ubi_verify_client
from src.storage.cache_db import normalize_custom_badge_style, normalize_custom_name_style
from src.core.scoring import get_scorer
from src.core.ubi_client import UbisoftClient, get_ubi_client
from src.models import FilterFlag, Platform, PlayerStats
from src.providers.ubi_provider import (
    CircuitBreakerError,
    CloudCredentialMaintenanceError,
    PlayerNotFoundError,
    UbisoftAPIError,
    UbisoftAuthError,
)

logger = logging.getLogger("shd_audit.web.routes")

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _is_tactical_guide_enabled() -> bool:
    return os.getenv("ENABLE_TACTICAL_GUIDE", "false").strip().lower() in ("1", "true", "yes", "on")


_STATIC_HASH_CACHE: Dict[str, Tuple[float, str]] = {}


def static_url(rel_path: str) -> str:
    """為 web/static/ 下的靜態資源附加 SHA-256 內容雜湊 (?v=<hash10>)。"""
    clean_rel = str(rel_path or "").lstrip("/").replace("\\", "/")
    target = BASE_DIR / "static" / clean_rel
    try:
        if target.exists() and target.is_file():
            mtime = target.stat().st_mtime
            cached = _STATIC_HASH_CACHE.get(clean_rel)
            if cached and cached[0] == mtime:
                return f"/static/{clean_rel}?v={cached[1]}"
            digest = hashlib.sha256(target.read_bytes()).hexdigest()[:10]
            _STATIC_HASH_CACHE[clean_rel] = (mtime, digest)
            return f"/static/{clean_rel}?v={digest}"
    except Exception:
        pass
    return f"/static/{clean_rel}"


templates.env.globals["is_tactical_guide_enabled"] = _is_tactical_guide_enabled
templates.env.globals["static_url"] = static_url
_PROCESS_START_MONOTONIC = time.monotonic()

_PUBLIC_CHANGELOG_PATH = Path(__file__).resolve().parent.parent / "config" / "public_changelog.json"
_PUBLIC_CHANGELOG_CACHE: Dict[str, Any] = {"mtime": None, "data": None}


def _load_public_changelog() -> Dict[str, Any]:
    try:
        if _PUBLIC_CHANGELOG_PATH.exists():
            mtime = _PUBLIC_CHANGELOG_PATH.stat().st_mtime
            if _PUBLIC_CHANGELOG_CACHE["data"] is not None and _PUBLIC_CHANGELOG_CACHE["mtime"] == mtime:
                return _PUBLIC_CHANGELOG_CACHE["data"]
            raw = json.loads(_PUBLIC_CHANGELOG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("releases"), list):
                _PUBLIC_CHANGELOG_CACHE["mtime"] = mtime
                _PUBLIC_CHANGELOG_CACHE["data"] = raw
                return raw
    except Exception as exc:
        logger.warning("讀取 public_changelog.json 失敗: %s", exc)
    return {"current_version": "2.3.0", "releases": []}


@router.get("/api/changelog")
async def api_public_changelog():
    return _load_public_changelog()


@router.get("/changelog", response_class=HTMLResponse)
async def page_changelog(request: Request):
    ctx = _base_page_context(request, active_page="changelog")
    ctx["changelog_data"] = _load_public_changelog()
    return templates.TemplateResponse(request=request, name="changelog.html", context=ctx)


@router.get("/manifest.json")
async def serve_pwa_manifest():
    from fastapi.responses import FileResponse
    return FileResponse(str(BASE_DIR / "static" / "manifest.json"), media_type="application/manifest+json")


@router.get("/sw.js")
async def serve_pwa_sw():
    from fastapi.responses import FileResponse
    resp = FileResponse(str(BASE_DIR / "static" / "sw.js"), media_type="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


# ==============================================================================
# 輕量記憶體工具與單 IP 限流器 (專為 1GB RAM 主機設計)
# ==============================================================================

def _get_memory_rss_mb() -> float:
    """無額外相依套件取得行程 RSS 記憶體用量 (MB)"""
    try:
        statm_path = Path("/proc/self/statm")
        if statm_path.exists():
            parts = statm_path.read_text().split()
            if len(parts) >= 2:
                rss_pages = int(parts[1])
                page_size = os.sysconf("SC_PAGE_SIZE")
                return round((rss_pages * page_size) / (1024 * 1024), 2)
    except Exception:
        pass

    try:
        import resource
        max_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(max_rss_kb / 1024.0, 2)
    except Exception:
        pass

    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / (1024 * 1024), 2)
        except Exception:
            pass
    return 0.0


class IPRateLimiter:
    """單一 IP 每分鐘滑動視窗限流器（僅扣未命中快取之即時外部查詢額度）"""

    def __init__(self, window_seconds: int = 60, max_tracked_ips: int = 4096):
        self.window_seconds = window_seconds
        self.max_tracked_ips = max_tracked_ips
        self._hits: Dict[str, Deque[float]] = {}

    def check_and_consume(self, client_ip: str, limit: int) -> Tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds

        # 定期輕量清理過期 IP，避免長駐 1GB 主機記憶體增長
        if len(self._hits) > self.max_tracked_ips:
            stale_ips = [ip for ip, dq in self._hits.items() if not dq or dq[-1] < cutoff]
            for ip in stale_ips:
                self._hits.pop(ip, None)

        dq = self._hits.get(client_ip)
        if dq is None:
            dq = deque()
            self._hits[client_ip] = dq

        while dq and dq[0] < cutoff:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, int(self.window_seconds - (now - dq[0])) + 1)
            return False, retry_after

        dq.append(now)
        return True, 0

    def reset(self) -> None:
        self._hits.clear()


_ip_rate_limiter = IPRateLimiter()
_batch_ip_rate_limiter = IPRateLimiter(window_seconds=300, max_tracked_ips=2048)
_card_ip_rate_limiter = IPRateLimiter(window_seconds=60, max_tracked_ips=4096)
_bot_live_rate_limiter = IPRateLimiter(window_seconds=60)
_bot_cache_rate_limiter = IPRateLimiter(window_seconds=60)
_bot_report_rate_limiter = IPRateLimiter(window_seconds=60)
_claim_ip_rate_limiter = IPRateLimiter(window_seconds=60)
_consumed_oauth_states: Dict[str, float] = {}

AUDIT_RESPONSE_CACHE_TTL_SECONDS = 60.0
AUDIT_RESPONSE_CACHE_MAX_SIZE = 256
_audit_response_cache: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()
_audit_bytes_cache: "OrderedDict[tuple, tuple[float, bytes]]" = OrderedDict()


def _get_audit_bytes_cache(cache_key: tuple) -> Optional[bytes]:
    now = time.monotonic()
    item = _audit_bytes_cache.get(cache_key)
    if item is None:
        return None
    exp_ts, payload_bytes = item
    if now >= exp_ts:
        _audit_bytes_cache.pop(cache_key, None)
        return None
    _audit_bytes_cache.move_to_end(cache_key)
    return payload_bytes


def _set_audit_bytes_cache(cache_key: tuple, payload_bytes: bytes) -> None:
    exp_ts = time.monotonic() + AUDIT_RESPONSE_CACHE_TTL_SECONDS
    _audit_bytes_cache[cache_key] = (exp_ts, payload_bytes)
    _audit_bytes_cache.move_to_end(cache_key)
    while len(_audit_bytes_cache) > AUDIT_RESPONSE_CACHE_MAX_SIZE:
        _audit_bytes_cache.popitem(last=False)


def _get_audit_response_cache(cache_key: tuple) -> Optional[dict]:
    now = time.monotonic()
    item = _audit_response_cache.get(cache_key)
    if item is None:
        return None
    exp_ts, payload = item
    if now >= exp_ts:
        _audit_response_cache.pop(cache_key, None)
        return None
    _audit_response_cache.move_to_end(cache_key)
    return payload


def _set_audit_response_cache(cache_key: tuple, payload: dict) -> None:
    exp_ts = time.monotonic() + AUDIT_RESPONSE_CACHE_TTL_SECONDS
    _audit_response_cache[cache_key] = (exp_ts, payload)
    _audit_response_cache.move_to_end(cache_key)
    while len(_audit_response_cache) > AUDIT_RESPONSE_CACHE_MAX_SIZE:
        _audit_response_cache.popitem(last=False)


def clear_audit_response_cache(username: Optional[str] = None) -> None:
    """清除查詢回應短效 LRU 快取（可指定玩家名稱或全清）"""
    if not username:
        _audit_response_cache.clear()
        _audit_bytes_cache.clear()
        return
    target = username.strip().lower()
    for k in list(_audit_response_cache.keys()):
        if len(k) >= 3 and str(k[2]).lower() == target:
            _audit_response_cache.pop(k, None)
    for k in list(_audit_bytes_cache.keys()):
        if len(k) >= 3 and str(k[2]).lower() == target:
            _audit_bytes_cache.pop(k, None)


def _consume_oauth_state_once(state: str, exp: float) -> bool:
    """確保 Discord OAuth2 state 僅能單次消耗（防重放攻擊）"""
    now = time.time()
    if len(_consumed_oauth_states) > 2000:
        expired_keys = [k for k, v in _consumed_oauth_states.items() if v <= now]
        for k in expired_keys:
            _consumed_oauth_states.pop(k, None)
        if len(_consumed_oauth_states) > 2000:
            _consumed_oauth_states.clear()
    if state in _consumed_oauth_states and _consumed_oauth_states[state] > now:
        return False
    _consumed_oauth_states[state] = max(now + 60.0, float(exp or now + 600.0))
    return True

BATCH_LIVE_LIMIT_PER_5MIN = 3
BATCH_MAX_CONCURRENT_REQUESTS = 4
CARD_RATE_LIMIT_PER_MIN = 30
CARD_RENDER_MAX_CONCURRENCY = 3
CARD_PNG_CACHE_MAX_SIZE = 512
CARD_PNG_CACHE_TTL_SECONDS = 300
CARD_FALLBACK_CACHE_TTL_SECONDS = 120
BOT_LIVE_RATE_LIMIT_PER_MIN = 15
BOT_CACHE_RATE_LIMIT_PER_MIN = 60
BOT_REPORT_RATE_LIMIT_PER_MIN = 10

_AUTOMATED_UA_KEYWORDS = (
    "curl",
    "python-requests",
    "python-urllib",
    "httpx",
    "aiohttp",
    "go-http-client",
    "wget",
    "scrapy",
    "bot",
    "crawler",
    "spider",
    "headless",
    "playwright",
    "puppeteer",
    "selenium",
    "postman",
    "insomnia",
)


def is_automated_user_agent(user_agent: Optional[str]) -> bool:
    """判斷 User-Agent 是否為空值或常見爬蟲／腳本／自動化工具。"""
    ua = (user_agent or "").strip().lower()
    if not ua:
        return True
    return any(kw in ua for kw in _AUTOMATED_UA_KEYWORDS)


def is_human_web_ui_request(request: Request, allow_dl_query: bool = False) -> bool:
    """區分真人瀏覽器前端操作與非瀏覽器／腳本直接呼叫。"""
    ua = request.headers.get("User-Agent")
    if is_automated_user_agent(ua):
        return False
    client_hdr = (request.headers.get("X-SHD-Client") or "").strip().lower()
    if client_hdr == "web-ui":
        return True
    if allow_dl_query and request.query_params.get("dl") == "1":
        return True
    return False


_usage_bg_tasks: Set[asyncio.Task] = set()


def _build_daily_usage_kwargs(
    request: Request,
    *,
    kind: str,
    allow_dl_query: bool = False,
) -> Optional[Tuple[object, dict]]:
    """建構每日使用統計寫入參數，失敗或未知類型回傳 None。"""
    client = get_ubi_client()
    is_human = is_human_web_ui_request(request, allow_dl_query=allow_dl_query)
    ip = _extract_client_ip(request)
    ua = (request.headers.get("User-Agent") or "").strip()
    uv_hash = client.cache_db.compute_daily_uv_hash(ip, ua) if is_human else None

    kwargs: Dict[str, object] = {"uv_hash": uv_hash}
    if kind == "audit":
        if is_human:
            kwargs["human_web_queries"] = 1
        else:
            kwargs["script_requests"] = 1
    elif kind in ("png", "png_ui_only"):
        if is_human:
            kwargs["png_exports"] = 1
        else:
            kwargs["script_requests"] = 1
    else:
        return None
    return client, kwargs


def _schedule_daily_usage_record(
    request: Request,
    *,
    kind: str,
    allow_dl_query: bool = False,
) -> None:
    """以非阻塞背景 Task 記錄不留明文 IP／個資之每日使用統計，失敗絕不影響主查詢。"""
    try:
        built = _build_daily_usage_kwargs(request, kind=kind, allow_dl_query=allow_dl_query)
        if not built:
            return
        client, kwargs = built
        loop = asyncio.get_running_loop()
        task = loop.create_task(client.cache_db.record_daily_usage(**kwargs))
        _usage_bg_tasks.add(task)
        task.add_done_callback(_usage_bg_tasks.discard)
    except Exception:
        pass


async def _record_daily_usage_now(
    request: Request,
    *,
    kind: str,
    allow_dl_query: bool = False,
) -> None:
    """直接非同步寫入每日使用統計（用於純遙測端點，確保回應前已完成寫入）。"""
    try:
        built = _build_daily_usage_kwargs(request, kind=kind, allow_dl_query=allow_dl_query)
        if not built:
            return
        client, kwargs = built
        await client.cache_db.record_daily_usage(**kwargs)
    except Exception:
        pass

_batch_semaphore: Optional[asyncio.Semaphore] = None
_batch_semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
_card_render_semaphore: Optional[asyncio.Semaphore] = None
_card_render_semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
_card_png_cache: OrderedDict[Tuple[str, ...], Tuple[float, bytes]] = OrderedDict()


def _get_batch_semaphore() -> asyncio.Semaphore:
    """取得綁定於當前事件迴圈的批次掃描併發上限控制器。"""
    global _batch_semaphore, _batch_semaphore_loop
    loop = asyncio.get_running_loop()
    if _batch_semaphore is None or _batch_semaphore_loop is not loop:
        _batch_semaphore = asyncio.Semaphore(BATCH_MAX_CONCURRENT_REQUESTS)
        _batch_semaphore_loop = loop
    return _batch_semaphore


def _get_card_render_semaphore() -> asyncio.Semaphore:
    """取得綁定於當前事件迴圈的 Pillow 圖片渲染併發上限控制器。"""
    global _card_render_semaphore, _card_render_semaphore_loop
    loop = asyncio.get_running_loop()
    if _card_render_semaphore is None or _card_render_semaphore_loop is not loop:
        _card_render_semaphore = asyncio.Semaphore(CARD_RENDER_MAX_CONCURRENCY)
        _card_render_semaphore_loop = loop
    return _card_render_semaphore


def _get_cached_card_png(cache_key: Tuple[str, ...]) -> Optional[bytes]:
    """讀取有界記憶體 PNG 快取（LRU + 短時效 TTL）。"""
    entry = _card_png_cache.get(cache_key)
    if entry is None:
        return None
    expires_at, png_bytes = entry
    if time.monotonic() >= expires_at:
        _card_png_cache.pop(cache_key, None)
        return None
    _card_png_cache.move_to_end(cache_key)
    return png_bytes


def _set_cached_card_png(cache_key: Tuple[str, ...], png_bytes: bytes, ttl_seconds: float) -> None:
    """寫入有界記憶體 PNG 快取，超過上限時自動淘汰最舊項目。"""
    if CARD_PNG_CACHE_MAX_SIZE <= 0 or ttl_seconds <= 0:
        return
    now_mono = time.monotonic()
    while _card_png_cache:
        oldest_key, (oldest_exp, _) = next(iter(_card_png_cache.items()))
        if now_mono >= oldest_exp:
            _card_png_cache.pop(oldest_key, None)
        else:
            break
    if cache_key in _card_png_cache:
        _card_png_cache.move_to_end(cache_key)
    _card_png_cache[cache_key] = (now_mono + ttl_seconds, png_bytes)
    while len(_card_png_cache) > CARD_PNG_CACHE_MAX_SIZE:
        _card_png_cache.popitem(last=False)


async def _render_card_png_limited(render_fn, *args, **kwargs) -> bytes:
    """在 Pillow 併發 Semaphore 保護下於背景執行緒渲染 PNG，避免阻塞事件迴圈或造成 CPU/RAM 飆升。"""
    async with _get_card_render_semaphore():
        return await asyncio.to_thread(render_fn, *args, **kwargs)


def _require_bot_identity(request: Request) -> str:
    """驗證外部 Discord Bot 專屬 X-Bot-Api-Key，僅授予唯讀查詢與提交待審舉報權限"""
    provided = request.headers.get("X-Bot-Api-Key", "").strip()
    bot_source = verify_bot_api_key(provided)
    if not bot_source:
        raise HTTPException(
            status_code=401,
            detail="缺少或無效的 X-Bot-Api-Key 驗證金鑰。",
        )
    return bot_source


def _extract_client_ip(request: Request) -> str:
    """從反向代理標頭（優先 Cloudflare CF-Connecting-IP，次 X-Real-IP / X-Forwarded-For）取得真實用戶端 IP"""
    cf_ip = request.headers.get("CF-Connecting-IP", "").strip()
    if cf_ip:
        return cf_ip
    real_ip = request.headers.get("X-Real-IP", "").strip()
    if real_ip:
        return real_ip
    xff = request.headers.get("X-Forwarded-For", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


SESSION_COOKIE_NAME = "shd_session"
ADMIN_COOKIE_NAME = "shd_admin_key"
REVIEW_COOKIE_NAME = "shd_review_key"

WHITELIST_APPEAL_CATEGORY = "核查結果申覆／白名單申請"

CHEATER_REPORT_CATEGORIES = {
    "實戰外掛（自瞄／改射速／透視）",
    "確認坐掛車／外掛同夥",
    "異常刷經驗／代刷",
    "其他違規",
}

VALID_REPORT_CATEGORIES = CHEATER_REPORT_CATEGORIES | {WHITELIST_APPEAL_CATEGORY}

VALID_RECORD_TYPES = {
    "confirmed_cheater",
    "cheater_companion",
    "watchlist",
    "verified_clean",
}

VALID_ASSIGNABLE_ROLES = {
    "senior_admin",
    "reviewer",
    "triage_viewer",
}

ROLE_DISPLAY_LABELS = {
    "owner": "站長",
    "senior_admin": "高階管理員",
    "reviewer": "一般審核員",
    "triage_viewer": "初審觀察員",
}


class LoginBruteForceGuard:
    """管理員登入防暴力破解：同一 IP 連續失敗 5 次鎖定 15 分鐘 (900 秒)"""

    def __init__(self, max_failures: int = 5, lock_seconds: int = 900):
        self.max_failures = max_failures
        self.lock_seconds = lock_seconds
        self._state: Dict[str, Dict[str, float]] = {}

    def check_locked(self, client_ip: str) -> int:
        entry = self._state.get(client_ip)
        if not entry:
            return 0
        locked_until = entry.get("locked_until", 0.0)
        now = time.monotonic()
        if locked_until > now:
            return max(1, int(locked_until - now))
        if locked_until > 0.0:
            self._state.pop(client_ip, None)
        return 0

    def record_failure(self, client_ip: str) -> int:
        now = time.monotonic()
        entry = self._state.get(client_ip)
        if not entry or entry.get("locked_until", 0.0) > 0.0:
            entry = {"failures": 0, "locked_until": 0.0}
            self._state[client_ip] = entry
        entry["failures"] = int(entry["failures"]) + 1
        if entry["failures"] >= self.max_failures:
            entry["locked_until"] = now + self.lock_seconds
            return self.lock_seconds
        return 0

    def record_success(self, client_ip: str) -> None:
        self._state.pop(client_ip, None)

    def reset(self) -> None:
        self._state.clear()


_login_brute_force_guard = LoginBruteForceGuard(max_failures=5, lock_seconds=900)


def _hash_admin_key(raw_key: str) -> str:
    """以 SHA-256 雜湊保存專屬金鑰（絕不明文存庫）"""
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


_PROCESS_ADMIN_SECRET = secrets.token_bytes(32)


def _get_session_signing_secret() -> bytes:
    secret = get_admin_sync_key()
    if not secret:
        return _PROCESS_ADMIN_SECRET
    return hashlib.sha256(f"shd-session-hmac:{secret}".encode("utf-8")).digest()


def _sign_session_token(payload: dict) -> str:
    body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(body_bytes).decode("ascii").rstrip("=")
    sig = hmac.new(_get_session_signing_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_session_token(token: str) -> Optional[dict]:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(_get_session_signing_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not secrets.compare_digest(sig, expected_sig):
            return None
        pad = "=" * ((4 - len(b64) % 4) % 4)
        data = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        if not isinstance(data, dict) or float(data.get("exp", 0)) <= time.time():
            return None
        return data
    except Exception:
        return None


def _is_admin_authorized(request: Request) -> bool:
    """常數時間比對站長權限（僅限 ADMIN_SYNC_KEY Header 或簽章 owner Session Cookie）"""
    expected = get_admin_sync_key()
    if not expected:
        return False
    provided_header = request.headers.get("X-Admin-Key", "").strip()
    if provided_header and secrets.compare_digest(provided_header, expected):
        return True
    sess_token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    sess = _verify_session_token(sess_token)
    if sess and sess.get("role") == "owner":
        return True
    provided_cookie = request.cookies.get(ADMIN_COOKIE_NAME, "").strip()
    if provided_cookie and secrets.compare_digest(provided_cookie, expected):
        return True
    return False


def _today_tw_date_str() -> str:
    """取得台灣時區 (UTC+8) 當日日期字串 YYYY-MM-DD"""
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def _resolve_verified_date(raw_date: Optional[str]) -> str:
    """解析驗證日期：留白自動帶入當日 YYYY-MM-DD，若有填寫則嚴格驗證格式"""
    cleaned = (raw_date or "").strip()
    if not cleaned:
        return _today_tw_date_str()
    try:
        datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="驗證日期格式錯誤，請使用 YYYY-MM-DD。")
    return cleaned


async def _resolve_auth_identity(request: Request) -> Optional[dict]:
    """解析目前請求的操作者身分（支援 owner / TEST_REVIEW_KEY / 資料庫有效 admin_keys，撤銷立即失效）"""
    admin_key = get_admin_sync_key()
    review_key = get_test_review_key()
    owner_sig = get_owner_display_name()

    # 0. 反代安全的本機回環 CLI 權杖驗證（必須同時滿足 4 項條件才映射為 owner）
    provided_internal = request.headers.get("X-Internal-Admin-Token", "").strip()
    if provided_internal:
        expected_internal = os.getenv("INTERNAL_ADMIN_TOKEN", "").strip()
        client_host = request.client.host if request.client else ""
        has_proxy_header = any(
            h in request.headers for h in ("x-forwarded-for", "x-real-ip", "forwarded")
        )
        if (
            expected_internal
            and client_host in ("127.0.0.1", "::1")
            and not has_proxy_header
            and hmac.compare_digest(provided_internal, expected_internal)
        ):
            return {"role": "owner", "actor": "cli:internal_token", "key_id": None, "signature_name": owner_sig}
        return None

    provided_header = request.headers.get("X-Admin-Key", "").strip()

    if provided_header:
        if admin_key and secrets.compare_digest(provided_header, admin_key):
            return {"role": "owner", "actor": "key:owner", "key_id": None, "signature_name": owner_sig}
        if review_key and secrets.compare_digest(provided_header, review_key):
            return {"role": get_test_review_key_role(), "actor": "key:test_review", "key_id": None, "signature_name": "測試審核員"}
        client = get_ubi_client()
        db_key = await client.cache_db.get_active_admin_key_by_hash(_hash_admin_key(provided_header))
        if db_key:
            await client.cache_db.touch_admin_key_last_used(db_key["id"])
            return {
                "role": db_key["role"],
                "actor": f"key:{db_key['label']}",
                "key_id": db_key["id"],
                "signature_name": db_key.get("signature_name") or db_key["label"],
            }
        return None

    # 驗證簽章 Session Cookie
    sess_token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    sess = _verify_session_token(sess_token)
    if sess:
        role = sess.get("role")
        key_id = sess.get("key_id")
        if role == "owner" and admin_key:
            return {"role": "owner", "actor": "key:owner", "key_id": None, "signature_name": owner_sig}
        if key_id is not None:
            client = get_ubi_client()
            rec = await client.cache_db.get_admin_key_by_id(int(key_id))
            if rec and rec["is_active"]:
                return {
                    "role": rec["role"],
                    "actor": f"key:{rec['label']}",
                    "key_id": rec["id"],
                    "signature_name": rec.get("signature_name") or rec["label"],
                }
            return None
        if role in VALID_ASSIGNABLE_ROLES and review_key:
            return {"role": get_test_review_key_role(), "actor": "key:test_review", "key_id": None, "signature_name": "測試審核員"}

    return None


async def _require_reviewer_identity(request: Request) -> dict:
    """要求具備站長或審核員身分（供 /api/admin/reports 與 /api/admin/verified 使用）"""
    ident = await _resolve_auth_identity(request)
    if not ident:
        raise HTTPException(status_code=403, detail="審核金鑰無效、已撤銷或尚未登入！")
    return ident


def _require_owner(request: Request) -> None:
    """嚴格要求站長 (owner) 權限（供金鑰管理、修改權重與同步憑證使用）"""
    _require_admin_key(request)


def _hash_reporter_ip(client_ip: str) -> str:
    """將訪客 IP 加鹽雜湊保存（僅供防灌水限流，不留存明文 IP）"""
    salt = get_admin_sync_key() or "shd-audit-report-salt"
    return hashlib.sha256(f"{salt}:{client_ip}".encode("utf-8")).hexdigest()


def _validate_evidence_urls(urls: List[str], require_at_least_one: bool = True) -> List[str]:
    """嚴格驗證外部佐證網址僅接受有效 http:// 或 https:// 連結"""
    cleaned: List[str] = []
    for raw in urls or []:
        u = str(raw).strip()
        if not u:
            continue
        if any(ch.isspace() for ch in u):
            raise HTTPException(status_code=400, detail=f"佐證網址格式不正確（不可含空白）: {u[:80]}")
        parsed = urlparse(u)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or "." not in parsed.netloc:
            raise HTTPException(status_code=400, detail=f"僅接受有效的 http:// 或 https:// 佐證連結: {u[:80]}")
        if u not in cleaned:
            cleaned.append(u)
    if require_at_least_one and not cleaned:
        raise HTTPException(status_code=400, detail="請至少提供一個有效的外部截圖或影片佐證連結！")
    if len(cleaned) > 10:
        raise HTTPException(status_code=400, detail="單筆最多僅能附上 10 個佐證連結。")
    return cleaned


def _require_admin_key(request: Request) -> None:
    """強制驗證管理員金鑰（用於 /api/admin/sync-session 與雲端敏感寫入操作）"""
    if not get_admin_sync_key():
        raise HTTPException(
            status_code=403,
            detail="伺服器尚未設定 ADMIN_SYNC_KEY，已拒絕管理員存取以確保安全。",
        )
    if not _is_admin_authorized(request):
        raise HTTPException(status_code=403, detail="管理員金鑰 (X-Admin-Key) 無效或缺失！")


def _require_admin_if_cloud(request: Request) -> None:
    """雲端模式 (DEPLOY_MODE=cloud) 必須提供正確 X-Admin-Key；本機模式放行"""
    if is_cloud_mode():
        _require_admin_key(request)


# ==============================================================================
# Pydantic Request Models
# ==============================================================================

class AuditRequest(BaseModel):
    username: str
    platform: str = "uplay"
    mode: str = "live"  # 預設固定走 Ubisoft 真實查詢與快取
    force_refresh: bool = False


class BatchAuditRequest(BaseModel):
    usernames: List[str]
    platform: str = "uplay"
    mode: str = "live"


class BrowserAuthLaunchRequest(BaseModel):
    is_refresh: bool = False


class ManualTokenRequest(BaseModel):
    ticket: str
    session_id: Optional[str] = None
    expiration: Optional[str] = None
    remember_me_ticket: Optional[str] = None
    profile_id: Optional[str] = None
    ubi_app_id: Optional[str] = None
    auto_push_cloud: bool = False


class SessionTokenRequest(BaseModel):
    ticket: str
    session_id: Optional[str] = None
    expiration_hours: Optional[int] = 24


class ServiceAccountRequest(BaseModel):
    email: Optional[str] = ""
    password: Optional[str] = ""
    remember_me_ticket: Optional[str] = ""


class AdminSyncSessionRequest(BaseModel):
    ticket: str
    session_id: Optional[str] = ""
    expiration: Optional[str] = None
    profile_id: Optional[str] = ""
    ubi_app_id: Optional[str] = ""
    remember_me_ticket: Optional[str] = ""


class CloudSyncConfigRequest(BaseModel):
    cloud_url: str
    admin_key: Optional[str] = ""


class CloudSyncPushRequest(BaseModel):
    cloud_url: Optional[str] = None
    admin_key: Optional[str] = None


class WeightsUpdateRequest(BaseModel):
    yaml: str


class AdminLoginRequest(BaseModel):
    admin_key: str


class AdminKeyCreateRequest(BaseModel):
    label: str
    signature_name: Optional[str] = ""
    role: str = "reviewer"


class ReportTriageRequest(BaseModel):
    triage_note: str


class ReportReviewNoteRequest(BaseModel):
    content: str


class AlertTestRequest(BaseModel):
    kind: str = "both"


class CommunityReportSubmitRequest(BaseModel):
    target_username: str
    platform: str = "uplay"
    category: str
    evidence_urls: List[str]
    description: str
    reporter_note: Optional[str] = ""


class BotReportSubmitRequest(BaseModel):
    target_player: str
    evidence_url: str
    reason: str
    platform: Optional[str] = "uplay"
    category: Optional[str] = "實戰外掛（自瞄／改射速／透視）"
    reporter_name: Optional[str] = ""


class ReportApproveRequest(BaseModel):
    record_type: str = "confirmed_cheater"
    summary: Optional[str] = ""
    admin_note: Optional[str] = ""
    profile_id: Optional[str] = ""
    evidence_urls: Optional[List[str]] = None
    verified_date: Optional[str] = ""


class ReportRejectRequest(BaseModel):
    admin_note: Optional[str] = ""
    reject_group: bool = False


class VerifiedRecordUpsertRequest(BaseModel):
    username: str
    platform: str = "uplay"
    profile_id: Optional[str] = ""
    record_type: str = "confirmed_cheater"
    evidence_urls: List[str] = []
    summary: Optional[str] = ""
    verifier_name: Optional[str] = ""
    verified_date: Optional[str] = ""


# ==============================================================================
# 今日戰鬥升級目標掉落 (Escalation Targeted Loot)
# ==============================================================================

@router.get("/api/targeted-loot")
async def get_daily_targeted_loot():
    """公開唯讀端點：回傳經後端 2 小時快取（重置窗口 5 分鐘重試）與繁中官方譯名對照的今日戰鬥升級目標掉落。"""
    headers = {"Cache-Control": "no-store, max-age=0"}
    try:
        from src.core.targeted_loot import get_targeted_loot

        payload = await get_targeted_loot()
        if not payload:
            return JSONResponse(content={"available": False}, headers=headers)
        return JSONResponse(content={"available": True, **payload}, headers=headers)
    except Exception:
        return JSONResponse(content={"available": False}, headers=headers)


@router.get("/api/targeted-loot/detail")
async def get_targeted_loot_detail(name: str = ""):
    """公開唯讀端點：依據目標掉落英文名稱回傳台灣繁中套裝／部位具名裝備詳情（Y8S4 ProtoTrack.gg）。"""
    try:
        from src.core.targeted_loot import lookup_loot_detail

        detail = lookup_loot_detail(name)
        if not detail:
            return JSONResponse(
                content={"available": False},
                status_code=404,
                headers={"Cache-Control": "no-store, max-age=0"},
            )
        return JSONResponse(
            content={"available": True, **detail},
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    except Exception:
        return JSONResponse(
            content={"available": False},
            status_code=500,
            headers={"Cache-Control": "no-store, max-age=0"},
        )


# ==============================================================================
# 健康檢查 (Health Check)
# ==============================================================================

@router.get("/health")
async def health_check(request: Request):
    """健康檢查端點：公開請求僅回傳必要健康狀態；帶管理員憑證（X-Admin-Key / INTERNAL_ADMIN_TOKEN / 管理員 Session）才回傳詳細遙測與節點狀態"""
    auth_mgr = get_browser_auth_manager()
    auth_status = auth_mgr.get_status()
    client = get_ubi_client()
    internal_channels = client.get_channels_health()

    _KNOWN_REGIONS = {"JP", "TW", "SG", "HK", "KR", "US", "EU"}
    admin_channels = []
    for idx, (ch_name, ch_info) in enumerate(internal_channels.items(), start=1):
        is_online = bool(ch_info.get("ready"))
        region_code = None
        for token in reversed(str(ch_name or "").upper().split("_")):
            normalized_token = token.rstrip("0123456789")
            if normalized_token in _KNOWN_REGIONS:
                region_code = normalized_token
                break
        if region_code is None and 3 <= idx <= 9:
            region_code = "JP"
        admin_channels.append(
            {
                "id": idx,
                "label": f"節點 {idx:02d}",
                "region": region_code,
                "status": "online" if is_online else "degraded",
                "online": is_online,
            }
        )

    total_channels = len(admin_channels)
    online_channels = sum(1 for ch in admin_channels if ch["online"])

    cloud = is_cloud_mode()
    any_ready = online_channels > 0 or bool(auth_status.get("is_authenticated"))
    overall_status = "degraded" if (cloud and not any_ready) else "ok"
    app_version = getattr(request.app, "version", None) or "2.2.0"

    payload = {
        "status": overall_status,
        "version": app_version,
        "deploy_mode": get_deploy_mode(),
        "credential_valid": any_ready,
        "channels_active": online_channels,
        "channels_online": online_channels,
        "channels_total": total_channels,
    }

    identity = await _resolve_auth_identity(request)
    if identity is not None:
        cached_count = await client.cache_db.get_cache_count()
        payload.update(
            {
                "uptime_seconds": round(time.monotonic() - _PROCESS_START_MONOTONIC, 1),
                "memory_rss_mb": _get_memory_rss_mb(),
                "credential_remaining_seconds": max(
                    [int(auth_status.get("remaining_seconds", 0))]
                    + [int(ch.get("remaining_seconds", 0)) for ch in internal_channels.values()]
                ),
                "has_remember_me": bool(auth_status.get("has_remember_me", False)) or any(
                    bool(ch.get("has_remember_me")) for ch in internal_channels.values()
                ),
                "channels": admin_channels,
                "cached_players": cached_count,
            }
        )

    return payload


# ==============================================================================
# 頁面路由 (HTML Pages)
# ==============================================================================

def _base_page_context(request: Request, active_page: str) -> dict:
    """組裝所有 HTML 頁面的共同模板參數（含雲端雙模式與維護提示狀態）"""
    cloud = is_cloud_mode()
    client = get_ubi_client()
    any_ready = client.is_any_channel_ready()
    is_admin = _is_admin_authorized(request)
    sess = _verify_session_token(request.cookies.get(SESSION_COOKIE_NAME, "").strip())
    recruit_enabled = is_recruit_enabled()
    recruit_show_nav = is_recruit_show_nav()
    recruit_open = is_recruit_open()
    if recruit_enabled:
        try:
            from src.core.recruit_config import load_recruit_config
            _cfg_nav = load_recruit_config(get_recruit_config_path())
            if not _cfg_nav.get("is_open", True):
                recruit_open = False
        except Exception:
            pass
    recruit_open_eff = bool(recruit_enabled and recruit_open)
    return {
        "active_page": active_page,
        "is_cloud": cloud,
        "deploy_mode": get_deploy_mode(),
        "is_admin": is_admin,
        "is_admin_logged_in": is_admin or (sess is not None),
        "cloud_maintenance": cloud and not any_ready,
        "batch_max_ids": get_batch_max_ids_cloud() if cloud else 100,
        "public_base_url": get_public_base_url(),
        "recruit_enabled": recruit_enabled,
        "recruit_open": recruit_open_eff,
        "recruit_show_nav": recruit_show_nav,
        "recruit_nav_visible": bool(recruit_enabled and recruit_show_nav and recruit_open_eff),
    }


@router.get("/recruit", response_class=HTMLResponse)
async def page_recruit(request: Request):
    """可開源通用版志願者招募頁面（預設由 RECRUIT_ENABLED=false 關閉並回傳 404）"""
    if not is_recruit_enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    from src.core.recruit_config import load_recruit_config

    recruit_cfg = load_recruit_config(get_recruit_config_path())
    ctx = _base_page_context(request, "recruit")
    ctx["recruit_cfg"] = recruit_cfg
    ctx["recruit_open"] = bool(ctx["recruit_open"] and recruit_cfg["is_open"])
    return templates.TemplateResponse(
        request=request,
        name="recruit.html",
        context=ctx,
    )


@router.get("/", response_class=HTMLResponse)
async def page_index(
    request: Request,
    username: Optional[str] = None,
    player: Optional[str] = None,
    platform: Optional[str] = None,
    u: Optional[str] = None,
    p: Optional[str] = None,
):
    """單人 ID 數據稽核頁面（支援 ?username= / ?player= / ?u= 與 ?platform= / ?p= 自動查詢與動態 OG 預覽卡）"""
    ctx = _base_page_context(request, "single")
    init_user = (username or player or u or "").strip() or None
    raw_plat = (platform or p or "uplay").strip().lower()
    init_platform = raw_plat if raw_plat in ("uplay", "psn", "xbl") else "uplay"

    public_base = get_public_base_url()
    raw_lang = (request.query_params.get("lang") or "").strip().lower()
    is_en = raw_lang == "en" or raw_lang.startswith("en-")
    ctx["is_en"] = is_en
    ctx["page_lang"] = "en" if is_en else "zh-TW"
    if is_en:
        og = {
            "site_name": "SHD-Audit",
            "title": "SHD-Audit | The Division 2 Stats Audit System",
            "description": "Unofficial third-party stats audit and anomaly evaluation tool for The Division 2, featuring 4-track scoring, batch scanning, and community whitelist verification",
            "image": f"{public_base}/static/og-banner.png?v=4",
            "url": f"{public_base}/?lang=en",
            "theme_color": "#FF6B00",
            "twitter_card": "summary_large_image",
        }
    else:
        og = {
            "site_name": "SHD-Audit",
            "title": "SHD-Audit｜全境封鎖 2 戰績稽核系統",
            "description": "《全境封鎖 2》非官方第三方數據稽核與異常評估工具，支援四項主要判斷標準、批次名單掃描與社群人工複核認證",
            "image": f"{public_base}/static/og-banner.png?v=4",
            "url": f"{public_base}/",
            "theme_color": "#FF6B00",
            "twitter_card": "summary_large_image",
        }

    if init_user:
        try:
            client = get_ubi_client()
            cached = await client.cache_db.get_cached_player(
                init_user, Platform(init_platform), allow_stale=True
            )
            if cached:
                cached_stats, cached_updated_at = cached
                og_vrec = await client.cache_db.get_verified_record_by_profile_id(cached_stats.profile_id)
                if not og_vrec:
                    og_vrec = await client.cache_db.find_verified_record_by_username(
                        cached_stats.username, init_platform
                    )
                og_whitelisted = bool(og_vrec and og_vrec.get("record_type") == "verified_clean")
                report = AnalysisEngine.analyze(cached_stats, is_whitelisted=og_whitelisted)
                sc = report.scoring
                risk_label_map = {
                    "CLEAN": ("正常", "#10B981"),
                    "WATCHLIST": ("數據偏高", "#F59E0B"),
                    "SUSPICIOUS": ("數據異常", "#FF6B00"),
                    "HIGH_RISK": ("高風險", "#EF4444"),
                }
                rk_key = sc.risk_level.value if sc else "CLEAN"
                if og_whitelisted:
                    rk_label, rk_color = ("認證白名單", "#10B981")
                else:
                    rk_label, rk_color = risk_label_map.get(rk_key, ("正常", "#FF6B00"))
                score_val = sc.total_score if sc else 0.0
                updated_ts = int(cached_updated_at.timestamp()) if cached_updated_at else int(time.time())
                card_img_url = f"{public_base}/api/card/{init_platform}/{quote(cached_stats.username, safe='')}.png?v={updated_ts}&tv={CARD_TEMPLATE_VERSION}"
                og = {
                    "site_name": "SHD-Audit",
                    "title": f"{cached_stats.username}｜SHD-Audit 戰績稽核（{score_val:.1f}/100 · {rk_label}）",
                    "description": (
                        f"綜合風險：{score_val:.1f}/100（{rk_label}）｜"
                        f"時均爆頭：{cached_stats.headshots_per_hour:.1f}/h｜"
                        f"NPC 擊殺：{cached_stats.kills_per_hour:.1f}/h｜"
                        f"總時數：{cached_stats.total_playtime_hours:.1f}h"
                    ),
                    "image": card_img_url,
                    "url": f"{public_base}/?username={quote(cached_stats.username)}&platform={init_platform}",
                    "theme_color": rk_color,
                    "twitter_card": "summary_large_image",
                }
            else:
                og["image"] = f"{public_base}/api/card/{init_platform}/{quote(init_user, safe='')}.png?tv={CARD_TEMPLATE_VERSION}"
                og["url"] = f"{public_base}/?u={quote(init_user)}&p={init_platform}"
        except Exception as exc:
            logger.debug("組裝動態 OG 預覽卡略過: %s", exc)

    ctx.update({"init_user": init_user, "init_platform": init_platform, "og": og})
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context=ctx,
    )


@router.get("/batch", response_class=HTMLResponse)
async def page_batch(request: Request):
    """批次 ID 掃描與篩選頁面"""
    return templates.TemplateResponse(
        request=request,
        name="batch.html",
        context=_base_page_context(request, "batch"),
    )


@router.get("/auth", response_class=HTMLResponse)
async def page_auth(request: Request):
    """Ubisoft Connect 官方本機一鍵驗證頁面（雲端公開模式受 X-Admin-Key 保護）"""
    if is_cloud_mode() and not _is_admin_authorized(request):
        raise HTTPException(
            status_code=403,
            detail="雲端公開模式 (DEPLOY_MODE=cloud) 已隱藏管理員驗證頁，訪客無須登入即可直接於首頁查詢。",
        )
    return templates.TemplateResponse(
        request=request,
        name="auth.html",
        context=_base_page_context(request, "auth"),
    )


@router.get("/weights", response_class=HTMLResponse)
async def page_weights(request: Request):
    """權重檢視與熱重載設定頁面（雲端模式預設為唯讀檢視）"""
    ctx = _base_page_context(request, "weights")
    public_base = get_public_base_url()
    raw_lang = (request.query_params.get("lang") or "").strip().lower()
    is_en = raw_lang == "en" or raw_lang.startswith("en-")
    ctx["is_en"] = is_en
    ctx["page_lang"] = "en" if is_en else "zh-TW"
    if is_en:
        ctx["og"] = {
            "site_name": "SHD-Audit",
            "title": "SHD-Audit | Scoring Weights & Rules",
            "description": "4-track scoring weights (45/20/30/10), 6-step risk evaluation pipeline, agent playstyle titles, and public benchmark reference",
            "image": f"{public_base}/static/og-banner.png?v=4",
            "url": f"{public_base}/weights?lang=en",
            "theme_color": "#FF6B00",
            "twitter_card": "summary_large_image",
        }
    else:
        ctx["og"] = {
            "site_name": "SHD-Audit",
            "title": "SHD-Audit｜評分權重與規則說明",
            "description": "四項主要判斷標準權重（45/20/30/10）、6 步驟計分順序、特工流派稱號與公開基準對照",
            "image": f"{public_base}/static/og-banner.png?v=4",
            "url": f"{public_base}/weights",
            "theme_color": "#FF6B00",
            "twitter_card": "summary_large_image",
        }
    ctx["yaml_content"] = get_scorer().get_raw_yaml()
    return templates.TemplateResponse(
        request=request,
        name="weights.html",
        context=ctx,
    )


@router.get("/report", response_class=HTMLResponse)
async def page_report(
    request: Request,
    u: Optional[str] = None,
    p: Optional[str] = "uplay",
    type: Optional[str] = None,
):
    """公開社群舉報／白名單申覆頁面"""
    ctx = _base_page_context(request, "report")
    raw_type = (type or "").strip().lower()
    init_type = "whitelist_appeal" if raw_type in ("whitelist_appeal", "appeal", "whitelist") else ""
    ctx.update({"init_user": u or "", "init_platform": (p or "uplay").lower(), "init_type": init_type})
    return templates.TemplateResponse(
        request=request,
        name="report.html",
        context=ctx,
    )


@router.get("/methodology", response_class=HTMLResponse)
async def page_methodology(request: Request):
    """公開深層技術附錄：方法論與公開模型對照"""
    ctx = _base_page_context(request, "methodology")
    public_base = get_public_base_url()
    raw_lang = (request.query_params.get("lang") or "").strip().lower()
    is_en = raw_lang == "en" or raw_lang.startswith("en-")
    ctx["is_en"] = is_en
    ctx["page_lang"] = "en" if is_en else "zh-TW"
    if is_en:
        ctx["og"] = {
            "site_name": "SHD-Audit",
            "title": "SHD-Audit Methodology & Public Model Comparison",
            "description": "A plain-language breakdown of how two public evaluation tools differ in calculation and results across 1,150 players.",
            "image": f"{public_base}/static/og-banner.png?v=4",
            "url": f"{public_base}/methodology?lang=en",
            "theme_color": "#FF6B00",
            "twitter_card": "summary_large_image",
        }
    else:
        ctx["og"] = {
            "site_name": "SHD-Audit",
            "title": "SHD-Audit 方法論與公開模型對照附錄",
            "description": "以白話說明兩套公開評估工具的計算方式差異與1,150位玩家實測結果",
            "image": f"{public_base}/static/og-banner.png?v=4",
            "url": f"{public_base}/methodology",
            "theme_color": "#FF6B00",
            "twitter_card": "summary_large_image",
        }
    return templates.TemplateResponse(
        request=request,
        name="methodology.html",
        context=ctx,
    )


_CLEAN_BASELINE_PATH = BASE_DIR.parent / "data" / "shd_clean_baseline.json"
_CLEAN_BASELINE_CACHE: Dict[str, Any] = {"sig": None, "payload": None}
_CLEAN_BASELINE_REQUIRED_METRICS = (
    "total_playtime_hours",
    "kills_per_hour",
    "headshots_per_hour",
    "real_hs_hit_rate",
    "bs_to_hs_ratio",
    "items_looted_per_hour",
)
_CLEAN_BASELINE_FALLBACK: Dict[str, Any] = {
    "source": "fallback",
    "sample_count": 951,
    "generated_at_utc": "2026-12-26T00:00:00+00:00",
    "metrics": {
        "total_playtime_hours": {"median": 1281.89, "mad": 805.22, "p99": 11193.03},
        "kills_per_hour": {"median": 196.2, "mad": 58.3, "p99": 494.45},
        "headshots_per_hour": {"median": 319.7, "mad": 89.0, "p99": 1141.9},
        "real_hs_hit_rate": {"median": 7.52, "mad": 2.07, "p99": 22.21},
        "bs_to_hs_ratio": {"median": 12.29, "mad": 3.60, "p99": 470.17},
        "items_looted_per_hour": {"median": 43.7, "mad": 16.5, "p99": 127.25},
    },
}


def _load_clean_baseline_summary(path: Optional[Path] = None) -> Dict[str, Any]:
    """依 mtime 快取並自動熱重載乾淨基準摘要，缺檔或損毀時安全回退至內建預設常數。"""
    target = path or _CLEAN_BASELINE_PATH
    try:
        st = target.stat()
        sig = (str(target), st.st_mtime_ns, st.st_size)
        if _CLEAN_BASELINE_CACHE["sig"] == sig and _CLEAN_BASELINE_CACHE["payload"] is not None:
            return _CLEAN_BASELINE_CACHE["payload"]
        raw = json.loads(target.read_text(encoding="utf-8"))
        raw_metrics = raw.get("metrics") if isinstance(raw, dict) else None
        if not isinstance(raw_metrics, dict):
            raise ValueError("invalid baseline metrics")
        sample_count = int(
            raw.get("sample_count")
            or (raw.get("summary") or {}).get("included_sample_count")
            or 0
        )
        generated_at_utc = str(
            raw.get("generated_at_utc") or raw.get("generated_at") or ""
        )
        metrics_clean: Dict[str, Dict[str, Optional[float]]] = {}
        for key in _CLEAN_BASELINE_REQUIRED_METRICS:
            src_m = raw_metrics.get(key)
            if isinstance(src_m, dict):
                metrics_clean[key] = {
                    "median": src_m.get("median"),
                    "mad": src_m.get("mad"),
                    "p99": src_m.get("p99"),
                }
            else:
                metrics_clean[key] = dict(_CLEAN_BASELINE_FALLBACK["metrics"][key])
        payload = {
            "source": "live",
            "sample_count": sample_count,
            "generated_at_utc": generated_at_utc,
            "metrics": metrics_clean,
        }
        _CLEAN_BASELINE_CACHE["sig"] = sig
        _CLEAN_BASELINE_CACHE["payload"] = payload
        return payload
    except Exception:
        return {
            "source": _CLEAN_BASELINE_FALLBACK["source"],
            "sample_count": _CLEAN_BASELINE_FALLBACK["sample_count"],
            "generated_at_utc": _CLEAN_BASELINE_FALLBACK["generated_at_utc"],
            "metrics": {k: dict(v) for k, v in _CLEAN_BASELINE_FALLBACK["metrics"].items()},
        }


@router.get("/api/baseline/summary")
async def api_baseline_summary():
    """公開唯讀端點：回傳去識別化乾淨基準摘要（僅中位數／MAD／P99／樣本數／更新時間）。"""
    return _load_clean_baseline_summary()


@router.get("/admin/reports", response_class=HTMLResponse)
async def page_admin_reports(request: Request):
    """管理員／審核員舉報審核、改名追蹤與專屬金鑰管理後台"""
    ident = await _resolve_auth_identity(request)
    ctx = _base_page_context(request, "admin_reports")
    ctx["is_reviewer"] = ident is not None
    ctx["is_admin_logged_in"] = ident is not None
    ctx["auth_role"] = ident["role"] if ident else ""
    ctx["auth_actor"] = ident["actor"] if ident else ""
    ctx["auth_signature_name"] = ident["signature_name"] if ident else ""
    return templates.TemplateResponse(
        request=request,
        name="admin_reports.html",
        context=ctx,
    )


# ==============================================================================
# 查詢 API (Audit Endpoints)
# ==============================================================================

_PLATFORM_PREFIX_RE = re.compile(r"^(pc|uplay|psn|xbl)\s*:\s*(.+)$", re.IGNORECASE)


def parse_platform_prefix(raw_username: str, default_platform: str) -> Tuple[str, str]:
    """
    解析選填平台前綴（psn:ID / xbl:ID / pc:ID / uplay:ID，不分大小寫）。
    若輸入包含前綴，強制覆蓋預設平台並回傳 (platform_str, clean_username)。
    """
    text = (raw_username or "").strip()
    m = _PLATFORM_PREFIX_RE.match(text)
    if m:
        prefix = m.group(1).lower()
        target_name = m.group(2).strip()
        mapped = "uplay" if prefix == "pc" else prefix
        return mapped, target_name
    return (default_platform or "uplay").strip().lower(), text


def _get_auto_platform_order(clean_name: str) -> Tuple[Platform, ...]:
    """
    智慧決定自動偵測平台順序：
    - 僅 Xbox Gamertag 允許空白字元（如 'Dark Stars 96'），含空白直接優先查 xbl，不浪費查詢 uplay/psn。
    - 一般 ID 依序查詢 uplay -> psn -> xbl。
    """
    if " " in (clean_name or ""):
        return (Platform.XBL,)
    return (Platform.UPLAY, Platform.PSN, Platform.XBL)


def _has_no_division2_history(player_stats) -> bool:
    """判斷特工是否完全沒有《全境封鎖 2》遊玩紀錄（總時數與核心統計皆為 0）"""
    if player_stats is None:
        return True
    return (
        float(getattr(player_stats, "total_playtime_hours", 0.0) or 0.0) <= 0.0
        and int(getattr(player_stats, "npc_kills", 0) or 0) == 0
        and int(getattr(player_stats, "pvp_kills", 0) or 0) == 0
        and int(getattr(player_stats, "weapon_hits", 0) or 0) == 0
        and int(getattr(player_stats, "headshot_hits", 0) or 0) == 0
        and int(getattr(player_stats, "shd_level", 0) or 0) == 0
        and int(getattr(player_stats, "commendation_score", 0) or 0) == 0
        and int(getattr(player_stats, "xp_ow", 0) or 0) == 0
        and int(getattr(player_stats, "dz_xp", 0) or 0) == 0
    )


async def _find_cached_active_platform(
    client,
    clean_name: str,
    platforms: Tuple[Platform, ...],
) -> Optional[Platform]:
    """優先掃描 SQLite 有效快取，回傳第一個已有實質《全境封鎖 2》遊玩紀錄的平台以省去即時 API 消耗"""
    for plat in platforms:
        hit = await client.cache_db.get_cached_player(clean_name, plat)
        if hit is not None and not _has_no_division2_history(hit[0]):
            return plat
    return None


async def _execute_single_audit(
    request: Request,
    username: str,
    platform_str: str,
    mode: str,
    force_refresh: bool = False,
) -> dict:
    """單筆特工查詢入口：支援前綴指定平台（psn:/xbl:/pc:）與 auto 智慧自動偵測（快取優先→空白鍵 Xbox 捷徑→PC→PSN→Xbox）"""
    effective_platform_str, clean_name = parse_platform_prefix(username, platform_str)
    if not clean_name:
        raise HTTPException(status_code=400, detail="特工名稱不可為空！")

    if force_refresh:
        clear_audit_response_cache(clean_name)

    if effective_platform_str == "auto":
        order = _get_auto_platform_order(clean_name)
        client = get_ubi_client()
        if not force_refresh:
            cached_plat = await _find_cached_active_platform(client, clean_name, order)
            if cached_plat is not None:
                return await _execute_single_audit_for_platform(
                    request=request,
                    clean_name=clean_name,
                    platform_enum=cached_plat,
                    mode=mode,
                    force_refresh=False,
                )

        fallback_zero_report: Optional[dict] = None
        for plat in order:
            try:
                res = await _execute_single_audit_for_platform(
                    request=request,
                    clean_name=clean_name,
                    platform_enum=plat,
                    mode=mode,
                    force_refresh=force_refresh,
                )
            except HTTPException as exc:
                if exc.status_code == 404:
                    continue
                raise

            if not res.get("no_play_history"):
                return res
            if fallback_zero_report is None:
                fallback_zero_report = res

        if fallback_zero_report is not None:
            return fallback_zero_report
        raise HTTPException(
            status_code=404,
            detail=f"在 PC / PlayStation / Xbox 皆找不到名為 [{clean_name}] 的特工，請確認拼寫是否正確！",
        )

    try:
        platform_enum = Platform(effective_platform_str)
    except ValueError:
        platform_enum = Platform.UPLAY

    return await _execute_single_audit_for_platform(
        request=request,
        clean_name=clean_name,
        platform_enum=platform_enum,
        mode=mode,
        force_refresh=force_refresh,
    )


def _is_public_stat_scalar(value: Any) -> bool:
    """公開統計保留純量，避免把上游巢狀診斷資料原封轉出。"""
    return isinstance(value, (str, int)) or (isinstance(value, float) and math.isfinite(value))


def _sanitize_public_raw_data(raw_data: Any) -> Dict[str, Any]:
    """僅保留公開戰績核對所需之定義欄位與安全旗標，過濾 HTTP 錯誤本文、例外字串與未知欄位。"""
    if not isinstance(raw_data, dict):
        return {}
    sanitized: Dict[str, Any] = {}
    for key, val in raw_data.items():
        if key in ("_stale_fallback", "is_simulated", "mock_case"):
            if isinstance(val, (bool, str, int, float)):
                sanitized[key] = val
            continue
        if isinstance(key, str) and ("/stats" in key or "/statscard" in key) and isinstance(val, dict):
            clean_entry: Dict[str, Any] = {}
            if isinstance(val.get("stats"), dict):
                clean_stats: Dict[str, Any] = {}
                for stat_k, stat_v in val["stats"].items():
                    if isinstance(stat_v, dict) and _is_public_stat_scalar(stat_v.get("value")):
                        clean_stats[stat_k] = {"value": stat_v["value"]}
                    elif _is_public_stat_scalar(stat_v):
                        clean_stats[stat_k] = stat_v
                clean_entry["stats"] = clean_stats
            if isinstance(val.get("Statscards"), list):
                clean_cards = []
                for card in val["Statscards"]:
                    if isinstance(card, dict):
                        filtered_card = {
                            ck: card[ck]
                            for ck in ("statName", "displayName", "value", "unit", "category")
                            if _is_public_stat_scalar(card.get(ck))
                        }
                        if filtered_card:
                            clean_cards.append(filtered_card)
                clean_entry["Statscards"] = clean_cards
            if isinstance(val.get("status_code"), int):
                clean_entry["status_code"] = val["status_code"]
            if isinstance(val.get("error_code"), str):
                clean_entry["error_code"] = val["error_code"][:64]
            if clean_entry:
                sanitized[key] = clean_entry
    return sanitized


def _sanitize_public_report_payload(payload: dict) -> dict:
    """確保單筆、批次與快取命中回傳的公開報告均套用一致的 raw_api_data / player.raw_data 過濾。"""
    sanitized_raw = _sanitize_public_raw_data(payload.get("raw_api_data"))
    if not sanitized_raw and isinstance(payload.get("player"), dict):
        sanitized_raw = _sanitize_public_raw_data(payload["player"].get("raw_data"))
    payload["raw_api_data"] = sanitized_raw
    if isinstance(payload.get("player"), dict):
        payload["player"]["raw_data"] = sanitized_raw or None
    return payload


def _build_public_trend_series(public_snaps: List[dict]) -> List[dict]:
    """從公開快照序列（已過濾 passive_24h / manual）組裝前端 SVG 折線圖趨勢點。"""
    if not isinstance(public_snaps, list) or len(public_snaps) < 2:
        return []
    points: List[dict] = []
    prev = None
    for snap in public_snaps[-24:]:
        if not isinstance(snap, dict):
            continue
        src_type = str(snap.get("source_type") or "passive_24h")
        if src_type not in ("passive_24h", "manual"):
            continue
        pt = float(snap.get("playtime_hours") or snap.get("total_playtime_hours") or 0.0)
        if pt <= 0.0:
            continue
        hs = int(snap.get("headshots") or 0)
        hits = int(snap.get("hits") or 0)
        eff_kills = int(snap.get("sum_npc_kills")) if snap.get("sum_npc_kills") is not None else int(snap.get("npc_kills") or 0)
        hs_ph = round(hs / pt, 1)
        hs_rate = round((hs / hits) * 100.0, 2) if hits > 0 else 0.0
        kills_ph = round(eff_kills / pt, 1)
        ts = str(snap.get("captured_at") or snap.get("recorded_at") or "")
        d_hours = d_hs_ph = d_hs_rate = d_kills_ph = None
        if prev is not None:
            dh = pt - prev["pt"]
            if dh >= 0.2:
                d_hours = round(dh, 2)
                d_hs = max(0, hs - prev["hs"])
                d_hits = max(0, hits - prev["hits"])
                d_k = max(0, eff_kills - prev["kills"])
                d_hs_ph = round(d_hs / dh, 1)
                if d_hits > 0:
                    d_hs_rate = round((d_hs / d_hits) * 100.0, 2)
                d_kills_ph = round(d_k / dh, 1)
        points.append({
            "ts": ts,
            "playtime_hours": round(pt, 2),
            "hs_per_hour": hs_ph,
            "hs_rate_pct": hs_rate,
            "kills_per_hour": kills_ph,
            "delta_hours": d_hours,
            "delta_hs_ph": d_hs_ph,
            "delta_hs_rate_pct": d_hs_rate,
            "delta_kills_ph": d_kills_ph,
        })
        prev = {"pt": pt, "hs": hs, "hits": hits, "kills": eff_kills}
    return points if len(points) >= 2 else []


async def _execute_single_audit_for_platform(
    request: Request,
    clean_name: str,
    platform_enum: Platform,
    mode: str,
    force_refresh: bool = False,
) -> dict:
    """單筆指定平台特工查詢共用核心：含快取命中直通、手動強制更新 (3 分鐘冷卻)、單 IP 限流與分析報告組裝"""
    client = get_ubi_client()
    # 公開 API 預設直接走真實查詢與快取（僅在環境變數明確啟用 MOCK_MODE=true 時允許離線模擬測試）
    env_mock_enabled = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
    effective_mode = "mock" if (client.use_mock or env_mock_enabled) else "live"
    is_mock_request = effective_mode == "mock"

    cooldown_sec = get_force_refresh_cooldown_seconds()
    # 檢查既有快取（含防刷冷卻計算）
    pre_cached = None if force_refresh else await client.cache_db.get_cached_player(clean_name, platform_enum)
    if force_refresh and not is_mock_request:
        latest_cached = await client.cache_db.get_cached_player(clean_name, platform_enum, allow_stale=True)
        if latest_cached is not None:
            age_sec = (datetime.now(timezone.utc) - latest_cached[1]).total_seconds()
            if age_sec < cooldown_sec:
                rem = max(1, int(cooldown_sec - age_sec))
                raise HTTPException(
                    status_code=429,
                    detail=f"剛剛已更新，請於 {rem} 秒後再試。",
                    headers={"Retry-After": str(rem)},
                )

    # 僅在「未命中快取（或強制刷新）且非 Mock」的即時查詢才計入單 IP 每分鐘限流
    if not is_mock_request and pre_cached is None:
        client_ip = _extract_client_ip(request)
        allowed, retry_after = _ip_rate_limiter.check_and_consume(
            client_ip, get_ip_rate_limit_per_minute()
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"查詢過於頻繁（單一 IP 每分鐘上限 {get_ip_rate_limit_per_minute()} 次即時查詢），請於 {retry_after} 秒後再試。",
                headers={"Retry-After": str(retry_after)},
            )

    matched_via_old_name: Optional[str] = None
    try:
        try:
            player_stats = await client.get_player_stats(
                username=clean_name,
                platform=platform_enum,
                mode=effective_mode,
                force_refresh=force_refresh,
            )
        except PlayerNotFoundError:
            # 若玩家改名後訪客仍搜尋舊 ID，嘗試反查 verified_records 歷史名稱並改查新名稱
            old_rec = await client.cache_db.find_verified_record_by_username(clean_name, platform_enum.value)
            if old_rec and old_rec["current_username"].lower() != clean_name.lower():
                matched_via_old_name = clean_name
                player_stats = await client.get_player_stats(
                    username=old_rec["current_username"],
                    platform=platform_enum,
                    mode=effective_mode,
                    force_refresh=force_refresh,
                )
            else:
                raise

        # 若此平台 Ubisoft 帳號存在但完全無《全境封鎖 2》遊玩紀錄：
        # 網頁端 API 明確回傳無紀錄狀態，且隱藏頭貼 URL、Ubisoft Profile ID 等所有個人資訊
        if _has_no_division2_history(player_stats):
            sanitized_player = PlayerStats(
                username=clean_name,
                profile_id="",
                platform=platform_enum,
            )
            report = AnalysisEngine.analyze(
                player=sanitized_player,
                nickname_history=[],
                is_cached=False,
                cache_updated_at=None,
            )
            report_data = report.model_dump(mode="json")
            if isinstance(report_data.get("player"), dict):
                report_data["player"]["profile_id"] = ""
                report_data["player"]["avatar_url"] = ""
            report_data["nickname_history"] = []
            report_data["is_cached"] = False
            report_data["cache_updated_at"] = None
            report_data["is_stale_fallback"] = False
            report_data["force_refreshed"] = False
            report_data["refresh_cooldown_seconds"] = 0
            report_data["verified_record"] = None
            report_data["snapshot_delta"] = None
            report_data["delta"] = None
            report_data["playstyle_tags"] = []
            report_data["population_pr"] = None
            report_data["no_play_history"] = True
            report_data["platform_hint"] = {
                "no_stats": True,
                "message": "已找到此 Ubisoft 帳號，但該 ID 尚無任何《全境封鎖 2》遊玩紀錄，請重新確認暱稱或平台是否輸入錯誤。",
                "linked_platforms": [],
            }
            report_data["raw_api_data"] = {}
            report_data["field_mappings"] = {}
            return report_data

        # 僅對已存在於 verified_records 的認證作弊者／同夥自動追蹤改名並附掛社群認證卡片
        verified_record, _ = await client.cache_db.record_verified_username_sighting(
            player_stats.profile_id, player_stats.username
        )
        if verified_record is None:
            verified_record = await client.cache_db.find_verified_record_by_username(
                clean_name, platform_enum.value
            )

        is_whitelisted = bool(verified_record and verified_record.get("record_type") == "verified_clean")

        is_stale_fallback = bool(
            isinstance(player_stats.raw_data, dict) and player_stats.raw_data.get("_stale_fallback")
        )
        cached = pre_cached or await client.cache_db.get_cached_player(
            player_stats.username, platform_enum, allow_stale=is_stale_fallback
        )
        is_cached = cached is not None
        cache_updated_at = cached[1] if cached else None
        audit_lru_key = (
            "audit",
            str(client.cache_db.db_path),
            player_stats.profile_id,
            cache_updated_at.isoformat() if cache_updated_at else "",
            effective_mode,
            matched_via_old_name or "",
            is_whitelisted,
        )
        if not force_refresh and is_cached:
            audit_hit = _get_audit_response_cache(audit_lru_key)
            if audit_hit is not None:
                return _sanitize_public_report_payload(audit_hit)

        nicknames = await client.cache_db.get_nickname_history(player_stats.profile_id)

        def _analyze_and_dump_sync():
            rep = AnalysisEngine.analyze(
                player=player_stats,
                nickname_history=nicknames,
                is_cached=is_cached,
                cache_updated_at=cache_updated_at,
                is_whitelisted=is_whitelisted,
            )
            return rep, rep.model_dump(mode="json")

        report, report_data = await asyncio.to_thread(_analyze_and_dump_sync)
        report_data["is_whitelisted"] = is_whitelisted
        report_data["raw_score"] = report.scoring.raw_score if report.scoring else 0.0
        report_data["is_stale_fallback"] = is_stale_fallback
        report_data["force_refreshed"] = bool(force_refresh and not is_stale_fallback)
        refresh_rem = 0
        if cache_updated_at is not None and not is_stale_fallback:
            age_now = (datetime.now(timezone.utc) - cache_updated_at).total_seconds()
            if age_now < cooldown_sec:
                refresh_rem = max(0, int(cooldown_sec - age_now))
        report_data["refresh_cooldown_seconds"] = refresh_rem
        report_data["verified_record"] = verified_record
        if matched_via_old_name:
            report_data["matched_via_old_name"] = matched_via_old_name
        claimed_row = None
        async with client.cache_db.read_session():
            try:
                report_data["snapshot_delta"] = await client.cache_db.compute_snapshot_delta(
                    player_stats.profile_id, player_stats
                )
            except Exception:
                report_data["snapshot_delta"] = None
            try:
                report_data["delta"] = await client.cache_db.compute_previous_delta(
                    player_stats.profile_id, player_stats
                )
            except Exception:
                report_data["delta"] = None
            try:
                public_snaps = await client.cache_db.get_public_snapshots(player_stats.profile_id, limit=60)
                pub_summary = compute_public_timeline_summary(public_snaps, min_hours=10.0)
                report_data["recent_delta"] = (
                    {"has_window": True, **pub_summary} if pub_summary is not None else {"has_window": False}
                )
                report_data["public_trend_series"] = _build_public_trend_series(public_snaps)
            except Exception:
                report_data["recent_delta"] = {"has_window": False}
                report_data["public_trend_series"] = []
            verified_type_for_clean = None
            if isinstance(report_data.get("verified_record"), dict):
                verified_type_for_clean = report_data["verified_record"].get("record_type")
            is_clean_no_anomaly = _is_clean_without_anomaly(
                report.scoring, player_stats, verified_type=verified_type_for_clean
            )
            try:
                claimed_row = await client.cache_db.get_claimed_profile(player_stats.profile_id)
            except Exception:
                claimed_row = None
            base_tags = detect_playstyle_tags(player_stats, scoring=report.scoring)
            report_data["system_playstyle_tags"] = base_tags
            report_data["playstyle_tags"] = await _merge_custom_and_playstyle_tags(
                client.cache_db,
                player_stats.profile_id,
                base_tags,
                is_clean_no_anomaly=is_clean_no_anomaly,
                claimed_row=claimed_row,
            )
        report_data["name_effect"] = _resolve_player_name_effect(report_data["playstyle_tags"], claimed_row=claimed_row)
        report_data["claim_status"] = {
            "is_claimed": bool(claimed_row),
            "ubi_profile_id": player_stats.profile_id,
            # 公開回應由訪客共用。持有者由登入後的個人檔案確認。
            "claimed_by_discord": None,
            "hide_system_tags": bool(claimed_row.get("hide_system_tags")) if claimed_row else False,
            "hidden_system_tags": list(claimed_row.get("hidden_system_tags") or []) if claimed_row else [],
            "is_clean_no_anomaly": is_clean_no_anomaly,
        }
        report_data["no_play_history"] = False
        report_data["platform_hint"] = None
        try:
            report_data["population_pr"] = await get_population_benchmark_cache().evaluate_player_pr(
                client.cache_db, player_stats
            )
        except Exception:
            report_data["population_pr"] = None
        sanitized_raw = _sanitize_public_raw_data(player_stats.raw_data)
        report_data["raw_api_data"] = sanitized_raw
        if isinstance(report_data.get("player"), dict):
            report_data["player"]["raw_data"] = sanitized_raw or None
        report_data["field_mappings"] = {
            "pve_playtime_hours": {"name": "PvE遊玩時數", "source": "TotalAbsolutePlaytime - TotalPlaytimeDarkzone - TotalPlaytimePvp", "mapped_to": "項目2（經驗速率時數分母）"},
            "dz_playtime_hours": {"name": "暗區遊玩時數", "source": "TotalPlaytimeDarkzone", "mapped_to": "項目4（暗區擊殺速率分母）"},
            "npc_kills": {"name": "NPC總擊殺數", "source": "SumNpcKills（缺欄位時 fallback SumPveKills）", "mapped_to": "項目3（每小時擊殺速率分子）"},
            "pvp_kills": {"name": "暗區PvP擊殺數", "source": "SumDzKills + SumPvpKills", "mapped_to": "毒性暗區PvE過濾器 / 項目4"},
            "dz_xp": {"name": "暗區經驗值", "source": "TotalXpDz", "mapped_to": "毒性暗區PvE過濾器"},
            "headshot_kills": {"name": "爆頭擊殺數", "source": "headshotKills", "mapped_to": "爆頭擊殺倒掛計數檢查"},
            "weapon_hits": {"name": "武器總命中數", "source": "SumHits", "mapped_to": "項目1（真實爆頭命中率分母）"},
            "headshot_hits": {"name": "爆頭命中數", "source": "SumHeadShots", "mapped_to": "項目1 / 每小時爆頭判定"},
            "shd_level": {"name": "角色等級(Level)", "source": "LatestLevel.rankType.NormalXP", "mapped_to": "基本資料純顯示"},
            "commendation_score": {"name": "功勳總分", "source": "LatestCommendationScore", "mapped_to": "基本資料純顯示（不列入風險評分）"},
            "headshots_per_hour": {"name": "每小時爆頭次數", "source": "SumHeadShots / TotalAbsolutePlaytime", "mapped_to": "項目1（<600正常 / 600–699 +10 / 700–999 +20 / 1,000–1,299 +35 / >=1,300 +45 / >=1,600高風險）"},
            "kills_per_hour": {"name": "每小時NPC擊殺數", "source": "SumNpcKills / TotalAbsolutePlaytime", "mapped_to": "項目3（501–1,000 +10 / >1,000 +20）"},
            "hits_per_hour": {"name": "每小時武器命中數", "source": "SumHits / TotalAbsolutePlaytime", "mapped_to": "純展示參考（不計分，避免電工／氧化劑流派誤判）"},
            "critical_hits": {"name": "武器暴擊命中數 / 暴擊率", "source": "SumCriticalHits / SumHits", "mapped_to": "戰鬥分析指標"},
            "skill_kills": {"name": "技能擊殺數", "source": "SumSkillKills", "mapped_to": "戰鬥統計指標"},
            "xp_ow": {"name": "開放世界經驗（總量 / 時均）", "source": "TotalXpOw / TotalAbsolutePlaytime", "mapped_to": "項目2異常經驗速率（200萬 +8 / 400萬 +15 / 700萬 +20）"},
        }
        if is_cached:
            _set_audit_response_cache(audit_lru_key, report_data)
        return report_data

    except (PlayerNotFoundError, ValueError) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except CircuitBreakerError as e:
        raise HTTPException(status_code=429, detail=str(e))
    except CloudCredentialMaintenanceError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except UbisoftAuthError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except UbisoftAPIError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        logger.exception("查詢特工 [%s] 發生非預期例外: %s", clean_name, e)
        raise HTTPException(status_code=500, detail=f"伺服器內部錯誤: {str(e)}")


@router.post("/api/audit")
async def api_audit_player(request: Request, req: AuditRequest):
    """單人特工戰績與四項主要判斷標準稽核 API（支援預序列化 bytes LRU 快取與 force_refresh 強制更新）"""
    _schedule_daily_usage_record(request, kind="audit")
    eff_plat, clean_name = parse_platform_prefix(req.username, req.platform)
    client = get_ubi_client()
    env_mock_enabled = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
    effective_mode = "mock" if (client.use_mock or env_mock_enabled) else "live"
    is_real_client = getattr(client.get_player_stats, "__func__", None) is UbisoftClient.get_player_stats
    bytes_key = ("audit_bytes", str(client.cache_db.db_path), clean_name.lower(), eff_plat, effective_mode)

    if req.force_refresh:
        clear_audit_response_cache(clean_name)
    elif clean_name and is_real_client:
        cached_bytes = _get_audit_bytes_cache(bytes_key)
        if cached_bytes is not None:
            return Response(content=cached_bytes, media_type="application/json")

    result = await _execute_single_audit(
        request,
        req.username,
        req.platform,
        req.mode,
        force_refresh=req.force_refresh,
    )
    if clean_name and is_real_client and isinstance(result, dict) and result.get("is_cached") and not result.get("no_play_history"):
        try:
            raw_bytes = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            _set_audit_bytes_cache(bytes_key, raw_bytes)
            return Response(content=raw_bytes, media_type="application/json")
        except Exception:
            pass
    return result


@router.post("/api/audit/batch")
async def api_audit_batch(request: Request, req: BatchAuditRequest):
    """批次特工掃描 API（cloud 模式下限制單次最多 15 個 ID，含單批去重、IP 冷卻與併發控管）"""
    _schedule_daily_usage_record(request, kind="audit")
    raw_names = [u.strip() for u in req.usernames if u and u.strip()]
    if not raw_names:
        raise HTTPException(status_code=400, detail="請提供至少一個特工 ID！")

    max_allowed = get_batch_max_ids_cloud() if is_cloud_mode() else 100
    if len(raw_names) > max_allowed:
        raise HTTPException(
            status_code=400,
            detail=f"目前模式單次批次查詢上限為 {max_allowed} 個特工 ID（本次送出 {len(raw_names)} 個），請分批查詢。",
        )

    # 單次批次內自動去重（保留原順序與 Xbox/XBL ID 中間空白字元）
    names: List[str] = []
    seen_batch_keys: set[Tuple[str, str]] = set()
    for raw_name in raw_names:
        eff_plat, clean_n = parse_platform_prefix(raw_name, req.platform)
        if not clean_n:
            continue
        dedup_key = (eff_plat, clean_n.lower())
        if dedup_key in seen_batch_keys:
            continue
        seen_batch_keys.add(dedup_key)
        names.append(raw_name)

    if not names:
        raise HTTPException(status_code=400, detail="請提供至少一個特工 ID！")

    # 針對含未命中快取目標的批次查詢套用獨立 5 分鐘單 IP 冷卻（全數命中 4 小時快取者不扣額度，亦不影響 /api/bot/）
    client = get_ubi_client()
    env_mock_enabled = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
    if not (client.use_mock or env_mock_enabled):
        has_uncached = False
        for raw_name in names:
            eff_plat, clean_n = parse_platform_prefix(raw_name, req.platform)
            if not clean_n:
                continue
            if eff_plat == "auto":
                order = _get_auto_platform_order(clean_n)
                if await _find_cached_active_platform(client, clean_n, order) is None:
                    has_uncached = True
                    break
            else:
                try:
                    p_enum = Platform(eff_plat)
                except ValueError:
                    p_enum = Platform.UPLAY
                if await client.cache_db.get_cached_player(clean_n, p_enum) is None:
                    has_uncached = True
                    break
        if has_uncached:
            client_ip = _extract_client_ip(request)
            allowed, retry_after = _batch_ip_rate_limiter.check_and_consume(
                client_ip, BATCH_LIVE_LIMIT_PER_5MIN
            )
            if not allowed:
                raise HTTPException(
                    status_code=429,
                    detail=f"批次掃描過於頻繁（每 5 分鐘上限 {BATCH_LIVE_LIMIT_PER_5MIN} 次即時批次），請於 {retry_after} 秒後再試。",
                    headers={"Retry-After": str(retry_after)},
                )

    results = []
    async with _get_batch_semaphore():
        for name in names:
            try:
                report_data = await _execute_single_audit(request, name, req.platform, req.mode)
                results.append({"success": True, "username": name, "data": report_data})
            except HTTPException as exc:
                results.append({"success": False, "username": name, "error": exc.detail})
                if exc.status_code == 429:
                    break
    return {"count": len(results), "max_allowed": max_allowed, "results": results}


# ==============================================================================
# 管理與雲端憑證同步 API (Admin Sync & Local Auth Endpoints)
# ==============================================================================

@router.post("/api/admin/sync-session")
async def api_admin_sync_session(request: Request, req: AdminSyncSessionRequest):
    """
    接收由本機端推送的最新 Ubisoft 憑證 (需驗證 X-Admin-Key)，寫入雲端 local_session.json 與 SQLite
    """
    _require_admin_key(request)

    ticket = req.ticket.strip()
    if ticket.startswith("Ubi_v1 t="):
        ticket = ticket[len("Ubi_v1 t="):].strip()
    if not ticket:
        raise HTTPException(status_code=400, detail="Ticket 不可為空！")

    auth_mgr = get_browser_auth_manager()
    auth_mgr.save_session(
        ticket=ticket,
        session_id=(req.session_id or "").strip(),
        expiration=req.expiration,
        profile_id=req.profile_id,
        ubi_app_id=req.ubi_app_id,
        remember_me_ticket=req.remember_me_ticket,
    )

    client = get_ubi_client()
    exp_iso = (req.expiration or "").strip() or (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    await client.cache_db.save_ubi_session(ticket, (req.session_id or "").strip() or "cloud-synced", exp_iso)
    await client.reset_circuit_breaker()
    get_owner_alert_notifier().reset_credential_outage_state()

    return {
        "status": "ok",
        "message": "憑證已成功同步至雲端主機並解除熔斷冷卻，免登入查詢服務已就緒！",
        "expiration": exp_iso,
    }


@router.post("/api/auth/cloud-sync/config")
async def api_save_cloud_sync_config(req: CloudSyncConfigRequest):
    """本機端：儲存 Oracle 雲端同步網址與管理金鑰至本機 .env"""
    if is_cloud_mode():
        raise HTTPException(status_code=403, detail="雲端模式不允許修改本機推送設定。")
    if not req.cloud_url.strip():
        raise HTTPException(status_code=400, detail="CLOUD_SYNC_URL 不可為空！")
    auth_mgr = get_browser_auth_manager()
    auth_mgr.save_cloud_sync_to_env(req.cloud_url, req.admin_key or "")
    return {"status": "ok", "message": "已成功保存雲端同步設定至本機 .env！"}


@router.post("/api/auth/push-cloud")
@router.post("/api/auth/cloud-sync/push")
async def api_push_session_to_cloud(req: CloudSyncPushRequest):
    """本機端：一鍵將最新本機 Ubisoft Ticket 推送至 Oracle 雲端主機"""
    if is_cloud_mode():
        raise HTTPException(status_code=403, detail="目前已經是雲端模式，無須執行本機推送。")
    auth_mgr = get_browser_auth_manager()
    try:
        res = await auth_mgr.push_session_to_cloud(
            cloud_url=req.cloud_url,
            admin_key=req.admin_key,
        )
        return {"status": "ok", "message": res.get("message", "已成功推送憑證至雲端！"), "cloud_response": res}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/api/auth/launch")
async def api_auth_launch(request: Request, req: BrowserAuthLaunchRequest):
    """啟動本機真實 Chromium 視窗導向官方登入頁面（cloud 模式禁用）"""
    if is_cloud_mode():
        raise HTTPException(status_code=403, detail="雲端模式 (DEPLOY_MODE=cloud) 已停用 Playwright 瀏覽器啟動。")
    auth_mgr = get_browser_auth_manager()
    return auth_mgr.launch_browser_login(is_refresh=req.is_refresh)


@router.get("/api/auth/status")
async def api_auth_status():
    """查詢驗證與模式狀態（cloud 模式不洩漏任何敏感遮罩欄位）"""
    auth_mgr = get_browser_auth_manager()
    status = auth_mgr.get_status()
    cloud = is_cloud_mode()
    status["batch_max_ids"] = get_batch_max_ids_cloud() if cloud else 100
    return status


@router.post("/api/auth/clear-session")
async def api_auth_clear_session(request: Request):
    """清除本機 local_session.json 與 SQLite session"""
    _require_admin_if_cloud(request)
    auth_mgr = get_browser_auth_manager()
    auth_mgr.clear_session()
    client = get_ubi_client()
    await client.cache_db.init_db()
    async with aiosqlite.connect(client.cache_db.db_path) as db:
        await db.execute("DELETE FROM ubi_session")
        await db.commit()
    return {"status": "ok", "message": "已成功清除本機儲存之 Ubisoft 憑證！"}


@router.post("/api/auth/reset-profile")
async def api_auth_reset_profile(request: Request):
    """重置本機瀏覽器紀錄 (data/ubi_browser_profile)"""
    _require_admin_if_cloud(request)
    auth_mgr = get_browser_auth_manager()
    auth_mgr.clear_session()
    auth_mgr.reset_browser_profile()
    return {"status": "ok", "message": "已成功清空本機瀏覽器紀錄目錄 (已完全登出)！"}


@router.post("/api/auth/manual-token")
async def api_auth_manual_token(request: Request, req: ManualTokenRequest):
    """手動覆寫本機 Token（支援貼入 Ubi_v1 t=...、rememberMeTicket 與官方真實 expiration，並可一鍵轉發雲端）"""
    _require_admin_if_cloud(request)
    ticket = (req.ticket or "").strip()
    if ticket.startswith("Ubi_v1 t="):
        ticket = ticket[len("Ubi_v1 t="):].strip()
    elif ticket.startswith("t="):
        ticket = ticket[len("t="):].strip()

    if not ticket:
        raise HTTPException(status_code=400, detail="Ticket 不可為空！")

    rm_ticket = (req.remember_me_ticket or "").strip()
    if rm_ticket.startswith("rm_v1 t="):
        rm_ticket = rm_ticket[len("rm_v1 t="):].strip()

    session_id = (req.session_id or "").strip()
    expiration = (req.expiration or "").strip() or None
    profile_id = (req.profile_id or "").strip() or None
    ubi_app_id = (req.ubi_app_id or "").strip() or None

    auth_mgr = get_browser_auth_manager()
    auth_mgr.save_session(
        ticket=ticket,
        session_id=session_id,
        expiration=expiration,
        profile_id=profile_id,
        ubi_app_id=ubi_app_id,
        remember_me_ticket=rm_ticket or None,
    )
    saved = auth_mgr.get_session_data() or {}
    client = get_ubi_client()
    await client.cache_db.save_ubi_session(
        ticket,
        saved.get("session_id") or "manual-session",
        saved.get("expiration") or (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(),
    )
    await client.reset_circuit_breaker()

    cloud_pushed = False
    cloud_msg = ""
    if req.auto_push_cloud and not is_cloud_mode():
        try:
            await auth_mgr.push_session_to_cloud()
            cloud_pushed = True
            cloud_msg = "，並已透過本機後端自動推送至 Oracle 雲端"
        except Exception as exc:
            cloud_msg = f"（本機已保存，但自動推送雲端失敗：{exc}）"

    has_rm = bool(saved.get("remember_me_ticket"))
    return {
        "status": "ok",
        "has_remember_me": has_rm,
        "expiration": saved.get("expiration"),
        "cloud_pushed": cloud_pushed,
        "message": f"已成功保存憑證（{'含長效 RememberMe' if has_rm else '僅短期 Ticket'}）並解除熔斷{cloud_msg}！",
    }


@router.post("/api/auth/service-account")
async def api_auth_service_account(request: Request, req: ServiceAccountRequest):
    """設定並即時驗證方案 C 服務專用空殼小號（cloud 模式禁止從公開網路觸發登入）"""
    if is_cloud_mode():
        raise HTTPException(status_code=403, detail="雲端公開模式禁止主動呼叫 Ubisoft 登入 API，請由本機取票後推送同步。")

    email = (req.email or "").strip()
    password = req.password or ""
    rm_ticket = (req.remember_me_ticket or "").strip()
    if rm_ticket.startswith("rm_v1 t="):
        rm_ticket = rm_ticket[len("rm_v1 t="):].strip()

    if not rm_ticket and not (email and password):
        raise HTTPException(status_code=400, detail="請輸入空殼小號信箱與密碼，或貼入長效 RememberMeTicket！")

    client = get_ubi_client()
    auth_mgr = get_browser_auth_manager()

    try:
        await client._ubi_provider.verify_and_login_service_account(
            email=email,
            password=password,
            remember_me_ticket=rm_ticket,
        )
        auth_mgr.save_service_account_to_env(
            email=email,
            password=password,
            remember_me_ticket=rm_ticket,
        )
        await client.reset_circuit_breaker()
        return {
            "status": "ok",
            "message": "空殼服務小號驗證成功並已啟用！所有使用者現在皆可免登入直接查詢真實戰績，Ticket 過期將自動無感續期。",
        }
    except (UbisoftAuthError, CircuitBreakerError) as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        logger.exception("設定空殼服務小號發生例外: %s", e)
        raise HTTPException(status_code=500, detail=f"服務小號驗證異常: {str(e)}")


@router.post("/api/auth/service-account/clear")
async def api_auth_clear_service_account(request: Request):
    """清除服務專用空殼小號設定與憑證"""
    _require_admin_if_cloud(request)
    auth_mgr = get_browser_auth_manager()
    auth_mgr.clear_service_account_from_env()
    client = get_ubi_client()
    await client.cache_db.init_db()
    async with aiosqlite.connect(client.cache_db.db_path) as db:
        await db.execute("DELETE FROM ubi_session")
        await db.commit()
    return {"status": "ok", "message": "已安全移除空殼服務小號設定與本機憑證！"}


@router.post("/api/session/token")
async def api_save_session_token(request: Request, req: SessionTokenRequest):
    """手動匯入有效之 Ubisoft Session Ticket"""
    _require_admin_if_cloud(request)
    client = get_ubi_client()
    ticket = req.ticket.strip()
    session_id = (req.session_id or "").strip() or "manual-session"
    exp_dt = datetime.now(timezone.utc) + timedelta(hours=req.expiration_hours or 24)
    exp_iso = exp_dt.isoformat()

    await client.cache_db.save_ubi_session(ticket, session_id, exp_iso)
    await client.reset_circuit_breaker()
    client._sync_token_file(ticket, session_id, exp_iso)

    return {
        "status": "ok",
        "message": f"成功保存 Ubisoft Session Ticket！效期至 {exp_iso}，已自動解除熔斷鎖定。",
    }


@router.post("/api/circuit-breaker/reset")
async def api_reset_circuit_breaker(request: Request):
    """手動解除熔斷狀態"""
    _require_admin_if_cloud(request)
    client = get_ubi_client()
    await client.reset_circuit_breaker()
    return {"status": "ok", "message": "熔斷保護已重設，已恢復正常連線！"}


@router.get("/api/circuit-breaker/status")
async def api_get_circuit_breaker_status():
    """查詢當前熔斷冷卻狀態"""
    client = get_ubi_client()
    auth_cb = await client.cache_db.check_circuit_breaker("auth")
    query_cb = await client.cache_db.check_circuit_breaker("query")
    return {
        "auth": {"is_locked": auth_cb is not None, "remaining_seconds": auth_cb[0] if auth_cb else 0, "reason": auth_cb[1] if auth_cb else None},
        "query": {"is_locked": query_cb is not None, "remaining_seconds": query_cb[0] if query_cb else 0, "reason": query_cb[1] if query_cb else None},
    }


@router.get("/api/weights")
async def api_get_weights():
    """獲取當前 weights.yaml 內容"""
    scorer = get_scorer()
    weights_dict = scorer.get_weights()
    yaml_text = scorer.get_raw_yaml()
    return {"yaml": yaml_text, "weights": weights_dict}


@router.post("/api/weights")
async def api_update_weights(request: Request, req: WeightsUpdateRequest):
    """儲存並即時熱重載 weights.yaml（cloud 模式下需驗證 X-Admin-Key）"""
    _require_admin_if_cloud(request)
    try:
        parsed_yaml = yaml.safe_load(req.yaml)
        if not isinstance(parsed_yaml, dict):
            raise HTTPException(status_code=400, detail="YAML 結構必須為頂層字典物件！")

        for section in ("tracks", "filters", "risk_levels", "rate_detectors", "low_playtime_protection"):
            if section in parsed_yaml and not isinstance(parsed_yaml[section], dict):
                raise HTTPException(status_code=400, detail=f"{section} 必須為字典物件")

        scorer = get_scorer()
        try:
            scorer.update_weights(parsed_yaml)
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        clear_audit_response_cache()
        get_population_benchmark_cache().invalidate()
        try:
            await get_ubi_client().cache_db.append_admin_audit_log(
                actor_signature=get_owner_display_name(),
                actor_role="owner",
                action="update_weights",
                summary="透過後台更新並熱重載 config/weights.yaml 權重設定",
            )
        except Exception:
            pass
        logger.info("weights.yaml 已透過 Web 介面成功更新並熱重載。")
        return {"status": "ok", "message": "權重已更新並即時套用！"}

    except HTTPException:
        raise
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"YAML 語法錯誤: {str(e)}")
    except Exception as e:
        logger.exception("更新權重失敗: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


# ==============================================================================
# 社群人工舉報、審核管理與改名追蹤 API
# ==============================================================================

@router.post("/api/reports")
async def api_submit_community_report(request: Request, req: CommunityReportSubmitRequest):
    """訪客提交作弊者舉報（100% 匿名，單 IP 每小時上限 3 筆）或白名單申訴（Discord＋Ubisoft 本人綁定 7 步閘門）"""
    target_username = req.target_username.strip()
    if not target_username or len(target_username) > 64:
        raise HTTPException(status_code=400, detail="請輸入有效的 Ubisoft 特工 ID（1–64 字元）。")

    platform_str = (req.platform or "uplay").strip().lower()
    if platform_str not in ("uplay", "psn", "xbl"):
        platform_str = "uplay"

    if req.category not in VALID_REPORT_CATEGORIES:
        raise HTTPException(status_code=400, detail="請選擇有效的舉報分類！")

    description = (req.description or "").strip()
    if not description:
        raise HTTPException(status_code=400, detail="請填寫舉報情況說明。")
    if len(description) > 500:
        raise HTTPException(status_code=400, detail="舉報說明不可超過 500 字。")

    reporter_note = (req.reporter_note or "").strip()[:60]
    client = get_ubi_client()
    client_ip = _extract_client_ip(request)
    ip_hash = _hash_reporter_ip(client_ip)

    is_appeal = req.category == WHITELIST_APPEAL_CATEGORY

    if is_appeal:
        # === 白名單申訴 7 步防灌水與本人綁定閘門 ===
        # 1. Discord OAuth2 Session (401)
        discord_session = _get_discord_session(request)
        if not discord_session or not str(discord_session.get("uid") or "").strip():
            raise HTTPException(
                status_code=401,
                detail="白名單申訴需先透過 Discord 社群帳號登入並完成本人 Ubisoft 特工檔案綁定。",
            )
        discord_uid = str(discord_session["uid"]).strip()

        # 2. 本人綁定比對 (403) -> 鎖定 DB 規範 (ubi_profile_id, platform, ubi_username)
        claimed_profiles = await client.cache_db.get_claimed_profiles_for_user(discord_uid)
        matched_claim = None
        for cp in claimed_profiles:
            cp_plat = str(cp.get("platform") or "").strip().lower()
            cp_name = str(cp.get("ubi_username") or "").strip().lower()
            if cp_plat == platform_str and cp_name == target_username.lower():
                matched_claim = cp
                break
        if matched_claim is None:
            raise HTTPException(
                status_code=403,
                detail="僅限針對您已透過 Discord 認領綁定之本人特工檔案提出白名單申訴。",
            )
        canonical_pid = str(matched_claim["ubi_profile_id"]).strip()
        canonical_plat = str(matched_claim["platform"]).strip().lower()
        canonical_username = str(matched_claim["ubi_username"]).strip()

        # 3. 已白名單檢查 (409)
        existing_vrec = await client.cache_db.get_verified_record_by_profile_id(canonical_pid)
        if existing_vrec and existing_vrec.get("record_type") == "verified_clean":
            raise HTTPException(
                status_code=409,
                detail="此特工檔案已在認證白名單中，無需重複申請。",
            )

        # 4. 重複申訴與靜默升級檢查（先判定 SILENT_OBSERVE 原地升級，絕不回 409；再阻擋其他進行中任務）
        open_target = await client.cache_db.get_open_monitored_target(canonical_pid, canonical_plat)
        upgrade_silent_target_id: Optional[int] = None
        if open_target is not None:
            if open_target["mode"] == "SILENT_OBSERVE":
                upgrade_silent_target_id = int(open_target["target_id"])
            else:
                raise HTTPException(
                    status_code=409,
                    detail="此特工檔案目前已有進行中的白名單觀察或監測任務，請耐心等候觀察期完成。",
                )

        pending_appeals = await client.cache_db.find_matching_pending_reports(
            profile_id=canonical_pid,
            target_username=canonical_username,
            platform=canonical_plat,
            only_category=WHITELIST_APPEAL_CATEGORY,
        )
        if pending_appeals:
            raise HTTPException(
                status_code=409,
                detail="此特工檔案已有待審中的白名單申訴案件，請勿重複提交。",
            )

        # 5. 駁回冷卻檢查 (429 + Retry-After)
        cooldown_until = await client.cache_db.get_latest_rejected_cooldown(canonical_pid, canonical_plat)
        if cooldown_until:
            cd_dt = parse_utc_iso(cooldown_until)
            retry_after = 86400
            if cd_dt is not None:
                retry_after = max(60, int((cd_dt - datetime.now(timezone.utc)).total_seconds()))
            raise HTTPException(
                status_code=429,
                detail="您上次的白名單申訴遭駁回，目前仍在冷卻期內，請於冷卻期滿後再提出申請。",
                headers={"Retry-After": str(retry_after)},
            )

        # 6. 證據連結選填（文字說明 1–500 字已驗證）
        evidence_urls = _validate_evidence_urls(req.evidence_urls, require_at_least_one=False)

        # 7. 先於交易外取得 T0 數據（優先借用 <= 30 分鐘快取，否則打 fetch_player_stats_silent；失敗直回 503 不落庫）
        t0_stats: Optional[PlayerStats] = None
        fresh_cached = await client.cache_db.get_cached_player(
            canonical_username, Platform(canonical_plat), ttl_minutes=30, allow_stale=False
        )
        if fresh_cached is not None and str(fresh_cached[0].profile_id or "").strip() == canonical_pid:
            t0_stats = fresh_cached[0]
        else:
            try:
                t0_stats = await client.fetch_player_stats_silent(
                    username=canonical_username,
                    platform=Platform(canonical_plat),
                    profile_id=canonical_pid,
                )
            except Exception:
                raise HTTPException(
                    status_code=503,
                    detail="目前無法取得 Ubisoft 基準數據，請稍後再試（未寫入任何申訴紀錄）。",
                    headers={"Retry-After": "60"},
                )

        # 確保寫入使用 DB 規範的 profile_id / platform
        if t0_stats.profile_id != canonical_pid:
            t0_stats = t0_stats.model_copy(update={"profile_id": canonical_pid, "username": canonical_username})

        try:
            atomic_res = await client.cache_db.submit_whitelist_appeal_atomic(
                player=t0_stats,
                discord_user_id=discord_uid,
                category=req.category,
                evidence_urls=evidence_urls,
                description=description,
                reporter_note=reporter_note,
                reporter_ip_hash=ip_hash,
                upgrade_silent_target_id=upgrade_silent_target_id,
            )
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="此特工檔案已有進行中的白名單觀察任務，請勿重複提交。",
            )

        created = atomic_res["report"]
        await get_owner_alert_notifier().notify_new_report(created)
        return {
            "status": "ok",
            "report_id": atomic_res["report_id"],
            "is_appeal": True,
            "message": "白名單申覆已成功送出並鎖定觀察基準，後續將由系統追蹤近期活躍區間並交由管理員人工覆核。",
        }

    # === 舉報疑似外掛（cheat_report）：維持 100% 匿名、每小時 IP 上限 3 次、必填至少 1 條證據連結 ===
    evidence_urls = _validate_evidence_urls(req.evidence_urls, require_at_least_one=True)
    recent_count = await client.cache_db.count_recent_reports_by_ip(ip_hash, window_seconds=3600)
    if recent_count >= 3:
        raise HTTPException(
            status_code=429,
            detail="同一 IP 每小時最多僅能送出 3 筆舉報，請稍後再試。",
            headers={"Retry-After": "3600"},
        )

    # 嘗試自動解析 profile_id（若雲端憑證維護中或暫時無法連線，保留空值待審核時補查）
    resolved_profile_id = ""
    cached = await client.cache_db.get_cached_player(target_username, Platform(platform_str), allow_stale=True)
    if cached:
        resolved_profile_id = cached[0].profile_id
    else:
        prof = await client._ubi_provider.lookup_profile_by_username(target_username, Platform(platform_str))
        if prof:
            resolved_profile_id, target_username = prof[0], prof[1]

    created = await client.cache_db.create_community_report(
        target_username=target_username,
        platform=platform_str,
        profile_id=resolved_profile_id,
        category=req.category,
        evidence_urls=evidence_urls,
        description=description,
        reporter_note=reporter_note,
        reporter_ip_hash=ip_hash,
    )
    await get_owner_alert_notifier().notify_new_report(created)
    return {
        "status": "ok",
        "report_id": created["id"],
        "is_appeal": False,
        "message": "舉報已成功送出並進入待審佇列，需經管理員核實佐證後才會公開顯示。",
    }


@router.post("/api/admin/login")
async def api_admin_login(request: Request, req: AdminLoginRequest):
    """
    特定金鑰登入（支援 ADMIN_SYNC_KEY / TEST_REVIEW_KEY / admin_keys 資料庫有效金鑰），
    含防暴力破解鎖定（連續失敗 5 次鎖定 15 分鐘）並核發簽章 HttpOnly Cookie。
    """
    client_ip = _extract_client_ip(request)
    locked_sec = _login_brute_force_guard.check_locked(client_ip)
    if locked_sec > 0:
        raise HTTPException(
            status_code=429,
            detail=f"登入失敗次數過多，已暫時鎖定，請於 {locked_sec} 秒後再試。",
            headers={"Retry-After": str(locked_sec)},
        )

    admin_key = get_admin_sync_key()
    review_key = get_test_review_key()
    provided = (req.admin_key or "").strip()

    matched_identity: Optional[dict] = None
    if provided:
        if admin_key and secrets.compare_digest(provided, admin_key):
            matched_identity = {
                "role": "owner",
                "actor": "key:owner",
                "key_id": None,
                "signature_name": get_owner_display_name(),
            }
        elif review_key and secrets.compare_digest(provided, review_key):
            matched_identity = {
                "role": get_test_review_key_role(),
                "actor": "key:test_review",
                "key_id": None,
                "signature_name": "測試審核員",
            }
        else:
            client = get_ubi_client()
            db_key = await client.cache_db.get_active_admin_key_by_hash(_hash_admin_key(provided))
            if db_key:
                await client.cache_db.touch_admin_key_last_used(db_key["id"])
                matched_identity = {
                    "role": db_key["role"],
                    "actor": f"key:{db_key['label']}",
                    "key_id": db_key["id"],
                    "signature_name": db_key.get("signature_name") or db_key["label"],
                }

    if not matched_identity:
        lock_for = _login_brute_force_guard.record_failure(client_ip)
        if lock_for > 0:
            raise HTTPException(
                status_code=429,
                detail=f"連續輸錯金鑰達 5 次，已強制鎖定此 IP 15 分鐘（剩餘 {lock_for} 秒）。",
                headers={"Retry-After": str(lock_for)},
            )
        raise HTTPException(status_code=403, detail="金鑰無效或已被停用！")

    _login_brute_force_guard.record_success(client_ip)
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    )
    session_payload = {
        "role": matched_identity["role"],
        "actor": matched_identity["actor"],
        "key_id": matched_identity["key_id"],
        "signature_name": matched_identity["signature_name"],
        "exp": int(time.time()) + 86400,
    }
    signed_token = _sign_session_token(session_payload)
    role_label = ROLE_DISPLAY_LABELS.get(matched_identity["role"], matched_identity["role"])
    resp = JSONResponse({
        "status": "ok",
        "role": matched_identity["role"],
        "role_label": role_label,
        "actor": matched_identity["actor"],
        "signature_name": matched_identity["signature_name"],
        "message": f"登入成功！目前身分：{role_label} · {matched_identity['signature_name']}",
    })
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=signed_token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=86400,
    )
    resp.delete_cookie(key=ADMIN_COOKIE_NAME)
    resp.delete_cookie(key=REVIEW_COOKIE_NAME)
    return resp


@router.post("/api/admin/logout")
async def api_admin_logout():
    """登出並清除簽章 Session Cookie"""
    resp = JSONResponse({"status": "ok", "message": "已登出管理後台。"})
    resp.delete_cookie(key=SESSION_COOKIE_NAME)
    resp.delete_cookie(key=ADMIN_COOKIE_NAME)
    resp.delete_cookie(key=REVIEW_COOKIE_NAME)
    return resp


@router.get("/api/admin/keys")
async def api_admin_list_keys(request: Request):
    """站長專屬：列出所有已發放之特定審核金鑰"""
    _require_owner(request)
    client = get_ubi_client()
    keys = await client.cache_db.list_admin_keys()
    return {"keys": keys}


@router.post("/api/admin/keys")
async def api_admin_create_key(request: Request, req: AdminKeyCreateRequest):
    """站長專屬：產生一組高強度特定審核金鑰並綁定專屬簽名（明文僅於建立當下回傳一次）"""
    _require_owner(request)
    label = (req.label or "").strip()
    if not label or len(label) > 40:
        raise HTTPException(status_code=400, detail="請輸入 1–40 字的內部備註名稱（例如：TiM 試用金鑰）。")
    sig_name = (req.signature_name or "").strip() or label
    if len(sig_name) > 40:
        raise HTTPException(status_code=400, detail="專屬簽名不可超過 40 字。")
    role = (req.role or "reviewer").strip().lower()
    if role not in VALID_ASSIGNABLE_ROLES:
        raise HTTPException(status_code=400, detail="無效的權限組，僅支援 senior_admin / reviewer / triage_viewer。")

    raw_key = f"shd_rev_{secrets.token_urlsafe(24)}"
    key_hash = _hash_admin_key(raw_key)
    key_prefix = raw_key[:8]

    client = get_ubi_client()
    rec = await client.cache_db.create_admin_key(
        label=label,
        key_hash=key_hash,
        key_prefix=key_prefix,
        role=role,
        signature_name=sig_name,
    )
    role_cn = ROLE_DISPLAY_LABELS.get(role, role)
    await client.cache_db.append_admin_audit_log(
        actor_signature=get_owner_display_name(),
        actor_role="owner",
        action="create_key",
        target_username=sig_name,
        summary=f"發放專屬金鑰「{label}」（權限組：{role_cn}，專屬簽名：{sig_name}，前綴：{key_prefix}...）",
    )
    return {
        "status": "ok",
        "message": f"已建立特定金鑰「{label}」（{role_cn} · 簽名：{sig_name}），明文僅顯示這一次，請立即複製保存！",
        "raw_key": raw_key,
        "key": rec,
    }


@router.post("/api/admin/keys/{key_id}/revoke")
@router.delete("/api/admin/keys/{key_id}")
async def api_admin_revoke_key(request: Request, key_id: int):
    """站長專屬：立即停用並撤銷指定特定金鑰"""
    _require_owner(request)
    client = get_ubi_client()
    key_info = await client.cache_db.get_admin_key_by_id(key_id)
    revoked = await client.cache_db.revoke_admin_key(key_id)
    if not revoked:
        raise HTTPException(status_code=404, detail="找不到指定的金鑰紀錄。")
    key_desc = f"「{key_info['label']}」（簽名：{key_info['signature_name']}）" if key_info else f"#{key_id}"
    await client.cache_db.append_admin_audit_log(
        actor_signature=get_owner_display_name(),
        actor_role="owner",
        action="revoke_key",
        target_username=key_info["signature_name"] if key_info else "",
        summary=f"停用並撤銷專屬金鑰 {key_desc}",
    )
    return {"status": "ok", "message": f"已立即停用並撤銷金鑰 #{key_id}。"}


@router.get("/api/admin/audit-logs")
async def api_admin_list_audit_logs(
    request: Request,
    actor_signature: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 200,
):
    """查詢不可竄改之管理員操作稽核日誌（僅開放 owner 與 senior_admin，其餘回傳 403）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅站長與高階管理員有權查閱團隊操作稽核日誌！")
    client = get_ubi_client()
    logs = await client.cache_db.list_admin_audit_logs(
        actor_signature=actor_signature,
        action=action,
        limit=limit,
    )
    return {"logs": logs, "count": len(logs)}


@router.post("/api/admin/alerts/test")
async def api_admin_test_alerts(request: Request, req: AlertTestRequest = AlertTestRequest()):
    """站長專屬：發送測試 Discord 告警通知（支援 kind: both | credential | report）"""
    _require_owner(request)
    kind = (req.kind or "both").strip().lower()
    if kind not in ("both", "credential", "report"):
        raise HTTPException(status_code=400, detail="無效的測試告警類型，僅支援 both / credential / report。")

    notifier = get_owner_alert_notifier()
    if not notifier.is_configured:
        raise HTTPException(
            status_code=400,
            detail="尚未設定 OWNER_ALERT_WEBHOOK_URL 環境變數，無法發送測試告警。",
        )

    res = await notifier.send_test_alerts(kind=kind)
    ok_cred = res["credential_sent"] in (True, None)
    ok_rep = res["report_sent"] in (True, None)
    if not (ok_cred and ok_rep):
        raise HTTPException(status_code=502, detail="Discord Webhook 測試通知發送失敗，請檢查網址是否正確。")

    return {
        "status": "ok",
        "message": "已成功發送測試告警通知至站長 Discord 頻道！",
        "results": res,
    }


_UUID_PROFILE_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _is_clean_without_anomaly(sc, player_stats: Optional[PlayerStats], verified_type: Optional[str] = None) -> bool:
    """判斷玩家是否為完全正常（CLEAN 且無任何異常指標／異常名單標記），作為是否允許隱藏系統流派稱號的唯一依據"""
    if not sc:
        return False
    if getattr(sc, "is_whitelisted", False) or str(verified_type or "").strip().lower() == "verified_clean":
        return True
    rk_val = str(getattr(sc.risk_level, "value", sc.risk_level) or "").strip().upper()
    if rk_val != "CLEAN":
        return False
    if getattr(sc, "rate_alerts", None):
        return False
    if player_stats is not None and _detect_hs_anomaly_level(sc, player_stats) is not None:
        return False
    if verified_type and str(verified_type).strip().lower() not in ("", "whitelist", "verified_clean"):
        return False
    return True


_CLAIMED_ROW_UNSET = object()


async def _merge_custom_and_playstyle_tags(
    cache_db,
    profile_id: str,
    base_tags: List[dict],
    *,
    is_clean_no_anomaly: bool = False,
    claimed_row: Any = _CLAIMED_ROW_UNSET,
) -> List[dict]:
    """將後台頒發之永久專屬稱號與已綁定玩家自訂稱號置頂排在 playstyle_tags 最前面（異常時強制揭露所有系統標籤）"""
    try:
        custom_rows = await cache_db.get_custom_titles_for_profile(profile_id)
    except Exception:
        custom_rows = []
    if claimed_row is _CLAIMED_ROW_UNSET:
        try:
            claimed_row = await cache_db.get_claimed_profile(profile_id)
        except Exception:
            claimed_row = None

    merged: List[dict] = []
    for row in custom_rows:
        desc = (row.get("description") or "").strip()
        grantor = (row.get("granted_by") or "管理員").strip()
        full_desc = f"{desc}（由 {grantor} 頒發之永久專屬稱號）" if desc else f"由 {grantor} 頒發之永久專屬稱號"
        merged.append(
            {
                "code": f"CUSTOM_TITLE_{row['id']}",
                "label": row["title_text"],
                "description": full_desc,
                "color": row.get("badge_style") or "gold",
                "is_custom": True,
                "granted_by": grantor,
                "name_style": row.get("name_style") or "none",
                "name_color_primary": row.get("name_color_primary") or "",
                "name_color_secondary": row.get("name_color_secondary") or "",
                "name_color_tertiary": row.get("name_color_tertiary") or "",
                "badge_custom_color": row.get("badge_custom_color") or "",
                "badge_color_primary": row.get("badge_color_primary") or row.get("badge_custom_color") or "",
                "badge_color_secondary": row.get("badge_color_secondary") or "",
                "badge_color_tertiary": row.get("badge_color_tertiary") or "",
            }
        )

    if claimed_row:
        ne = claimed_row.get("name_effect") or {}
        claimed_titles = claimed_row.get("custom_titles") or []
        if not claimed_titles and (claimed_row.get("custom_title") or "").strip():
            te = claimed_row.get("title_effect") or {}
            claimed_titles = [{
                "title_text": claimed_row["custom_title"].strip(),
                "badge_style": te.get("badge_style") or "gold",
                "badge_custom_color": te.get("badge_custom_color") or "",
                "badge_color_primary": te.get("badge_color_primary") or te.get("badge_custom_color") or "",
                "badge_color_secondary": te.get("badge_color_secondary") or "",
                "badge_color_tertiary": te.get("badge_color_tertiary") or "",
            }]
        for idx, t_item in enumerate(claimed_titles):
            t_text = (t_item.get("title_text") or "").strip()
            if not t_text:
                continue
            merged.append(
                {
                    "code": f"CLAIMED_TITLE_{claimed_row['ubi_profile_id']}_{idx}",
                    "label": t_text,
                    "description": "Discord 已綁定特工自訂稱號",
                    "color": t_item.get("badge_style") or "gold",
                    "is_custom": True,
                    "is_claimed": True,
                    "granted_by": claimed_row.get("ubi_username") or "Discord 綁定特工",
                    "name_style": ne.get("style") or "none",
                    "name_color_primary": ne.get("primary") or "",
                    "name_color_secondary": ne.get("secondary") or "",
                    "name_color_tertiary": ne.get("tertiary") or "",
                    "badge_custom_color": t_item.get("badge_custom_color") or "",
                    "badge_color_primary": t_item.get("badge_color_primary") or t_item.get("badge_custom_color") or "",
                    "badge_color_secondary": t_item.get("badge_color_secondary") or "",
                    "badge_color_tertiary": t_item.get("badge_color_tertiary") or "",
                }
            )

    if is_clean_no_anomaly and claimed_row:
        hidden_codes = {
            str(c).strip().upper()
            for c in (claimed_row.get("hidden_system_tags") or [])
            if str(c or "").strip()
        }
        if claimed_row.get("hide_system_tags") and not hidden_codes:
            return merged
        if hidden_codes:
            visible_base = [
                t for t in (base_tags or [])
                if str((t or {}).get("code") or "").strip().upper() not in hidden_codes
            ]
            if not merged:
                return visible_base
            merged.extend(visible_base)
            return merged

    if not merged:
        return list(base_tags or [])
    merged.extend(base_tags or [])
    return merged


def _resolve_player_name_effect(tags: List[dict], claimed_row: Optional[dict] = None) -> Optional[dict]:
    """從 playstyle_tags 選出最新頒發（或第一順位）有設定 name_style != 'none' 的玩家 ID 特效（管理員專屬稱號優先於認領自訂）"""
    admin_custom_tags = [t for t in (tags or []) if t.get("is_custom") and not t.get("is_claimed")]
    for t in reversed(admin_custom_tags):
        st = (t.get("name_style") or "none").strip().lower()
        if st != "none":
            return {
                "style": st,
                "primary": t.get("name_color_primary") or "",
                "secondary": t.get("name_color_secondary") or "",
                "tertiary": t.get("name_color_tertiary") or "",
            }

    if claimed_row:
        ne = claimed_row.get("name_effect") or {}
        st = (ne.get("style") or "none").strip().lower()
        if st != "none":
            return {
                "style": st,
                "primary": ne.get("primary") or "",
                "secondary": ne.get("secondary") or "",
                "tertiary": ne.get("tertiary") or "",
            }

    claimed_tags = [t for t in (tags or []) if t.get("is_custom") and t.get("is_claimed")]
    for t in reversed(claimed_tags):
        st = (t.get("name_style") or "none").strip().lower()
        if st != "none":
            return {
                "style": st,
                "primary": t.get("name_color_primary") or "",
                "secondary": t.get("name_color_secondary") or "",
                "tertiary": t.get("name_color_tertiary") or "",
            }
    return None


async def build_weekly_health_summary(client) -> dict:
    """組裝每週系統健康簡報所需之資料庫、匿名通道與主機資源摘要（絕不含任何 IP 或機密）"""
    from src.core.alerts import get_host_resource_snapshot

    db_stats = await client.cache_db.get_weekly_report_db_stats(days=7)
    ch_stats_map = db_stats.get("channel_stats_7d") or {}
    if hasattr(client, "get_all_channels_overview"):
        overview = await client.get_all_channels_overview()
        public_channels = []
        for ch in overview:
            st_7d = ch_stats_map.get(ch["channel_name"], {})
            public_channels.append(
                {
                    "id": ch["id"],
                    "label": ch["label"],
                    "state": ch["state"],
                    "status": ch["state"].lower(),
                    "online": ch["online"],
                    "last_renewed_at": ch.get("last_renewed_at", ""),
                    "queries_7d": int(st_7d.get("queries", 0)),
                    "rate_limit_429_7d": int(st_7d.get("rate_limit_429", 0)),
                }
            )
    else:
        internal_channels = client.get_channels_health()
        public_channels = []
        for idx, (ch_name, ch_info) in enumerate(internal_channels.items(), start=1):
            is_on = bool(ch_info.get("ready"))
            st_7d = ch_stats_map.get(ch_name, {})
            public_channels.append(
                {
                    "id": idx,
                    "label": f"通道 {idx}",
                    "state": "Active" if is_on else "Paused",
                    "status": "online" if is_on else "degraded",
                    "online": is_on,
                    "last_renewed_at": "",
                    "queries_7d": int(st_7d.get("queries", 0)),
                    "rate_limit_429_7d": int(st_7d.get("rate_limit_429", 0)),
                }
            )
    pop_n = 0
    try:
        snap = await get_population_benchmark_cache().get_population_stats(client.cache_db)
        pop_n = int(snap.get("sample_size", 0)) if snap else 0
    except Exception:
        pop_n = 0
    host_resources = get_host_resource_snapshot(str(client.cache_db.db_path))
    return {
        "db_stats": db_stats,
        "population_normal_count": pop_n,
        "channels": public_channels,
        "host_resources": host_resources,
    }


class CustomTitleCreateRequest(BaseModel):
    target: str = ""          # 玩家 ID 或直接貼入 Ubisoft profile_id (UUID)
    platform: str = "auto"    # auto / uplay / psn / xbl
    title_text: str           # 例如：🛠️ 先鋒測試員
    badge_style: str = "gold" # gold / cyan / purple / crimson / custom / solid / gradient / holographic
    badge_custom_color: str = "" # 向下相容舊版自訂 RGB HEX (#RRGGBB)
    badge_color_primary: str = ""
    badge_color_secondary: str = ""
    badge_color_tertiary: str = ""
    description: str = ""     # 頒發說明（點擊／懸停氣泡顯示）
    name_style: str = "none"  # none / solid / gradient / holographic
    name_color_primary: str = ""
    name_color_secondary: str = ""
    name_color_tertiary: str = ""


class CustomTitleUpdateRequest(BaseModel):
    title_text: Optional[str] = None
    badge_style: Optional[str] = None
    badge_custom_color: Optional[str] = None
    badge_color_primary: Optional[str] = None
    badge_color_secondary: Optional[str] = None
    badge_color_tertiary: Optional[str] = None
    description: Optional[str] = None
    name_style: Optional[str] = None
    name_color_primary: Optional[str] = None
    name_color_secondary: Optional[str] = None
    name_color_tertiary: Optional[str] = None


@router.get("/api/admin/custom-titles")
async def api_admin_list_custom_titles(request: Request):
    """取得所有已頒發之永久專屬稱號清單（限 owner 與 senior_admin）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅限站長或高階管理員檢視與管理專屬稱號。")
    client = get_ubi_client()
    titles = await client.cache_db.list_custom_titles()
    return {"titles": titles, "count": len(titles)}


@router.post("/api/admin/custom-titles")
async def api_admin_create_custom_title(request: Request, req: CustomTitleCreateRequest):
    """頒發永久專屬稱號（支援輸入玩家 ID + 平台自動反查 profile_id，或直接貼 UUID；限 owner / senior_admin）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅限站長或高階管理員頒發專屬稱號。")

    raw_target = (req.target or "").strip()
    if not raw_target:
        raise HTTPException(status_code=400, detail="請輸入目標特工 ID 或 Ubisoft profile_id (UUID)。")
    clean_title = (req.title_text or "").strip()
    if not clean_title or len(clean_title) > 48:
        raise HTTPException(status_code=400, detail="稱號文字長度須為 1–48 字元。")
    try:
        style, b_custom, bc1, bc2, bc3 = normalize_custom_badge_style(
            req.badge_style,
            req.badge_custom_color,
            req.badge_color_primary,
            req.badge_color_secondary,
            req.badge_color_tertiary,
        )
        n_style, c1, c2, c3 = normalize_custom_name_style(
            req.name_style, req.name_color_primary, req.name_color_secondary, req.name_color_tertiary
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    client = get_ubi_client()
    resolved_pid = ""
    resolved_name = raw_target
    resolved_plat = (req.platform or "auto").strip().lower()

    if _UUID_PROFILE_RE.match(raw_target):
        resolved_pid = raw_target.lower()
        # 嘗試從歷史名稱表補齊備忘名稱
        try:
            nicks = await client.cache_db.get_nickname_history(resolved_pid)
            if nicks:
                resolved_name = nicks[-1]
        except Exception:
            pass
        if resolved_plat not in ("uplay", "psn", "xbl"):
            resolved_plat = "uplay"
    else:
        # 依序從快取或即時查詢解析對應 profile_id
        order = _get_auto_platform_order(raw_target) if resolved_plat == "auto" else (
            Platform(resolved_plat) if resolved_plat in ("uplay", "psn", "xbl") else Platform.UPLAY,
        )
        cached_plat = await _find_cached_active_platform(client, raw_target, order)
        if cached_plat is not None:
            hit = await client.cache_db.get_cached_player(raw_target, cached_plat)
            if hit:
                resolved_pid = hit[0].profile_id
                resolved_name = hit[0].username
                resolved_plat = cached_plat.value
        if not resolved_pid:
            # 退而查 stale 快取
            for plat in order:
                stale_hit = await client.cache_db.get_cached_player(raw_target, plat, allow_stale=True)
                if stale_hit and stale_hit[0].profile_id:
                    resolved_pid = stale_hit[0].profile_id
                    resolved_name = stale_hit[0].username
                    resolved_plat = plat.value
                    break
        if not resolved_pid:
            # 最後透過 Ubisoft 即時查詢取得正確 profile_id
            env_mock = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
            eff_mode = "mock" if (client.use_mock or env_mock) else "live"
            for plat in order:
                try:
                    ps = await client.get_player_stats(username=raw_target, platform=plat, mode=eff_mode, force_refresh=False)
                    if ps and ps.profile_id:
                        resolved_pid = ps.profile_id
                        resolved_name = ps.username
                        resolved_plat = plat.value
                        break
                except PlayerNotFoundError:
                    continue
                except Exception as exc:
                    raise HTTPException(status_code=502, detail=f"查詢特工 profile_id 失敗：{exc}")
        if not resolved_pid:
            raise HTTPException(
                status_code=404,
                detail=f"找不到特工 [{raw_target}] 對應的 Ubisoft profile_id，請確認 ID 與平台拼字，或直接貼入 UUID。",
            )

    record = await client.cache_db.add_custom_title(
        profile_id=resolved_pid,
        display_name=resolved_name,
        platform=resolved_plat,
        title_text=clean_title,
        badge_style=style,
        description=(req.description or "").strip(),
        granted_by=ident["signature_name"],
        name_style=n_style,
        name_color_primary=c1,
        name_color_secondary=c2,
        name_color_tertiary=c3,
        badge_custom_color=b_custom,
        badge_color_primary=bc1,
        badge_color_secondary=bc2,
        badge_color_tertiary=bc3,
    )
    clear_share_card_cache()
    clear_audit_response_cache()
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="grant_custom_title",
        target_username=resolved_name,
        target_profile_id=resolved_pid,
        summary=f"頒發永久專屬稱號「{clean_title}」(配色={style}, 名稱特效={n_style})：{req.description or '無附加說明'}",
    )
    return {"status": "ok", "title": record, "message": f"已頒發永久專屬稱號「{clean_title}」予 {resolved_name}！"}


@router.patch("/api/admin/custom-titles/{title_id}")
async def api_admin_update_custom_title(request: Request, title_id: int, req: CustomTitleUpdateRequest):
    """編輯既有永久專屬稱號之文字、徽章配色或玩家名稱顏色特效（限 owner / senior_admin）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅限站長或高階管理員編輯專屬稱號。")
    if req.title_text is not None:
        ct = req.title_text.strip()
        if not ct or len(ct) > 48:
            raise HTTPException(status_code=400, detail="稱號文字長度須為 1–48 字元。")
    if req.badge_style is not None and req.badge_style.strip().lower() not in (
        "gold", "cyan", "purple", "crimson", "custom", "preset", "solid", "gradient", "holographic"
    ):
        raise HTTPException(status_code=400, detail="無效的稱號配色。")

    client = get_ubi_client()
    try:
        updated = await client.cache_db.update_custom_title(
            title_id,
            title_text=req.title_text,
            badge_style=req.badge_style,
            description=req.description,
            name_style=req.name_style,
            name_color_primary=req.name_color_primary,
            name_color_secondary=req.name_color_secondary,
            name_color_tertiary=req.name_color_tertiary,
            badge_custom_color=req.badge_custom_color,
            badge_color_primary=req.badge_color_primary,
            badge_color_secondary=req.badge_color_secondary,
            badge_color_tertiary=req.badge_color_tertiary,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not updated:
        raise HTTPException(status_code=404, detail=f"找不到編號 #{title_id} 的專屬稱號。")

    clear_share_card_cache()
    clear_audit_response_cache()
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="update_custom_title",
        target_username=updated.get("display_name", ""),
        target_profile_id=updated.get("profile_id", ""),
        summary=f"編輯永久專屬稱號 #{title_id}「{updated.get('title_text', '')}」(名稱特效={updated.get('name_style', 'none')})",
    )
    return {"status": "ok", "title": updated, "message": f"已更新專屬稱號「{updated.get('title_text', '')}」！"}


@router.delete("/api/admin/custom-titles/{title_id}")
async def api_admin_delete_custom_title(request: Request, title_id: int):
    """移除一筆已頒發之永久專屬稱號（限 owner / senior_admin，寫入稽核日誌）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅限站長或高階管理員移除專屬稱號。")
    client = get_ubi_client()
    deleted = await client.cache_db.delete_custom_title(title_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"找不到編號 #{title_id} 的專屬稱號。")
    clear_share_card_cache()
    clear_audit_response_cache()
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="revoke_custom_title",
        target_username=deleted.get("display_name", ""),
        target_profile_id=deleted.get("profile_id", ""),
        summary=f"移除永久專屬稱號 #{title_id}「{deleted.get('title_text', '')}」",
    )
    return {"status": "ok", "deleted": deleted, "message": f"已移除專屬稱號「{deleted.get('title_text', '')}」。"}


@router.post("/api/admin/weekly-report/test")
async def api_admin_send_weekly_report_test(request: Request):
    """站長專屬：立即彙整並發送一次測試版「每週系統健康簡報」至管理員 Discord Webhook"""
    _require_owner(request)
    notifier = get_owner_alert_notifier()
    if not notifier.is_configured:
        raise HTTPException(
            status_code=400,
            detail="尚未設定 OWNER_ALERT_WEBHOOK_URL 環境變數，無法發送測試週報。",
        )
    client = get_ubi_client()
    summary = await build_weekly_health_summary(client)
    res = await notifier.send_weekly_health_report(summary=summary, is_test=True)
    if not res.get("sent"):
        raise HTTPException(status_code=502, detail="Discord Webhook 測試週報發送失敗，請檢查 Webhook 網址。")
    return {
        "status": "ok",
        "message": "已成功發送測試版「每週系統健康簡報」至管理員 Discord 頻道！",
        "summary": summary,
    }


@router.post("/api/telemetry/png-export")
async def api_telemetry_png_export(request: Request):
    """輕量記錄前端匯出戰報 PNG 圖片次數（不存個資／明文 IP）"""
    await _record_daily_usage_now(request, kind="png_ui_only")
    return {"ok": True}


@router.get("/api/admin/usage-stats")
async def api_admin_usage_stats(request: Request):
    """取得今日與近 7 天真實使用熱度統計（僅限管理員／審核員檢視）"""
    await _require_reviewer_identity(request)
    loop = asyncio.get_running_loop()
    pending = [t for t in list(_usage_bg_tasks) if not t.done() and t.get_loop() is loop]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    client = get_ubi_client()
    return await client.cache_db.get_usage_stats_summary(days=7)


@router.get("/api/admin/reports")
async def api_admin_list_reports(request: Request, status: Optional[str] = None):
    """取得舉報佇列與所有已認證作弊紀錄"""
    ident = await _require_reviewer_identity(request)
    client = get_ubi_client()
    reports = await client.cache_db.list_community_reports(status=status)
    verified = await client.cache_db.list_verified_records()
    return {
        "role": ident["role"],
        "actor": ident["actor"],
        "signature_name": ident["signature_name"],
        "reports": reports,
        "verified_records": verified,
        "pending_count": sum(1 for r in reports if r["status"] == "pending"),
        "verified_count": len(verified),
    }


@router.get("/api/admin/v2-overview")
async def api_admin_v2_overview(request: Request, q: Optional[str] = None):
    """取得 V2.0 綁定與營運統計總覽（唯讀，至少 reviewer 以上權限）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin", "reviewer"):
        raise HTTPException(status_code=403, detail="僅限審核員（reviewer）以上權限檢視 V2.0 綁定總覽。")
    client = get_ubi_client()
    return await client.cache_db.get_v2_overview_stats(search=(q or "").strip()[:100])


@router.post("/api/admin/reports/{report_id}/triage")
async def api_admin_triage_report(request: Request, report_id: int, req: ReportTriageRequest):
    """儲存待審舉報之初審內部備註（所有後台角色含 triage_viewer 皆可使用，自動帶入專屬簽名）"""
    ident = await _require_reviewer_identity(request)
    note = (req.triage_note or "").strip()
    if len(note) > 500:
        raise HTTPException(status_code=400, detail="初審內部備註不可超過 500 字。")
    client = get_ubi_client()
    rep = await client.cache_db.get_community_report(report_id)
    if not rep:
        raise HTTPException(status_code=404, detail="找不到該筆舉報紀錄。")

    updated = await client.cache_db.update_community_report_triage(
        report_id=report_id,
        triage_note=note,
        triage_by=ident["signature_name"],
    )
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="add_triage_note",
        target_username=rep["target_username"],
        target_profile_id=rep.get("profile_id", ""),
        summary=f"於舉報 #{report_id} 寫入初審備註：{note[:120]}",
    )
    return {
        "status": "ok",
        "message": f"已儲存舉報 #{report_id} 的初審內部備註（簽署：{ident['signature_name']}）。",
        "report": updated,
    }


@router.get("/api/admin/watermark-config")
async def api_admin_watermark_config(request: Request):
    """管理後台脫敏版防外洩浮水印設定（預設啟用，由 ADMIN_WATERMARK_ENABLED 與 ADMIN_WATERMARK_SECRET 控制）"""
    import hashlib
    import hmac as _hmac
    from src.config import get_admin_watermark_secret, is_admin_watermark_enabled

    ident = await _require_reviewer_identity(request)
    enabled = is_admin_watermark_enabled()
    wm_code = ""
    if enabled:
        secret = get_admin_watermark_secret().encode("utf-8")
        day_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
        msg = f"{ident.get('role', '')}|{ident.get('actor', '')}|{day_tag}".encode("utf-8")
        digest = _hmac.new(secret, msg, hashlib.sha256).hexdigest()[:8].upper()
        wm_code = f"SHD-WM-{digest}"

    return {
        "enabled": enabled,
        "watermark_code": wm_code,
        "role": ident.get("role", ""),
        "signature_name": ident.get("signature_name", ""),
    }


@router.post("/api/admin/reports/{report_id}/notes")
async def api_admin_create_report_note(request: Request, report_id: int, req: ReportReviewNoteRequest):
    """新增一條初審內部備註（所有後台角色皆可使用，自動帶入當前簽名與時間，不覆蓋舊備註）"""
    ident = await _require_reviewer_identity(request)
    content = (req.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="初審備註內容不可為空。")
    if len(content) > 2000:
        raise HTTPException(status_code=400, detail="單條初審備註不可超過 2000 字。")
    client = get_ubi_client()
    rep = await client.cache_db.get_community_report(report_id)
    if not rep:
        raise HTTPException(status_code=404, detail="找不到該筆舉報紀錄。")

    note = await client.cache_db.add_report_review_note(
        report_id=report_id,
        author=ident["signature_name"],
        content=content,
    )
    notes = await client.cache_db.list_report_review_notes(report_id)
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="add_triage_note",
        target_username=rep["target_username"],
        target_profile_id=rep.get("profile_id", ""),
        summary=f"於舉報 #{report_id} 新增初審備註 #{note['id']}：{content[:120]}",
    )
    return {
        "status": "ok",
        "message": f"已新增舉報 #{report_id} 的初審備註。",
        "note": note,
        "notes": notes,
        "note_count": len(notes),
    }


@router.patch("/api/admin/reports/{report_id}/notes/{note_id}")
@router.put("/api/admin/reports/{report_id}/notes/{note_id}")
async def api_admin_update_report_note(
    request: Request,
    report_id: int,
    note_id: int,
    req: ReportReviewNoteRequest,
):
    """編輯指定單條初審備註並更新 updated_at"""
    ident = await _require_reviewer_identity(request)
    content = (req.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="初審備註內容不可為空。")
    if len(content) > 2000:
        raise HTTPException(status_code=400, detail="單條初審備註不可超過 2000 字。")
    client = get_ubi_client()
    rep = await client.cache_db.get_community_report(report_id)
    if not rep:
        raise HTTPException(status_code=404, detail="找不到該筆舉報紀錄。")

    updated = await client.cache_db.update_report_review_note(
        report_id=report_id,
        note_id=note_id,
        content=content,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="找不到指定的初審備註。")
    notes = await client.cache_db.list_report_review_notes(report_id)
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="edit_triage_note",
        target_username=rep["target_username"],
        target_profile_id=rep.get("profile_id", ""),
        summary=f"編輯舉報 #{report_id} 初審備註 #{note_id}：{content[:120]}",
    )
    return {
        "status": "ok",
        "message": f"已更新備註 #{note_id}。",
        "note": updated,
        "notes": notes,
        "note_count": len(notes),
    }


@router.delete("/api/admin/reports/{report_id}/notes/{note_id}")
async def api_admin_delete_report_note(request: Request, report_id: int, note_id: int):
    """刪除指定單條初審備註"""
    ident = await _require_reviewer_identity(request)
    client = get_ubi_client()
    rep = await client.cache_db.get_community_report(report_id)
    if not rep:
        raise HTTPException(status_code=404, detail="找不到該筆舉報紀錄。")

    deleted = await client.cache_db.delete_report_review_note(report_id=report_id, note_id=note_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="找不到指定的初審備註。")
    notes = await client.cache_db.list_report_review_notes(report_id)
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="delete_triage_note",
        target_username=rep["target_username"],
        target_profile_id=rep.get("profile_id", ""),
        summary=f"刪除舉報 #{report_id} 初審備註 #{note_id}",
    )
    return {
        "status": "ok",
        "message": f"已刪除備註 #{note_id}。",
        "deleted_note_id": note_id,
        "notes": notes,
        "note_count": len(notes),
    }


@router.post("/api/admin/reports/{report_id}/approve")
async def api_admin_approve_report(request: Request, report_id: int, req: ReportApproveRequest):
    """核准舉報並自動建檔至 verified_records（依三級權限組嚴格驗證）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] == "triage_viewer":
        raise HTTPException(status_code=403, detail="初審觀察員僅能唯讀瀏覽與填寫初審備註，無權核准舉報！")
    if req.record_type not in VALID_RECORD_TYPES:
        raise HTTPException(status_code=400, detail="無效的認證分類！")
    if ident["role"] == "reviewer" and req.record_type == "verified_clean":
        raise HTTPException(status_code=403, detail="一般審核員無權建立或編輯「人工複核白名單」，請洽高階管理員或站長。")

    client = get_ubi_client()
    rep = await client.cache_db.get_community_report(report_id)
    if not rep:
        raise HTTPException(status_code=404, detail="找不到該筆舉報紀錄。")

    is_appeal_rep = str(rep.get("category") or "").strip() == WHITELIST_APPEAL_CATEGORY
    if is_appeal_rep and req.record_type != "verified_clean":
        raise HTTPException(
            status_code=400,
            detail="白名單申覆單僅能核准為「認證白名單 (verified_clean)」，嚴禁誤建檔為作弊或觀察名單！",
        )

    target_username = rep["target_username"]
    platform_str = rep["platform"]
    profile_id = (req.profile_id or "").strip() or rep.get("profile_id", "").strip()

    if not profile_id:
        cached = await client.cache_db.get_cached_player(target_username, Platform(platform_str), allow_stale=True)
        if cached:
            profile_id = cached[0].profile_id
        else:
            prof = await client._ubi_provider.lookup_profile_by_username(target_username, Platform(platform_str))
            if prof:
                profile_id, target_username = prof[0], prof[1]

    if not profile_id:
        raise HTTPException(
            status_code=400,
            detail="無法自動解析此特工的 Ubisoft Profile ID（可能憑證維護中或 ID 不存在），請手動填入 Profile ID 或先同步憑證後再核准。",
        )

    if ident["role"] == "reviewer":
        existing_rec = await client.cache_db.get_verified_record_by_profile_id(profile_id)
        if existing_rec and existing_rec.get("record_type") == "verified_clean":
            raise HTTPException(status_code=403, detail="一般審核員無權覆寫既有的「人工複核白名單」紀錄！")

    # 自動找出同目標之所有 pending 舉報／申覆（依分類嚴格隔離）並合併去重佐證網址
    group_pending = await client.cache_db.find_matching_pending_reports(
        profile_id=profile_id,
        target_username=target_username,
        platform=platform_str,
        only_category=WHITELIST_APPEAL_CATEGORY if is_appeal_rep else None,
        exclude_category=None if is_appeal_rep else WHITELIST_APPEAL_CATEGORY,
    )
    if not any(item["id"] == report_id for item in group_pending):
        group_pending.insert(0, rep)

    combined_urls: List[str] = []
    if req.evidence_urls is not None:
        combined_urls.extend(_validate_evidence_urls(req.evidence_urls, require_at_least_one=False))
    for item in group_pending:
        for u in item.get("evidence_urls") or []:
            if u not in combined_urls:
                combined_urls.append(u)

    summary = (req.summary or "").strip() or rep["description"]
    verified_date = _resolve_verified_date(req.verified_date)
    verifier_name = ident["signature_name"]

    verified_rec = await client.cache_db.upsert_verified_record(
        profile_id=profile_id,
        current_username=target_username,
        platform=platform_str,
        record_type=req.record_type,
        evidence_urls=combined_urls,
        summary=summary,
        merge_evidence=True,
        updated_by=ident["actor"],
        verifier_name=verifier_name,
        verified_date=verified_date,
    )
    if req.record_type != "verified_clean":
        await client.cache_db.close_active_spotchecks_for_profile(
            profile_id=profile_id,
            platform=platform_str,
            reason=f"舉報 #{report_id} 經 {ident['signature_name']} 核准改標為 {req.record_type}，自動終止白名單抽檢。",
        )
    merged_ids: List[int] = []
    updated_rep = None
    for item in group_pending:
        res_item = await client.cache_db.update_community_report_status(
            report_id=item["id"],
            status="approved",
            admin_note=(req.admin_note or "").strip(),
            profile_id=profile_id,
            reviewed_by=ident["actor"],
        )
        merged_ids.append(item["id"])
        if item["id"] == report_id:
            updated_rep = res_item

    merge_note = f"（合併同目標 {len(merged_ids)} 筆舉報，共 {len(combined_urls)} 筆佐證）" if len(merged_ids) > 1 else ""
    clear_share_card_cache()
    clear_audit_response_cache()
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="approve_report",
        target_username=target_username,
        target_profile_id=profile_id,
        summary=f"核准舉報 #{report_id}{merge_note}，分類：{req.record_type}，備註：{summary[:100]}",
    )
    return {
        "status": "ok",
        "message": f"已核准舉報 #{report_id}{merge_note}並完成社群認證建檔！",
        "report": updated_rep,
        "verified_record": verified_rec,
        "merged_report_ids": merged_ids,
        "merged_count": len(merged_ids),
    }


@router.post("/api/admin/reports/{report_id}/reject")
async def api_admin_reject_report(request: Request, report_id: int, req: ReportRejectRequest):
    """駁回舉報（triage_viewer 無權駁回；支援 reject_group=True 一鍵駁回同目標全部待審舉報）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] == "triage_viewer":
        raise HTTPException(status_code=403, detail="初審觀察員僅能唯讀瀏覽與填寫初審備註，無權駁回舉報！")
    client = get_ubi_client()
    rep = await client.cache_db.get_community_report(report_id)
    if not rep:
        raise HTTPException(status_code=404, detail="找不到該筆舉報紀錄。")

    targets = [rep]
    if req.reject_group:
        is_appeal_rep = str(rep.get("category") or "").strip() == WHITELIST_APPEAL_CATEGORY
        group_pending = await client.cache_db.find_matching_pending_reports(
            profile_id=rep.get("profile_id", ""),
            target_username=rep["target_username"],
            platform=rep["platform"],
            only_category=WHITELIST_APPEAL_CATEGORY if is_appeal_rep else None,
            exclude_category=None if is_appeal_rep else WHITELIST_APPEAL_CATEGORY,
        )
        if group_pending:
            targets = group_pending
            if not any(item["id"] == report_id for item in targets):
                targets.insert(0, rep)

    rejected_ids: List[int] = []
    updated_rep = None
    for item in targets:
        res_item = await client.cache_db.update_community_report_status(
            report_id=item["id"],
            status="rejected",
            admin_note=(req.admin_note or "").strip(),
            reviewed_by=ident["actor"],
        )
        rejected_ids.append(item["id"])
        if item["id"] == report_id:
            updated_rep = res_item

    grp_txt = f"（同目標共 {len(rejected_ids)} 筆一併駁回）" if len(rejected_ids) > 1 else ""
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="reject_report",
        target_username=rep["target_username"],
        target_profile_id=rep.get("profile_id", ""),
        summary=f"駁回舉報 #{report_id}{grp_txt}" + (f"：{req.admin_note.strip()[:100]}" if req.admin_note and req.admin_note.strip() else ""),
    )
    return {
        "status": "ok",
        "message": f"已駁回舉報 #{report_id}{grp_txt}。",
        "report": updated_rep,
        "rejected_report_ids": rejected_ids,
    }


@router.post("/api/admin/verified")
async def api_admin_upsert_verified(request: Request, req: VerifiedRecordUpsertRequest):
    """直接手動建檔或編輯已認證紀錄（依三級權限組嚴格驗證）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] == "triage_viewer":
        raise HTTPException(status_code=403, detail="初審觀察員僅能唯讀瀏覽與填寫初審備註，無權手動建檔或編輯名單！")
    if req.record_type not in VALID_RECORD_TYPES:
        raise HTTPException(status_code=400, detail="無效的認證分類！")
    if ident["role"] == "reviewer" and req.record_type == "verified_clean":
        raise HTTPException(status_code=403, detail="一般審核員無權建立或編輯「人工複核白名單」，請洽高階管理員或站長。")

    username = req.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail="請輸入特工名稱！")
    platform_str = (req.platform or "uplay").strip().lower()
    if platform_str not in ("uplay", "psn", "xbl"):
        platform_str = "uplay"

    # 防冒名：reviewer 一律強制採用 Session 綁定之 signature_name，忽略前端偽造值；owner 預設帶入站長簽名
    if ident["role"] != "owner":
        verifier_name = ident["signature_name"]
    else:
        verifier_name = (req.verifier_name or "").strip()[:60] or ident["signature_name"]
    verified_date = _resolve_verified_date(req.verified_date)

    evidence_urls = _validate_evidence_urls(req.evidence_urls, require_at_least_one=False)
    client = get_ubi_client()
    profile_id = (req.profile_id or "").strip()

    if not profile_id:
        cached = await client.cache_db.get_cached_player(username, Platform(platform_str), allow_stale=True)
        if cached:
            profile_id = cached[0].profile_id
        else:
            prof = await client._ubi_provider.lookup_profile_by_username(username, Platform(platform_str))
            if prof:
                profile_id, username = prof[0], prof[1]

    if not profile_id:
        raise HTTPException(
            status_code=400,
            detail="無法自動查詢到此特工的 Profile ID，請確認 ID 拼字或手動填入 Profile ID。",
        )

    if ident["role"] == "reviewer":
        existing_rec = await client.cache_db.get_verified_record_by_profile_id(profile_id)
        if existing_rec and existing_rec.get("record_type") == "verified_clean":
            raise HTTPException(status_code=403, detail="一般審核員無權修改既有的「人工複核白名單」紀錄！")

    rec = await client.cache_db.upsert_verified_record(
        profile_id=profile_id,
        current_username=username,
        platform=platform_str,
        record_type=req.record_type,
        evidence_urls=evidence_urls,
        summary=(req.summary or "").strip(),
        merge_evidence=False,
        updated_by=ident["actor"],
        verifier_name=verifier_name,
        verified_date=verified_date,
    )
    if req.record_type != "verified_clean":
        await client.cache_db.close_active_spotchecks_for_profile(
            profile_id=profile_id,
            platform=platform_str,
            reason=f"認證分類已由 {ident['signature_name']} 變更為 {req.record_type}，自動終止白名單抽檢。",
        )
    clear_share_card_cache()
    clear_audit_response_cache()
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="upsert_record",
        target_username=rec["current_username"],
        target_profile_id=profile_id,
        summary=f"手動建檔／編輯分類：{req.record_type}，日期：{verified_date}" + (f"，備註：{rec['summary'][:100]}" if rec["summary"] else ""),
    )
    return {"status": "ok", "message": f"已儲存 {rec['current_username']} 的社群認證紀錄！", "verified_record": rec}


@router.delete("/api/admin/verified/{profile_id}")
async def api_admin_delete_verified(request: Request, profile_id: str):
    """撤銷並刪除指定 profile_id 之認證紀錄（僅限 owner 與 senior_admin）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅站長與高階管理員有權撤銷已認證紀錄！")
    client = get_ubi_client()
    existing = await client.cache_db.get_verified_record_by_profile_id(profile_id)
    deleted = await client.cache_db.delete_verified_record(profile_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="找不到對應的認證紀錄。")
    # 跨表同步：撤銷白名單時同步關閉進行中的 WHITELIST_SPOTCHECK 抽檢任務，避免殭屍抽檢
    await client.cache_db.close_active_spotchecks_for_profile(
        profile_id=profile_id,
        platform=(existing.get("platform") if existing else None),
        reason=f"由 {ident['signature_name']} 透過認證名單管理介面撤銷白名單，自動終止抽檢。",
    )
    clear_share_card_cache()
    clear_audit_response_cache()
    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="revoke_record",
        target_username=existing["current_username"] if existing else "",
        target_profile_id=profile_id,
        summary=f"撤銷已認證紀錄（原分類：{existing['record_type']}）" if existing else f"撤銷認證紀錄 {profile_id}",
    )
    return {"status": "ok", "message": "已撤銷並移除該筆社群認證紀錄。"}


@router.post("/api/admin/verified/refresh-names")
async def api_admin_refresh_verified_names(request: Request):
    """一鍵檢查所有已認證名單是否改名，並自動更新 username_history（triage_viewer 無權執行）"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] == "triage_viewer":
        raise HTTPException(status_code=403, detail="初審觀察員無權執行批次改名更新！")
    client = get_ubi_client()
    records = await client.cache_db.list_verified_records()
    if not records:
        return {"status": "ok", "checked": 0, "renamed_count": 0, "renamed": []}

    profile_ids = [r["profile_id"] for r in records]
    try:
        latest_map = await client._ubi_provider.batch_lookup_profiles_by_ids(profile_ids)
    except CloudCredentialMaintenanceError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except CircuitBreakerError as e:
        raise HTTPException(status_code=429, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"批次檢查改名失敗: {e}")

    renamed_list = []
    for rec in records:
        pid = rec["profile_id"]
        new_name = latest_map.get(pid)
        if not new_name:
            continue
        old_name = rec["current_username"]
        updated, changed = await client.cache_db.record_verified_username_sighting(pid, new_name)
        if changed:
            renamed_list.append({"profile_id": pid, "old_name": old_name, "new_name": new_name})

    return {
        "status": "ok",
        "checked": len(records),
        "resolved": len(latest_map),
        "renamed_count": len(renamed_list),
        "renamed": renamed_list,
        "message": f"已完成 {len(records)} 筆認證名單檢查，偵測到 {len(renamed_list)} 人改名並已自動更新歷史名稱。",
    }


# ==============================================================================
# 外部 Discord Bot 專屬串接 API（嚴格權限隔離：僅限唯讀查詢與提交待審舉報）
# ==============================================================================

_BOT_RISK_LABELS_ZH = {
    "CLEAN": "正常",
    "WATCHLIST": "數據偏高",
    "SUSPICIOUS": "數據異常",
    "HIGH_RISK": "高風險",
}

_BOT_VERIFIED_LABELS_ZH = {
    "verified_clean": "認證白名單",
    "confirmed_cheater": "確認作弊者",
    "cheater_companion": "確認外掛同夥",
    "watchlist": "社群觀察名單",
}


@router.get("/api/bot/player/{username}")
async def api_bot_query_player(
    request: Request,
    username: str,
    platform: Optional[str] = None,
    refresh: bool = False,
):
    """
    外部 Discord Bot 專屬端點一：玩家戰績與風險查詢（Header: X-Bot-Api-Key）
    - 預設優先讀取 4 小時 SQLite 快取（快取限流 60/min；穿透 Ubisoft 即時查詢限流 15/min）
    - 省略 platform、傳空值或 platform=auto 時皆自動偵測跨平台（PC/uplay → PSN → Xbox）；明確指定 uplay/psn/xbl（不分大小寫）時維持單平台查詢
    - refresh=true 沿用 3 分鐘（180 秒）防刷冷卻保護
    """
    bot_source = _require_bot_identity(request)
    await get_ubi_client().cache_db.record_telemetry_event("bot_api_call", bot_source)
    clean_name = username.strip()
    if not clean_name or len(clean_name) > 64:
        raise HTTPException(status_code=422, detail="特工名稱長度須為 1–64 字元。")

    plat_lower = (platform or "").strip().lower() or "auto"
    if plat_lower not in ("uplay", "psn", "xbl", "auto"):
        raise HTTPException(status_code=422, detail="無效的平台參數，僅支援 uplay / psn / xbl / auto。")

    if plat_lower == "auto":
        order = _get_auto_platform_order(clean_name)
        client = get_ubi_client()
        if not refresh:
            cached_plat = await _find_cached_active_platform(client, clean_name, order)
            if cached_plat is not None:
                return await _execute_bot_query_for_platform(
                    bot_source=bot_source,
                    clean_name=clean_name,
                    platform_enum=cached_plat,
                    refresh=False,
                )

        fallback_zero: Optional[dict] = None
        for plat in order:
            try:
                res = await _execute_bot_query_for_platform(
                    bot_source=bot_source,
                    clean_name=clean_name,
                    platform_enum=plat,
                    refresh=refresh,
                )
            except HTTPException as exc:
                if exc.status_code == 404:
                    continue
                raise

            p_info = res.get("player") or {}
            if float(p_info.get("total_playtime_hours") or 0.0) > 0.0:
                return res
            if fallback_zero is None:
                fallback_zero = res

        if fallback_zero is not None:
            return fallback_zero
        raise HTTPException(
            status_code=404,
            detail=f"在 PC / PlayStation / Xbox 皆找不到名為 [{clean_name}] 的特工，請確認拼寫是否正確！",
        )

    return await _execute_bot_query_for_platform(
        bot_source=bot_source,
        clean_name=clean_name,
        platform_enum=Platform(plat_lower),
        refresh=refresh,
    )


async def _execute_bot_query_for_platform(
    bot_source: str,
    clean_name: str,
    platform_enum: Platform,
    refresh: bool = False,
) -> dict:
    """外部 Bot 單一指定平台查詢核心（維持 100% 既有 JSON 回傳欄位不變）"""
    plat_lower = platform_enum.value

    client = get_ubi_client()
    env_mock_enabled = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
    effective_mode = "mock" if (client.use_mock or env_mock_enabled) else "live"
    is_mock_request = effective_mode == "mock"
    cooldown_sec = get_force_refresh_cooldown_seconds()

    pre_cached = None if refresh else await client.cache_db.get_cached_player(clean_name, platform_enum)

    # 1. 強制重整冷卻保護（180 秒）
    if refresh and not is_mock_request:
        latest_cached = await client.cache_db.get_cached_player(clean_name, platform_enum, allow_stale=True)
        if latest_cached is not None:
            age_sec = (datetime.now(timezone.utc) - latest_cached[1]).total_seconds()
            if age_sec < cooldown_sec:
                rem = max(1, int(cooldown_sec - age_sec))
                raise HTTPException(
                    status_code=429,
                    detail=f"該特工剛剛已更新，請於 {rem} 秒後再試。",
                    headers={"Retry-After": str(rem)},
                )

    # 2. Bot 專屬雙軌 Rate Limit（快取命中 60/min；穿透即時查詢 15/min）
    if pre_cached is not None:
        allowed, retry_after = _bot_cache_rate_limiter.check_and_consume(
            bot_source, BOT_CACHE_RATE_LIMIT_PER_MIN
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"Bot 快取查詢速率超限（上限 {BOT_CACHE_RATE_LIMIT_PER_MIN} 次/分鐘），請於 {retry_after} 秒後再試。",
                headers={"Retry-After": str(retry_after)},
            )
    else:
        allowed, retry_after = _bot_live_rate_limiter.check_and_consume(
            bot_source, BOT_LIVE_RATE_LIMIT_PER_MIN
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"Bot 即時查詢速率超限（上限 {BOT_LIVE_RATE_LIMIT_PER_MIN} 次/分鐘），請於 {retry_after} 秒後再試。",
                headers={"Retry-After": str(retry_after)},
            )

    bot_lru_key = ("bot", str(client.cache_db.db_path), clean_name.lower(), plat_lower, effective_mode)
    if refresh:
        clear_audit_response_cache(clean_name)
    elif pre_cached is not None:
        bot_hit = _get_audit_response_cache(bot_lru_key)
        if bot_hit is not None:
            out = dict(bot_hit)
            out["source"] = bot_source
            return out

    matched_via_old_name: Optional[str] = None
    try:
        try:
            player_stats = await client.get_player_stats(
                username=clean_name,
                platform=platform_enum,
                mode=effective_mode,
                force_refresh=bool(refresh and not is_mock_request),
            )
        except PlayerNotFoundError:
            old_rec = await client.cache_db.find_verified_record_by_username(clean_name, plat_lower)
            if old_rec and old_rec["current_username"].lower() != clean_name.lower():
                matched_via_old_name = clean_name
                player_stats = await client.get_player_stats(
                    username=old_rec["current_username"],
                    platform=platform_enum,
                    mode=effective_mode,
                    force_refresh=bool(refresh and not is_mock_request),
                )
            else:
                raise

        nicknames = await client.cache_db.get_nickname_history(player_stats.profile_id)
        is_stale_fallback = bool(
            isinstance(player_stats.raw_data, dict) and player_stats.raw_data.get("_stale_fallback")
        )
        is_cached = pre_cached is not None or is_stale_fallback
        cache_updated_at = pre_cached[1] if pre_cached else None
        if not cache_updated_at:
            latest_row = await client.cache_db.get_cached_player(
                player_stats.username, platform_enum, allow_stale=True
            )
            if latest_row:
                cache_updated_at = latest_row[1]

        verified_record = await client.cache_db.get_verified_record_by_profile_id(player_stats.profile_id)
        if verified_record:
            verified_record, _ = await client.cache_db.record_verified_username_sighting(
                player_stats.profile_id, player_stats.username
            )
        else:
            by_name = await client.cache_db.find_verified_record_by_username(player_stats.username, plat_lower)
            if by_name:
                verified_record = by_name

        is_whitelisted = bool(verified_record and verified_record.get("record_type") == "verified_clean")

        report = await asyncio.to_thread(
            AnalysisEngine.analyze,
            player=player_stats,
            nickname_history=nicknames,
            is_cached=is_cached,
            cache_updated_at=cache_updated_at,
            is_whitelisted=is_whitelisted,
        )
        sc = report.scoring

        try:
            snapshot_delta = await client.cache_db.compute_snapshot_delta(
                player_stats.profile_id, player_stats
            )
            if isinstance(snapshot_delta, dict):
                # 關閉外部 Bot API 的近期數據暴衝警告旗標（保留所有既有欄位名稱維持 100% 向下相容）
                snapshot_delta = dict(snapshot_delta)
                snapshot_delta["is_recent_spike"] = False
                snapshot_delta["spike_warning"] = None
        except Exception:
            snapshot_delta = None

        try:
            public_snaps = await client.cache_db.get_public_snapshots(player_stats.profile_id, limit=60)
            timeline_summary = compute_public_timeline_summary(public_snaps, min_hours=10.0)
        except Exception:
            timeline_summary = None

        base_tags = detect_playstyle_tags(player_stats, scoring=sc)
        bot_vtype = verified_record.get("record_type") if verified_record else None
        playstyle_tags = await _merge_custom_and_playstyle_tags(
            client.cache_db,
            player_stats.profile_id,
            base_tags,
            is_clean_no_anomaly=_is_clean_without_anomaly(sc, player_stats, verified_type=bot_vtype),
        )
        try:
            population_pr = await get_population_benchmark_cache().evaluate_player_pr(
                client.cache_db, player_stats
            )
        except Exception:
            population_pr = None

        refresh_rem = 0
        if cache_updated_at is not None and not is_stale_fallback:
            age_now = (datetime.now(timezone.utc) - cache_updated_at).total_seconds()
            if age_now < cooldown_sec:
                refresh_rem = max(0, int(cooldown_sec - age_now))

        pve_hours = round(
            float(player_stats.pve_playtime_hours)
            if float(player_stats.pve_playtime_hours or 0.0) > 0.0
            else max(
                0.0,
                float(player_stats.total_playtime_hours)
                - float(player_stats.dz_playtime_hours)
                - float(getattr(player_stats, "pvp_playtime_hours", 0.0) or 0.0),
            ),
            2,
        )
        avatar_url = player_stats.avatar_url or (
            f"https://ubisoft-avatars.akamaized.net/{player_stats.profile_id}/default_256_256.png"
            if player_stats.profile_id
            else ""
        )
        rk_code = sc.risk_level.value if sc else "CLEAN"
        raw_score_val = sc.raw_score if sc else 0.0
        filter_tags = sc.filter_tags if sc else []
        flags_set = {t.flag.value for t in filter_tags}
        if is_whitelisted:
            triggers = [f"[認證白名單] 經人工／實戰覆核排除（原計算分數{raw_score_val:.1f}分）"]
        else:
            triggers = [t.badge_text for t in filter_tags]
            if sc and sc.tracks:
                for trk in sc.tracks:
                    if trk.score > 0:
                        triggers.append(f"依據 {trk.track_id} ({trk.name}): +{trk.score:.0f}/{trk.max_score:.0f}")

        if verified_record:
            v_type = verified_record.get("record_type", "")
            verification_obj = {
                "status": v_type,
                "label_zh": _BOT_VERIFIED_LABELS_ZH.get(v_type, v_type),
                "is_whitelisted": v_type == "verified_clean",
                "is_confirmed_blacklist": v_type in ("confirmed_cheater", "cheater_companion"),
                "verifier_name": verified_record.get("verifier_name", ""),
                "verified_date": verified_record.get("verified_date", ""),
                "summary": verified_record.get("summary", ""),
                "evidence_urls": verified_record.get("evidence_urls", []),
                "matched_via_old_name": matched_via_old_name,
            }
        else:
            verification_obj = {
                "status": "none",
                "label_zh": "無紀錄",
                "is_whitelisted": False,
                "is_confirmed_blacklist": False,
                "verifier_name": "",
                "verified_date": "",
                "summary": "",
                "evidence_urls": [],
                "matched_via_old_name": None,
            }

        public_base = get_public_base_url()
        report_url = f"{public_base}/?player={quote(player_stats.username)}"
        if plat_lower != "uplay":
            report_url += f"&platform={plat_lower}"
        card_ts = int(cache_updated_at.timestamp()) if cache_updated_at else int(time.time())
        card_image_url = f"{public_base}/api/card/{plat_lower}/{quote(player_stats.username, safe='')}.png?v={card_ts}&tv={CARD_TEMPLATE_VERSION}"

        logger.info("Bot 查詢特工 [%s] (%s) 來源=%s cached=%s", player_stats.username, plat_lower, bot_source, is_cached)
        bot_payload = {
            "source": bot_source,
            "player": {
                "username": player_stats.username,
                "profile_id": player_stats.profile_id,
                "platform": plat_lower,
                "avatar_url": avatar_url,
                "level": player_stats.shd_level,
                "total_playtime_hours": round(float(player_stats.total_playtime_hours), 2),
                "pve_playtime_hours": pve_hours,
                "dz_playtime_hours": round(float(player_stats.dz_playtime_hours), 2),
                "npc_kills": player_stats.npc_kills,
                "pvp_kills": player_stats.pvp_kills,
                "rogue_kills": player_stats.rogue_kills,
                "headshot_hits": player_stats.headshot_hits,
                "weapon_hits": player_stats.weapon_hits,
                "real_hs_hit_rate": round(float(player_stats.real_hs_hit_rate), 2),
                "headshots_per_hour": round(float(player_stats.headshots_per_hour), 1),
                "kills_per_hour": round(float(player_stats.kills_per_hour), 1),
                "xp_per_hour": round(float(player_stats.xp_per_hour), 1),
                "clan_xp_per_hour": round(float(player_stats.clan_xp_per_hour), 1),
                "xp_ow": player_stats.xp_ow,
                "clan_xp": player_stats.clan_xp,
                "items_looted": player_stats.items_looted if player_stats.items_looted is not None else 0,
                "items_looted_per_hour": round(float(player_stats.items_looted_per_hour), 1),
            },
            "risk": {
                "total_score": sc.total_score if sc else 0.0,
                "raw_score": raw_score_val,
                "is_whitelisted": is_whitelisted,
                "risk_level": rk_code,
                "risk_label_zh": "認證白名單" if is_whitelisted else _BOT_RISK_LABELS_ZH.get(rk_code, "正常"),
                "tracks": [
                    {
                        "track_id": t.track_id,
                        "name": t.name,
                        "score": t.score,
                        "max_score": t.max_score,
                        "indicator_value": t.indicator_value,
                        "reason": t.formula,
                    }
                    for t in (sc.tracks if sc else [])
                ],
                "triggers": triggers,
                "toxic_dz_filtered": "TOXIC_DZ_PVE_FILTERED" in flags_set,
                "data_integrity_anomaly": "DATA_INTEGRITY_ANOMALY" in flags_set,
                "extreme_xp_anomaly": "EXTREME_XP_ANOMALY" in flags_set,
                "filter_tags": [
                    {
                        "flag": t.flag.value,
                        "title": t.title,
                        "badge_text": t.badge_text,
                        "color": t.color,
                    }
                    for t in filter_tags
                ],
            },
            "verification": verification_obj,
            "playstyle_tags": playstyle_tags,
            "population_pr": population_pr,
            "snapshot_delta": snapshot_delta,
            "timeline_summary": timeline_summary,
            "cache": {
                "cached": is_cached,
                "stale_fallback": is_stale_fallback,
                "updated_at": cache_updated_at.isoformat() if cache_updated_at else datetime.now(timezone.utc).isoformat(),
                "refresh_cooldown_seconds": refresh_rem,
            },
            "report_url": report_url,
            "card_image_url": card_image_url,
        }
        _set_audit_response_cache(bot_lru_key, bot_payload)
        return bot_payload

    except (PlayerNotFoundError, ValueError) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except CircuitBreakerError as e:
        raise HTTPException(status_code=429, detail=str(e))
    except CloudCredentialMaintenanceError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except (UbisoftAuthError, UbisoftAPIError) as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/api/bot/reports")
async def api_bot_submit_report(request: Request, req: BotReportSubmitRequest):
    """
    外部 Discord Bot 專屬端點二：透過 Discord 彈窗表單即時提交待審舉報（Header: X-Bot-Api-Key）
    - 嚴格寫入 pending 待審佇列，沿用同目標自動合併機制，並觸發管理員 Discord Webhook 通知
    - 每組 Bot Key 每分鐘上限 10 筆舉報（防洗版）
    """
    bot_source = _require_bot_identity(request)

    allowed, retry_after = _bot_report_rate_limiter.check_and_consume(
        bot_source, BOT_REPORT_RATE_LIMIT_PER_MIN
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Bot 提交舉報過於頻繁（上限 {BOT_REPORT_RATE_LIMIT_PER_MIN} 筆/分鐘），請於 {retry_after} 秒後再試。",
            headers={"Retry-After": str(retry_after)},
        )

    target_player = (req.target_player or "").strip()
    if not target_player or len(target_player) > 64:
        raise HTTPException(status_code=422, detail="target_player 不可為空且不可超過 64 字元。")

    reason = (req.reason or "").strip()
    if not reason or len(reason) > 500:
        raise HTTPException(status_code=422, detail="reason（舉報原因）不可為空且不可超過 500 字。")

    platform_str = (req.platform or "uplay").strip().lower()
    if platform_str not in ("uplay", "psn", "xbl"):
        raise HTTPException(status_code=422, detail="無效的 platform，僅支援 uplay / psn / xbl。")

    raw_category = (req.category or "").strip()
    category = raw_category if raw_category in CHEATER_REPORT_CATEGORIES else "實戰外掛（自瞄／改射速／透視）"

    # 沿用現有外部佐證網址嚴格檢核，格式錯誤回傳 422
    try:
        evidence_urls = _validate_evidence_urls([req.evidence_url], require_at_least_one=True)
    except HTTPException as exc:
        raise HTTPException(status_code=422, detail=exc.detail) from exc

    reporter_raw = (req.reporter_name or "").strip()[:45]
    reporter_note = f"[{bot_source}] {reporter_raw}" if reporter_raw else f"[{bot_source}]"

    client = get_ubi_client()
    resolved_profile_id = ""
    cached = await client.cache_db.get_cached_player(target_player, Platform(platform_str), allow_stale=True)
    if cached:
        resolved_profile_id = cached[0].profile_id
    else:
        try:
            prof = await client._ubi_provider.lookup_profile_by_username(target_player, Platform(platform_str))
            if prof:
                resolved_profile_id, target_player = prof[0], prof[1]
        except Exception:
            pass

    existing_pending = await client.cache_db.find_matching_pending_reports(
        profile_id=resolved_profile_id,
        target_username=target_player,
        platform=platform_str,
        exclude_category=WHITELIST_APPEAL_CATEGORY,
    )

    created = await client.cache_db.create_community_report(
        target_username=target_player,
        platform=platform_str,
        profile_id=resolved_profile_id,
        category=category,
        evidence_urls=evidence_urls,
        description=reason,
        reporter_note=reporter_note,
        reporter_ip_hash=_hash_reporter_ip(bot_source),
    )
    await get_owner_alert_notifier().notify_new_report(created)

    is_merged_group = len(existing_pending) > 0
    total_in_group = len(existing_pending) + 1
    logger.info("Bot 提交舉報 #%s 目標=[%s] 來源=%s group_count=%s", created["id"], target_player, bot_source, total_in_group)
    return {
        "status": "merged" if is_merged_group else "created",
        "report_id": created["id"],
        "target_player": target_player,
        "pending_group_count": total_in_group,
        "source": bot_source,
        "message": (
            f"已收到舉報 #{created['id']}，並自動歸併至目標「{target_player}」的待審分組（累計 {total_in_group} 筆），等待管理員核實。"
            if is_merged_group
            else f"已建立待審舉報 #{created['id']}（目標：{target_player}），將由管理員人工核實佐證後處理。"
        ),
    }


def _detect_hs_anomaly_level(sc, player_stats: PlayerStats) -> Optional[str]:
    """沿用後端 Scoring 引擎的判斷依據 1（每小時爆頭數）異常旗標與門檻"""
    if not sc:
        return None
    flags_set = {t.flag for t in (sc.filter_tags or [])}
    if FilterFlag.HEADSHOT_RATE_CHEATER in flags_set:
        return "cheater"
    if FilterFlag.HEADSHOT_RATE_SUSPECT in flags_set:
        return "suspect"
    try:
        hs_cfg = (
            get_scorer()
            .config.get("tracks", {})
            .get("track1_headshots", {})
            .get("headshots_per_hour", {})
        )
        normal_max = float(hs_cfg.get("normal_max", 500.0))
        t1 = next((t for t in (sc.tracks or []) if t.track_id == 1), None)
        if t1 and t1.score > 0 and float(player_stats.headshots_per_hour) > normal_max:
            return "suspect"
    except Exception:
        pass
    return None


@router.get("/api/card/{platform}/{player}.png")
async def api_share_card_png(request: Request, platform: str, player: str):
    """
    獨立 1200x630 Pillow 戰報分享預覽圖（供 Open Graph og:image 與外部 Bot 使用）。
    優先讀取既有快取與資料庫，並具備單 IP 限流、有界 PNG 快取與 Pillow 併發上限（絕不回傳 500）。
    """
    client_ip = _extract_client_ip(request)
    allowed, retry_after = _card_ip_rate_limiter.check_and_consume(
        client_ip, CARD_RATE_LIMIT_PER_MIN
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"分享圖卡請求過於頻繁（每分鐘上限 {CARD_RATE_LIMIT_PER_MIN} 次），請於 {retry_after} 秒後再試。",
            headers={"Retry-After": str(retry_after)},
        )

    _schedule_daily_usage_record(request, kind="png", allow_dl_query=True)

    clean_name = unquote(player).strip()
    plat_lower = (platform or "uplay").strip().lower()
    if not clean_name or len(clean_name) > 64:
        fb_key = ("invalid", "invalid", "fallback", "invalid_id", CARD_TEMPLATE_VERSION)
        png = _get_cached_card_png(fb_key)
        if png is None:
            png = await _render_card_png_limited(render_fallback_card_png, "SHD Agent", "uplay", "無效的特工 ID 參數")
            _set_cached_card_png(fb_key, png, CARD_FALLBACK_CACHE_TTL_SECONDS)
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=120"})

    client = get_ubi_client()
    resolved_plat: Optional[Platform] = None
    if plat_lower == "auto":
        order = _get_auto_platform_order(clean_name)
        resolved_plat = await _find_cached_active_platform(client, clean_name, order)
        if resolved_plat is None:
            resolved_plat = Platform.UPLAY
    elif plat_lower in ("uplay", "psn", "xbl"):
        resolved_plat = Platform(plat_lower)
    else:
        fb_key = ("invalid_plat", clean_name.lower(), "fallback", "unsupported_platform", CARD_TEMPLATE_VERSION)
        png = _get_cached_card_png(fb_key)
        if png is None:
            png = await _render_card_png_limited(render_fallback_card_png, clean_name, "uplay", "不支援的平台類型")
            _set_cached_card_png(fb_key, png, CARD_FALLBACK_CACHE_TTL_SECONDS)
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=120"})

    try:
        cached = await client.cache_db.get_cached_player(clean_name, resolved_plat, allow_stale=True)
        if cached is None:
            old_rec = await client.cache_db.find_verified_record_by_username(clean_name, resolved_plat.value)
            if old_rec and old_rec.get("current_username"):
                cached = await client.cache_db.get_cached_player(
                    old_rec["current_username"], resolved_plat, allow_stale=True
                )

        if cached is None:
            fb_key = (resolved_plat.value, clean_name.lower(), "fallback", "not_cached", CARD_TEMPLATE_VERSION)
            png = _get_cached_card_png(fb_key)
            if png is None:
                png = await _render_card_png_limited(render_fallback_card_png, clean_name, resolved_plat.value)
                _set_cached_card_png(fb_key, png, CARD_FALLBACK_CACHE_TTL_SECONDS)
            return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=120"})

        player_stats, updated_at = cached
        if float(player_stats.total_playtime_hours or 0.0) <= 0.0 and int(player_stats.npc_kills or 0) <= 0:
            fb_key = (resolved_plat.value, player_stats.username.lower(), "fallback", "no_history", CARD_TEMPLATE_VERSION)
            png = _get_cached_card_png(fb_key)
            if png is None:
                png = await _render_card_png_limited(
                    render_fallback_card_png,
                    player_stats.username,
                    resolved_plat.value,
                    "尚無《全境封鎖 2》有效遊玩紀錄",
                )
                _set_cached_card_png(fb_key, png, CARD_FALLBACK_CACHE_TTL_SECONDS)
            return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=300"})

        verified_record = await client.cache_db.get_verified_record_by_profile_id(player_stats.profile_id)
        if not verified_record:
            verified_record = await client.cache_db.find_verified_record_by_username(
                player_stats.username, resolved_plat.value
            )
        verified_type = verified_record.get("record_type") if verified_record else None
        is_whitelisted = bool(verified_type == "verified_clean")

        report = await asyncio.to_thread(
            AnalysisEngine.analyze,
            player=player_stats,
            is_cached=True,
            cache_updated_at=updated_at,
            is_whitelisted=is_whitelisted,
        )
        sc = report.scoring
        rk_code = sc.risk_level.value if sc else "CLEAN"
        score_val = float(sc.total_score) if sc else 0.0
        hs_anomaly = None if is_whitelisted else _detect_hs_anomaly_level(sc, player_stats)

        base_tags = detect_playstyle_tags(player_stats, scoring=sc)
        is_clean_no_anomaly = _is_clean_without_anomaly(sc, player_stats, verified_type=verified_type)
        playstyle_tags = await _merge_custom_and_playstyle_tags(
            client.cache_db,
            player_stats.profile_id,
            base_tags,
            is_clean_no_anomaly=is_clean_no_anomaly,
        )
        claimed_row = None
        try:
            claimed_row = await client.cache_db.get_claimed_profile(player_stats.profile_id)
        except Exception:
            claimed_row = None
        card_name_effect = _resolve_player_name_effect(playstyle_tags, claimed_row=claimed_row)

        fingerprint = hashlib.sha1(
            f"{updated_at.isoformat() if updated_at else ''}|{score_val:.2f}|{rk_code}|{verified_type or ''}|{card_name_effect or ''}|{','.join(str(t) for t in playstyle_tags)}".encode("utf-8")
        ).hexdigest()
        card_key = (resolved_plat.value, player_stats.username.lower(), fingerprint, CARD_TEMPLATE_VERSION)
        cached_png = _get_cached_card_png(card_key)
        if cached_png is not None:
            return Response(
                content=cached_png,
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=300"},
            )

        avatar_url = player_stats.avatar_url or (
            f"https://ubisoft-avatars.akamaized.net/{player_stats.profile_id}/default_256_256.png"
            if player_stats.profile_id
            else ""
        )
        avatar_bytes = await fetch_avatar_bytes(avatar_url, timeout_seconds=2.5)

        png = await _render_card_png_limited(
            render_share_card_png,
            username=player_stats.username,
            platform=resolved_plat.value,
            total_score=score_val,
            risk_level=rk_code,
            total_playtime_hours=float(player_stats.total_playtime_hours),
            real_hs_hit_rate=float(player_stats.real_hs_hit_rate),
            kills_per_hour=float(player_stats.kills_per_hour),
            headshots_per_hour=float(player_stats.headshots_per_hour),
            commendation_score=int(player_stats.commendation_score or 0),
            playstyle_tags=playstyle_tags,
            hs_anomaly_level=hs_anomaly,
            verified_type=verified_type,
            is_whitelisted=is_whitelisted,
            updated_at=updated_at,
            avatar_bytes=avatar_bytes,
            name_effect=card_name_effect,
        )
        _set_cached_card_png(card_key, png, CARD_PNG_CACHE_TTL_SECONDS)
        return Response(
            content=png,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=300"},
        )
    except Exception as exc:
        logger.warning("生成分享預覽圖失敗 [%s/%s]: %s", resolved_plat.value, clean_name, exc)
        png = await _render_card_png_limited(render_fallback_card_png, clean_name, resolved_plat.value)
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=60"})


_AVATAR_PID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")


@router.get("/api/avatar/{profile_id}")
async def api_avatar_proxy(profile_id: str):
    """同源代理玩家 Ubisoft 頭貼，避免前端 Canvas 匯出 PNG 遭遇跨域 CORS 污染"""
    pid = (profile_id or "").strip()
    if not _AVATAR_PID_RE.match(pid):
        return Response(status_code=404)
    avatar_url = f"https://ubisoft-avatars.akamaized.net/{pid}/default_256_256.png"
    data = await fetch_avatar_bytes(avatar_url, timeout_seconds=2.5)
    if not data:
        return Response(status_code=404)
    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ==========================================
# Discord OAuth2 單群驗證登入 & Claim Profile
# ==========================================
def _should_use_secure_cookie(request: Request) -> bool:
    """依請求協定（含反向代理 X-Forwarded-Proto）判斷 Cookie 是否應設為 Secure；本機 http://localhost 不強制"""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").split(",")[0].strip().lower()
    if proto == "http":
        return False
    return proto == "https" or is_https_public_url()


def _is_local_dev_mock_allowed(request: Request) -> bool:
    """僅當 CLAIM_DEV_MOCK_VERIFY=true 且請求 Host 為 localhost / 127.0.0.1 時才允許開發模擬；正式網域一律強制真實驗證"""
    verify_cfg = get_ubi_verify_config()
    if not verify_cfg.get("dev_mock_verify"):
        return False
    raw_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.hostname or "").split(",")[0].strip().lower()
    host_only = raw_host.split(":", 1)[0].strip()
    return host_only in ("localhost", "127.0.0.1")


def _get_discord_session(request: Request) -> Optional[dict]:
    """從 HttpOnly 簽章 Cookie 解析目前登入的 Discord Session"""
    raw = request.cookies.get(DISCORD_SESSION_COOKIE_NAME)
    payload = verify_signed_payload(raw)
    if not payload or not payload.get("uid"):
        return None
    return payload


class ClaimStartRequest(BaseModel):
    username: str
    platform: str = "uplay"


class ClaimVerifyRequest(BaseModel):
    ubi_profile_id: str


class ClaimStyleUpdateRequest(BaseModel):
    custom_title: str = ""
    name_style: str = "none"
    name_color_primary: str = ""
    name_color_secondary: str = ""
    name_color_tertiary: str = ""
    badge_style: str = "gold"
    badge_custom_color: str = ""
    badge_color_primary: str = ""
    badge_color_secondary: str = ""
    badge_color_tertiary: str = ""
    custom_titles: Optional[List[dict]] = None
    hide_system_tags: Optional[bool] = None
    hidden_system_tags: Optional[List[str]] = None


_DISCORD_LOGIN_NEXT_RE = re.compile(r"^/(report|admin/reports)(\?type=whitelist_appeal)?$")


def _sanitize_discord_login_next(raw_next: Optional[str]) -> str:
    """嚴格白名單正則過濾 OAuth2 登入後導向路徑，徹底防堵 Open Redirect。"""
    s = str(raw_next or "").strip()
    if s and _DISCORD_LOGIN_NEXT_RE.fullmatch(s):
        return s
    return "/"


@router.get("/auth/discord/login")
async def auth_discord_login(request: Request, next: Optional[str] = None):
    """導向 Discord OAuth2 授權頁（scope 僅限 identify guilds.members.read）"""
    cfg = get_discord_oauth_config()
    if not cfg.get("client_id") or not cfg.get("client_secret"):
        return RedirectResponse(url="/?discord_auth_error=not_configured", status_code=302)

    safe_next = _sanitize_discord_login_next(next)
    state = secrets.token_urlsafe(24)
    state_cookie = sign_payload({"state": state, "next": safe_next}, ttl_seconds=OAUTH_STATE_MAX_AGE_SECONDS)
    authorize_url = build_discord_authorize_url(state)
    resp = RedirectResponse(url=authorize_url, status_code=302)
    resp.set_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        value=state_cookie,
        max_age=OAUTH_STATE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_should_use_secure_cookie(request),
        path="/",
    )
    return resp


@router.get("/auth/discord/callback")
async def auth_discord_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    """Discord OAuth2 回調：驗證 state、交換 access_token、檢查單群成員資格並核發 HttpOnly Session Cookie"""
    if error:
        resp = RedirectResponse(url="/?discord_auth_error=cancelled", status_code=302)
        resp.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        return resp

    state_cookie_raw = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
    state_payload = verify_signed_payload(state_cookie_raw)
    if (
        not state_payload
        or not state
        or not hmac.compare_digest(str(state_payload.get("state", "")), str(state))
        or not _consume_oauth_state_once(str(state), float(state_payload.get("exp", 0) or 0))
    ):
        resp = RedirectResponse(url="/?discord_auth_error=invalid_state", status_code=302)
        resp.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        return resp

    if not code:
        resp = RedirectResponse(url="/?discord_auth_error=missing_code", status_code=302)
        resp.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        return resp

    cfg = get_discord_oauth_config()
    allowed_guilds: List[str] = list(cfg.get("allowed_guild_ids") or [])

    try:
        token_data = await exchange_code_for_token(code)
        access_token = str(token_data.get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError("Missing access_token")

        user_info = await fetch_discord_user(access_token)
        discord_uid = str(user_info.get("id") or "").strip()
        if not discord_uid:
            raise RuntimeError("Missing Discord user id")

        is_member, matched_guild_id, member_info = await check_allowed_guild_membership(
            access_token, allowed_guilds
        )
    except Exception as exc:
        logger.warning("Discord OAuth2 回調驗證失敗: %s", exc)
        resp = RedirectResponse(url="/?discord_auth_error=oauth_failed", status_code=302)
        resp.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        return resp

    if not is_member:
        resp = RedirectResponse(url="/?discord_auth_error=not_guild_member", status_code=302)
        resp.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        resp.delete_cookie(DISCORD_SESSION_COOKIE_NAME, path="/")
        return resp

    client = get_ubi_client()
    await client.cache_db.upsert_discord_user(
        discord_user_id=discord_uid,
        username=str(user_info.get("username") or ""),
        global_name=str(user_info.get("global_name") or ""),
        avatar=str(user_info.get("avatar") or ""),
        guild_id=matched_guild_id,
        guild_nickname=str((member_info or {}).get("nick") or ""),
    )

    session_token = sign_payload(
        {"uid": discord_uid, "gid": matched_guild_id},
        ttl_seconds=SESSION_MAX_AGE_SECONDS,
    )
    safe_next = _sanitize_discord_login_next(state_payload.get("next"))
    redirect_sep = "&" if "?" in safe_next else "?"
    resp = RedirectResponse(url=f"{safe_next}{redirect_sep}discord_auth=ok", status_code=302)
    resp.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
    resp.set_cookie(
        key=DISCORD_SESSION_COOKIE_NAME,
        value=session_token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_should_use_secure_cookie(request),
        path="/",
    )
    return resp


@router.post("/auth/logout")
async def auth_discord_logout():
    """登出 Discord Session"""
    resp = JSONResponse({"status": "ok"})
    resp.delete_cookie(DISCORD_SESSION_COOKIE_NAME, path="/")
    return resp


@router.get("/api/auth/me")
async def api_auth_me(request: Request):
    """取得目前 Discord 登入狀態與已認領的 Ubisoft Profile 清單"""
    discord_cfg = get_discord_oauth_config()
    verify_cfg = get_ubi_verify_config()
    oauth_configured = bool(discord_cfg.get("client_id") and discord_cfg.get("client_secret"))
    verify_configured = bool(verify_cfg.get("dev_mock_verify") or len(get_ubi_client().get_channel_providers()) > 0)
    max_profiles = int(verify_cfg.get("max_profiles_per_user", 1) or 1)

    session = _get_discord_session(request)
    if not session:
        return {
            "authenticated": False,
            "user": None,
            "claimed_profiles": [],
            "oauth_configured": oauth_configured,
            "verify_configured": verify_configured,
            "max_profiles_per_user": max_profiles,
            "verify_account_name": verify_cfg.get("account_name") or "",
        }

    client = get_ubi_client()
    uid = str(session["uid"])
    user = await client.cache_db.get_discord_user(uid)
    if not user:
        return {
            "authenticated": False,
            "user": None,
            "claimed_profiles": [],
            "oauth_configured": oauth_configured,
            "verify_configured": verify_configured,
            "max_profiles_per_user": max_profiles,
            "verify_account_name": verify_cfg.get("account_name") or "",
        }

    claimed_profiles = await client.cache_db.get_claimed_profiles_for_user(uid)
    return {
        "authenticated": True,
        "user": user,
        "claimed_profiles": claimed_profiles,
        "oauth_configured": oauth_configured,
        "verify_configured": verify_configured,
        "max_profiles_per_user": max_profiles,
        "verify_account_name": verify_cfg.get("account_name") or "",
    }


@router.post("/api/claim/start")
async def api_claim_start(request: Request, req: ClaimStartRequest):
    """鎖定欲認領的 Ubisoft Profile ID，並建立 10 分鐘好友驗證挑戰"""
    session = _get_discord_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="請先透過 Discord 社群帳號登入後再進行認領")

    client_ip = _extract_client_ip(request)
    allowed, _retry = _claim_ip_rate_limiter.check_and_consume(f"claim_start:{client_ip}", 20)
    if not allowed:
        raise HTTPException(status_code=429, detail="認領請求過於頻繁，請稍後再試")

    clean_name = (req.username or "").strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="請輸入有效的 Ubisoft ID")
    if len(clean_name) > 64:
        raise HTTPException(status_code=400, detail="Ubisoft ID 長度不可超過 64 字元")

    plat_raw = (req.platform or "uplay").strip().lower()
    if plat_raw not in ("uplay", "psn", "xbl"):
        plat_raw = "uplay"
    plat_enum = Platform(plat_raw)

    client = get_ubi_client()
    verify_cfg = get_ubi_verify_config()
    is_dev_mock = _is_local_dev_mock_allowed(request)
    max_profiles = int(verify_cfg.get("max_profiles_per_user", 1) or 1)
    resolved_username = clean_name
    resolved_platform = plat_enum.value
    pid = ""

    try:
        player_stats = await client.get_player_stats(clean_name, platform=plat_enum, mode="cache_first")
        pid = (player_stats.profile_id or "").strip()
        resolved_username = player_stats.username
        resolved_platform = player_stats.platform.value
    except PlayerNotFoundError:
        if not is_dev_mock:
            raise HTTPException(status_code=404, detail=f"找不到特工「{clean_name}」的 Ubisoft 檔案")
    except (CircuitBreakerError, CloudCredentialMaintenanceError, UbisoftAuthError, UbisoftAPIError) as exc:
        if not is_dev_mock:
            logger.warning("認領查詢 Ubisoft 檔案失敗 (%s): %s", clean_name, exc)
            raise HTTPException(status_code=503, detail="目前 Ubisoft 驗證服務暫時異常，請稍後再試")

    if not pid and is_dev_mock:
        safe_slug = re.sub(r"[^a-zA-Z0-9_-]", "_", clean_name.lower()).strip("_") or "agent"
        pid = f"dev-mock-{safe_slug}"
        resolved_username = clean_name

    if not pid:
        raise HTTPException(status_code=404, detail="無法解析該玩家的 Ubisoft Profile ID")

    existing_claim = await client.cache_db.get_claimed_profile(pid)
    if existing_claim:
        if existing_claim["discord_user_id"] == session["uid"]:
            return {
                "status": "already_claimed",
                "message": "您已綁定過此特工檔案，可直接編輯稱號與特效。",
                "claimed_profile": existing_claim,
            }
        raise HTTPException(status_code=409, detail="此 Ubisoft Profile 已被其他 Discord 帳號綁定")

    user_claimed = await client.cache_db.get_claimed_profiles_for_user(str(session["uid"]))
    if len(user_claimed) >= max_profiles:
        raise HTTPException(
            status_code=403,
            detail=f"每個 Discord 帳號最多僅能綁定 {max_profiles} 個 Ubisoft 檔案，您目前已達綁定上限",
        )

    verify_client = get_ubi_verify_client()
    try:
        verify_channel_id, verify_name = await verify_client.select_verify_channel(allow_dev_mock=is_dev_mock)
    except Exception as exc:
        logger.warning("挑選驗證通道失敗: %s", exc)
        raise HTTPException(status_code=503, detail="目前 Ubisoft 驗證服務暫時異常，請稍後再試")

    if not verify_channel_id or not verify_name:
        raise HTTPException(status_code=503, detail="目前 Ubisoft 驗證服務暫時異常，請稍後再試")

    challenge = await client.cache_db.create_claim_challenge(
        discord_user_id=str(session["uid"]),
        guild_id=str(session.get("gid") or ""),
        ubi_profile_id=pid,
        ubi_username=resolved_username,
        platform=resolved_platform,
        verify_channel_id=verify_channel_id,
        verify_account_name=verify_name,
        ttl_minutes=10,
    )

    return {
        "status": "pending",
        "challenge": challenge,
        "verify_account_name": verify_name,
        "message": (
            f"已確認特工{resolved_username}！請於10分鐘內透過 Ubisoft Connect 加驗證帳號「{verify_name}」為好友，"
            "完成後點擊「我已送出，立即驗證」。"
            "（若為 PlayStation / Xbox 玩家，請務必透過遊戲內 Ubisoft Connect 選單或 Ubisoft Connect 網頁版送出邀請，勿使用 PSN / Xbox 主機好友系統）"
        ),
    }


@router.post("/api/claim/verify")
async def api_claim_verify(request: Request, req: ClaimVerifyRequest):
    """按需查詢驗證空頭帳號的待處理好友邀請，比對成功後完成認領並拒絕邀請"""
    session = _get_discord_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="請先透過 Discord 社群帳號登入")

    client_ip = _extract_client_ip(request)
    allowed, _retry = _claim_ip_rate_limiter.check_and_consume(f"claim_verify:{client_ip}", 20)
    if not allowed:
        raise HTTPException(status_code=429, detail="驗證請求過於頻繁，請稍後再試")

    pid = (req.ubi_profile_id or "").strip()
    if not pid:
        raise HTTPException(status_code=400, detail="缺少 ubi_profile_id")

    client = get_ubi_client()
    uid = str(session["uid"])
    challenge = await client.cache_db.get_active_claim_challenge(uid, pid)
    if not challenge:
        raise HTTPException(status_code=400, detail="待驗證挑戰不存在或已超過 10 分鐘效期，請重新發起認領")

    bound_channel_id = str(challenge.get("verify_channel_id") or "").strip()
    if not bound_channel_id:
        raise HTTPException(status_code=400, detail="挑戰紀錄缺少綁定驗證通道，請重新發起認領")

    is_dev_mock = _is_local_dev_mock_allowed(request)
    verify_cfg = get_ubi_verify_config()
    max_profiles = int(verify_cfg.get("max_profiles_per_user", 1) or 1)
    user_claimed = await client.cache_db.get_claimed_profiles_for_user(uid)
    if len(user_claimed) >= max_profiles and not any(c.get("ubi_profile_id") == pid for c in user_claimed):
        raise HTTPException(
            status_code=403,
            detail=f"每個 Discord 帳號最多僅能綁定 {max_profiles} 個 Ubisoft 檔案，您目前已達綁定上限",
        )

    verify_client = get_ubi_verify_client()
    try:
        matched = await verify_client.is_friend_request_pending(
            pid, channel_id=bound_channel_id, allow_dev_mock=is_dev_mock
        )
    except Exception as exc:
        logger.warning("查詢驗證通道待處理好友清單失敗 (channel=%s): %s", bound_channel_id, exc)
        raise HTTPException(status_code=503, detail="目前 Ubisoft 驗證服務暫時異常，請稍後再試")

    if not matched:
        return {
            "status": "pending",
            "verified": False,
            "message": "尚未在驗證帳號的待處理好友邀請中偵測到您的帳號，請確認已在Ubisoft Connect送出邀請後再試。",
        }

    try:
        claimed = await client.cache_db.complete_claim_profile(
            ubi_profile_id=pid,
            ubi_username=challenge["ubi_username"],
            platform=challenge["platform"],
            discord_user_id=uid,
            guild_id=challenge["guild_id"] or str(session.get("gid") or ""),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    # 僅於該筆挑戰綁定的單一通道拒絕該好友邀請，維持 0 好友、不佔名額
    await verify_client.decline_friend_request(pid, channel_id=bound_channel_id, allow_dev_mock=is_dev_mock)

    return {
        "status": "verified",
        "verified": True,
        "claimed_profile": claimed,
        "message": f"綁定驗證成功！已綁定特工檔案{claimed['ubi_username']}。",
    }


@router.put("/api/claim/profile/{ubi_profile_id}/style")
async def api_claim_update_style(request: Request, ubi_profile_id: str, req: ClaimStyleUpdateRequest):
    """已認領本人更新自己的自訂稱號與名稱／稱號特效（含純文字防 XSS 與管理員特效白名單控管）"""
    session = _get_discord_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="請先透過 Discord 社群帳號登入")

    client = get_ubi_client()
    try:
        updated = await client.cache_db.update_claimed_profile_style(
            ubi_profile_id=ubi_profile_id,
            discord_user_id=str(session["uid"]),
            custom_title=req.custom_title,
            name_style=req.name_style,
            name_color_primary=req.name_color_primary,
            name_color_secondary=req.name_color_secondary,
            name_color_tertiary=req.name_color_tertiary,
            badge_style=req.badge_style,
            badge_custom_color=req.badge_custom_color,
            badge_color_primary=req.badge_color_primary,
            badge_color_secondary=req.badge_color_secondary,
            badge_color_tertiary=req.badge_color_tertiary,
            custom_titles=req.custom_titles,
            hide_system_tags=req.hide_system_tags,
            hidden_system_tags=req.hidden_system_tags,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        clear_share_card_cache()
        clear_audit_response_cache()
    except Exception:
        pass

    return {"status": "ok", "claimed_profile": updated}


@router.delete("/api/claim/profile/{ubi_profile_id}")
async def api_claim_unbind_profile(request: Request, ubi_profile_id: str):
    """已綁定本人解除綁定特工檔案（清除自訂稱號與特效、釋放綁定額度，含 10 分鐘防濫用冷卻；不動管理員稱號）"""
    session = _get_discord_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="請先透過 Discord 社群帳號登入")

    client = get_ubi_client()
    try:
        removed = await client.cache_db.unbind_claimed_profile(
            ubi_profile_id=ubi_profile_id,
            discord_user_id=str(session["uid"]),
            cooldown_minutes=10,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc))

    try:
        clear_share_card_cache()
        clear_audit_response_cache()
    except Exception:
        pass

    return {
        "status": "ok",
        "unbound_profile_id": removed["ubi_profile_id"],
        "message": "已解除綁定特工檔案，您自行設定的自訂稱號與特效已一併清除。",
    }


# ==============================================================================
# v2.2 後台近期活躍區間監測與白名單抽檢管理 API (/api/admin/monitoring/*)
# ==============================================================================

class MonitorTargetCreateRequest(BaseModel):
    username: str
    platform: str = "uplay"
    mode: str = "SILENT_OBSERVE"
    profile_id: Optional[str] = ""
    admin_note: Optional[str] = ""
    target_min_hours: Optional[float] = None
    target_min_days: Optional[int] = None
    target_distinct_active_days: Optional[int] = 5


class MonitorDecisionRequest(BaseModel):
    action: str  # approve_whitelist | extend_watch | reject_appeal | revoke_whitelist
    admin_note: Optional[str] = ""
    extra_hours: Optional[float] = 10.0
    extra_days: Optional[int] = 7
    cooldown_days: Optional[int] = None
    verified_date: Optional[str] = ""


@router.get("/api/admin/monitoring/targets")
async def api_admin_list_monitoring_targets(
    request: Request,
    mode: Optional[str] = None,
    status: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 200,
):
    """列出近期活躍區間監測目標（SILENT_OBSERVE 僅限 owner / senior_admin 可見）。"""
    ident = await _require_reviewer_identity(request)
    can_view_silent = ident["role"] in ("owner", "senior_admin")
    clean_mode = (mode or "").strip().upper() or None
    if clean_mode == "SILENT_OBSERVE" and not can_view_silent:
        raise HTTPException(status_code=403, detail="僅站長與高階管理員可檢視靜默觀察 (SILENT_OBSERVE) 目標。")

    client = get_ubi_client()
    targets = await client.cache_db.list_monitored_targets(
        mode=clean_mode,
        status=(status or "").strip().upper() or None,
        include_silent=can_view_silent,
        search=(q or "").strip()[:100],
        limit=limit,
    )
    needs_review_count = await client.cache_db.count_needs_review_targets(include_silent=can_view_silent)
    return {
        "role": ident["role"],
        "actor": ident["actor"],
        "signature_name": ident["signature_name"],
        "targets": targets,
        "needs_review_count": needs_review_count,
        "total": len(targets),
    }


@router.post("/api/admin/monitoring/targets")
async def api_admin_create_monitoring_target(request: Request, req: MonitorTargetCreateRequest):
    """手動新增監測目標並鎖定 T0（僅限 owner / senior_admin，含本機回環 INTERNAL_ADMIN_TOKEN）。"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅站長與高階管理員可新增監測目標！")

    username = (req.username or "").strip()
    if not username:
        raise HTTPException(status_code=400, detail="請輸入目標特工名稱。")

    platform_str = (req.platform or "uplay").strip().lower()
    if platform_str not in ("uplay", "psn", "xbl"):
        raise HTTPException(status_code=400, detail="無效的平台參數，僅支援 uplay / psn / xbl。")

    mode_str = (req.mode or "SILENT_OBSERVE").strip().upper()
    if mode_str not in ("SILENT_OBSERVE", "APPEAL_WATCH", "WHITELIST_SPOTCHECK"):
        raise HTTPException(status_code=400, detail="無效的監測模式。")

    client = get_ubi_client()
    known_pid = (req.profile_id or "").strip() or None

    # 1. 先於 DB 交易外執行靜默查詢取得 T0 基準（絕不觸碰公開快取；失敗回 503 不落庫）
    try:
        stats = await client.fetch_player_stats_silent(
            username=username,
            platform=Platform(platform_str),
            profile_id=known_pid,
        )
    except PlayerNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"查無此特工 ({username} / {platform_str}): {exc}")
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"目前無法向 Ubisoft 取得 T0 基準數據，請稍後再試 ({type(exc).__name__})。",
            headers={"Retry-After": "60"},
        )

    # 2. 單一 BEGIN IMMEDIATE 交易寫入 t0_lock 與 monitored_targets（撞唯一索引轉 409）
    try:
        created = await client.cache_db.create_monitored_target_atomic(
            player=stats,
            mode=mode_str,
            enrolled_by=ident["signature_name"],
            admin_note=(req.admin_note or "").strip(),
            target_min_hours=req.target_min_hours,
            target_min_days=req.target_min_days,
            target_distinct_active_days=req.target_distinct_active_days or 5,
        )
    except sqlite3.IntegrityError:
        raise HTTPException(
            status_code=409,
            detail=f"特工 {stats.username} ({platform_str}) 已存在進行中的監測任務。",
        )

    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action="enroll_monitor_target",
        target_username=stats.username,
        target_profile_id=stats.profile_id,
        summary=f"鎖定監測目標 #{created['target_id']}（模式：{mode_str}，T0=#{created['t0_snapshot_id']}）",
    )
    return {
        "status": "ok",
        "message": f"已鎖定 {stats.username} ({platform_str}) 的 T0 基準並加入監測佇列。",
        "target": created,
    }


@router.get("/api/admin/monitoring/targets/{target_id}/snapshots")
async def api_admin_get_monitoring_target_snapshots(request: Request, target_id: int):
    """查看單一監測目標之完整快照時間線與累積 Delta（含 prior_t0_snapshot_id 申訴前基線對照）。"""
    ident = await _require_reviewer_identity(request)
    client = get_ubi_client()
    tgt = await client.cache_db.get_monitored_target(target_id)
    if not tgt:
        raise HTTPException(status_code=404, detail="找不到該筆監測目標。")
    if tgt["mode"] == "SILENT_OBSERVE" and ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅站長與高階管理員可存取靜默觀察目標之快照明細。")

    t0_snap = await client.cache_db.get_snapshot_by_id(tgt["t0_snapshot_id"])
    prior_t0_snap = (
        await client.cache_db.get_snapshot_by_id(tgt["prior_t0_snapshot_id"])
        if tgt.get("prior_t0_snapshot_id") is not None
        else None
    )
    snapshots = await client.cache_db.get_snapshots_for_monitoring(
        profile_id=tgt["profile_id"],
        from_snapshot_id=tgt["t0_snapshot_id"],
    )
    return {
        "target": tgt,
        "t0_snapshot": t0_snap,
        "prior_t0_snapshot": prior_t0_snap,
        "snapshots": snapshots,
    }


@router.post("/api/admin/monitoring/targets/{target_id}/decision")
async def api_admin_monitoring_decision(
    request: Request,
    target_id: int,
    req: MonitorDecisionRequest,
):
    """人工審核決策（僅限 owner / senior_admin）：approve_whitelist / extend_watch / reject_appeal / revoke_whitelist。"""
    ident = await _require_reviewer_identity(request)
    if ident["role"] not in ("owner", "senior_admin"):
        raise HTTPException(status_code=403, detail="僅站長與高階管理員可執行監測目標審核決策！")

    action = (req.action or "").strip().lower()
    if action not in ("approve_whitelist", "extend_watch", "reject_appeal", "revoke_whitelist"):
        raise HTTPException(
            status_code=400,
            detail="無效的決策動作，僅支援 approve_whitelist / extend_watch / reject_appeal / revoke_whitelist。",
        )

    client = get_ubi_client()
    tgt = await client.cache_db.get_monitored_target(target_id)
    if not tgt:
        raise HTTPException(status_code=404, detail="找不到該筆監測目標。")

    note = (req.admin_note or "").strip()
    if action == "approve_whitelist":
        verified_date = _resolve_verified_date(req.verified_date)
        updated = await client.cache_db.decide_approve_whitelist(
            target_id=target_id,
            actor=ident["actor"],
            signature_name=ident["signature_name"],
            admin_note=note,
            verified_date=verified_date,
        )
        clear_share_card_cache()
        clear_audit_response_cache()
        msg = f"已核准 {tgt['username']} 進入認證白名單並啟動背景靜默抽檢。"
    elif action == "extend_watch":
        updated = await client.cache_db.decide_extend_watch(
            target_id=target_id,
            extra_hours=float(req.extra_hours if req.extra_hours is not None else 10.0),
            extra_days=int(req.extra_days if req.extra_days is not None else 7),
            actor=ident["actor"],
            admin_note=note,
        )
        msg = f"已延長 {tgt['username']} 的觀察週期並恢復 ACTIVE 追蹤。"
    elif action == "reject_appeal":
        updated = await client.cache_db.decide_reject_appeal(
            target_id=target_id,
            actor=ident["actor"],
            admin_note=note,
            cooldown_days=req.cooldown_days,
        )
        msg = f"已駁回 {tgt['username']} 的白名單申訴並設定冷卻期。"
    else:  # revoke_whitelist
        updated = await client.cache_db.decide_revoke_whitelist(
            target_id=target_id,
            actor=ident["actor"],
            admin_note=note,
            cooldown_days=req.cooldown_days,
        )
        clear_share_card_cache()
        clear_audit_response_cache()
        msg = f"已撤銷 {tgt['username']} 的認證白名單資格並關閉抽檢任務。"

    await client.cache_db.append_admin_audit_log(
        actor_signature=ident["signature_name"],
        actor_role=ident["role"],
        action=f"monitor_{action}",
        target_username=tgt["username"],
        target_profile_id=tgt["profile_id"],
        summary=f"監測目標 #{target_id} 執行 {action}" + (f"：{note[:120]}" if note else ""),
    )
    return {
        "status": "ok",
        "action": action,
        "message": msg,
        "target": updated,
    }
