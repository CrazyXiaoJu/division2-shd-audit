#!/usr/bin/env bash
set -euo pipefail

# SHD-Audit Cloudflare R2 每日加密異地備份腳本
# 用法：
#   ./deploy/r2_backup.sh            # 執行完整熱備份、AES-256-CBC 加密並上傳至 Cloudflare R2
#   ./deploy/r2_backup.sh --dry-run  # 本機模擬打包與加密，不上傳亦不刪除遠端備份

DRY_RUN=false
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=true ;;
        -h|--help)
            echo "Usage: $0 [--dry-run]"
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown argument: $arg" >&2
            exit 2
            ;;
    esac
done

APP_DIR="${APP_DIR:-/opt/shd-audit}"
ENV_FILE="${ENV_FILE:-${APP_DIR}/.env}"
if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
fi

DB_PATH="${DB_PATH:-${CACHE_DB_PATH:-shd_cache.db}}"
if [[ "$DB_PATH" != /* ]]; then
    DB_PATH="${APP_DIR}/${DB_PATH}"
fi
R2_REMOTE="${R2_REMOTE:-r2}"
R2_BUCKET="${R2_BUCKET:-shd-audit-backups}"
R2_PREFIX="${R2_PREFIX:-daily}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
EXTRA_BACKUP_DIRS="${EXTRA_BACKUP_DIRS:-}"
R2_BACKUP_PASSPHRASE="${R2_BACKUP_PASSPHRASE:-}"
OWNER_ALERT_WEBHOOK_URL="${OWNER_ALERT_WEBHOOK_URL:-}"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_BASENAME="shd-audit-backup-${TIMESTAMP}.tar.gz.enc"
TMP_DIR="$(mktemp -d)"

send_failure_alert() {
    local reason="$1"
    if [[ -n "$OWNER_ALERT_WEBHOOK_URL" && "$DRY_RUN" == "false" ]] && command -v curl >/dev/null 2>&1; then
        local payload
        payload=$(printf '{"content":"🚨 **[SHD-Audit R2 備份失敗]** 時間(UTC): `%s`\\n原因: `%s`"}' "$TIMESTAMP" "${reason//\"/\'}")
        curl -sS -m 10 -H "Content-Type: application/json" -d "$payload" "$OWNER_ALERT_WEBHOOK_URL" >/dev/null || true
    fi
}

cleanup() {
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT
trap 'send_failure_alert "Line ${LINENO} exited with status $?"' ERR

if [[ -z "$R2_BACKUP_PASSPHRASE" ]]; then
    echo "[ERROR] R2_BACKUP_PASSPHRASE is not set." >&2
    exit 1
fi

for cmd in sqlite3 openssl tar sha256sum; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "[ERROR] Required command not found: $cmd" >&2
        exit 1
    fi
done

if [[ "$DRY_RUN" == "false" ]] && ! command -v rclone >/dev/null 2>&1; then
    echo "[ERROR] Required command not found: rclone" >&2
    exit 1
fi

STAGE_DIR="${TMP_DIR}/payload"
mkdir -p "$STAGE_DIR"

# 1. SQLite 線上熱備份（不鎖死 WAL 寫入）
if [[ -s "$DB_PATH" ]]; then
    echo "[INFO] Running SQLite hot backup: $DB_PATH"
    sqlite3 "$DB_PATH" ".backup '${STAGE_DIR}/shd_cache.db'"
else
    echo "[ERROR] Database missing or empty: $DB_PATH" >&2
    send_failure_alert "Database missing or empty"
    exit 1
fi

# 2. 納入 .env（若存在）
if [[ -f "$ENV_FILE" ]]; then
    cp -p "$ENV_FILE" "${STAGE_DIR}/.env"
fi

# 3. 納入選配額外目錄（以冒號或空白分隔）
if [[ -n "$EXTRA_BACKUP_DIRS" ]]; then
    mkdir -p "${STAGE_DIR}/extra"
    IFS=': ' read -r -a extra_arr <<< "$EXTRA_BACKUP_DIRS"
    for dir_path in "${extra_arr[@]}"; do
        if [[ -n "$dir_path" && -e "$dir_path" ]]; then
            echo "[INFO] Including extra path: $dir_path"
            cp -a "$dir_path" "${STAGE_DIR}/extra/"
        elif [[ -n "$dir_path" ]]; then
            echo "[WARN] Extra backup path missing, skipping: $dir_path" >&2
        fi
    done
fi

# 4. 打包與 AES-256-CBC 加密
ARCHIVE_TAR="${TMP_DIR}/backup.tar.gz"
ENCRYPTED_FILE="${TMP_DIR}/${BACKUP_BASENAME}"
CHECKSUM_FILE="${ENCRYPTED_FILE}.sha256"

tar -C "$STAGE_DIR" -czf "$ARCHIVE_TAR" .
openssl enc -aes-256-cbc -pbkdf2 -iter 100000 -salt \
    -in "$ARCHIVE_TAR" \
    -out "$ENCRYPTED_FILE" \
    -pass env:R2_BACKUP_PASSPHRASE

(cd "$TMP_DIR" && sha256sum "$BACKUP_BASENAME" > "${CHECKSUM_FILE}")
echo "[INFO] Encrypted archive ready: ${BACKUP_BASENAME} ($(wc -c < "$ENCRYPTED_FILE") bytes)"

if [[ "$DRY_RUN" == "true" ]]; then
    echo "[DRY-RUN] Skipping rclone upload to ${R2_REMOTE}:${R2_BUCKET}/${R2_PREFIX}/${BACKUP_BASENAME}"
    echo "[DRY-RUN] Skipping retention cleanup (--min-age ${RETENTION_DAYS}d)"
    exit 0
fi

# 5. 上傳至 Cloudflare R2（含 SHA-256 校驗檔）
DEST_BASE="${R2_REMOTE}:${R2_BUCKET}/${R2_PREFIX}"
echo "[INFO] Uploading to ${DEST_BASE}/${BACKUP_BASENAME}"
rclone copyto "$ENCRYPTED_FILE" "${DEST_BASE}/${BACKUP_BASENAME}" --no-traverse
rclone copyto "$CHECKSUM_FILE" "${DEST_BASE}/${BACKUP_BASENAME}.sha256" --no-traverse

# 6. 清理超過保留天數（預設 14 天）的舊備份
echo "[INFO] Pruning remote backups older than ${RETENTION_DAYS} days"
rclone delete "${DEST_BASE}" --min-age "${RETENTION_DAYS}d"

echo "[OK] R2 backup completed: ${BACKUP_BASENAME}"
