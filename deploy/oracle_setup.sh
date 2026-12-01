#!/usr/bin/env bash
# Oracle Cloud Always Free (1GB RAM) 一鍵初始化與無痛更新腳本
# 支援 Ubuntu / Debian 與 Oracle Linux，並可於 git pull 後重複執行更新。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
if [ -d "${APP_DIR}/.git" ]; then
    REPO_ROOT="${APP_DIR}"
else
    REPO_ROOT="$(cd "${APP_DIR}/.." && pwd)"
fi
SERVICE_NAME="shd-audit.service"
SERVICE_USER="${SUDO_USER:-$(whoami)}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "=================================================="
echo " SHD-Audit Oracle Cloud (1GB RAM) 部署與更新腳本"
echo " App Directory : ${APP_DIR}"
echo " Service User  : ${SERVICE_USER}"
echo "=================================================="

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1; then
        SUDO="sudo"
    else
        echo "[ERROR] 需要 root 或 sudo 權限以建立 Swap 與註冊 systemd 服務"
        exit 1
    fi
fi

# 1. 檢查並建立 1GB Swap（避免 1GB RAM 主機 OOM）
if ! swapon --show | grep -qE '^/'; then
    if [ ! -f /swapfile ]; then
        echo "[1/6] 偵測到系統尚無 Swap，正在建立 1GB /swapfile..."
        if command -v fallocate >/dev/null 2>&1; then
            ${SUDO} fallocate -l 1G /swapfile || ${SUDO} dd if=/dev/zero of=/swapfile bs=1M count=1024 status=progress
        else
            ${SUDO} dd if=/dev/zero of=/swapfile bs=1M count=1024 status=progress
        fi
        ${SUDO} chmod 600 /swapfile
        ${SUDO} mkswap /swapfile
    fi
    ${SUDO} swapon /swapfile
    if ! grep -q '^/swapfile ' /etc/fstab; then
        echo '/swapfile none swap sw 0 0' | ${SUDO} tee -a /etc/fstab >/dev/null
    fi
    echo "[OK] 1GB Swap 已啟用"
else
    echo "[1/6] Swap 已存在，略過建立"
fi

# 2. 檢查 Git 更新（若已有 .git）
if [ -d "${REPO_ROOT}/.git" ] && [ "${SKIP_GIT_PULL:-0}" != "1" ]; then
    echo "[2/6] 檢查 Git 最新程式碼..."
    if git -C "${REPO_ROOT}" remote get-url origin >/dev/null 2>&1; then
        git -C "${REPO_ROOT}" pull --ff-only || echo "[WARN] git pull 未能快進，保留目前工作目錄"
    else
        echo "[INFO] 尚未設定 Git remote origin，略過 git pull"
    fi
else
    echo "[2/6] 略過 Git 拉取"
fi

# 3. 確認 Python venv 工具並建立/更新輕量化 .venv
echo "[3/6] 準備 Python 虛擬環境 (.venv)..."
if ! ${PYTHON_BIN} -m venv --help >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then
        ${SUDO} apt-get update -y
        ${SUDO} apt-get install -y python3-venv python3-pip
    elif command -v dnf >/dev/null 2>&1; then
        ${SUDO} dnf install -y python3 python3-pip
    fi
fi

cd "${APP_DIR}"
if [ ! -d ".venv" ]; then
    ${PYTHON_BIN} -m venv .venv
fi

.venv/bin/pip install --no-cache-dir --upgrade pip
.venv/bin/pip install --no-cache-dir -r requirements-cloud.txt

# 4. 準備 .env 與資料目錄
echo "[4/6] 檢查 .env 與 data 目錄..."
mkdir -p "${APP_DIR}/data"
if [ ! -f "${APP_DIR}/.env" ]; then
    cp "${APP_DIR}/.env.example" "${APP_DIR}/.env"
    if grep -q '^DEPLOY_MODE=' "${APP_DIR}/.env"; then
        sed -i 's/^DEPLOY_MODE=.*/DEPLOY_MODE=cloud/' "${APP_DIR}/.env"
    else
        echo 'DEPLOY_MODE=cloud' >> "${APP_DIR}/.env"
    fi
    RANDOM_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(24))')"
    if grep -q '^ADMIN_SYNC_KEY=' "${APP_DIR}/.env"; then
        sed -i "s/^ADMIN_SYNC_KEY=.*/ADMIN_SYNC_KEY=${RANDOM_KEY}/" "${APP_DIR}/.env"
    else
        echo "ADMIN_SYNC_KEY=${RANDOM_KEY}" >> "${APP_DIR}/.env"
    fi
    echo "[IMPORTANT] 已建立 ${APP_DIR}/.env (DEPLOY_MODE=cloud)"
    echo "[IMPORTANT] 自動產生 ADMIN_SYNC_KEY=${RANDOM_KEY}"
    echo "[IMPORTANT] 請將此金鑰填入家用電腦的 .env 作為一鍵同步金鑰！"
fi

# 5. 部署並啟動 systemd 服務
echo "[5/6] 寫入並啟用 /etc/systemd/system/${SERVICE_NAME}..."
SERVICE_GROUP="$(id -gn "${SERVICE_USER}")"
TMP_UNIT="$(mktemp)"
sed -e "s|User=ubuntu|User=${SERVICE_USER}|g" \
    -e "s|Group=ubuntu|Group=${SERVICE_GROUP}|g" \
    -e "s|/opt/shd-audit/shd-audit|${APP_DIR}|g" \
    "${APP_DIR}/deploy/shd-audit.service" > "${TMP_UNIT}"

${SUDO} cp "${TMP_UNIT}" "/etc/systemd/system/${SERVICE_NAME}"
rm -f "${TMP_UNIT}"

${SUDO} systemctl daemon-reload
${SUDO} systemctl enable "${SERVICE_NAME}"
${SUDO} systemctl restart "${SERVICE_NAME}"

# 6. 驗證服務健康檢查
echo "[6/6] 驗證服務啟動狀態..."
sleep 2
${SUDO} systemctl --no-pager --full status "${SERVICE_NAME}" | head -n 18 || true

if command -v curl >/dev/null 2>&1; then
    echo ""
    echo "Health Check 回應:"
    curl -fsS http://127.0.0.1:8000/health || echo "[WARN] /health 尚未回應，請檢查: sudo journalctl -u ${SERVICE_NAME} -n 50"
    echo ""
fi

echo "=================================================="
echo " 部署完成！監看即時日誌指令："
echo "   sudo journalctl -u ${SERVICE_NAME} -f"
echo " 若需開啟 Oracle 防火牆 (iptables / firewalld)："
echo "   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 8000 -j ACCEPT"
echo "   (建議搭配 deploy/Caddyfile.example 開啟 HTTPS 80/443 並保留 8000 僅本機)"
echo "=================================================="
