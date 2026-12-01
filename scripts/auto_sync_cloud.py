"""
Windows 開機與定時自動同步腳本 (scripts/auto_sync_cloud.py)
從本機 Ubisoft Connect 快取或 local_session.json 擷取有效 Ticket，
經 Ubisoft API 驗證尚未過期後，自動推送至 Oracle Cloud 雲端主機 (/api/admin/sync-session)。
"""

from datetime import datetime, timezone
import logging
from pathlib import Path
import sys

import httpx

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

# 確保工作目錄固定為 shd-audit，正確載入 .env 與 data/
import os
os.chdir(APP_ROOT)

from dotenv import load_dotenv
load_dotenv(APP_ROOT / ".env", override=True)

from src.config import get_admin_sync_key, get_cloud_sync_url
from src.core.browser_auth import BrowserAuthManager

LOG_DIR = APP_ROOT / "data"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "auto_sync.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("shd_audit.auto_sync")


def _verify_ticket_with_ubisoft(ticket: str, session_id: str, app_id: str) -> bool:
    """向 Ubisoft Profiles 端點輕量驗證該 Ticket 是否仍有效（避免把已過期的舊票推上雲端）"""
    headers = {
        "Authorization": f"Ubi_v1 t={ticket}",
        "Ubi-AppId": app_id or "f35adcb5-1911-440c-b1c9-48fdc1701c68",
        "User-Agent": "SHD-Audit-Bot/2.0 (Division 2 AutoSync)",
        "Accept": "application/json",
    }
    if session_id:
        headers["Ubi-SessionId"] = session_id

    try:
        resp = httpx.get(
            "https://public-ubiservices.ubi.com/v3/profiles",
            params={"namesOnPlatform": "Ubisoft", "platformType": "uplay"},
            headers=headers,
            timeout=10.0,
        )
        if resp.status_code == 200:
            return True
        logger.warning("本機 Ticket 驗證未通過 (HTTP %s): %s", resp.status_code, resp.text[:160])
        return False
    except Exception as exc:
        logger.warning("驗證本機 Ticket 時發生連線異常: %s", exc)
        return False


def main() -> int:
    cloud_url = get_cloud_sync_url()
    admin_key = get_admin_sync_key()
    if not cloud_url or not admin_key:
        logger.error("未設定 CLOUD_SYNC_URL 或 ADMIN_SYNC_KEY，請先檢查 .env")
        return 1

    mgr = BrowserAuthManager()

    # 1. 優先檢查現有 local_session.json 是否已具 Ubisoft 有效 Ticket（避免被舊版桌面快取覆蓋）
    session = mgr.get_session_data()
    valid_existing = False
    if session and session.get("ticket"):
        valid_existing = _verify_ticket_with_ubisoft(
            session["ticket"],
            session.get("session_id", ""),
            session.get("ubi_app_id", ""),
        )

    # 2. 僅在現有憑證缺失或已過期時，嘗試從本機桌面版 Ubisoft Connect 快取擷取最新 Ticket
    if not valid_existing:
        try:
            synced_launcher = mgr.try_sync_from_launcher()
            if synced_launcher:
                logger.info("已從本機 Ubisoft Connect 桌面版擷取到最新快取憑證。")
                session = mgr.get_session_data()
        except Exception as exc:
            logger.warning("讀取本機 Ubisoft Connect 快取時略過異常: %s", exc)

    if not session or not session.get("ticket"):
        logger.warning("本機尚無可用 Ticket，請開啟 Ubisoft Connect 或於 /auth 登入一次。")
        return 2

    ticket = session["ticket"]
    session_id = session.get("session_id", "")
    app_id = session.get("ubi_app_id", "")

    # 3. 確認最終要推送的 Ticket 尚未於 Ubisoft 端過期
    if not valid_existing and not _verify_ticket_with_ubisoft(ticket, session_id, app_id):
        logger.warning(
            "本機 Ticket 已於 Ubisoft 端過期（略過推送，避免覆蓋雲端狀態）。"
            "請開啟一次 Ubisoft Connect 客戶端或於本機 /auth 登入更新。"
        )
        return 3

    # 3. 推送至 Oracle 雲端
    res = mgr.push_session_to_cloud_sync()
    if res and res.get("status") == "ok":
        logger.info("成功將有效 Ticket 同步至 Oracle 雲端 (%s)！", cloud_url)
        return 0

    logger.error("推送至 Oracle 雲端失敗，請確認網路與雲端主機狀態。")
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
