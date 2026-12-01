"""
FastAPI 應用程式主入口 (web/app.py)
《全境封鎖 2》特工數據稽核網頁工具 (SHD-Audit Web)
"""

import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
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
logger = logging.getLogger("shd_audit.web")


async def _background_session_renewer(client) -> None:
    """
    極輕量背景主動續票排程（預設每 25 分鐘檢查一次）：
    針對所有已啟用通道（acc_1_jp / acc_2_tw）各自獨立檢查：
    只要存有 rememberMeTicket 且距離到期不到 35 分鐘（或已過期），
    即透過該通道專屬代理與狀態檔執行單次 rm_v1 滾動換票；單次失敗即停手，絕不無限重試。
    """
    interval_sec = max(60, int(os.getenv("SESSION_RENEW_CHECK_INTERVAL_SECONDS", "1500")))
    proactive_window_sec = int(os.getenv("SESSION_RENEW_PROACTIVE_SECONDS", "2100"))
    try:
        await asyncio.sleep(5)
        while True:
            try:
                providers = client.get_channel_providers()
                for prov in providers:
                    ch_name = prov.channel_name
                    try:
                        st = prov.get_channel_status()
                        has_rm = bool(st.get("has_remember_me"))
                        is_valid = bool(st.get("ready"))
                        rem_sec = int(st.get("remaining_seconds", 0))
                        if has_rm and (not is_valid or rem_sec < proactive_window_sec):
                            logger.info(
                                "背景排程偵測通道 [%s] 憑證剩餘 %s 秒 (< %s 秒) 且具備 rememberMeTicket，執行單次 rm_v1 主動滾動續票...",
                                ch_name,
                                rem_sec,
                                proactive_window_sec,
                            )
                            res = await prov.renew_via_remember_me()
                            if res:
                                logger.info("背景排程通道 [%s] 主動續票成功。", ch_name)
                                get_owner_alert_notifier().reset_channel_degraded_state(ch_name)
                            else:
                                logger.warning("背景排程通道 [%s] 主動續票失敗，已停止重試。", ch_name)
                                if len(providers) > 1:
                                    await get_owner_alert_notifier().notify_channel_degraded(
                                        channel_name=ch_name,
                                        consecutive_failures=1,
                                        reason="背景 25 分鐘排程 rm_v1 主動續票失敗",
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    """應用程式生命週期管理"""
    logger.info("正在啟動 SHD-Audit Web 服務...")
    # 預熱 Scorer 與 Ubi Client
    get_scorer()
    client = get_ubi_client()
    await client.cache_db.init_db()
    renew_task = asyncio.create_task(_background_session_renewer(client))
    logger.info("SHD-Audit Web 核心模組就緒，伺服器已啟動（已啟用每 25 分鐘主動續票排程）。")

    yield

    logger.info("正在關閉 SHD-Audit Web 服務與釋放連線資源...")
    renew_task.cancel()
    try:
        await renew_task
    except asyncio.CancelledError:
        pass
    await client.close()


app = FastAPI(
    title="《全境封鎖 2》特工數據稽核系統 (SHD-Audit Web)",
    description="The Division 2 Agent Telemetry & Anomaly Audit Tool",
    version="2.0.0",
    lifespan=lifespan,
)

# 跨來源資源共享 (CORS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# 標準安全 HTTP 標頭中介軟體
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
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
