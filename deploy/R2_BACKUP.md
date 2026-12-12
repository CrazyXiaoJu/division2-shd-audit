# SHD-Audit Cloudflare R2 每日加密異地備份手冊

本指南說明如何啟用 `deploy/r2_backup.sh` 與 `deploy/r2_restore.sh`，將 `shd_cache.db`（透過 `sqlite3 .backup` 線上熱備份）、`.env` 與選配額外目錄以 **AES-256-CBC** 加密後上傳至 Cloudflare R2，並自動保留最近 14 天備份。

---

## 1. 安裝相依工具與設定 `rclone`

```bash
sudo apt-get update && sudo apt-get install -y sqlite3 openssl rclone
rclone config
```

在 `rclone config` 中建立名為 `r2` 的 S3 相容遠端：
- Storage type：`s3`
- Provider：`Cloudflare`
- 填入 Cloudflare R2 的 `access_key_id`、`secret_access_key` 與 `endpoint`（格式：`https://<ACCOUNT_ID>.r2.cloudflarestorage.com`）。

驗證連線：
```bash
rclone lsd r2:
```

---

## 2. 設定 `.env` 環境變數

於 `/opt/shd-audit/.env` 加入以下設定（切勿提交至 Git）：

```env
R2_REMOTE=r2
R2_BUCKET=shd-audit-backups
R2_PREFIX=daily
RETENTION_DAYS=14
R2_BACKUP_PASSPHRASE=請填入高強度隨機密碼
# 選配：額外要一併加密打包的設定目錄（多路徑以冒號分隔）
EXTRA_BACKUP_DIRS=
# 選配：備份失敗時發送 Discord Webhook 告警（可沿用既有站長告警 Webhook）
OWNER_ALERT_WEBHOOK_URL=
```

---

## 3. 本機乾跑測試（Dry-Run）

上傳前先執行 `--dry-run`，確認 SQLite 熱備份、打包與加密皆正常：

```bash
chmod +x /opt/shd-audit/deploy/r2_backup.sh /opt/shd-audit/deploy/r2_restore.sh
/opt/shd-audit/deploy/r2_backup.sh --dry-run
```

---

## 4. 啟用每日自動排程（UTC+8 凌晨 03:30）

```bash
sudo cp /opt/shd-audit/deploy/shd-audit-backup.service /etc/systemd/system/
sudo cp /opt/shd-audit/deploy/shd-audit-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now shd-audit-backup.timer
sudo systemctl list-timers shd-audit-backup.timer
```

手動立即執行一次備份：
```bash
sudo systemctl start shd-audit-backup.service
sudo journalctl -u shd-audit-backup.service -n 30 --no-pager
```

---

## 5. 還原操作（`r2_restore.sh`）

1. 列出遠端可用備份檔：
   ```bash
   /opt/shd-audit/deploy/r2_restore.sh --list
   ```
2. 下載、解密並驗證完整性（不覆蓋正式資料庫）：
   ```bash
   /opt/shd-audit/deploy/r2_restore.sh --dry-run
   ```
3. 正式還原（先停止服務，並加上 `--force`）：
   ```bash
   sudo systemctl stop shd-audit.service
   /opt/shd-audit/deploy/r2_restore.sh --file <備份檔名.tar.gz.enc> --force
   sudo systemctl start shd-audit.service
   ```
