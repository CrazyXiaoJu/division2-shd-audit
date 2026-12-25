"""
FastAPI 應用程式主入口 (web/app.py)
《全境封鎖 2》特工數據稽核網頁工具 (SHD-Audit Web)
"""

import asyncio
import logging
import os
import random
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

from src.core.alerts import get_owner_alert_notifier
from src.core.browser_auth import get_browser_auth_manager
from src.core.scoring import get_scorer
from src.core.ubi_client import get_ubi_client
from web.routes import router

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# HTTPX 的 INFO 請求紀錄包含完整網址，Webhook 路徑含有密鑰。
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("shd_audit.web")


async def _background_session_renewer(client) -> None:
    """
    兩層全自動背景續期排程：
    1. 每日錯開滑動續期（全部已啟用通道）：每條通道間隔 12 分鐘 + 隨機抖動，強制透過專屬出口執行 rm_v1 滾動續期；
       若失敗且 .env 備有帳密／TOTP_SECRET，自動切入第 2 層純 HTTP Basic + pyotp 2FA 補登。
    2. 例行主動續票（預設每 25 分鐘檢查一次）：若距離到期不足 35 分鐘亦會執行兩層續期。
    3. 任一通道連續失敗 2 次即標記為 PAUSED 停止重試，並發送 Discord Webhook 即時警報。
    """
    interval_sec = max(60, int(os.getenv("SESSION_RENEW_CHECK_INTERVAL_SECONDS", "1500")))
    proactive_window_sec = int(os.getenv("SESSION_RENEW_PROACTIVE_SECONDS", "2100"))
    stagger_step_sec = int(os.getenv("SESSION_DAILY_STAGGER_SECONDS", "720"))
    tw_tz = timezone(timedelta(hours=8))
    daily_next_run_mono: dict[str, float] = {}

    try:
        await asyncio.sleep(5)
        while True:
            try:
                now_tw = datetime.now(tw_tz)
                today_str = now_tw.strftime("%Y-%m-%d")
                now_mono = asyncio.get_running_loop().time()
                providers = client.get_channel_providers()

                for idx, prov in enumerate(providers):
                    ch_name = prov.channel_name
                    if client.is_channel_paused(ch_name):
                        continue
                    try:
                        # 每日錯開排程：首次看見今日尚未執行每日滑動續期時，排定 idx * 12min + 隨機抖動
                        last_slide_date = ""
                        try:
                            last_slide_date = (await client.cache_db.get_kv(f"channel_daily_slide_date:{ch_name}")) or ""
                        except Exception:
                            last_slide_date = ""

                        due_daily = False
                        if last_slide_date != today_str:
                            if ch_name not in daily_next_run_mono:
                                jitter = random.uniform(0.0, 120.0)
                                daily_next_run_mono[ch_name] = now_mono + (idx * stagger_step_sec) + jitter
                            if now_mono >= daily_next_run_mono[ch_name]:
                                due_daily = True

                        st = prov.get_channel_status()
                        has_rm = bool(st.get("has_remember_me"))
                        is_valid = bool(st.get("ready"))
                        rem_sec = int(st.get("remaining_seconds", 0))
                        due_proactive = has_rm and (not is_valid or rem_sec < proactive_window_sec)

                        if due_daily or due_proactive:
                            logger.info(
                                "背景排程執行通道 [%s] 兩層續期（原因=%s, 剩餘=%ss）...",
                                ch_name,
                                "每日錯開滑動續期" if due_daily else "臨期主動續票",
                                rem_sec,
                            )
                            ok = await client.renew_channel_two_layer(prov, force=due_daily)
                            if ok:
                                logger.info("背景排程通道 [%s] 續期成功。", ch_name)
                                get_owner_alert_notifier().reset_channel_degraded_state(ch_name)
                                if due_daily:
                                    daily_next_run_mono.pop(ch_name, None)
                                    try:
                                        await client.cache_db.set_kv(f"channel_daily_slide_date:{ch_name}", today_str)
                                    except Exception:
                                        pass
                            else:
                                logger.warning("背景排程通道 [%s] 兩層續期失敗。", ch_name)
                                if due_daily:
                                    daily_next_run_mono[ch_name] = now_mono + 3600
                                if len(providers) > 1 and not client.is_channel_paused(ch_name):
                                    await get_owner_alert_notifier().notify_channel_degraded(
                                        channel_name=ch_name,
                                        consecutive_failures=1,
                                        reason="背景排程兩層續期失敗（第 1 次）",
                                    )
                    except asyncio.CancelledError:
                        raise
                    except Exception as ch_exc:
                        logger.warning("背景主動續票通道 [%s] 發生例外: %s", ch_name, ch_exc)

                if client.is_any_channel_ready():
                    get_owner_alert_notifier().reset_credential_outage_state()
                else:
                    await get_owner_alert_notifier().notify_credential_outage(
                        "所有憑證通道皆已失效或背景 rm_v1 主動續票失敗，網站已進入維護模式。"
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("背景主動續票檢查發生例外: %s", exc)
                await get_owner_alert_notifier().notify_credential_outage(
                    f"背景主動續票排程發生例外: {exc}"
                )
            await asyncio.sleep(interval_sec)
    except asyncio.CancelledError:
        return


async def _background_weekly_health_reporter(client) -> None:
    """
    每週一上午 09:00 (UTC+8) 自動發送一次 Discord 系統健康簡報。
    使用 SQLite system_kv 紀錄已發送之 ISO 週次（例如 2026-W49），防止服務重啟重複發送。
    """
    tw_tz = timezone(timedelta(hours=8))
    try:
        await asyncio.sleep(20)
        while True:
            try:
                now_tw = datetime.now(tw_tz)
                # 每日執行一次 30 天陳年純玩家快取清理 + PRAGMA optimize（不動業務資料）
                today_str = now_tw.strftime("%Y-%m-%d")
                last_prune = await client.cache_db.get_kv("player_cache_last_prune_date")
                if last_prune != today_str:
                    pruned = await client.cache_db.prune_stale_player_cache(max_age_days=30)
                    await client.cache_db.set_kv("player_cache_last_prune_date", today_str)
                    if pruned > 0:
                        logger.info("已清理 %d 筆超過 30 天未更新之純玩家快取列並完成 PRAGMA optimize。", pruned)

                # 週一 (weekday == 0) 且 09:00–09:15 視窗內檢查是否尚未發送本週週報
                if now_tw.weekday() == 0 and now_tw.hour == 9 and now_tw.minute < 15:
                    iso_year, iso_week, _ = now_tw.isocalendar()
                    week_key = f"{iso_year}-W{iso_week:02d}"
                    last_sent = await client.cache_db.get_kv("weekly_health_report_last_week")
                    if last_sent != week_key:
                        notifier = get_owner_alert_notifier()
                        if notifier.is_configured:
                            from web.routes import build_weekly_health_summary
                            summary = await build_weekly_health_summary(client)
                            res = await notifier.send_weekly_health_report(summary=summary, is_test=False)
                            if res.get("sent"):
                                await client.cache_db.set_kv("weekly_health_report_last_week", week_key)
                                logger.info("每週系統健康簡報已發送完成（週次 %s）。", week_key)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("每週系統健康簡報排程檢查發生例外: %s", exc)
            await asyncio.sleep(60)
    except asyncio.CancelledError:
        return


@asynccontextmanager
async def lifespan(app: FastAPI):
    """應用程式生命週期管理"""
    from src.core.bg_poller import run_bg_poller_loop

    logger.info("正在啟動 SHD-Audit Web 服務...")
    # 預熱 Scorer 與 Ubi Client
    get_scorer()
    client = get_ubi_client()
    await client.cache_db.init_db()
    bg_stop_event = asyncio.Event()
    renew_task = asyncio.create_task(_background_session_renewer(client))
    weekly_task = asyncio.create_task(_background_weekly_health_reporter(client))
    poller_task = asyncio.create_task(run_bg_poller_loop(client, bg_stop_event))
    logger.info("SHD-Audit Web 核心模組就緒，伺服器已啟動（已啟用每 25 分鐘主動續票、每週一 09:00 健康簡報與低優先序監測排程）。")

    yield

    logger.info("正在關閉 SHD-Audit Web 服務與釋放連線資源...")
    bg_stop_event.set()
    try:
        await asyncio.wait_for(poller_task, timeout=8.0)
    except asyncio.TimeoutError:
        poller_task.cancel()
        try:
            await poller_task
        except asyncio.CancelledError:
            pass
    except asyncio.CancelledError:
        pass

    renew_task.cancel()
    weekly_task.cancel()
    for task in (renew_task, weekly_task):
        try:
            await task
        except asyncio.CancelledError:
            pass
    await client.close()


app = FastAPI(
    title="《全境封鎖 2》特工數據稽核系統 (SHD-Audit Web)",
    description="The Division 2 Agent Telemetry & Anomaly Audit Tool",
    version="2.3.0",
    lifespan=lifespan,
)

# 跨來源資源共享 (CORS)：嚴格限制允許來源，避免 allow_origins=["*"] 與 allow_credentials=True 衝突
from src.config import get_public_base_url

_cors_origins = {
    get_public_base_url(),
    "https://shd-audit1.com",
    "https://www.shd-audit1.com",
    "http://localhost",
    "http://127.0.0.1",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
}
_extra_cors = os.getenv("CORS_ALLOWED_ORIGINS", "").strip()
if _extra_cors:
    for _o in _extra_cors.split(","):
        if _o.strip():
            _cors_origins.add(_o.strip().rstrip("/"))

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(_cors_origins),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


# 標準安全 HTTP 標頭中介軟體
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.url.path.startswith("/static/") and response.status_code == 200:
        if "v" in request.query_params:
            response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        else:
            response.headers.setdefault("Cache-Control", "public, max-age=3600")
    return response

# 掛載靜態資源目錄（SHD 鳳凰徽章與 Favicon）
_STATIC_DIR = Path(__file__).resolve().parent / "static"
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# 掛載路由
app.include_router(router)


def run_web(host: str = "127.0.0.1", port: int = 8000, reload: bool = False):
    """啟動 Web 服務 (嚴格綁定 127.0.0.1 保障安全性)"""
    uvicorn.run("web.app:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    host = os.getenv("WEB_HOST", "127.0.0.1")
    port = int(os.getenv("WEB_PORT", "8000"))
    run_web(host=host, port=port, reload=False)
