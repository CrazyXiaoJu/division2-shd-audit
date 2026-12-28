🌐 **繁體中文** | [English](README.en.md)

# SHD-Audit

> 《全境封鎖 2》（Tom Clancy's The Division 2）跨平台戰績查詢與透明化異常數據分析工具

[![CI](https://github.com/CrazyXiaoJu/division2-shd-audit/actions/workflows/ci.yml/badge.svg)](https://github.com/CrazyXiaoJu/division2-shd-audit/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/Version-v2.4.0-FF6B00)](https://github.com/CrazyXiaoJu/division2-shd-audit/releases/tag/v2.4.0)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-shd--audit1.com-FF6B00)](https://shd-audit1.com/)
[![Language](https://img.shields.io/badge/UI-繁體中文%20%7C%20English-0EA5E9)](https://shd-audit1.com/?lang=en)

**SHD-Audit** 是一套以 **Python + FastAPI + SQLite（WAL 模式）** 打造的開源玩家戰績分析與社群協作工具，**預設單機搭配單組 Ubisoft 憑證即可完整開箱運作**，可在一般個人電腦或任意入門級 1GB RAM Linux VPS 上長期穩定運行。所有風險評分門檻與防誤判規則皆集中於公開的 [`config/weights.yaml`](config/weights.yaml)，將官方公開統計整理為具可解釋性的指標報告，協助玩家與社群管理員客觀檢視異常線索。

- **線上示範站點（Live Demo）**：[https://shd-audit1.com/](https://shd-audit1.com/)（支援 `繁體中文 / English` 雙語切換，免登入即可查詢）
- **Discord Bot／自動化串接文件**：[`docs/BOT_API.md`](docs/BOT_API.md)
- **可選 `/recruit` 志願者招募範本設定指南**：[`docs/recruit_setup.md`](docs/recruit_setup.md)（預設關閉 `RECRUIT_ENABLED=false`）

---

## 介面預覽

### 單人查詢、四項判斷標準與母體 PR 排行（深色模式）
![SHD-Audit 首頁與戰績報告](docs/screenshots/home-dark.png)

### 一鍵匯出 PNG 戰報
![PNG 戰報](docs/screenshots/report-card.png)

### A.N.N.A. 叛變終端主題與匿名服務健康狀態面板
![A.N.N.A. 叛變終端主題](docs/screenshots/anna-mode.png)
<sub>註：示範截圖取自公開示範站（依公開流量另行擴充為多通道）；一般單機自架預設即為單組憑證開箱運作。</sub>

### 戰術引導助手（選用功能，預設關閉）

本專案內建選用之桌面端左下角互動式戰術引導助手（僅於 `>= 1024px` 桌面寬螢幕掛載），支援 **Kestrel（紅隼）** 與 **Warden（守望）** 雙角色切換、**突擊／便衣**雙套裝切換、**S / M / L / XL** 四段縮放，並會依據特工查核結果即時切換戰術台詞與快捷操作按鈕（判讀戰報、複製 Discord 報告等）。

> **預設為關閉狀態**：開源版預設維持純淨版面（`ENABLE_TACTICAL_GUIDE=false`）。若需於自架環境啟用，請於 `.env` 加入以下設定後重啟服務：
> ```dotenv
> ENABLE_TACTICAL_GUIDE=true
> ```

| Kestrel（紅隼）突擊套裝與待機卡片 | Kestrel（紅隼）便衣套裝與 S/M/L/XL 縮放 |
| :---: | :---: |
| ![紅隼突擊套裝](docs/screenshots/guide-kestrel-tactical.png) | ![紅隼便衣與縮放](docs/screenshots/guide-kestrel-casual.png) |
| 紅隼突擊戰術服裝搭配首頁待機互動引導卡片。 | 即時切換便衣造型與 S / M / L / XL 四段顯示尺寸。 |

| Warden（守望）角色切換 | 查核結果情境台詞與快捷操作 |
| :---: | :---: |
| ![守望角色切換](docs/screenshots/guide-warden.png) | ![查核結果情境台詞](docs/screenshots/guide-audit-action.png) |
| 一鍵切換為男性特工守望（Warden）與終端待機台詞。 | 依查核風險結果觸發對應台詞，並提供複製 Discord 報告等快捷鍵。 |

---

## 開源自架模組總覽

SHD-Audit 採「核心開箱即用＋進階模組依需啟用」設計，自架者可視社群需求決定是否開啟會員綁定或志願者招募頁面：

### 1. 核心預設功能（開箱即用）
無須額外申請 Discord OAuth2 或設定會員系統，啟動後預設即完整具備以下功能：
- 單人跨平台戰績稽核、批次掃描（`/batch`）與 1v1 並排對照
- 四項公開透明風險評分、母體 PR 排行與 18 項流派稱號
- 一鍵生成 PNG 戰報圖片、`1200×630` 社群預覽分享卡與雙語 Discord 摘要
- 全站 **Full Light / Dark 雙主題**（含管理後台 [`web/static/admin_theme.css`](web/static/admin_theme.css) 語意 CSS 變數，`html.light !important` 減少 66%）、**`zh-TW` / `en` 1,211 組雙語鍵對齊與即時熱切換**（修復 `/recruit` `nav.*` 原始鍵、表單 `①→②→③` 連續編號與重複 `Data: ProtoTrack.gg` 頁尾），以及每日／每週目標掉落整合（`Data: ProtoTrack.gg`）
- 多層權限管理員後台（`/admin/reports`），內建 **防外流浮水印亮色自動調色**（`web/static/admin_guard.js`）、**Custom Title 徽章與 ID 配色深／淺背景即時預覽**，以及外部 Bot API

### 2. 可選啟用模組：YAML 驅動 `/recruit` 志願者招募範本（預設關閉）
- **預設關閉**：開源版預設 `RECRUIT_ENABLED=false`（關閉時 `/recruit` 回傳 `404` 且不顯示於公開導覽列）。
- **彈性自訂**：可複製 [`config/recruit.example.yaml`](config/recruit.example.yaml) 為 `config/recruit.yaml`（已列於 `.gitignore`），自訂資格條件、角色名額、動態調查題目與 FAQ；詳見 [`docs/recruit_setup.md`](docs/recruit_setup.md)。

### 3. 可選啟用模組：Discord 社群登入與特工檔案綁定（預設關閉）
- **開關方式**：若僅需純戰績查詢站，保持 Discord 相關環境變數留空即可（預設關閉，前台不顯示登入入口）；有需要時再於 `.env` 填入 `DISCORD_CLIENT_ID`、`DISCORD_CLIENT_SECRET`、`DISCORD_REDIRECT_URI` 與 `SESSION_SECRET` 即可啟用。
- **全體 Discord 使用者開放或單群白名單**：`DISCORD_ALLOWED_GUILD_IDS` 留空時，開放所有通過 Discord OAuth2 驗證的使用者登入綁定（僅請求最小 `identify` 權限，不要求群組成員權限）；若填入伺服器 ID（逗號分隔），則僅限指定伺服器成員登入。
- **隨機驗證通道派發與查詢池共用**：啟用綁定後，Ubisoft 好友驗證可直接與既有的單帳號或多帳號分流查詢池共用，無須額外準備專用驗證帳號：
  - **預設自動隨機派發（`UBI_VERIFY_CHANNEL_INDEX` 留空）**：每次認領隨機從所有健康在線的查詢通道派發驗證帳號，並於 10 分鐘挑戰期間鎖定該通道。
  - **指定或專職模式（設定 `UBI_VERIFY_CHANNEL_INDEX`）**：可鎖定特定通道負責驗證；若搭配多帳號分流查詢池並設定 `UBI_VERIFY_DEDICATE_CHANNEL=true`，可將該通道自戰績查詢輪詢中獨立出來專職驗證。
- **戰績頁內嵌個人化設定與防誤判揭露**：
  - 通過 Discord 登入並完成 Ubisoft Connect 好友邀請驗證後，即可自助綁定與解除綁定（`CLAIM_MAX_PROFILES_PER_USER` 預設 `1`，含解綁冷卻防護）。
  - 已綁定玩家可直接在自己的戰績頁展開「個人化稱號與特效內嵌面板」，套用預設漸層／全息樣板或自訂純色／漸層／全息配色（每人最多 3 組自訂稱號），並支援**逐一勾選隱藏系統流派稱號**；若玩家戰績處於**異常狀態**，系統仍會**強制公開揭露流派稱號**並聯動 **A.N.N.A.** 叛變主題。
  - 管理員後台（`/admin/reports`）提供「V2.0 綁定總覽」唯讀統計分頁（`reviewer` 以上權限），且管理員頒發的永久專屬稱號優先權高於玩家自訂設定。

![V2.0 個人化稱號與特效內嵌面板](docs/screenshots/v2-customization-panel.png)

---

## 核心功能

### 戰績查詢與透明化分析
- **跨平台自動偵測查詢（PC / PSN / Xbox）**：單人查詢與批次掃描皆支援自動偵測跨平台（優先命中 4 小時快取，無紀錄平台自動跳過並於全平台空紀錄時遮罩個資）。批次掃描（`/batch`）另提供名單自動清洗去重、失敗重試、CSV 匯出與 **1v1 並排對照視窗**。
- **四項公開判斷標準與關鍵指標 `?` 說明（`/weights`）**：依 [`config/weights.yaml`](config/weights.yaml) 計算風險分（總分上限 `min(100.0, total)`：爆頭表現 45、XP 速率 20、擊殺效率 30、PvP 異常 10），並提供 `/methodology` 統計方法論附錄、`/api/baseline/summary` 母體基準摘要與主要數據旁的 `?` 客觀說明氣泡：
  - **四級分數線與標籤**：`CLEAN`（`< 25` 正常）、`WATCHLIST`（`25–44.9` 數據偏高）、`SUSPICIOUS`（`45–64.9` 數據異常）、`HIGH_RISK`（`>= 65` 高風險），以及 **認證白名單**（`WHITELIST_OVERRIDE`，覆寫總分並保留原始分 `raw_score`）。
  - **Track 1 爆頭階梯（`headshots_per_hour`）**：`< 600: 0`、`600–699: 10`、`700–999: 20`、`1,000–1,299: 35`、`>= 1,300: 45`。
  - **4 條 `HIGH_RISK (85.0)` 硬覆寫**：`>= 1,600 HS/h` 單軌紅線、`>= 1,000 HS/h` 且（`HS% >= 30%` 或 `BS/HS < 2.0`）、`>= 1,300 HS/h` 且 `T2+T3+T4 >= 8`、`EXTREME_XP_ANOMALY`。
  - **防誤判與特殊標記**：內建 `SKILL_HIT_INFLATION`（電工／氧化劑命中膨脹特徵，僅豁免 Rule 3、絕不豁免 Rule 1）、`AFK_KILL_FARM`、`WHITELIST_OVERRIDE`，並保留「毒性暗區 PvE 誤記過濾器」與「爆頭擊殺倒掛標記」。
- **母體百分位排行與 18 項特工流派稱號**：以本站快取母體計算各項核心指標的 PR 百分位，並自動頒發 18 項流派、派系與資歷稱號（點擊可檢視完整觸發條件）。
- **管理員「永久專屬稱號」與 ID 配色預覽（Classic / Solid / Gradient / Holographic）**：管理員可為特定 `profile_id` 核發與線上編輯（`PATCH`）永久專屬稱號，支援預設樣式（Classic）與**自訂純色（Solid）／雙色漸層（Gradient）／三色全息（Holographic）徽章及 ID 特效**，後台內建**深／淺背景即時預覽**，並獨立保存同步套用於網頁、PNG 戰報與社群分享卡。
- **歷史快照增量、近期活躍觀察與背景低優先序輪詢**：透過 `player_snapshots`（智慧去重）與 `monitored_targets` 追蹤近期活躍區間變化與趨勢；可選配啟用 `bg_poller` 背景低優先序輪詢與白名單隨機抽檢（週期、jitter、退避與抽檢區間全由環境變數控制，預設關閉），公開查詢與 `/api/bot/` 嚴格維持僅讀取 `passive_24h` 與 `manual` 快照。

### 視覺呈現、戰報匯出與互動體驗
- **Full Light / Dark 雙主題與 `admin_theme.css` 語意變數**：全站前台與管理後台皆完整支援深色／淺色雙主題切換；管理後台樣式已抽離至 [`web/static/admin_theme.css`](web/static/admin_theme.css) 並採用 `:root` / `html.light` 語意 CSS 變數（亮色模式 `!important` 減少 66%），改善內部備註、摘要預覽、展開抽屜與稱號膠囊的閱讀對比度。另提供 SHD 圓環／ISAC 長條雙款讀取動畫，以及 **A.N.N.A. 叛變終端主題**（冷炭黑＋戰術朱紅，正常評級維持翠綠防誤判，PNG 戰報亦可同步套用）。
- **防外流浮水印亮色自動調色**：管理後台 [`web/static/admin_guard.js`](web/static/admin_guard.js)（預設由 `ADMIN_WATERMARK_ENABLED=true` 啟用）監聽深／淺主題切換，自動調整對角浮水印墨色濃度與頂部審核警語橫幅樣式，確保深色與淺色背景皆清晰可辨且不干擾閱讀。
- **`zh-TW` / `en` 1,211 組雙語鍵對齊與即時熱切換**：預設繁體中文，導覽列支援 `繁中 | EN` 即時熱切換與 `?lang=en` 分享連結，涵蓋首頁（`/`）、批次掃描（`/batch`）、舉報申覆（`/report`）、判斷標準（`/weights`）、方法論（`/methodology`）、更新日誌（`/changelog`）、志願者招募（`/recruit`）與管理後台（`/admin/reports`），具備 `nav.*` 雙語回退保護並已移除頁尾重複的 `Data: ProtoTrack.gg` 字樣。
- **每日與每週目標掉落 & 戰術引導助手（`Data: ProtoTrack.gg`）**：於 `>= 1440px` 寬螢幕右側固定顯示每日／每週目標戰利品（窄螢幕收合），本機快取 ProtoTrack.gg 資料與圖標、對齊每日 `16:00 UTC+8` 重置倒數並以 `data/meta_loot.json` 標記 **★ 熱門（META）** 裝備；`Data: ProtoTrack.gg` 標註嚴格僅用於每日／每週目標掉落與選用 Guide Widget。
- **PNG 戰報預覽彈窗、Discord 摘要複製與 `1200×630` 社群分享卡**：純前端 Canvas 一鍵生成高解析度 PNG 戰報（支援剪貼簿複製／下載）與雙語 Discord Markdown 報告；後端 Pillow（`/api/card/{platform}/{player}.png`）同步產出 `1200×630` 動態 Open Graph 分享卡，支援真實頭貼合成與異常警示欄位替換。
- **URL 深層連結、短 UUID 複製與快捷鍵**：查詢後自動同步 `?u=<ID>&p=<平台>` 網址，點擊短 UUID 膠囊可複製完整 `profile_id`；支援本機最近查詢紀錄、釘選收藏、`/` 聚焦與 `Esc` 關閉彈窗。

### 穩定性、選配擴充與安全權限
- **4 小時快取、Single-Flight 與防風控節流**：網頁與 `/api/bot/` 共用 **4 小時（240 分鐘）** 快取，提供冷卻保護的手動強制更新按鈕；內建 Single-Flight 併發合併、上游節流與併發保護、單 IP 限流、429/403 雙向熔斷與每日陳年快取清理（`PRAGMA optimize`）。
- **開箱即用單通道＋選配多帳號憑證池**：**預設單組 Ubisoft 憑證即可開箱運作**；高並發站點可選配主通道代理（`UBI_PROXY_URL`）與多帳號／多代理憑證池進行輪詢分流、Failover、2FA TOTP 自動補登與主動續票，並支援 Discord Webhook 異常告警與每週健康簡報。
- **本機驗證（`/auth`）、Discord 登入綁定與可設定 `/recruit` 範本**：本機模式提供 `/auth` 一鍵瀏覽器取票（`DEPLOY_MODE=cloud` 自動對公開訪客隱藏並鎖定為 `owner` 專用）；可選啟用 Discord OAuth2 單群／全體登入與特工檔案認領；另內建 YAML 驅動通用版 `/recruit` 志願者招募範本（預設 `RECRUIT_ENABLED=false` 關閉並回傳 `404`，詳見 [`docs/recruit_setup.md`](docs/recruit_setup.md)）。
- **社群舉報、多層權限管理後台與系統健康監控**：支援公開舉報與白名單申覆（`/report`，申覆需完成 Discord 登入與 Ubisoft 帳號綁定驗證）；管理後台（`/admin/reports`）具備 `owner`、`senior_admin`、`reviewer`、`triage_viewer` 四層 RBAC，整合舉報與認證名單、多筆記審核時間軸、V2.0 綁定總覽、專屬稱號管理、不可竄改稽核日誌與系統健康／使用統計。公開 `/health` 僅回傳必要健康狀態，詳細遙測須驗證管理員金鑰或 `INTERNAL_ADMIN_TOKEN`。
- **外部 Discord Bot 與自動化串接 API**：提供 `GET /api/bot/player/{username}` 與 `POST /api/bot/reports` 供 Discord Bot 或自動化工作流串接，採獨立 `X-Bot-Api-Key` 驗證與分層限流，與管理權限完全隔離，維持既有欄位與評級 enum **100% 向下相容**並提供公開快照時間軸摘要（`timeline_summary`，僅採計 `passive_24h`／`manual`）（詳見 [`docs/BOT_API.md`](docs/BOT_API.md)）。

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
│   ├── public_changelog.json     # 站內 /changelog 公開更新日誌資料
│   ├── recruit.example.yaml      # 可選：通用版 /recruit 志願者招募設定範本（預設關閉）
│   └── weights.yaml              # 四項判斷標準與過濾器權重設定（支援熱重載）
├── data/
│   └── meta_loot.json            # 今日目標掉落 ★ 熱門（META）標記與定位設定
├── deploy/
│   ├── Caddyfile.example         # Caddy 反向代理與自動 HTTPS 範本
│   ├── backup_db.sh              # SQLite WAL 熱備份與 PRAGMA optimize 腳本
│   ├── enable_caddy_https.sh     # Caddy 安裝輔助腳本
│   ├── oracle_setup.sh           # Ubuntu VPS 初始化部署腳本
│   ├── r2_backup.sh              # Cloudflare R2 每日 AES-256-CBC 加密異地熱備份腳本
│   ├── r2_restore.sh             # Cloudflare R2 加密備份一鍵下載、解密與驗證還原腳本
│   ├── shd-audit-backup.service  # R2 每日備份 systemd 服務範本
│   ├── shd-audit-backup.timer    # R2 每日備份定時器（UTC+8 凌晨 03:30）
│   ├── R2_BACKUP.md              # Cloudflare R2 異地備份與還原操作手冊
│   └── shd-audit.service         # systemd 服務設定（僅綁定 127.0.0.1:8000）
├── docs/
│   ├── screenshots/              # README 介面預覽截圖（繁中／英文）
│   ├── BOT_API.md                # 外部 Discord Bot 串接 API 規格文件
│   └── recruit_setup.md          # 可選：/recruit 志願者招募範本設定指南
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
│   ├── static/                   # i18n.js、admin_theme.css、admin_guard.js、字型、卡片底圖、og-banner.png、掉落圖示與 Favicon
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
| `UBI_PROXY_URL` / 多帳號憑證池變數 | （空）／`false` | 選配進階擴充；主通道代理與額外帳號／代理憑證池（預設單機單憑證即可運作，非必備，詳見 `.env.example`） |
| `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` / `DISCORD_REDIRECT_URI` | （空） | 選填；Discord OAuth2 登入設定（Redirect URI 格式如 `https://your-domain.example/auth/discord/callback`） |
| `DISCORD_ALLOWED_GUILD_IDS` | （空） | 選填；留空時開放所有 Discord 使用者（僅請求 `identify`），填入伺服器 ID（逗號分隔）則限制僅該群成員可登入 |
| `SESSION_SECRET` | （空） | 選填；`HttpOnly` Session Cookie 簽章隨機密鑰（建議 32 bytes hex） |
| `UBI_VERIFY_CHANNEL_INDEX` / `UBI_VERIFY_ACCOUNT_NAME` | （空） | 選填；留空時自動從健康通道池輪詢並讀取 `nameOnPlatform`，亦可手動鎖定指定通道與顯示名稱 |
| `UBI_VERIFY_DEDICATE_CHANNEL` | `false` | 選填；設為 `true` 時將手動指定的驗證通道自查詢輪詢排除 |
| `CLAIM_MAX_PROFILES_PER_USER` | `1` | 選填；單一 Discord 帳號最多可綁定的 Ubisoft 檔案數量上限 |
| `CLAIM_DEV_MOCK_VERIFY` | `false` | 選填；僅限本機 `localhost` / `127.0.0.1` 開發測試跳過真實好友 API，正式網域強制忽略 |
| `ENABLE_TACTICAL_GUIDE` | `false` | 選填；是否啟用桌面端左下角戰術引導助手（Kestrel / Warden），預設關閉 |
| `ADMIN_WATERMARK_ENABLED` | `true` | 選填；是否於管理後台啟用防外流浮水印與頂部審核警語（支援淺色模式自動調色） |
| `RECRUIT_ENABLED` / `RECRUIT_CONFIG_PATH` | `false` / `config/recruit.example.yaml` | 選填；是否啟用通用版 `/recruit` 志願者招募範本與自訂 YAML 路徑（詳見 [`docs/recruit_setup.md`](docs/recruit_setup.md)） |
| `BG_POLLER_ENABLED` | `false` | 選填；是否啟用背景低優先序輪詢與白名單隨機抽檢排程（週期、jitter 與退避參數詳見 `.env.example`） |
| `INTERNAL_ADMIN_TOKEN` | （空） | 選填；本機回環 CLI 專用管理員權杖（僅限 `127.0.0.1`/`::1` 且無反代標頭，留空即停用） |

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
- **建議架構**：`systemd` 託管 `uvicorn`（`--host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 30`）＋ SQLite WAL（每次連線皆套用 `busy_timeout=5000` 鎖表防護）＋ 反向代理（如 **Caddy** 自動 HTTPS，範本見 `deploy/`），若前方掛載 CDN／Proxy（如 Cloudflare）限流器會自動讀取 `CF-Connecting-IP`。
- **定期備份**：可搭配 `cron` 每日執行 `deploy/backup_db.sh`，進行 SQLite WAL 線上熱備份與 `PRAGMA optimize;`。
- **Ubisoft `rm_v1` 實務注意事項**：
  1. **地區一致性（Geo-lock）**：`rememberMeTicket`（`rm_v1`）綁定核發時的國家／地區，首次取票請確保登入出口與伺服器位於相同地區，之後即由背景排程每 25 分鐘自動滾動續票。
  2. **單一實例滾動原則**：`rm_v1` 為單次消耗滾動機制（換發新票後舊票立即作廢），**切勿讓多個環境或主機同時共用同一組帳號票券**，以免互相覆蓋失效。

### 3. 進階選配：多帳號／多代理憑證池與外部 Bot／自動化串接
- **多通道憑證池（選配，非自架必備）**：一般個人或戰隊自架使用預設單組憑證即可；若公開站點有較高並發需求，可依 `.env.example` 選配主通道代理（`UBI_PROXY_URL`）與額外帳號／SOCKS5 代理憑證池及選配 2FA 自動補登（`TOTP_SECRET`）。系統會自動輪詢分流、異常瞬間 Failover，且 `/health` 公開端點僅回報必要健康摘要，詳細節點資訊需驗證管理員憑證。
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

## 資料來源、致謝與授權

- **非官方聲明**：本專案為非官方開源專案，與 Ubisoft Entertainment 及 Massive Entertainment 無任何合作或從屬關係。所有遊戲名稱、商標與原始統計資料權利均歸原廠所有。
- **每日／每週目標掉落與攻略元件資料來源**：[ProtoTrack.gg](https://prototrack.gg/)（僅用於每日／每週目標掉落與攻略元件，非玩家戰績來源）
- **射擊統計基準參考**：[alexanderthegreat96/isac-ml](https://github.com/alexanderthegreat96/isac-ml)（MIT License，178,543 筆射擊樣本參考；僅含射擊指標，不含 XP、掉寶與暗區數據）
- **開源授權**：[MIT License](LICENSE)
