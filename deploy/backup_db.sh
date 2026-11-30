#!/usr/bin/env bash
# SHD-Audit Oracle Cloud SQLite WAL 安全線上熱備份腳本
# 1. 使用 SQLite Online Backup API（相容 WAL 模式，絕不鎖死服務）
# 2. 壓縮保存於 ~/shd-audit/backups/shd_audit_YYYYMMDD_HHMMSS.sqlite.gz 並自動清理超過 14 天的舊檔
# 3. 若 .env 設定 OCI_BACKUP_PAR_URL，自動透過 curl 上傳至 Oracle Always Free 20GB Object Storage

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_DIR="${APP_DIR}/backups"
LOG_FILE="${BACKUP_DIR}/backup.log"

mkdir -p "${BACKUP_DIR}"

log() {
    echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') $1" | tee -a "${LOG_FILE}"
}

# 載入 .env（僅讀取必要變數）
CACHE_DB_PATH="shd_cache.db"
OCI_BACKUP_PAR_URL=""
if [ -f "${APP_DIR}/.env" ]; then
    ENV_DB="$(grep -E '^CACHE_DB_PATH=' "${APP_DIR}/.env" | tail -n 1 | cut -d'=' -f2- | tr -d '\r' || true)"
    ENV_PAR="$(grep -E '^OCI_BACKUP_PAR_URL=' "${APP_DIR}/.env" | tail -n 1 | cut -d'=' -f2- | tr -d '\r' || true)"
    [ -n "${ENV_DB}" ] && CACHE_DB_PATH="${ENV_DB}"
    [ -n "${ENV_PAR}" ] && OCI_BACKUP_PAR_URL="${ENV_PAR}"
fi

if [[ "${CACHE_DB_PATH}" = /* ]]; then
    DB_FILE="${CACHE_DB_PATH}"
else
    DB_FILE="${APP_DIR}/${CACHE_DB_PATH}"
fi

if [ ! -f "${DB_FILE}" ]; then
    log "[WARN] 找不到資料庫檔案 ${DB_FILE}，略過本次備份。"
    exit 0
fi

TS="$(date '+%Y%m%d_%H%M%S')"
TMP_SQLITE="${BACKUP_DIR}/shd_audit_${TS}.sqlite"
FILENAME="shd_audit_${TS}.sqlite.gz"
GZ_FILE="${BACKUP_DIR}/${FILENAME}"

# 1. 執行 WAL 安全線上熱備份
if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 "${DB_FILE}" ".timeout 5000" ".backup '${TMP_SQLITE}'"
else
    PYTHON_BIN="${APP_DIR}/.venv/bin/python"
    [ -x "${PYTHON_BIN}" ] || PYTHON_BIN="python3"
    "${PYTHON_BIN}" -c "import sqlite3, sys; src=sqlite3.connect(sys.argv[1], timeout=10); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()" "${DB_FILE}" "${TMP_SQLITE}"
fi

# 2. 壓縮並刪除暫存未壓縮檔
gzip -f "${TMP_SQLITE}"
SIZE_HUMAN="$(du -h "${GZ_FILE}" | awk '{print $1}')"
log "[OK] 本機熱備份完成: ${GZ_FILE} (${SIZE_HUMAN})"

# 3. 清理超過 14 天之本機舊備份
DELETED_COUNT="$(find "${BACKUP_DIR}" -maxdepth 1 -type f -name 'shd_audit_*.sqlite.gz' -mtime +14 -print -delete | wc -l | tr -d ' ')"
if [ "${DELETED_COUNT}" -gt 0 ]; then
    log "[INFO] 已清理 ${DELETED_COUNT} 份超過 14 天的舊本機備份"
fi

# 4. 若已設定 Oracle Object Storage PAR URL，自動上傳至 20GB 免費物件儲存空間
if [ -n "${OCI_BACKUP_PAR_URL}" ]; then
    UPLOAD_URL="${OCI_BACKUP_PAR_URL%/}/${FILENAME}"
    if curl -sSf --max-time 60 -T "${GZ_FILE}" "${UPLOAD_URL}"; then
        log "[OK] 已成功上傳備份至 Oracle Object Storage (${FILENAME})"
    else
        log "[ERROR] 上傳至 Oracle Object Storage 失敗（本機備份仍保留）"
        exit 1
    fi
else
    log "[INFO] 未設定 OCI_BACKUP_PAR_URL，僅保留本機 14 天輪替備份。"
fi

# 5. 自動瘦身：清理超過 30 天的舊 query_logs（若資料表存在）並執行 PRAGMA optimize;
PYTHON_BIN="${APP_DIR}/.venv/bin/python"
[ -x "${PYTHON_BIN}" ] || PYTHON_BIN="python3"
SLIM_OUT="$("${PYTHON_BIN}" -c "
import sqlite3, sys
from datetime import datetime, timezone, timedelta
conn = sqlite3.connect(sys.argv[1], timeout=10)
cur = conn.cursor()
cur.execute(\"SELECT name FROM sqlite_master WHERE type='table' AND name='query_logs'\")
deleted = 0
if cur.fetchone():
    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    cur.execute('DELETE FROM query_logs WHERE created_at < ?', (cutoff,))
    deleted = cur.rowcount
    conn.commit()
cur.execute('PRAGMA optimize;')
conn.close()
print(f'deleted_query_logs={deleted}')
" "${DB_FILE}" 2>&1 || true)"
log "[INFO] 資料庫維護瘦身完成 (${SLIM_OUT})"
