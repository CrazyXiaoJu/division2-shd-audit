"""
SHD-Audit 上線前唯讀檢查腳本 (scripts/preflight_check.py)

嚴格規範：
- 100% 唯讀：絕不修改任何資料庫、設定檔或環境變數。
- 絕不印出任何環境變數值、Token、密碼、Cookie 或 Webhook URL（僅回報「已設定 / 未設定」）。
- 檢查項目：
  1. 關鍵環境變數存在與否
  2. CORS / Cookie 安全設定（PUBLIC_BASE_URL、DEPLOY_MODE、CORS_ALLOWED_ORIGINS）
  3. SQLite DB 檔案權限與 WAL 模式（若檔案存在）
  4. 靜態檔語法檢查（node --check）與版本雜湊摘要
  5. 核心模組檔案（src/core/scoring.py 等）雜湊與 Git 異動警告
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent

KEY_ENV_VARS = (
    "DEPLOY_MODE",
    "PUBLIC_BASE_URL",
    "ADMIN_PASSWORD",
    "SESSION_SECRET",
    "DISCORD_CLIENT_ID",
    "DISCORD_CLIENT_SECRET",
    "OWNER_ALERT_WEBHOOK_URL",
    "CORS_ALLOWED_ORIGINS",
    "MOCK_MODE",
)

REDLINE_FILES = (
    "src/core/scoring.py",
    "src/core/score_meta.py",
)

STATIC_JS_FILES = (
    "web/static/i18n.js",
    "web/static/sw.js",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_env_presence() -> Dict[str, Any]:
    """僅檢查關鍵環境變數是否存在且非空白，絕不回傳或列印實際值。"""
    status: Dict[str, str] = {}
    warnings: List[str] = []
    for name in KEY_ENV_VARS:
        val = os.getenv(name)
        is_set = bool(val and val.strip())
        status[name] = "SET" if is_set else "UNSET"

    deploy_mode = (os.getenv("DEPLOY_MODE") or "").strip().lower()
    if deploy_mode == "cloud":
        for req in ("PUBLIC_BASE_URL", "SESSION_SECRET"):
            if status.get(req) != "SET":
                warnings.append(f"DEPLOY_MODE=cloud 但 {req} 尚未設定")
    if (os.getenv("MOCK_MODE") or "").strip().lower() in ("1", "true", "yes"):
        if deploy_mode == "cloud":
            warnings.append("MOCK_MODE 已開啟且 DEPLOY_MODE=cloud，上線前請確認是否為預期設定")

    return {"vars": status, "warnings": warnings}


def check_cors_and_cookie() -> Dict[str, Any]:
    warnings: List[str] = []
    pub_url = (os.getenv("PUBLIC_BASE_URL") or "").strip()
    is_https = pub_url.lower().startswith("https://")
    extra_cors = (os.getenv("CORS_ALLOWED_ORIGINS") or "").strip()
    has_wildcard = "*" in [o.strip() for o in extra_cors.split(",") if o.strip()]

    if has_wildcard:
        warnings.append("CORS_ALLOWED_ORIGINS 含萬用字元 '*'，與 allow_credentials=True 不相容")
    if pub_url and not is_https and "localhost" not in pub_url and "127.0.0.1" not in pub_url:
        warnings.append("PUBLIC_BASE_URL 非 HTTPS，Secure Cookie 可能無法正確套用")

    return {
        "public_base_url_configured": bool(pub_url),
        "public_base_url_is_https": is_https,
        "cors_extra_configured": bool(extra_cors),
        "cors_has_wildcard": has_wildcard,
        "warnings": warnings,
    }


def check_sqlite_db(db_path: Path) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "path": str(db_path),
        "exists": db_path.exists(),
        "size_bytes": 0,
        "wal_exists": False,
        "wal_size_bytes": 0,
        "journal_mode": None,
        "world_readable_or_writable": None,
        "warnings": [],
    }
    if not db_path.exists():
        result["warnings"].append(f"SQLite 資料庫檔案不存在：{db_path}（若為全新環境或本機未初始化可忽略）")
        return result

    st = db_path.stat()
    result["size_bytes"] = int(st.st_size)
    if os.name != "nt":
        mode = stat.S_IMODE(st.st_mode)
        result["octal_mode"] = oct(mode)
        world_perm = bool(mode & (stat.S_IROTH | stat.S_IWOTH))
        result["world_readable_or_writable"] = world_perm
        if world_perm:
            result["warnings"].append(f"DB 權限過寬 ({oct(mode)})，建議改為 0640 或 0600")

    wal_path = Path(f"{db_path}-wal")
    if wal_path.exists():
        result["wal_exists"] = True
        result["wal_size_bytes"] = int(wal_path.stat().st_size)

    try:
        uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            row = conn.execute("PRAGMA journal_mode;").fetchone()
            jmode = str(row[0]).lower() if row and row[0] else ""
            result["journal_mode"] = jmode
            if jmode != "wal":
                result["warnings"].append(f"SQLite journal_mode 為 '{jmode}'（建議為 'wal'）")
        finally:
            conn.close()
    except Exception as exc:
        result["warnings"].append(f"唯讀開啟 DB 失敗：{exc}")

    return result


def check_static_assets(root_dir: Path = ROOT_DIR) -> Dict[str, Any]:
    node_bin = shutil.which("node")
    assets: Dict[str, Any] = {}
    warnings: List[str] = []

    for rel in STATIC_JS_FILES:
        fpath = root_dir / rel
        if not fpath.exists():
            assets[rel] = {"exists": False, "sha256_10": None, "node_check": "MISSING"}
            warnings.append(f"靜態檔案遺失：{rel}")
            continue
        digest10 = _sha256_file(fpath)[:10]
        syntax_status = "SKIPPED_NO_NODE"
        if node_bin:
            proc = subprocess.run(
                [node_bin, "--check", str(fpath)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0:
                syntax_status = "OK"
            else:
                syntax_status = "FAIL"
                warnings.append(f"node --check 失敗：{rel} ({proc.stderr.strip()[:200]})")
        assets[rel] = {"exists": True, "sha256_10": digest10, "node_check": syntax_status}

    return {"node_available": bool(node_bin), "assets": assets, "warnings": warnings}


def check_redline_files(root_dir: Path = ROOT_DIR) -> Dict[str, Any]:
    files: Dict[str, Any] = {}
    warnings: List[str] = []

    for rel in REDLINE_FILES:
        fpath = root_dir / rel
        if not fpath.exists():
            files[rel] = {"exists": False, "sha256": None, "git_modified": None}
            continue
        digest = _sha256_file(fpath)
        git_modified: Optional[bool] = None
        if shutil.which("git"):
            proc = subprocess.run(
                ["git", "status", "--porcelain", "--", rel],
                cwd=str(root_dir),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0:
                git_modified = bool(proc.stdout.strip())
                if git_modified:
                    warnings.append(f"紅線檔案存在未提交異動：{rel}（請立即確認）")
        files[rel] = {"exists": True, "sha256": digest, "git_modified": git_modified}

    return {"files": files, "warnings": warnings}


def run_preflight(db_path: Optional[Path] = None, root_dir: Path = ROOT_DIR) -> Dict[str, Any]:
    resolved_db = db_path or Path(os.getenv("DB_PATH") or (root_dir / "data" / "shd_cache.db"))
    env_res = check_env_presence()
    cors_res = check_cors_and_cookie()
    db_res = check_sqlite_db(resolved_db)
    static_res = check_static_assets(root_dir=root_dir)
    redline_res = check_redline_files(root_dir=root_dir)

    all_warnings = (
        env_res["warnings"]
        + cors_res["warnings"]
        + db_res["warnings"]
        + static_res["warnings"]
        + redline_res["warnings"]
    )
    has_syntax_fail = any(
        meta.get("node_check") == "FAIL" for meta in static_res["assets"].values()
    )
    has_redline_dirty = any(
        bool(meta.get("git_modified")) for meta in redline_res["files"].values()
    )

    return {
        "ok": not has_syntax_fail and not has_redline_dirty and not cors_res["cors_has_wildcard"],
        "env": env_res,
        "cors_cookie": cors_res,
        "sqlite": db_res,
        "static_assets": static_res,
        "redline_files": redline_res,
        "warnings": all_warnings,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="SHD-Audit 上線前唯讀檢查腳本")
    parser.add_argument("--db-path", type=Path, default=None, help="指定 SQLite DB 路徑")
    parser.add_argument("--json", action="store_true", help="輸出 JSON 格式報告")
    args = parser.parse_args(argv)

    report = run_preflight(db_path=args.db_path)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("=== SHD-Audit Preflight Check (Read-Only) ===")
        print(f"Overall OK: {report['ok']}")
        print(f"Env Vars: {json.dumps(report['env']['vars'], ensure_ascii=False)}")
        print(f"SQLite: exists={report['sqlite']['exists']} journal_mode={report['sqlite']['journal_mode']} size={report['sqlite']['size_bytes']}B wal={report['sqlite']['wal_size_bytes']}B")
        for rel, meta in report["static_assets"]["assets"].items():
            print(f"Static {rel}: check={meta['node_check']} sha256_10={meta['sha256_10']}")
        for rel, meta in report["redline_files"]["files"].items():
            print(f"Redline {rel}: git_modified={meta['git_modified']} sha256={meta['sha256'][:16] if meta['sha256'] else None}...")
        if report["warnings"]:
            print("Warnings:")
            for w in report["warnings"]:
                print(f"  - [WARN] {w}")
        else:
            print("Warnings: none")

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
