"""
FastAPI 應用程式相容入口 (src/web/app.py，歷史相容用；正式主入口為 web/app.py)
《全境封鎖 2》特工數據稽核網頁工具 (SHD-Audit Web)
"""

import logging
import os
import sys
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from src.core.scoring import get_scorer
from src.core.ubi_client import get_ubi_client
from web.routes import router

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("shd_audit.web")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """應用程式生命週期管理"""
    logger.info("正在啟動 SHD-Audit Web 服務...")
    # 預熱 Scorer 與 Ubi Client
    get_scorer()
    client = get_ubi_client()
    await client.cache_db.init_db()
    logger.info("SHD-Audit Web 核心模組就緒，伺服器已啟動。")

    yield

    logger.info("正在關閉 SHD-Audit Web 服務與釋放連線資源...")
    await client.close()


app = FastAPI(
    title="《全境封鎖 2》特工數據稽核系統 (SHD-Audit Web)",
    description="The Division 2 Agent Telemetry & Anomaly Audit Tool",
    version="2.2.0",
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

# 掛載路由
app.include_router(router)


def run_web(host: str = "0.0.0.0", port: int = 8000, reload: bool = False):
    """啟動 Web 服務"""
    uvicorn.run("web.app:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    host = os.getenv("WEB_HOST", "0.0.0.0")
    port = int(os.getenv("WEB_PORT", "8000"))
    run_web(host=host, port=port, reload=True)
