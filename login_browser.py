"""
本機官方登入獨立啟動器 (login_browser.py)
可雙擊執行、由終端執行，或由 FastAPI Web 後端以 subprocess.Popen 獨立子行程啟動，
完全避開 Windows 上 Uvicorn asyncio 事件迴圈與 Playwright 的衝突。
"""

import argparse
from pathlib import Path
import sys
import traceback

APP_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_ROOT))

import os
os.chdir(APP_ROOT)

from dotenv import load_dotenv
load_dotenv(APP_ROOT / ".env", override=False)

from src.core.browser_auth import get_browser_auth_manager

ERROR_LOG_FILE = APP_ROOT / "data" / "browser_auth_error.txt"


def main() -> int:
    parser = argparse.ArgumentParser(description="SHD-Audit 本機 Ubisoft 官方登入取票啟動器")
    parser.add_argument("--login-url", default="https://connect.ubisoft.com/")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--non-interactive", action="store_true", help="由 Web 後端啟動時不等待按 Enter")
    args = parser.parse_args()

    ERROR_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if ERROR_LOG_FILE.exists():
        try:
            ERROR_LOG_FILE.unlink()
        except Exception:
            pass

    if not args.non_interactive:
        print("=" * 60)
        print("【SHD-Audit】正在啟動 Ubisoft Connect 官方登入視窗...")
        print("請於即將彈出的 Chromium 視窗中輸入帳密完成驗證")
        print("=" * 60)

    auth_mgr = get_browser_auth_manager()
    try:
        auth_mgr._run_sync_playwright_flow(
            login_url=args.login_url,
            is_refresh=args.refresh,
        )
    except Exception as exc:
        err_msg = f"啟動瀏覽器失敗: {exc}\n{traceback.format_exc()}"
        ERROR_LOG_FILE.write_text(err_msg, encoding="utf-8")
        if not args.non_interactive:
            print(err_msg)
        return 1

    if auth_mgr._last_error:
        ERROR_LOG_FILE.write_text(auth_mgr._last_error, encoding="utf-8")

    status = auth_mgr.get_status()
    if not args.non_interactive:
        if status["is_authenticated"]:
            print("\n✅ 驗證成功！憑證已成功保存至 data/local_session.json")
            print(f"剩餘有效時間: {status['remaining_seconds'] // 3600} 小時")
            print("您現在可以返回網頁 http://127.0.0.1:8000 開始查詢真實特工戰績！")
        else:
            print(f"\n⚠️ 驗證未完成: {status.get('last_error') or '使用者關閉了視窗'}")
        input("\n按 Enter 鍵關閉此視窗...")

    return 0 if status["is_authenticated"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
