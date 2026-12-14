#!/usr/bin/env bash
set -euo pipefail

# SHD-Audit Cloudflare R2 加密備份一鍵下載、解密與安全還原腳本
# 用法：
#   ./deploy/r2_restore.sh --list
#   ./deploy/r2_restore.sh --file shd-audit-backup-20261213T033000Z.tar.gz.enc [--dry-run] [--force]

DRY_RUN=false
LIST_ONLY=false
FORCE_OVERWRITE=false
AUTO_YES=false
TARGET_FILE=""
LOCAL_ARCHIVE=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN=true; shift ;;
        --list) LIST_ONLY=true; shift ;;
        --force) FORCE_OVERWRITE=true; shift ;;
        --yes) AUTO_YES=true; shift ;;
        --file) TARGET_FILE="${2:-}"; shift 2 ;;
        --local) LOCAL_ARCHIVE="${2:-}"; shift 2 ;;
        -h|--help)
            echo "Usage: $0 [--list] [--file <remote_filename>] [--local <local_enc_path>] [--dry-run] [--force] [--yes]"
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown argument: $1" >&2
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
R2_BACKUP_PASSPHRASE="${R2_BACKUP_PASSPHRASE:-}"
DEST_BASE="${R2_REMOTE}:${R2_BUCKET}/${R2_PREFIX}"

if [[ "$LIST_ONLY" == "true" ]]; then
    rclone lsf "${DEST_BASE}" --files-only | grep '\.tar\.gz\.enc$' | sort -r
    exit 0
fi

if [[ -z "$R2_BACKUP_PASSPHRASE" ]]; then
    echo "[ERROR] R2_BACKUP_PASSPHRASE is not set." >&2
    exit 1
fi

TMP_DIR="$(mktemp -d)"
cleanup() {
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT

ENCRYPTED_PATH=""
if [[ -n "$LOCAL_ARCHIVE" ]]; then
    if [[ ! -f "$LOCAL_ARCHIVE" ]]; then
        echo "[ERROR] Local archive not found: $LOCAL_ARCHIVE" >&2
        exit 1
    fi
    ENCRYPTED_PATH="$LOCAL_ARCHIVE"
else
    if [[ -z "$TARGET_FILE" ]]; then
        TARGET_FILE="$(rclone lsf "${DEST_BASE}" --files-only | grep '\.tar\.gz\.enc$' | sort -r | head -n 1 || true)"
    fi
    if [[ -z "$TARGET_FILE" ]]; then
        echo "[ERROR] No backup archive found in ${DEST_BASE}" >&2
        exit 1
    fi
    ENCRYPTED_PATH="${TMP_DIR}/${TARGET_FILE}"
    echo "[INFO] Downloading ${DEST_BASE}/${TARGET_FILE}"
    rclone copyto "${DEST_BASE}/${TARGET_FILE}" "$ENCRYPTED_PATH" --no-traverse
    if rclone copyto "${DEST_BASE}/${TARGET_FILE}.sha256" "${ENCRYPTED_PATH}.sha256" --no-traverse 2>/dev/null; then
        (cd "$TMP_DIR" && sha256sum -c "${TARGET_FILE}.sha256")
    fi
fi

# 解密並解壓縮至暫存區驗證完整性
DECRYPTED_TAR="${TMP_DIR}/restored.tar.gz"
EXTRACT_DIR="${TMP_DIR}/extracted"
mkdir -p "$EXTRACT_DIR"

openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 \
    -in "$ENCRYPTED_PATH" \
    -out "$DECRYPTED_TAR" \
    -pass env:R2_BACKUP_PASSPHRASE

tar -C "$EXTRACT_DIR" -xzf "$DECRYPTED_TAR"

if [[ ! -s "${EXTRACT_DIR}/shd_cache.db" ]]; then
    echo "[ERROR] Missing or empty shd_cache.db in archive." >&2
    exit 1
fi
INTEGRITY="$(sqlite3 "${EXTRACT_DIR}/shd_cache.db" "PRAGMA integrity_check;")"
if [[ "$INTEGRITY" != "ok" ]]; then
    echo "[ERROR] SQLite integrity check failed: $INTEGRITY" >&2
    exit 1
fi
echo "[OK] SQLite integrity_check passed."

if [[ "$DRY_RUN" == "true" ]]; then
    echo "[DRY-RUN] Decryption and integrity verification succeeded. Files inside archive:"
    ls -la "$EXTRACT_DIR"
    exit 0
fi

# 安全防呆：預設不覆蓋既有正式資料庫
if [[ -f "$DB_PATH" && "$FORCE_OVERWRITE" != "true" ]]; then
    echo "[ABORT] Target database already exists at $DB_PATH." >&2
    echo "        Stop shd-audit.service and re-run with --force to overwrite." >&2
    exit 1
fi

if [[ "$AUTO_YES" != "true" ]]; then
    read -r -p "確認還原至 ${DB_PATH}？請輸入 RESTORE 繼續: " confirm_word
    if [[ "$confirm_word" != "RESTORE" ]]; then
        echo "[ABORT] Restore cancelled by user."
        exit 1
    fi
fi

if [[ -f "${EXTRACT_DIR}/shd_cache.db" ]]; then
    if [[ -f "$DB_PATH" ]]; then
        cp -p "$DB_PATH" "${DB_PATH}.pre-restore.$(date -u +%Y%m%dT%H%M%SZ).bak"
    fi
    cp -p "${EXTRACT_DIR}/shd_cache.db" "$DB_PATH"
    rm -f "${DB_PATH}-wal" "${DB_PATH}-shm"
    echo "[OK] Restored database to $DB_PATH"
fi

if [[ -f "${EXTRACT_DIR}/.env" && ! -f "$ENV_FILE" ]]; then
    cp -p "${EXTRACT_DIR}/.env" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "[OK] Restored .env to $ENV_FILE"
fi

echo "[OK] Restore completed. Please restart shd-audit.service if needed."
