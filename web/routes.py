"""
FastAPI 路由模組 (web/routes.py)
支援本機 (DEPLOY_MODE=local) 與 Oracle Cloud 24/7 公開免登入 (DEPLOY_MODE=cloud) 雙模式架構
"""

from collections import deque
from datetime import datetime, timezone, timedelta
import logging
import os
from pathlib import Path
import secrets
import time
from typing import Deque, Dict, List, Optional, Tuple

import aiosqlite
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import yaml

from src.analyzer.engine import AnalysisEngine
from src.config import (
    get_admin_sync_key,
    get_batch_max_ids_cloud,
    get_deploy_mode,
    get_ip_rate_limit_per_minute,
    is_cloud_mode,
)
from src.core.browser_auth import get_browser_auth_manager
from src.core.scoring import get_scorer
from src.core.ubi_client import get_ubi_client
from src.models import Platform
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
_PROCESS_START_MONOTONIC = time.monotonic()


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


def _extract_client_ip(request: Request) -> str:
    """從反向代理標頭（優先 X-Real-IP / X-Forwarded-For）或連線取得真實用戶端 IP"""
    real_ip = request.headers.get("X-Real-IP", "").strip()
    if real_ip:
        return real_ip
    xff = request.headers.get("X-Forwarded-For", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _is_admin_authorized(request: Request) -> bool:
    """常數時間比對 X-Admin-Key"""
    expected = get_admin_sync_key()
    provided = request.headers.get("X-Admin-Key", "").strip()
    if not expected or not provided:
        return False
    return secrets.compare_digest(provided, expected)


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


class BatchAuditRequest(BaseModel):
    usernames: List[str]
    platform: str = "uplay"
    mode: str = "live"


class BrowserAuthLaunchRequest(BaseModel):
    is_refresh: bool = False


class ManualTokenRequest(BaseModel):
    ticket: str
    session_id: Optional[str] = None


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


# ==============================================================================
# 健康檢查 (Health Check)
# ==============================================================================

@router.get("/health")
async def health_check():
    """Oracle Cloud 24/7 健康檢查端點：回傳運行狀態、記憶體估算、憑證狀態與快取數量"""
    auth_mgr = get_browser_auth_manager()
    auth_status = auth_mgr.get_status()
    client = get_ubi_client()
    cached_count = await client.cache_db.get_cache_count()

    cloud = is_cloud_mode()
    cred_valid = bool(auth_status.get("is_authenticated"))
    overall_status = "degraded" if (cloud and not cred_valid) else "ok"

    return {
        "status": overall_status,
        "deploy_mode": get_deploy_mode(),
        "uptime_seconds": round(time.monotonic() - _PROCESS_START_MONOTONIC, 1),
        "memory_rss_mb": _get_memory_rss_mb(),
        "credential_valid": cred_valid,
        "credential_remaining_seconds": auth_status.get("remaining_seconds", 0),
        "cached_players": cached_count,
    }


# ==============================================================================
# 頁面路由 (HTML Pages)
# ==============================================================================

def _base_page_context(request: Request, active_page: str) -> dict:
    """組裝所有 HTML 頁面的共同模板參數（含雲端雙模式與維護提示狀態）"""
    cloud = is_cloud_mode()
    auth_status = get_browser_auth_manager().get_status()
    return {
        "active_page": active_page,
        "is_cloud": cloud,
        "deploy_mode": get_deploy_mode(),
        "is_admin": _is_admin_authorized(request),
        "cloud_maintenance": cloud and not bool(auth_status.get("is_authenticated")),
        "batch_max_ids": get_batch_max_ids_cloud() if cloud else 100,
    }


@router.get("/", response_class=HTMLResponse)
async def page_index(request: Request, u: Optional[str] = None, p: Optional[str] = "uplay"):
    """單人 ID 數據稽核頁面"""
    ctx = _base_page_context(request, "single")
    ctx.update({"init_user": u, "init_platform": p})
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
    return templates.TemplateResponse(
        request=request,
        name="weights.html",
        context=_base_page_context(request, "weights"),
    )


# ==============================================================================
# 查詢 API (Audit Endpoints)
# ==============================================================================

async def _execute_single_audit(
    request: Request,
    username: str,
    platform_str: str,
    mode: str,
) -> dict:
    """單筆特工查詢共用核心：含快取命中直通、單 IP 限流與四軌道分析報告組裝"""
    clean_name = username.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="特工名稱不可為空！")

    try:
        platform_enum = Platform(platform_str.lower())
    except ValueError:
        platform_enum = Platform.UPLAY

    client = get_ubi_client()
    # 公開 API 預設直接走真實查詢與快取（僅在環境變數明確啟用 MOCK_MODE=true 時允許離線模擬測試）
    env_mock_enabled = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
    effective_mode = "mock" if (client.use_mock or env_mock_enabled) else "live"
    is_mock_request = effective_mode == "mock"

    # 先檢查是否命中 12 小時有效快取；僅在「未命中快取且非 Mock」的即時查詢才計入單 IP 每分鐘限流
    pre_cached = await client.cache_db.get_cached_player(clean_name, platform_enum)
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

    try:
        player_stats = await client.get_player_stats(
            username=clean_name,
            platform=platform_enum,
            mode=effective_mode,
        )

        is_stale_fallback = bool(
            isinstance(player_stats.raw_data, dict) and player_stats.raw_data.get("_stale_fallback")
        )
        cached = pre_cached or await client.cache_db.get_cached_player(
            clean_name, platform_enum, allow_stale=is_stale_fallback
        )
        is_cached = cached is not None
        cache_updated_at = cached[1] if cached else None
        nicknames = await client.cache_db.get_nickname_history(player_stats.profile_id)

        report = AnalysisEngine.analyze(
            player=player_stats,
            nickname_history=nicknames,
            is_cached=is_cached,
            cache_updated_at=cache_updated_at,
        )

        report_data = report.model_dump(mode="json")
        report_data["is_stale_fallback"] = is_stale_fallback
        report_data["raw_api_data"] = player_stats.raw_data or {}
        report_data["field_mappings"] = {
            "pve_playtime_hours": {"name": "PvE 遊玩時數", "source": "timeplayed / pve_time", "mapped_to": "軌道 2 (擊殺速率時數母數)"},
            "dz_playtime_hours": {"name": "暗區遊玩時數", "source": "timeplayed_darkzone", "mapped_to": "軌道 4 (暗區擊殺速率分母)"},
            "npc_kills": {"name": "NPC 總擊殺數", "source": "SumNpcKills + SumPveKills", "mapped_to": "軌道 2 (每小時擊殺速率分子)"},
            "pvp_kills": {"name": "暗區 PvP 擊殺數", "source": "SumDzKills + SumPvpKills", "mapped_to": "防誤判過濾器 1 (毒性暗區比值) / 軌道 4"},
            "dz_xp": {"name": "暗區經驗值", "source": "TotalXpDz", "mapped_to": "防誤判過濾器 1 (毒性暗區比值 DZ_XP/PVP)"},
            "headshot_kills": {"name": "爆頭擊殺數", "source": "headshotKills", "mapped_to": "防誤判過濾器 2 (爆頭倒掛比值 HSK/Total)"},
            "weapon_hits": {"name": "武器總命中數", "source": "SumHits", "mapped_to": "軌道 1 (真實爆頭命中率分母)"},
            "headshot_hits": {"name": "爆頭命中數", "source": "SumHeadShots", "mapped_to": "軌道 1 / 每小時爆頭紅線判定"},
            "shd_level": {"name": "SHD 手錶等級", "source": "LatestLevel.rankType.NormalXP", "mapped_to": "基本資料純顯示"},
            "commendation_score": {"name": "功勳總分", "source": "LatestCommendationScore", "mapped_to": "基本資料純顯示（不列入作弊評分）"},
            "headshots_per_hour": {"name": "每小時爆頭次數", "source": "SumHeadShots / TotalAbsolutePlaytime", "mapped_to": "軌道 1（<=500 正常 / 501–699 +10 / 700–999 +30 嫌疑 / >=1000 作弊紅線）"},
            "kills_per_hour": {"name": "每小時 NPC 擊殺數", "source": "(SumNpcKills+SumPveKills) / TotalAbsolutePlaytime", "mapped_to": "軌道 3（501–1000 +8 / >1000 +15）"},
            "hits_per_hour": {"name": "每小時武器命中數", "source": "SumHits / TotalAbsolutePlaytime", "mapped_to": "軌道 1 改射速偵測（>=50,000 +20，含 API 溢位排除）"},
            "critical_hits": {"name": "武器暴擊命中數 / 暴擊率", "source": "SumCriticalHits / SumHits", "mapped_to": "戰鬥分析指標"},
            "skill_kills": {"name": "技能擊殺數", "source": "SumSkillKills", "mapped_to": "戰鬥統計指標"},
            "xp_ow": {"name": "開放世界經驗 (總量 / 時均)", "source": "TotalXpOw / TotalAbsolutePlaytime", "mapped_to": "軌道 2 異常經驗速率（20萬 +10 / 50萬 +20 / 100萬 +30）"},
        }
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
    """單人特工戰績與四軌道異常稽核 API"""
    return await _execute_single_audit(request, req.username, req.platform, req.mode)


@router.post("/api/audit/batch")
async def api_audit_batch(request: Request, req: BatchAuditRequest):
    """批次特工掃描 API（cloud 模式下限制單次最多 15 個 ID）"""
    names = [u.strip() for u in req.usernames if u and u.strip()]
    if not names:
        raise HTTPException(status_code=400, detail="請提供至少一個特工 ID！")

    max_allowed = get_batch_max_ids_cloud() if is_cloud_mode() else 100
    if len(names) > max_allowed:
        raise HTTPException(
            status_code=400,
            detail=f"目前模式單次批次查詢上限為 {max_allowed} 個特工 ID（本次送出 {len(names)} 個），請分批查詢。",
        )

    results = []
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
    exp_iso = req.expiration or (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
    await client.cache_db.save_ubi_session(ticket, (req.session_id or "").strip() or "cloud-synced", exp_iso)
    await client.reset_circuit_breaker()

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
    """手動覆寫本機 Token (支援直接貼入 Ubi_v1 t=... 格式或純 ticket)"""
    _require_admin_if_cloud(request)
    ticket = req.ticket.strip()
    if ticket.startswith("Ubi_v1 t="):
        ticket = ticket[len("Ubi_v1 t="):].strip()
    elif ticket.startswith("t="):
        ticket = ticket[len("t="):].strip()

    if not ticket:
        raise HTTPException(status_code=400, detail="Ticket 不可為空！")

    session_id = (req.session_id or "").strip()
    auth_mgr = get_browser_auth_manager()
    auth_mgr.save_session(ticket=ticket, session_id=session_id)
    client = get_ubi_client()
    await client.reset_circuit_breaker()
    return {"status": "ok", "message": "已成功保存 Token，並自動解除所有熔斷冷卻！"}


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
    yaml_text = yaml.safe_dump(weights_dict, allow_unicode=True, sort_keys=False)
    return {"yaml": yaml_text, "weights": weights_dict}


@router.post("/api/weights")
async def api_update_weights(request: Request, req: WeightsUpdateRequest):
    """儲存並即時熱重載 weights.yaml（cloud 模式下需驗證 X-Admin-Key）"""
    _require_admin_if_cloud(request)
    try:
        parsed_yaml = yaml.safe_load(req.yaml)
        if not isinstance(parsed_yaml, dict):
            raise HTTPException(status_code=400, detail="YAML 結構必須為頂層字典物件！")

        scorer = get_scorer()
        scorer.update_weights(parsed_yaml)
        logger.info("weights.yaml 已透過 Web 介面成功更新並熱重載。")
        return {"status": "ok", "message": "權重已更新並即時套用！"}

    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"YAML 語法錯誤: {str(e)}")
    except Exception as e:
        logger.exception("更新權重失敗: %s", e)
        raise HTTPException(status_code=500, detail=str(e))
