# SHD-Audit — 《全境封鎖 2》玩家戰績查詢與透明化異常數據參考工具

## 1. 專案簡介與定位

**SHD-Audit** 是一套免費、開源、免登入即可查詢的《全境封鎖 2》（Tom Clancy's The Division 2）玩家公開統計分析工具，採用 Python + FastAPI + SQLite（WAL 模式）架構，可在一般個人電腦或 1GB RAM 的低階 VPS 上長期運行。

- **定位**：透過公開可檢視的 YAML 權重設定（`config/weights.yaml`）與前置防誤判過濾器（毒性暗區 PvE 誤記排除、爆頭擊殺倒掛標記），將官方統計數據整理成具可解釋性的指標摘要，協助玩家與社群管理員快速檢視異常線索。
- **非官方聲明**：本專案為非官方第三方開源專案，與 Ubisoft 或 Massive Entertainment 無任何關聯。所有評分門檻與演算法完全公開透明，**分析結果僅供技術研究與社群討論參考，不應作為單一封鎖、公審或處分依據**。

---

## 2. 主要功能

- **單人查詢與透明化四項判斷標準（`/`）**
  - 查詢 PC（Ubisoft）、PlayStation（PSN）、Xbox（XBL）特工公開統計，完整展開帳號資訊、戰鬥紀錄、戰鬥分析與原始 JSON。
  - 依 `config/weights.yaml` 計算四項主要判斷標準（每小時爆頭數與真實爆頭率 40 分＋硬紅線、開放世界／戰隊 XP 速率 20 分、擊殺與產出效率 30 分、真實 PvP 異常 10 分），功勳分數與每小時總命中僅作展示參考不計分。
  - 支援首頁 URL 參數直達查詢（`/?username=<ID>&platform=<uplay|psn|xbl>`）、本機最近 6 筆查詢快捷膠囊（`localStorage`）、光亮／黑暗模式切換，以及一鍵複製適合手機閱讀的 Discord Markdown 報告。
- **批次名單掃描與 1v1 並排對照（`/batch`）**
  - 支援最多 15 格動態特工輸入欄位（支援多行一次貼上自動拆分）、失敗目標分類與一鍵重掃暫時性錯誤（自動排除 404 查無此人）、CSV 匯出。
  - 內建 **1v1 並排對照視窗**：勾選 2 位特工即可開啟專為 Discord 截圖設計的左右數據對比畫面。
- **動態 Discord／社群分享預覽卡（Open Graph）**
  - 首頁分享連結自動輸出 `og:title`、`og:description`、`og:image` 與 `theme-color`；帶查詢參數且命中 SQLite 快取時，動態渲染該特工的綜合風險分、時均爆頭、NPC 擊殺速率與官方頭貼（不為爬蟲額外消耗即時 API）。
- **30 分鐘自動快取與手動強制更新**
  - 預設快取 30 分鐘（`CACHE_TTL_HOURS=0.5`），並提供帶 3 分鐘防刷冷卻的「更新最新戰績」按鈕；對外直連 Ubisoft API 採全域 3 秒佇列與單 IP 限流、429/403 雙向熔斷保護。
- **歷史快照區間增量趨勢（Snapshot Delta）**
  - 每 24 小時節流紀錄一次特工快照（`player_snapshots`）；累積 2 筆以上且區間時數差 `>= 1.0` 小時時，自動計算近期區間時均爆頭與 NPC 擊殺速率，若全生涯看似正常但近期區間暴衝 `>= 1,000/hr` 則顯示輔助趨勢警示（不改動全生涯總分算式）。
- **社群影片舉證檢舉與多層權限管理後台（`/report`、`/admin/reports`）**
  - 訪客僅能提交外部截圖／影片連結舉報（單 IP 每小時上限 3 筆），後台自動將同目標多筆待審舉報分組並支援一鍵合併佐證建檔。
  - 支援 **三級可指派專屬金鑰權限組（RBAC）**：`senior_admin`（高階管理員，含白名單與撤銷）、`reviewer`（一般審核員，不可碰白名單與撤銷）、`triage_viewer`（初審觀察員，唯讀＋初審備註）；站長（`owner`）可發放／撤銷金鑰並綁定不可冒名的專屬簽名。
  - 支援 **人工複核白名單（`verified_clean`）**、**不可竄改之團隊操作稽核日誌（`admin_audit_logs`）**、以 `profile_id` 追蹤改名歷史，以及選用的站長私人 Discord Webhook 自動告警（憑證維護異常＋新舉報通知）。

---

## 3. 依自身環境與工具選擇使用／開發方式

不同背景的使用者不需要全部採用同一套部署流程，可依自己的環境與目標選擇最合適的方式：

### 方式 A：完全沒有程式或編譯經驗的使用者
如果不熟悉終端機指令、Python 虛擬環境或伺服器設定，**不建議硬啃指令手打**。建議直接將本專案下載（或 Clone）到本機後，交由 AI 寫程式助手（例如 **Antigravity、Cursor、Claude Code、Gemini CLI** 等）讀取專案檔案，讓 AI 根據你的作業系統一步步協助安裝、設定 `.env`、啟動與排錯。

以下是一段**可直接複製貼給 AI 助手的萬用啟動提示詞範例**：

```text
我想在自己的環境啟動／部署這個 SHD-Audit 專案，我沒有太多程式或終端機經驗。
請先閱讀專案裡的 README.md 與 .env.example，然後依序問我以下問題再帶我一步步操作：
1. 我目前的作業系統（Windows / macOS / Linux）以及目標是「僅本機自己查戰績」還是「部署到 VPS 給社群 24/7 使用」？
2. 幫我檢查電腦是否已安裝 Python 3.11+，並建立虛擬環境與安裝相依套件。
3. 幫我由 .env.example 建立 .env，逐步引導我填入必要設定（如 ADMIN_SYNC_KEY、PUBLIC_BASE_URL）。
4. 啟動服務並在瀏覽器確認首頁與 /health 正常運作；若過程中出現任何錯誤訊息，請直接幫我解讀並修復。
```

### 方式 B：本機試跑／自用研究（Windows / macOS / Linux）
若只需要在自己電腦查詢戰績、批次掃描或調整 `config/weights.yaml` 權重，**不需要租 VPS 也不用買網域**：

- 只需 Python 3.11+ 與 `venv`，即可在 `http://127.0.0.1:8000` 啟動完整介面。
- 使用 `DEPLOY_MODE=local` 時，可透過內建 `/auth`（或 `login_browser.py`）在本機完成一次 Ubisoft Connect 登入取票，憑證僅存於本機 `data/local_session.json`。
- 若想先在不登入任何 Ubisoft 帳號的情況下體驗所有功能，可於 `.env` 暫時設定 `MOCK_MODE=true` 啟動離線模擬模式。

### 方式 C：低成本／免費 VPS 24/7 部署（小群組／戰隊自架）
本專案針對低記憶體環境最佳化，**單核 1GB RAM 等級主機**（如 Oracle Always Free ARM/AMD 或入門 VPS）即可穩定運作：

- **推薦架構**：`systemd` 託管 `uvicorn`（`--host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 30`）＋ SQLite WAL 模式 ＋ **Caddy** 自動申請與續期 HTTPS 憑證（可參考 `deploy/shd-audit.service`、`deploy/Caddyfile.example` 與 `deploy/oracle_setup.sh`）。
- **Ubisoft `rm_v1` 票券運作實務注意事項（重要）**：
  1. **地區一致性（Geo-lock）**：Ubisoft 的 `rememberMeTicket`（`rm_v1`）綁定核發時的國家／地區。若你的 VPS 在日本或新加坡，在本機台灣 IP 登入取得的票券送到 VPS 換票時可能遭拒（`ClientIp country doesn't match`）；建議於首次取票時透過 VPS 的臨時 SSH SOCKS5 通道登入一次，取得與 VPS 同地區的長效票券，之後即由 VPS 背景排程每 25 分鐘自動滾動換票。
  2. **單一實例滾動原則**：Ubisoft `rm_v1` 採單次消耗滾動機制（換發新票後舊票 Nonce 立即作廢）。**切勿讓本機排程與 VPS、或多台伺服器同時使用同一組小號票券**，否則會互相覆蓋導致 `Nonce was not found` 失效。

### 方式 D：公開服務與進階整合（大型社群／開發者）
- **網路安全與備份**：建議在 Caddy 前方掛上 **Cloudflare Proxy**（SSL Full Strict），FastAPI 限流器會自動優先讀取 `CF-Connecting-IP` 辨識真實訪客 IP；搭配 `uvicorn --host 127.0.0.1` 封鎖外部直連 8000 埠，並用 `cron` 每日執行 `deploy/backup_db.sh` 進行 SQLite WAL 熱備份與 `PRAGMA optimize;` 自動瘦身。
- **自訂評分權重**：直接編輯 `config/weights.yaml`（或在 `/weights` 以 `owner` 身分熱重載），所有門檻立即生效且無須重啟。
- **整合既有 Discord Bot**：除內建的 `src/bot/discord_bot.py` 外，也可直接呼叫 `POST /api/audit`（JSON）或 `GET /api/audit/{username}?platform=uplay` 串接至你現有的 Discord Bot 指令。

---

## 4. 快速啟動與目錄結構

### 專案目錄結構

```text
shd-audit/
├── config/
│   └── weights.yaml              # 四項判斷標準與過濾器權重設定（支援熱重載）
├── deploy/
│   ├── Caddyfile.example         # Caddy 反向代理與自動 HTTPS 範例
│   ├── backup_db.sh              # SQLite WAL 線上熱備份與自動瘦身腳本
│   ├── enable_caddy_https.sh     # Caddy 安裝輔助腳本
│   ├── oracle_setup.sh           # Ubuntu VPS 初始化部署腳本
│   └── shd-audit.service         # systemd 服務設定（僅綁定 127.0.0.1:8000）
├── scripts/
│   └── auto_sync_cloud.py        # 選用：手動推送本機憑證至雲端工具
├── src/
│   ├── analyzer/                 # 規則評估與綜合風險分析引擎
│   ├── bot/                      # 選用：Discord Bot 整合模組
│   ├── core/                     # 評分器、Ubisoft 客戶端、瀏覽器憑證管理、Discord 告警
│   ├── providers/                # Ubisoft API Provider 與離線 Mock Provider
│   ├── storage/                  # SQLite WAL 快取、歷史快照、舉報、RBAC 金鑰與稽核日誌
│   ├── cli.py                    # 命令列查詢工具
│   ├── config.py                 # 環境變數讀取
│   └── models.py                 # Pydantic 資料模型
├── web/
│   ├── app.py                    # FastAPI 主入口、安全標頭中介軟體與背景續票排程
│   ├── routes.py                 # Web 頁面與 REST API 路由
│   ├── static/                   # 靜態圖示與 Favicon
│   └── templates/                # Jinja2 前端模板（SHD 戰術 HUD）
├── tests/                        # pytest 單元測試套件
├── .env.example                  # 環境變數設定範本
├── .gitignore                    # Git 忽略清單（排除機密、資料庫與快取）
├── Dockerfile                    # 容器化建置檔
├── LICENSE                       # MIT 授權條款
├── requirements.txt              # 本機完整相依套件
└── requirements-cloud.txt        # 雲端輕量部署相依套件（不含 Playwright）
```

### 本機快速安裝與啟動

```bash
# 1. 建立並啟用虛擬環境
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 2. 安裝相依套件（若僅需雲端輕量模式可改裝 requirements-cloud.txt）
pip install -r requirements.txt

# 3. 複製並編輯環境變數
cp .env.example .env

# 4. 啟動 Web 服務（預設監聽 http://127.0.0.1:8000）
uvicorn web.app:app --host 127.0.0.1 --port 8000

# 5. 執行單元測試
python -m pytest tests/ -q
```

### 核心環境變數對照表

| 變數名稱 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `DEPLOY_MODE` | `local` | 運行模式：`local`（本機）或 `cloud`（VPS 免登入公開模式） |
| `MOCK_MODE` | `false` | 設為 `true` 可不連網直接體驗離線模擬案例 |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | 對外公開網址，供 OG 預覽卡、Discord 報告連結與告警使用 |
| `ADMIN_SYNC_KEY` | （空） | 站長（`owner`）主金鑰，保護後台、金鑰管理、權重與憑證同步 |
| `OWNER_DISPLAY_NAME` | `站長` | 站長對外顯示的審核簽署名稱 |
| `OWNER_ALERT_WEBHOOK_URL` | （空） | 選填；站長私人 Discord Webhook，未設定時靜默跳過 |
| `CACHE_TTL_HOURS` | `0.5` | 戰績自動快取有效時間（小時，預設 30 分鐘） |
| `FORCE_REFRESH_COOLDOWN_SECONDS` | `180` | 單一特工手動強制更新防刷冷卻秒數（預設 3 分鐘） |
| `UBI_OUTBOUND_MIN_INTERVAL_SECONDS` | `3.0` | 對 Ubisoft API 出站全域最小間隔秒數 |
| `IP_RATE_LIMIT_PER_MINUTE` | `10` | 單一 IP 每分鐘未命中快取之即時查詢上限 |
| `BATCH_MAX_IDS_CLOUD` | `15` | 雲端模式單次批次掃描最大 ID 數量 |
| `OCI_BACKUP_PAR_URL` | （空） | 選填；`deploy/backup_db.sh` 異地備份上傳網址 |

---

## 5. 免責聲明與授權

- **資料來源與非官方聲明**：本工具讀取之公開統計資料來源為 Ubisoft Connect 相關遊戲統計端點，所有遊戲名稱、商標與原始數據權利皆歸 Ubisoft Entertainment 及 Massive Entertainment 所有。本專案與官方無任何合作或背書關係。
- **使用限制**：所有風險評分與趨勢警示皆為基於公開門檻的統計輔助指標，可能受遊戲改版、高難度模式（如戰鬥升級）或 API 計數誤差影響，**僅供個人研究與社群討論參考，請勿將單一分數作為封鎖或指控依據**。
- **授權條款**：本專案以 [MIT License](LICENSE) 開源釋出，歡迎自由使用、修改與二次部署。
