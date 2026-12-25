"""
SHD-Audit SQLite 安全熱備份腳本 (scripts/backup_sqlite_safe.py)

特性：
- 使用 SQLite Online Backup API (sqlite3.Connection.backup)，安全支援 WAL 模式併發寫入中熱備份。
- 備份完成後立即對備份檔執行 PRAGMA integrity_check，驗證失敗即回傳非零退出碼並移除壞檔。
- 支援保留份數輪替 (--keep N)，自動清理最舊的同前綴備份檔。
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any, Dict, List, Optional


def backup_sqlite_safe(
    source_path: Path,
    dest_dir: Path,
    *,
    keep: int = 7,
    prefix: str = "shd_cache_backup",
) -> Dict[str, Any]:
    src = Path(source_path)
    dst_dir = Path(dest_dir)
    if not src.exists():
        raise FileNotFoundError(f"找不到來源 SQLite 資料庫：{src}")
    if keep < 1:
        raise ValueError("keep 參數必須 >= 1")

    dst_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    backup_file = dst_dir / f"{prefix}_{ts}.db"

    # 以唯讀 URI 連線來源庫（支援 WAL 讀取一致性快照）
    src_uri = f"file:{src.resolve().as_posix()}?mode=ro"
    src_conn = sqlite3.connect(src_uri, uri=True, timeout=30.0)
    dst_conn = sqlite3.connect(str(backup_file), timeout=30.0)
    try:
        src_conn.backup(dst_conn, pages=256, sleep=0.01)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    # 對備份檔執行 PRAGMA integrity_check
    verify_conn = sqlite3.connect(str(backup_file), timeout=15.0)
    try:
        rows = verify_conn.execute("PRAGMA integrity_check;").fetchall()
        integrity_values = [str(r[0]) for r in rows]
        integrity_ok = len(integrity_values) == 1 and integrity_values[0].lower() == "ok"
    finally:
        verify_conn.close()

    if not integrity_ok:
        try:
            backup_file.unlink(missing_ok=True)
        except Exception:
            pass
        raise RuntimeError(f"備份完整性檢查失敗：{integrity_values}")

    # 輪替清理舊備份（僅針對相同前綴之 .db 檔案）
    existing = sorted(
        dst_dir.glob(f"{prefix}_*.db"),
        key=lambda p: p.name,
        reverse=True,
    )
    removed: List[str] = []
    for old_file in existing[keep:]:
        try:
            old_file.unlink()
            removed.append(str(old_file))
        except Exception:
            pass

    return {
        "ok": True,
        "source": str(src),
        "backup_file": str(backup_file),
        "backup_size_bytes": int(backup_file.stat().st_size),
        "integrity_check": "ok",
        "kept_count": min(len(existing), keep),
        "removed_files": removed,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="SHD-Audit SQLite Online Backup 安全熱備份工具")
    parser.add_argument("--source", type=Path, required=True, help="來源 SQLite DB 路徑")
    parser.add_argument("--dest-dir", type=Path, required=True, help="備份輸出目錄")
    parser.add_argument("--keep", type=int, default=7, help="保留最新備份份數（預設 7）")
    parser.add_argument("--prefix", type=str, default="shd_cache_backup", help="備份檔名前綴")
    parser.add_argument("--json", action="store_true", help="輸出 JSON 格式報告")
    args = parser.parse_args(argv)

    try:
        res = backup_sqlite_safe(
            source_path=args.source,
            dest_dir=args.dest_dir,
            keep=args.keep,
            prefix=args.prefix,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"[ERROR] 備份失敗：{exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print("=== SHD-Audit SQLite Safe Backup ===")
        print(f"Backup File: {res['backup_file']} ({res['backup_size_bytes']} bytes)")
        print(f"Integrity Check: {res['integrity_check']}")
        print(f"Kept: {res['kept_count']} | Removed: {len(res['removed_files'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
