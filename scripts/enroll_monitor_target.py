#!/usr/bin/env python3
"""
SHD-Audit v2.2 零號樣本／靜默觀察目標即時鎖定 CLI (scripts/enroll_monitor_target.py)
嚴格遵守：
- 讀取 .env 中的 INTERNAL_ADMIN_TOKEN 與 WEB_PORT（預設 8000）
- 僅直連 http://127.0.0.1:<PORT>/api/admin/monitoring/targets（帶 X-Internal-Admin-Token）
- 嚴禁在 CLI 內另行實例化 UbiServicesProvider 或直寫 SQLite
- 冪等設計：若目標已在監測中 (HTTP 409) 預設回傳 exit code 0
"""

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description="SHD-Audit 零號樣本／監測目標本機鎖定工具")
    parser.add_argument("username", help="目標特工名稱 (Ubisoft / PSN / XBL)")
    parser.add_argument("--platform", default="uplay", choices=["uplay", "psn", "xbl"], help="平台（預設 uplay）")
    parser.add_argument(
        "--mode",
        default="SILENT_OBSERVE",
        choices=["SILENT_OBSERVE", "APPEAL_WATCH", "WHITELIST_SPOTCHECK"],
        help="監測模式（預設 SILENT_OBSERVE）",
    )
    parser.add_argument("--profile-id", default="", help="已知 Ubisoft Profile ID（選填）")
    parser.add_argument("--note", default="", help="內部管理員備註（選填）")
    parser.add_argument("--port", type=int, default=0, help="本機 Web 埠號（預設讀 WEB_PORT 或 8000）")
    parser.add_argument("--strict", action="store_true", help="遇到 409 已存在時以非零代碼結束")
    args = parser.parse_args()

    # 載入專案根目錄 .env
    root_env = Path(__file__).resolve().parent.parent / ".env"
    if root_env.exists():
        load_dotenv(root_env)
    else:
        load_dotenv()

    token = os.getenv("INTERNAL_ADMIN_TOKEN", "").strip()
    if not token:
        print("錯誤：.env 尚未設定 INTERNAL_ADMIN_TOKEN，無法呼叫本機管理端點。", file=sys.stderr)
        return 2

    port = args.port or int(os.getenv("WEB_PORT", "8000") or "8000")
    url = f"http://127.0.0.1:{port}/api/admin/monitoring/targets"
    payload = {
        "username": args.username.strip(),
        "platform": args.platform,
        "mode": args.mode,
        "profile_id": args.profile_id.strip(),
        "admin_note": args.note.strip(),
    }

    try:
        resp = httpx.post(
            url,
            json=payload,
            headers={"X-Internal-Admin-Token": token},
            timeout=30.0,
        )
    except httpx.RequestError as exc:
        print(f"連線本機服務失敗 ({url}): {exc}", file=sys.stderr)
        return 3

    try:
        body = resp.json()
    except Exception:
        body = {"raw": resp.text}

    if resp.status_code == 200:
        tgt = body.get("target") or {}
        print(
            f"[OK] 已鎖定 T0 監測目標 #{tgt.get('target_id')}：{tgt.get('username')} ({tgt.get('platform')}) "
            f"mode={tgt.get('mode')} t0_snapshot_id={tgt.get('t0_snapshot_id')} next_poll_at={tgt.get('next_poll_at')}"
        )
        return 0

    if resp.status_code == 409:
        print(f"[SKIP] 目標 {args.username} ({args.platform}) 已存在進行中的監測任務：{body.get('detail', '')}")
        return 1 if args.strict else 0

    print(f"[ERROR] HTTP {resp.status_code}: {json.dumps(body, ensure_ascii=False)}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
