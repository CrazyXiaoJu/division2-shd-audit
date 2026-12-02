# SHD-Audit

> 《全境封鎖 2》（Tom Clancy's The Division 2）跨平台戰績查詢與透明化異常數據分析工具

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Live Site](https://img.shields.io/badge/Online-shd--audit1.com-FF6B00)](https://shd-audit1.com/)

**SHD-Audit** 是一套以 **Python + FastAPI + SQLite（WAL 模式）** 打造的開源玩家戰績分析與社群協作工具，可在一般個人電腦或 1GB RAM 的低階 VPS 上長期穩定運行。所有風險評分門檻與防誤判規則皆集中於公開的 [`config/weights.yaml`](config/weights.yaml)，將官方公開統計整理為具可解釋性的指標報告，協助玩家與社群管理員客觀檢視異常線索。

- **線上展示站點**：[https://shd-audit1.com/](https://shd-audit1.com/)（免登入即可查詢）
- **Discord Bot 串接文件**：[`docs/BOT_API.md`](docs/BOT_API.md)

---

## 介面預覽

> 目前尚未放入實機截圖，可將截圖依下列建議路徑加入 `docs/screenshots/` 後取消註解下方圖片連結：
>
> | 建議檔名 | 建議展示畫面 |
> | :--- | :--- |
> | `docs/screenshots/home-dark.png` | 首頁單人查詢、四項判斷依據明細與母體 PR 排行（深色模式） |
> | `docs/screenshots/report-card.png` | 一鍵匯出 2 倍高清 PNG 戰報圖與 18 項特工稱號 |
> | `docs/screenshots/anna-mode.png` | A.N.N.A. 叛變終端主題與頂部匿名三通道服務狀態面板 |

<!--
![SHD-Audit 首頁與戰績報告](docs/screenshots/home-dark.png)
![2 倍高清 PNG 戰報圖](docs/screenshots/report-card.png)
![A.N.N.A. 叛變終端主題](docs/screenshots/anna-mode.png)
-->

---

## 核心功能

### 戰績查詢與透明化分析
- **跨平台查詢與自動偵測**：支援 PC（Ubisoft）、PlayStation（PSN）、Xbox（XBL）；批次掃描（`/batch`）支援多行一次貼上自動拆分、跨平台自動偵測、失敗目標分類重試、CSV 匯出與 **1v1 並排對照視窗**。
- **四項公開判斷標準與防誤判保護**：依 [`config/weights.yaml`](config/weights.yaml) 計算風險分（每小時爆頭數與真實爆頭率 40 分、開放世界／戰隊 XP 速率 20 分、擊殺與產出效率 30 分、真實 PvP 異常 10 分），內建「毒性暗區 PvE 誤記過濾器」與「爆頭擊殺倒掛標記」；功勳分數與每小時總命中僅供展示不計分。
- **母體百分位排行與 18 項特工流派稱號**：以本站快取母體計算各項核心指標的 PR 百分位對比，並自動歸納 18 項流派／派系／資歷稱號（如技能電工、獵頭狙擊手、全火輸出手、暗區老獵人等），點擊任一稱號即可檢視完整觸發條件與門檻說明。
- **歷史快照區間趨勢**：每日節流紀錄特工快照（`player_snapshots`），累積多筆紀錄後自動呈現近期區間增量趨勢。

### 視覺呈現、戰報匯出與互動體驗
- **2 倍高清 PNG 戰報圖片**：純前端 Canvas 一鍵生成 2x 高解析度戰報圖（含基礎戰績、四項依據與流派稱號），另提供 Discord Markdown 摘要複製與動態 Open Graph 社群預覽卡。
- **雙款戰術讀取動畫與三種視覺主題**：支援深色／淺色模式切換、SHD 圓環／ISAC 長條雙款隨機戰術讀取動畫，以及 **A.N.N.A. 叛變終端主題**（冷炭黑＋戰術朱紅，正常評級維持翠綠防誤判，且 PNG 戰報可同步套用）與 **獵人 EMP 干擾彩蛋特效**。
- **匿名化三通道服務狀態指示器**：導覽列即時顯示通道可用數（例如 `運作中 (3/3)`），滑鼠懸停或手機點擊可展開檢視 `通道 1 / 通道 2 / 通道 3` 狀態；公開 `/health` 僅輸出匿名編號與健康布林值，不暴露任何 IP、地區或內部代號。

### 穩定性、多通道分流與安全權限
- **4 小時快取與防風控節流**：預設快取 **4 小時（240 分鐘）**（網頁查詢與 `/api/bot/` 共用），保留手動強制更新按鈕與 3 分鐘防刷冷卻；對外請求具備全域 3 秒佇列、單 IP 限流與 429/403 雙向熔斷保護。
- **多通道憑證池與自動 Failover**：支援多組獨立出口與獨立狀態檔（輪詢分流、任一通道逾時或異常立即無縫切換、背景每 25 分鐘獨立執行 `rm_v1` 滾動續票），並可選配 Discord Webhook 異常告警。
- **Discord Bot 專屬串接 API**：提供 `GET /api/bot/player/{username}` 與 `POST /api/bot/reports`，採獨立 `X-Bot-Api-Key` 常數時間驗證與分層限流，嚴格隔離於管理後台權限之外（詳見 [`docs/BOT_API.md`](docs/BOT_API.md)）。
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
├── deploy/
│   ├── Caddyfile.example         # Caddy 反向代理與自動 HTTPS 範本
│   ├── backup_db.sh              # SQLite WAL 熱備份與 PRAGMA optimize 腳本
│   ├── enable_caddy_https.sh     # Caddy 安裝輔助腳本
│   ├── oracle_setup.sh           # Ubuntu VPS 初始化部署腳本
│   └── shd-audit.service         # systemd 服務設定（僅綁定 127.0.0.1:8000）
├── docs/
│   └── BOT_API.md                # 外部 Discord Bot 串接 API 規格文件
├── scripts/
│   └── auto_sync_cloud.py        # 選用：手動推送本機憑證至雲端工具
├── src/
│   ├── analyzer/                 # 規則評估與綜合風險分析引擎
│   ├── bot/                      # 選用：內建 Discord Bot 範例模組
│   ├── core/                     # 評分器、母體 PR 與 18 項稱號、多通道 Client、告警
│   ├── providers/                # Ubisoft API Provider 與離線 Mock Provider
│   ├── storage/                  # SQLite WAL 快取、快照、舉報、RBAC 金鑰與稽核日誌
│   ├── cli.py                    # 命令列查詢工具
│   ├── config.py                 # 環境變數讀取
│   └── models.py                 # Pydantic 資料模型
├── web/
│   ├── app.py                    # FastAPI 主入口、安全標頭與 25 分鐘背景續票排程
│   ├── routes.py                 # 網頁路由、REST API、Bot API 與匿名 /health
│   ├── static/                   # SHD／A.N.N.A. 圖示與 Favicon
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
| `UBI_ACC2_*` / `UBI_ACC3_*` | `false` | 選填；啟用多通道憑證池與獨立 SOCKS5 出口（詳見 `.env.example`） |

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
<summary><strong>🚀 依自身環境選擇部署與二創方式（本機試跑／單機 VPS／多通道分流／Discord Bot 串接）</strong></summary>

### 1. 本機試跑與權重研究（Windows / macOS / Linux）
- 不需要租 VPS 或網域，僅需 Python 3.11+ 與虛擬環境即可於 `http://127.0.0.1:8000` 啟動完整介面。
- `DEPLOY_MODE=local` 下可透過內建 `/auth`（或 `login_browser.py`）在本機完成一次 Ubisoft Connect 登入取票，憑證僅存於本機 `data/local_session.json`。
- 若只想先體驗介面與自訂 `config/weights.yaml` 門檻，將 `.env` 設為 `MOCK_MODE=true` 即可免帳號離線試跑。

### 2. 低成本／免費單機 VPS 24/7 部署（戰隊／社群自架）
- 專案針對低記憶體環境最佳化，**單核 1GB RAM 主機**（如 Oracle Always Free 或入門 VPS）即可穩定運行。
- **建議架構**：`systemd` 託管 `uvicorn`（`--host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 30`）＋ SQLite WAL ＋ **Caddy** 自動 HTTPS（範本見 `deploy/`）＋ 前方掛載 Cloudflare Proxy（限流器自動讀取 `CF-Connecting-IP`）。
- **定期備份**：可搭配 `cron` 每日執行 `deploy/backup_db.sh`，進行 SQLite WAL 線上熱備份與 `PRAGMA optimize;`。
- **Ubisoft `rm_v1` 實務注意事項**：
  1. **地區一致性（Geo-lock）**：`rememberMeTicket`（`rm_v1`）綁定核發時的國家／地區，首次取票請確保登入出口與 VPS 位於相同地區，之後即由背景排程每 25 分鐘自動滾動續票。
  2. **單一實例滾動原則**：`rm_v1` 為單次消耗滾動機制（換發新票後舊票立即作廢），**切勿讓多個環境或主機同時共用同一組帳號票券**，以免互相覆蓋失效。

### 3. 多通道分流與外部 Discord Bot API 串接（進階擴充）
- **多通道憑證池**：當查詢量成長時，可於 `.env` 啟用 `UBI_ACC2_*`、`UBI_ACC3_*`，為每組額外帳號配置獨立的本機 SOCKS5 代理（例如 WireGuard / SSH 內網隧道）與獨立狀態檔（`data/local_session_acc2.json`、`data/local_session_acc3.json`）。系統會自動輪詢分流、異常瞬間 Failover，並在 `/health` 僅回報匿名編號（`通道 1`、`通道 2`、`通道 3`）。
- **串接既有 Discord Bot**：除內建範例 `src/bot/discord_bot.py` 外，推薦透過專屬 REST API（`GET /api/bot/player/{username}`、`POST /api/bot/reports`）整合至你現有的 Discord Bot，支援 Slash Command 查詢、Modal 彈窗舉報與獨立金鑰權限隔離。完整請求／回應格式請參閱 [`docs/BOT_API.md`](docs/BOT_API.md)。

</details>

---

## 免責聲明與授權

- **非官方聲明**：本專案為非官方開源專案，與 Ubisoft Entertainment 及 Massive Entertainment 無任何合作或從屬關係。所有遊戲名稱、商標與原始統計資料權利均歸原廠所有。
- **數據僅供參考**：所有風險評分、母體 PR 排行與流派稱號皆基於公開統計資料與透明門檻推算，可能受遊戲改版、高難度模式或官方 API 統計延遲／誤差影響，**僅供個人研究與社群討論參考，請勿將單一數值作為封鎖、公審或處分依據**。
- **授權條款**：本專案以 [MIT License](LICENSE) 開源釋出，歡迎自由使用、修改與二次部署。
