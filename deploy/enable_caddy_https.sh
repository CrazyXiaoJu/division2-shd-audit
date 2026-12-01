#!/usr/bin/env bash
# 一鍵啟用 Caddy 自動 HTTPS 反向代理腳本
# 用法: sudo bash deploy/enable_caddy_https.sh <你的網域名稱>
# 範例: sudo bash deploy/enable_caddy_https.sh shdaudit.duckdns.org

set -euo pipefail

if [ $# -lt 1 ] || [ -z "$1" ]; then
    echo "用法: sudo bash $0 <網域名稱>"
    echo "範例: sudo bash $0 shdaudit.duckdns.org"
    exit 1
fi

DOMAIN="$1"

cat > /etc/caddy/Caddyfile <<EOF
${DOMAIN} {
    encode gzip zstd

    reverse_proxy 127.0.0.1:8000 {
        header_up X-Real-IP {remote_host}
        header_up X-Forwarded-For {remote_host}
        header_up X-Forwarded-Proto {scheme}
    }

    header {
        X-Content-Type-Options "nosniff"
        X-Frame-Options "SAMEORIGIN"
        Referrer-Policy "strict-origin-when-cross-origin"
    }
}
EOF

caddy validate --config /etc/caddy/Caddyfile
systemctl enable --now caddy
systemctl reload caddy

echo "=================================================="
echo " Caddy HTTPS 已套用網域: https://${DOMAIN}"
echo " 驗證指令: curl -fsS https://${DOMAIN}/health"
echo "=================================================="
