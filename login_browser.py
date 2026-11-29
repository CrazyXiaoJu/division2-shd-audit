"""
本機官方登入獨立啟動器 (login_browser.py)
雙擊此檔案或於終端執行: python login_browser.py
直接在 Windows 桌面上彈出官方 Chromium 視窗完成驗證，抓取 Ticket 後自動關閉
"""

import sys
import time
from pathlib import Path

# 將當前目錄加入 path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.core.browser_auth import get_browser_auth_manager

def main():
    print("=" * 60)
    print("【SHD-Audit】正在啟動 Ubisoft Connect 官方登入視窗...")
    print("請於即將彈出的 Chromium 視窗中輸入帳密完成驗證")
    print("=" * 60)

    auth_mgr = get_browser_auth_manager()
    # 直接以同步模式運行
    auth_mgr._run_sync_playwright_flow(
        login_url="https://connect.ubisoft.com/",
        is_refresh=False,
    )

    status = auth_mgr.get_status()
    if status["is_authenticated"]:
        print("\n 驗證成功！憑證已成功保存至 data/local_session.json")
        print(f"剩餘有效時間: {status['remaining_seconds'] // 3600} 小時")
        print("您現在可以返回網頁 http://127.0.0.1:8000 開始查詢真實特工戰績！")
    else:
        print(f"\n⚠️ 驗證未完成: {status.get('last_error') or '使用者關閉了視窗'}")

    input("\n按 Enter 鍵關閉此視窗...")

if __name__ == "__main__":
    main()
