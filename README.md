🌐 **繁體中文** | [English](README.en.md)

# SHD-Audit

> 《全境封鎖 2》（Tom Clancy's The Division 2）跨平台戰績查詢與透明化異常數據分析工具

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-shd--audit1.com-FF6B00)](https://shd-audit1.com/)
[![Language](https://img.shields.io/badge/UI-繁體中文%20%7C%20English-0EA5E9)](https://shd-audit1.com/?lang=en)

**SHD-Audit** 是一套以 **Python + FastAPI + SQLite（WAL 模式）** 打造的開源玩家戰績分析與社群協作工具，**預設單機搭配單組 Ubisoft 憑證即可完整開箱運作**，可在一般個人電腦或任意入門級 1GB RAM Linux VPS 上長期穩定運行。所有風險評分門檻與防誤判規則皆集中於公開的 [`config/weights.yaml`](config/weights.yaml)，將官方公開統計整理為具可解釋性的指標報告，協助玩家與社群管理員客觀檢視異常線索。

- **線上示範站點（Live Demo）**：[https://shd-audit1.com/](https://shd-audit1.com/)（支援 `繁體中文 / English` 雙語切換，免登入即可查詢）
- **Discord Bot／自動化串接文件**：[`docs/BOT_API.md`](docs/BOT_API.md)

---

## 介面預覽

### 單人查詢、四項判斷標準與母體 PR 排行（深色模式）
![SHD-Audit 首頁與戰績報告](docs/screenshots/home-dark.png)

### 一鍵匯出 PNG 戰報
![PNG 戰報](docs/screenshots/report-card.png)

### A.N.N.A. 叛變終端主題與匿名服務健康狀態面板
![A.N.N.A. 叛變終端主題](docs/screenshots/anna-mode.png)
<sub>註：示範截圖取自公開示範站（依公開流量另行擴充為多通道）；一般單機自架預設即為單組憑證開箱運作。</sub>

---

## 核心功能

### 戰績查詢與透明化分析
- **跨平台自動偵測查詢（PC / PSN / Xbox）**：單人查詢與批次掃描皆支援**自動偵測跨平台**（優先命中 SQLite 4 小時快取；含空白字元之 Xbox Gamertag 自動直查 Xbox，其餘依序探測 PC → PSN → Xbox，自動跳過無遊玩紀錄的空平台並於結果卡片標示實際命中平台徽章；若全平台皆無紀錄則自動遮罩 `profile_id`／頭貼等個資）。批次掃描（`/batch`）另支援多行一次貼上、**名單雜訊自動清洗與去重計數**（自動剝除 `[戰隊]` 前綴、行首編號與重複 ID）、失敗目標分類重試、CSV 匯出與 **1v1 並排對照視窗**。
- **四項公開判斷標準與關鍵指標 `?` 說明**：依 [`config/weights.yaml`](config/weights.yaml) 計算風險分（每小時爆頭數與真實爆頭率 40 分、開放世界／戰隊 XP 速率 20 分、擊殺與產出效率 30 分、真實 PvP 異常 10 分），內建「毒性暗區 PvE 誤記過濾器」與「爆頭擊殺倒掛標記」；並在**遊玩時數、真實爆頭率與時均爆頭、暴擊率、爆頭擊殺率**旁提供客觀 `?` 微型說明氣泡。
- **母體百分位排行與 18 項特工流派稱號**：以本站快取母體計算各項核心指標的 PR 百分位對比，並自動歸納 18 項流派／派系／資歷稱號（如技能電工、獵頭狙擊手、全火輸出手、暗區老獵人等），點擊任一稱號即可檢視完整觸發條件與門檻說明。
- **管理員手動頒發「永久專屬稱號」與 ID 顏色特效**：支援由管理員於後台為特定玩家（綁定 `profile_id`）核發與線上編輯永久保留的專屬稱號，提供金／青／紫／緋紅四款預設樣式，以及**自訂純色（`solid`）／雙色漸層（`gradient`）／三色全息（`holographic`）徽章與玩家 ID 顏色特效**，獨立於 4 小時戰績快取之外永久保存並置頂顯示，同步套用於網頁、2x PNG 戰報與社群分享卡。
- **歷史快照增量與區間趨勢**：每日節流紀錄特工快照（`player_snapshots`），查詢時自動比對前次有效紀錄顯示「較 N 天前：+時數 / +擊殺」增量（`delta`），累積多筆後並呈現近期區間效率趨勢。

### 視覺呈現、戰報匯出與互動體驗
- **繁體中文預設／English 雙語切換**：預設以繁體中文顯示，導覽列提供 `繁中 | EN` 分段切換器，支援透過 `?lang=en` 網址直接分享英文版介面，全站四個公開分頁與互動抽屜／彈窗／Toast 提示皆完整雙語化。
- **URL 深層連結分享、短 UUID 複製與快捷鍵**：查詢後自動更新網址為 `?u=<ID>&p=<平台>` 並提供一鍵「複製結果連結」按鈕，結果卡片上的短 UUID 膠囊（`#xxxxxxxx`）支援點擊一鍵複製完整 Ubisoft `profile_id`；輸入框下方支援 `localStorage` 最近查詢紀錄膠囊（最多 8 筆，含風險狀態色點與單筆刪除），並支援 `/` 快速聚焦搜尋與 `Esc` 關閉彈窗。
- **今日戰鬥升級目標掉落（Escalation Targeted Loot）**：首頁於 `>= 1440px` 寬螢幕右側固定顯示（`< 1440px` 改為收合卡片），由後端定時抓取並本機快取 ProtoTrack.gg 資料與圖標（對齊《全境封鎖 2》官方繁中譯名，對齊每日 `16:00 UTC+8` 重置倒數與刷新窗口），並透過 `data/meta_loot.json` 標記 **★ 熱門（META）** 裝備組／品牌高亮與定位提示。
- **2x PNG 戰報預覽彈窗與 `1200×630` 社群預覽分享卡（雙語同步）**：純前端 Canvas 一鍵生成 2x 高解析度 PNG 戰報並開啟預覽彈窗（支援直接複製圖片至剪貼簿或下載），依當前介面語言自動產出繁體中文或英文版本，另提供雙語 Discord Markdown 摘要複製；後端 Pillow 同步提供 `/api/card/{platform}/{player}.png` 端點產出 `1200×630` 動態 Open Graph 社群預覽卡（支援真實頭貼合成、異常爆頭動態替換警示欄位與無快取預設降級卡）。
- **雙款戰術讀取動畫與三種視覺主題**：支援深色／淺色模式切換、SHD 圓環／ISAC 長條雙款隨機戰術讀取動畫，以及 **A.N.N.A. 叛變終端主題**（冷炭黑＋戰術朱紅，正常評級維持翠綠防誤判，且 PNG 戰報可同步套用）與 **獵人 EMP 干擾彩蛋特效**。
- **匿名化服務通道狀態指示器與 3 狀態維護橫幅**：導覽列即時顯示服務可用狀態，滑鼠懸停或手機點擊可展開檢視各節點健康狀態，並依在線數自動切換「全部在線／部分離線／全部離線」3 狀態維護橫幅（支援 `?preview_channel_status=partial|offline` 預覽）；公開 `/health` 僅輸出匿名節點編號、健康狀態與地區代碼（如 `JP`／`TW`／`SG`），絕不暴露任何 IP 或內部代號。

### 穩定性、選配擴充與安全權限
- **4 小時快取、Single-Flight 與防風控節流**：預設快取 **4 小時（240 分鐘）**（網頁查詢與 `/api/bot/` 共用），保留手動強制更新按鈕與 3 分鐘防刷冷卻；內建 Single-Flight 同目標併發請求合併與 `Semaphore(8)` 上游併發上限、全域 3 秒佇列、單 IP 限流與 429/403 雙向熔斷保護，並每日自動清理 30 天陳年純玩家快取與執行 `PRAGMA optimize`。
- **開箱即用單通道＋選配多通道憑證池**：**預設單機單組 Ubisoft 憑證即可完整開箱運作**；若公開站點有較高並發需求，亦可選配額外帳號與獨立代理組成多通道憑證池（支援主通道 `UBI_PROXY_URL` 與擴充通道 `UBI_ACC2`–`UBI_ACC10` 輪詢分流、異常自動 Failover、每日錯開滑動續期、第 2 層 HTTP Basic + TOTP 2FA 自動補登與每 25 分鐘主動 `rm_v1` 滾動續票，非自架必備），並可選配 Discord Webhook 異常告警與每週一 09:00 (UTC+8) 系統健康簡報。
- **外部 Bot 與自動化串接 API**：提供 `GET /api/bot/player/{username}` 與 `POST /api/bot/reports`，可供外部 Discord Bot 或自動化工作流（如 Webhook／n8n 等）對接，採獨立 `X-Bot-Api-Key` 常數時間驗證與分層限流，嚴格隔離於管理後台權限之外（詳見 [`docs/BOT_API.md`](docs/BOT_API.md)）。
- **社群舉報、多層權限後台與雲端收斂**：支援外部影片／截圖舉報（`/report`）與同目標自動歸併；後台（`/admin/reports`）實作 `owner`、`senior_admin`、`reviewer`、`triage_viewer` 四層 RBAC 權限、人工複核白名單、改名歷史追蹤（依 `profile_id`）與不可竄改操作稽核日誌；公開雲端模式（`DEPLOY_MODE=cloud`）自動對訪客隱藏本機驗證入口並鎖定 `/auth` 僅限站長存取。

---

## 快速啟動（Quick Start）

需求：**Python 3.11+**

```bash
# 1. 取得專案並建立虛擬環境
git clone https://github.com/CrazyXiaoJu/division2-shd-audit.git
cd division2-shd-audit
python -m venv .venv

# 2. 啟用虛擬環境
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 3. 安裝相依套件（雲端無瀏覽器部署可改用 requirements-cloud.txt）
pip install -r requirements.txt

# 4. 建立設定檔（可將 MOCK_MODE=true 先以離線模擬資料試跑）
cp .env.example .env

# 5. 啟動 Web 服務（預設監聽 http://127.0.0.1:8000）
uvicorn web.app:app --host 127.0.0.1 --port 8000

# 6. 執行單元測試
python -m pytest tests/ -q
```

### 目錄結構

```text
division2-shd-audit/
├── config/
│   └── weights.yaml              # 四項判斷標準與過濾器權重設定（支援熱重載）
├── data/
│   └── meta_loot.json            # 今日目標掉落 ★ 熱門（META）標記與定位設定
├── deploy/
│   ├── Caddyfile.example         # Caddy 反向代理與自動 HTTPS 範本
│   ├── backup_db.sh              # SQLite WAL 熱備份與 PRAGMA optimize 腳本
│   ├── enable_caddy_https.sh     # Caddy 安裝輔助腳本
│   ├── oracle_setup.sh           # Ubuntu VPS 初始化部署腳本
│   └── shd-audit.service         # systemd 服務設定（僅綁定 127.0.0.1:8000）
├── docs/
│   ├── screenshots/              # README 介面預覽截圖（繁中／英文）
│   └── BOT_API.md                # 外部 Discord Bot 串接 API 規格文件
├── scripts/
│   └── auto_sync_cloud.py        # 選用：手動推送本機憑證至雲端工具
├── src/
│   ├── analyzer/                 # 規則評估與綜合風險分析引擎
│   ├── bot/                      # 選用：內建 Discord Bot 範例模組
│   ├── core/                     # 評分器、母體 PR 與 18 項稱號、1200×630 分享卡繪製、目標掉落、多通道 Client、告警
│   ├── providers/                # Ubisoft API Provider 與離線 Mock Provider
│   ├── storage/                  # SQLite WAL 快取、快照、舉報、專屬稱號、RBAC 與稽核日誌
│   ├── cli.py                    # 命令列查詢工具
│   ├── config.py                 # 環境變數讀取
│   └── models.py                 # Pydantic 資料模型
├── web/
│   ├── app.py                    # FastAPI 主入口、安全標頭、雙層背景續期與週報／快取清理排程
│   ├── routes.py                 # 網頁路由、REST API、Bot API、分享卡 PNG 與匿名 /health
│   ├── static/                   # i18n.js、字型、卡片底圖、og-banner.png、掉落圖示與 Favicon
│   └── templates/                # Jinja2 戰術 HUD 前端模板
├── tests/                        # pytest 單元測試套件
├── .env.example                  # 環境變數範本（不含任何真實金鑰）
├── Dockerfile                    # 容器化建置檔
├── requirements.txt              # 本機完整相依套件
└── requirements-cloud.txt        # 雲端輕量相依套件（不含 Playwright）
```

### 核心環境變數一覽

| 變數名稱 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `DEPLOY_MODE` | `local` | 運行模式：`local`（本機驗證自用）或 `cloud`（VPS 免登入公開服務） |
| `MOCK_MODE` | `false` | 設為 `true` 可不登入 Ubisoft 帳號直接以模擬資料體驗介面 |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | 對外公開網址（供 OG 預覽卡、Discord 連結與告警使用） |
| `ADMIN_SYNC_KEY` | （空） | 站長（`owner`）主金鑰，保護後台、金鑰管理、權重重載與 `/auth` |
| `BOT_API_KEYS` | （空） | 選填；外部 Discord Bot 專用金鑰（格式 `名稱:隨機金鑰`，逗號分隔） |
| `OWNER_ALERT_WEBHOOK_URL` | （空） | 選填；站長私人 Discord Webhook 告警網址（未設定時靜默跳過） |
| `CACHE_TTL_HOURS` | `4` | 戰績自動快取有效時間（小時，預設 4 小時 = 240 分鐘） |
| `FORCE_REFRESH_COOLDOWN_SECONDS` | `180` | 單一特工手動強制更新冷卻秒數（預設 3 分鐘） |
| `UBI_OUTBOUND_MIN_INTERVAL_SECONDS` | `3.0` | 對 Ubisoft API 出站全域最小間隔秒數 |
| `IP_RATE_LIMIT_PER_MINUTE` | `10` | 單一 IP 每分鐘未命中快取之即時查詢上限 |
| `UBI_PROXY_URL` / `UBI_ACC2_*`–`UBI_ACC10_*` | （空）／`false` | 選配進階擴充；主通道代理與多帳號／多代理憑證池（預設單機單憑證即可運作，非必備） |

---

## 進階指南與部署方式（展開檢視）

<details>
<summary><strong>🤖 給零程式／無編譯經驗者：搭配 AI 寫程式助手上手指南</strong></summary>

如果你不熟悉終端機指令、Python 虛擬環境或伺服器設定，不需要硬啃指令手打。建議將本專案下載（或 Clone）到本機後，交給 AI 寫程式助手（如 **Antigravity、Cursor、Claude Code、Gemini CLI** 等）讀取專案檔案，讓 AI 依你的作業系統一步步協助安裝、建立 `.env`、啟動與排錯。

可直接複製以下萬用啟動提示詞貼給 AI 助手：

```text
我想在自己的環境啟動／部署這個 SHD-Audit 專案，我沒有太多程式或終端機經驗。
請先閱讀專案裡的 README.md 與 .env.example，然後依序問我以下問題再帶我一步步操作：
1. 我目前的作業系統（Windows / macOS / Linux），以及目標是「僅本機自己查戰績」還是「部署到 VPS 給社群 24/7 使用」？
2. 幫我檢查電腦是否已安裝 Python 3.11+，並建立虛擬環境與安裝相依套件。
3. 幫我從 .env.example 建立 .env，逐步引導我填入必要設定（例如 ADMIN_SYNC_KEY、PUBLIC_BASE_URL，或先開 MOCK_MODE=true 體驗）。
4. 啟動服務並在瀏覽器確認首頁與 /health 正常運作；過程中若出現任何錯誤訊息，請直接幫我解讀並修復。
```

</details>

<details>
<summary><strong>🚀 依自身環境選擇部署與二創方式（本機試跑／單機 VPS／選配多通道與 Bot API 串接）</strong></summary>

### 1. 本機試跑與權重研究（Windows / macOS / Linux）
- 不需要租 VPS 或網域，僅需 Python 3.11+ 與虛擬環境即可於 `http://127.0.0.1:8000` 啟動完整介面。
- `DEPLOY_MODE=local` 下可透過內建 `/auth`（或 `login_browser.py`）在本機完成一次 Ubisoft Connect 登入取票，憑證僅存於本機 `data/local_session.json`。
- 若只想先體驗介面與自訂 `config/weights.yaml` 門檻，將 `.env` 設為 `MOCK_MODE=true` 即可免帳號離線試跑。

### 2. 入門單機 VPS 24/7 部署（戰隊／社群自架）
- 專案針對低記憶體環境最佳化，**預設單機單組憑證**即可在任意入門級 **1GB RAM Linux VPS**（Ubuntu / Debian 等）穩定運行。
- **建議架構**：`systemd` 託管 `uvicorn`（`--host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 30`）＋ SQLite WAL ＋ 反向代理（如 **Caddy** 自動 HTTPS，範本見 `deploy/`），若前方掛載 CDN／Proxy（如 Cloudflare）限流器會自動讀取 `CF-Connecting-IP`。
- **定期備份**：可搭配 `cron` 每日執行 `deploy/backup_db.sh`，進行 SQLite WAL 線上熱備份與 `PRAGMA optimize;`。
- **Ubisoft `rm_v1` 實務注意事項**：
  1. **地區一致性（Geo-lock）**：`rememberMeTicket`（`rm_v1`）綁定核發時的國家／地區，首次取票請確保登入出口與伺服器位於相同地區，之後即由背景排程每 25 分鐘自動滾動續票。
  2. **單一實例滾動原則**：`rm_v1` 為單次消耗滾動機制（換發新票後舊票立即作廢），**切勿讓多個環境或主機同時共用同一組帳號票券**，以免互相覆蓋失效。

### 3. 進階選配：多帳號／多代理憑證池與外部 Bot／自動化串接
- **多通道憑證池（選配，非自架必備）**：一般個人或戰隊自架使用預設單組憑證即可；若公開站點有較高並發需求（例如線上示範站依公開流量另行擴充），可於 `.env` 選配主通道 `UBI_PROXY_URL` 與擴充通道 `UBI_ACC2_*`–`UBI_ACC10_*`，為額外帳號設定獨立的 SOCKS5 代理、獨立狀態檔與選配 2FA 自動補登（`TOTP_SECRET`）。系統會自動輪詢分流、異常瞬間 Failover，並在 `/health` 僅回報匿名節點狀態與地區代碼。
- **外部 Discord Bot／自動化工作流串接**：除內建範例 `src/bot/discord_bot.py` 外，推薦透過專屬 REST API（`GET /api/bot/player/{username}`、`POST /api/bot/reports`）整合至外部 Discord Bot 或自動化工作流（如 Webhook／n8n 等），支援查詢、舉報提交與獨立金鑰權限隔離。完整規格請參閱 [`docs/BOT_API.md`](docs/BOT_API.md)。

</details>

<details>
<summary><strong>🔑 取得 Ubisoft <code>rememberMeTicket</code> 完整步驟（空頭帳號建議＋F12 腳本）</strong></summary>

### 事前注意事項（重要）
1. **建議使用免費註冊的空頭小號**：查詢玩家公開統計**不需要購買《全境封鎖 2》本體**，直接免費註冊一組專用 Ubisoft 帳號即可，避免與個人主帳號混用。
2. **地區一致性（Geo-lock）**：Ubisoft 核發的 `rememberMeTicket`（`rm_v1`）綁定登入時的國家／地區。若你要部署到海外 VPS，登入取票時請確保瀏覽器出口與 VPS 位於相同地區（例如透過 VPS 建立臨時 SSH SOCKS5 隧道讓瀏覽器走一次登入）。
3. **抓完票後「直接關閉分頁／視窗」，絕對不要點擊登出**：點擊 Ubisoft 網站的「登出」按鈕會立即作廢剛剛核發的票券。

### 方法一：本機一鍵自動取票（最簡單，適合 `DEPLOY_MODE=local`）
1. 確認已安裝完整依賴並初始化 Playwright 瀏覽器：
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```
2. 執行 `python login_browser.py`（或啟動服務後前往 `http://127.0.0.1:8000/auth`），在彈出的視窗中勾選 **「記住我（Remember me）」** 完成登入。
3. 程式會自動攔截並將憑證保存至 `data/local_session.json`；**存檔成功後直接關閉視窗即可**。

### 方法二：純瀏覽器 F12 手動抓取（免裝 Playwright，適合直接填入 VPS 的 `.env`）
1. 開啟無痕視窗前往 Ubisoft Connect 登入頁（`https://connect.ubisoft.com/`），**先不要按登入**。
2. 按 **`F12`** 開啟開發者工具，切到 **Console（主控台）** 分頁，貼上並執行以下輔助腳本（僅在記憶體中攔截並印出本次登入回應的 `rememberMeTicket`，不會外傳任何資料）：
   ```javascript
   (() => {
     const origFetch = window.fetch;
     window.fetch = async (...args) => {
       const res = await origFetch(...args);
       try {
         const url = typeof args[0] === 'string' ? args[0] : (args[0] && args[0].url) || '';
         if (url.includes('/v3/profiles/sessions')) {
           const clone = res.clone();
           const data = await clone.json();
           if (data && data.rememberMeTicket) {
             console.log('%c[SHD-Audit] 已擷取 rememberMeTicket（請直接複製下方完整字串）：', 'color:#FF6B00;font-weight:bold');
             console.log(data.rememberMeTicket);
           }
         }
       } catch (_) {}
       return res;
     };
     console.log('[SHD-Audit] 攔截器已就緒，請勾選「記住我」後登入。');
   })();
   ```
3. 回到頁面勾選 **「記住我」** 並完成登入，Console 即會印出一串以 `ewogIC...` 開頭、由兩個 `.` 分隔三段的 JWE 字串（若未觸發 `fetch`，也可切到 **Network** 分頁篩選 `sessions`，點開 `POST /v3/profiles/sessions` 的 Response JSON 複製 `rememberMeTicket` 欄位）。
4. 複製完整字串填入 `.env` 的 `UBI_REMEMBER_ME_TICKET=`（留意前後不可多出空白或換行），**然後直接關閉該無痕視窗（切勿點登出）**。

</details>

<details>
<summary><strong>🛡️ 管理員後台 <code>/admin/reports</code> 金鑰格式與多層權限登入方式</strong></summary>

### 1. 設定站長主金鑰（`owner`）
在 `.env` 中設定高強度隨機字串作為 `ADMIN_SYNC_KEY`（可用下列指令快速產生）：
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```
- `ADMIN_SYNC_KEY` 代表最高權限 **`owner`（站長）**，同時保護 `/admin/reports` 後台、團隊金鑰核發、專屬稱號管理、`/weights` 權重熱重載，以及 `DEPLOY_MODE=cloud` 下的 `/auth` 路由。
- 可透過 `OWNER_DISPLAY_NAME` 自訂站長對外顯示的審核簽名（預設為 `站長`）。

### 2. 登入後台與核發團隊審核金鑰（RBAC）
1. 啟動服務後開啟 `http://127.0.0.1:8000/admin/reports`（或你的網域 `/admin/reports`）。
2. 在登入框貼上 `ADMIN_SYNC_KEY` 即可取得 `owner` 身分進入後台。
3. 切至 **「金鑰管理」** 分頁，可為社群管理團隊核發獨立金鑰並綁定專屬簽名（不可冒名、可隨時撤銷）：
   - **`senior_admin`（高階管理員）**：審核舉報、檢視操作稽核日誌、管理人工複核白名單與撤銷紀錄。
   - **`reviewer`（一般審核員）**：核准／駁回社群舉報與手動建檔（不可操作白名單或撤銷）。
   - **`triage_viewer`（初審觀察員）**：唯讀檢視待審舉報與新增初審備註。
4. 若本機測試需要一組固定非站長金鑰，也可於 `.env` 選填 `TEST_REVIEW_KEY` 與 `TEST_REVIEW_KEY_ROLE=senior_admin`（或 `reviewer` / `triage_viewer`）。

</details>

<details>
<summary><strong>🩺 常見首次啟動錯誤排解（FAQ）</strong></summary>

| 常見現象／錯誤訊息 | 原因說明 | 排解方式 |
| :--- | :--- | :--- |
| **`HTTP 401: ClientIp country doesn't match`** | `rememberMeTicket` 有地區鎖（Geo-lock），取票時的國家／地區與目前伺服器 IP 不一致 | 確認取票瀏覽器與執行服務的主機位於同地區，重新取一次票並覆寫 `.env` 與刪除舊的 `data/local_session.json` |
| **`HTTP 401: Nonce was not found` 或 `Ticket is invalid`** | 常見三種原因：(1) 多台主機同時共用同一組小號票券互搶滾動；(2) 抓完票後誤按了網站「登出」；(3) 貼進 `.env` 時多複製了空白或字元 | 確保同一組小號只給單一實例使用、抓完票直接關分頁不按登出，並檢查 `.env` 中 `UBI_REMEMBER_ME_TICKET` 無多餘字元 |
| **`ModuleNotFoundError` 或 `ImportError: socksio`** | 尚未啟用 `.venv` 虛擬環境，或安裝依賴時漏裝 SOCKS 代理套件 | 先啟用 `.venv`，再執行 `pip install -r requirements.txt`（或 `pip install "httpx[socks]"`） |
| **`Address already in use`（埠號 8000 衝突）** | 本機 8000 埠已被其他程式佔用 | 改用其他埠啟動，例如 `uvicorn web.app:app --host 127.0.0.1 --port 8080` |
| **本機 `/auth` 無法啟動瀏覽器（Playwright 報錯）** | 尚未下載 Playwright 內建 Chromium 瀏覽器 | 執行 `playwright install chromium` 後再試，或改用上方「方法二：純瀏覽器 F12 手動抓取」 |
| **雲端模式開啟 `/auth` 回傳 `403` 或找不到入口** | 此為預期安全設計：`DEPLOY_MODE=cloud` 會自動對公開訪客隱藏並鎖定 `/auth` | 先至 `/admin/reports` 以 `owner` 主金鑰登入，即可存取 `/auth` |

</details>

---

## 免責聲明與授權

- **非官方聲明**：本專案為非官方開源專案，與 Ubisoft Entertainment 及 Massive Entertainment 無任何合作或從屬關係。所有遊戲名稱、商標與原始統計資料權利均歸原廠所有。
- **數據僅供參考**：所有風險評分、母體 PR 排行與流派稱號皆基於公開統計資料與透明門檻推算，可能受遊戲改版、高難度模式或官方 API 統計延遲／誤差影響，**僅供個人研究與社群討論參考，請勿將單一數值作為封鎖、公審或處分依據**。
