# 《全境封鎖 2》特工數據稽核系統 (SHD-Audit Web & Bot)

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33.svg)](https://playwright.dev/)
[![TailwindCSS](https://img.shields.io/badge/Tailwind-CDN-38B2AC.svg)](https://tailwindcss.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Architecture](https://img.shields.io/badge/Architecture-Four--Track%20Scoring-orange.svg)]()

本專案為專為《全境封鎖 2》（The Division 2）打造的特工戰績即時查詢與四軌道異常數據稽核系統。  
**核心準則：先執行獨立防誤判過濾器，再計算四軌道客觀風險評分（滿分 100 分），杜絕單一武斷的外掛標籤，100% 呈現原始算式與 API 對照。**

---

## 🛡️ 本機官方驗證架構（零密碼接觸、根治 DataDome 封鎖）

為解決 Ubisoft API 後端全面啟用的 DataDome 人機驗證（HTTP 403 / Captcha）與第三方帳密儲存之資安風險，本專案全面採用 **「本機官方瀏覽器一鍵登入＋自動擷取 Ticket」** 機制：

1. **密碼零接觸**：
   本工具**絕不收集、接觸或儲存任何 Ubisoft 帳號與密碼**，徹底移除程式直連帳密登入（絕不向 `POST /v3/profiles/sessions` 發送帳密）。
2. **官方真實頁面驗證 (`/auth`)**：
   在 Web 介面點擊「啟動本機瀏覽器登入 Ubisoft」，後端將使用 Playwright 在您的本機電腦開啟真實官方 Chromium 視窗導向 `https://connect.ubisoft.com/`。您在真實官方介面輸入帳密並完成 2FA 或 Captcha 滑動。
3. **自動攔截 Ticket**：
   後端監聽本機發往 Ubisoft Gateway 的流量，自動擷取 `Authorization: Ubi_v1 t=<ticket>` 與 `sessionId`，成功取得後**立即自動關閉瀏覽器**並保存至本機 `data/local_session.json`。
4. **2 秒快速續期與登出**：
   - 瀏覽器快取有效時，點擊「重新整理憑證」可在 2 秒內於背景抓回新 Ticket 並自動關閉。
   - 提供「清除本機憑證」與「重置本機瀏覽器紀錄（刪除 Profile 目錄）」按鈕，隨時清空本機登入狀態。
5. **本地隔離保護**：
   Web 伺服器嚴格綁定 `127.0.0.1`，憑證檔 `data/local_session.json` 與瀏覽器目錄 `data/ubi_browser_profile/` 均已被 `.gitignore` 排除，**絕不上傳至任何外部伺服器**。

---

## 📌 系統核心評分模型

### 1. 獨立防誤判過濾器（不灌水作弊總分，獨立標籤提示）
- **毒性暗區 PvE 擊殺過濾 (`TOXIC_DZ_PVE_FILTERED`，🔵 藍色標籤)**：
  - **條件**：`Conflict Level == 0`、`PVP XP == 0`、`Rogue Kills <= 5` 且 `PVP Kills > 0`。
  - **公式**：計算 `dz_xp_per_pvp_kill = DZ XP / PVP Kills`。
  - **判定**：若比值落在 `150 ~ 350` 區間（一般 PvE 玩家約 232~245），判定該 `PVP Kills` 來自毒性暗區 NPC（Ubisoft 後端將毒區 NPC 套用 PvP 規則誤記所致），**強制將軌道 4（PvP 異常分數）設為 0 分**，並標註：  
    `[INFO] 偵測到毒性暗區 PvE 擊殺特徵，已排除 PvP 異常加權`。
- **爆頭擊殺倒掛／資料源異常過濾 (`DATA_INTEGRITY_ANOMALY`，🟡 黃色標籤)**：
  - **條件**：計算 `hsk_to_total_ratio = Headshot Kills / (NPC Kills + PVP Kills)`。
  - **判定**：若 `hsk_to_total_ratio > 1.0`（爆頭擊殺數 > 總擊殺數）：**禁止判定為外掛**（因 100% 鎖頭外掛上限亦為 100%），改標記黃色警告標籤：  
    `[DATA_ANOMALY] 爆頭擊殺數大於總擊殺數（疑似射擊場累計或 API 計數不同步）`。
  - 觸發時，軌道 1 **完全改採真實爆頭命中率（`Headshots / Weapon Hits`）**計分，不額外加分。

### 2. 四軌道加權評分模型與時均爆頭紅線（滿分 100 分，`config/weights.yaml` 可熱重載）
- **軌道 1：真實爆頭命中率異常（滿分 35 分）**：
  - 指標：`Headshots / Weapon Hits`（需 `Weapon Hits >= 10,000` 才計分）。
  - `< 45%` 給 0 分；`45%–59.9%` 給 10 分；`60%–74.9%` 給 22 分；`>= 75%` 給 35 分。
- **軌道 2：擊殺速率與時數合理性（滿分 25 分）**：
  - 指標：`NPC Kills / Total Playtime (hr)`（需時數 `>= 20h` 才計分）。
  - `<= 500/hr` 給 0 分；`501–800/hr` 給 10 分；`801–1200/hr` 給 18 分；`> 1200/hr` 給 25 分。
- **軌道 3：帳號進度與功勳一致性（滿分 20 分）**：
  - 檢查高擊殺數（`NPC Kills >= 100,000`）下，是否出現 `Commendation Score < 500`（+12 分）或拾取比 `Items Looted / NPC Kills < 0.05`（+8 分）的腳本刷等特徵。
- **軌道 4：真實 PvP 異常（滿分 20 分）**：
  - 僅在**未觸發** `TOXIC_DZ_PVE_FILTERED` 且（`PVP XP > 0` 或 `Rogue Kills >= 20`）時啟用。
  - 檢查 `Rogue Kills / Time played rogue (hr)`，依梯度給予 0–20 分。
- **每小時爆頭次數判定（`Average Headshots /hour`，門檻保留於 `config/weights.yaml`）**：
  - **`<= 699 /hr`**：正常（0 分）。
  - **`700 – 999 /hr`**：標記 **嫌疑（Suspect / Watchlist）**，給予 **+35 分** 並顯示黃色標籤：`[SUSPECT] 每小時爆頭數偏高（700–999/hr），可能受舊版 T10 戰鬥升級或 Y8S4 新 T4 戰鬥升級影響，建議人工複核`。
  - **`>= 1,000 /hr`**：**直接觸發硬紅線判定為作弊者（Cheater / High Risk）**，強制將總風險分數下限拉至 **>= 85 分**，並顯示紅色標籤：`[CHEATER_RULE] 每小時爆頭次數 >= 1,000/hr，觸發作弊者紅線標準`。

### 3. 風險分級標準
| 分數區間 | 評定等級 | 代表顏色 | 說明 |
| :---: | :---: | :---: | :--- |
| **0 – 24** | **CLEAN** | 🟢 綠標 | 各項指標位於合理常規區間，未檢測出任何異常指標。 |
| **25 – 49** | **WATCHLIST** | 🟡 黃標 | 戰鬥或時數指標略微偏高，建議進行人工複核。 |
| **50 – 74** | **SUSPICIOUS** | 🟠 橘標 | 偵測到顯著數值偏離常理，具備高度異常特徵。 |
| **75 – 100** | **HIGH_RISK** | 🔴 紅標 | 觸發極端高危指標，數據嚴重超出常規遊戲極限。 |

---

## 🌐 網頁介面四大功能頁面

系統採用 FastAPI + Jinja2 + Tailwind CDN + Chart.js CDN，**無需任何 Node.js 建置步驟，啟動即開即用**：

### 1. 單人 ID 數據稽核頁 (`/`)
- 支援輸入特工名稱與平台（`uplay`、`psn`、`xbl`）。
- 支援切換 **「自動」**、**「離線 Mock 模式 (免帳密)」** 與 **「Ubisoft 直連 (已驗證憑證)」**。
- **離線動態特工生成**：在 Mock 模式輸入任意特工名稱（如您自己的 ID），系統自動動態生成合理展示數據，免登入也能完整體驗四軌道報告。
- **🔍 原始 API 回傳 JSON 與權重對照檢視器**：
  - 查詢結果下方提供可折疊檢視器，完整列出 Ubisoft API 原始字段、特工數值，以及如何映射至軌道 1~4 與防誤判過濾器。
  - 提供格式化原始 JSON 檢視器與「一鍵複製原始 JSON」功能。
- **一鍵複製 Discord Markdown 報告**：點擊直接產生排版美觀的 Markdown 報告至剪貼簿。

### 2. 本機官方驗證頁 (`/auth`)
- **啟動本機瀏覽器登入**：一鍵開啟 Chromium 視窗導向 Ubisoft Connect。
- **即時輪詢狀態卡片**：顯示已驗證／未驗證狀態、憑證有效剩餘倒數（時:分:秒）。
- **免重打密碼快速續期**：2 秒內自動更新過期憑證。
- **清除與重置按鈕**：一鍵清空本機憑證與刪除瀏覽器 Profile。
- **進階手動 Token 折疊區**：提供手動檢視與覆寫 Token。

### 3. 批次 ID 掃描與篩選頁 (`/batch`)
- 多行文字框：支援一次貼入多個特工 ID（每行一個，如天梯排行榜名單）。
- 依序排隊查詢，遵守 1.5 秒節流防風控與 SQLite 快取，顯示動態進度條。
- **可排序表格**：點擊各欄位表頭進行升冪/降冪排序。
- **異常篩選勾選框**：勾選「只顯示 Headshot Kills > Total Kills 的案例」，即時篩選倒掛帳號。
- **匯出 CSV**：一鍵下載帶有 UTF-8 BOM 的 CSV 檔案，Excel 開啟不亂碼。

### 4. 權重設定與熱重載頁 (`/weights`)
- 即時讀取 `config/weights.yaml` 的門檻與權重。
- 線上編輯後點擊「儲存並套用權重」，即刻熱重載生效，無需重啟伺服器。

---

## 🚀 本機快速啟動步驟

### 1. 安裝環境與套件
```bash
# 進入專案目錄
cd shd-audit

# 安裝 Python 核心與 Web 套件
pip install -r requirements.txt

# 安裝 Playwright 專用 Chromium 核心（本機官方驗證所需）
playwright install chromium
```

### 2. 環境變數設定 (`.env`)
複製 `.env.example` 為 `.env`：
```bash
cp .env.example .env
```
*(注意：`.env` 中不需要填入任何 Ubisoft 帳號密碼，所有驗證皆於瀏覽器安全完成)*

### 3. 啟動 Web 服務
```bash
# 啟動 Web 服務 (綁定 127.0.0.1 保障本機安全性)
uvicorn web.app:app --host 127.0.0.1 --port 8000 --reload
```
啟動後打開瀏覽器訪問：**`http://127.0.0.1:8000`**。

---

## ☁️ 雙模式架構與 Oracle Cloud Always Free (1GB RAM) 24/7 部署

系統透過環境變數 `DEPLOY_MODE` 區分 **`local`（本機取票）** 與 **`cloud`（Oracle 24/7 公開免登入服務）**：

| 功能項目 | `DEPLOY_MODE=local` (本機) | `DEPLOY_MODE=cloud` (Oracle 24/7) |
| :--- | :--- | :--- |
| **公開免登入查詢 (`/`, `/batch`)** | 本機使用 | ✅ 訪客開箱即用，無須登入 |
| **Playwright / 官方登入 API** | ✅ 允許於 `/auth` 擷取 Ticket | 🚫 嚴格停用（不含 `playwright` 依賴） |
| **一鍵推送憑證至雲端** | ✅ `/auth` 設定 `CLOUD_SYNC_URL` 並推送 | ✅ `POST /api/admin/sync-session` (`X-Admin-Key`) 接收 |
| **管理寫入保護 (`/auth`, `/weights`)** | 本機自由管理 | 🔒 須帶正確 `X-Admin-Key`（訪客唯讀或拒絕） |
| **憑證失效優雅降級** | 提示重新驗證 | ✅ 顯示維護中提示 bar，仍可查詢歷史快取 |
| **防刷保護與資源上限** | 本機一般節流 | ✅ SQLite WAL + 12h 快取、全域 3 秒佇列、單 IP 10 次/分、批次上限 15 ID、`MemoryMax=450M` |

### 1. Oracle Cloud 1GB 主機一鍵安裝（`venv + systemd`，零 Docker 開銷）
```bash
git clone <your-repo-url> /opt/shd-audit
cd /opt/shd-audit/shd-audit
chmod +x deploy/oracle_setup.sh
./deploy/oracle_setup.sh
```
腳本會自動完成：
1. 若無 Swap 自動建立 `1GB` `/swapfile`。
2. 建立 `.venv` 並只安裝 `requirements-cloud.txt`（嚴格排除 `playwright` 與測試套件）。
3. 初始化 `DEPLOY_MODE=cloud` 的 `.env` 並產生高強度 `ADMIN_SYNC_KEY`。
4. 註冊並啟動 `deploy/shd-audit.service`（單 Worker `--workers 1 --limit-concurrency 30`、`Restart=always`、`MemoryMax=450M`）。
5. 之後每次 `git pull` 只需重新執行 `./deploy/oracle_setup.sh` 即可無痛更新重啟；可搭配 `deploy/Caddyfile.example` 啟用自動 HTTPS 反向代理與 `GET /health` 監控。

### 2. 家用電腦一鍵同步憑證至雲端
在本機 `/auth` 頁面的「**一鍵推送憑證至 Oracle 雲端**」卡片填入 Oracle 同步網址（例如 `https://your-domain/api/admin/sync-session`）與 `ADMIN_SYNC_KEY`：
- 儲存設定後，每當您在家裡電腦透過 Playwright 登入取得新 Ticket，系統即自動同步至 Oracle 主機生效；也可隨時手動點擊按鈕立即推送。

---

## 🧪 自動化測試 (Automated Tests)

專案包含 10 項完整單元與 Web 整合測試：
```bash
pytest -v
```
**測試項目**：
1. `test_case_focus_0571_new_weights`: 驗證毒區與爆頭倒掛過濾，總分 0 分 CLEAN。
2. `test_case_litangunmann_new_weights`: 驗證毒區過濾，總分 0 分 CLEAN。
3. `test_case_normal_agent`: 驗證正常特工 0 分 CLEAN。
4. `test_case_xp_exploiter`: 驗證進度異常。
5. `test_case_aimbot_suspect`: 驗證 81% 爆頭率自瞄特徵。
6. `test_cache_hit_and_ttl_expiration`: 驗證 SQLite 快取寫入與 TTL 15 分鐘過期。
7. `test_nickname_history_tracking`: 驗證不變 UUID `profileId` 更名歷史保存。
8. `test_circuit_breaker_trip_and_block`: 驗證 429 速率限制熔斷保護。
9. `test_discord_embed_generation`: 驗證 Discord Embed 渲染。
10. `test_web_routes_and_api`: 驗證 FastAPI 各頁面（`/`, `/batch`, `/auth`, `/weights`）與 API。

---

## ⚠️ 免責聲明 (Disclaimer)

1. 本專案為第三方開源統計分析工具，非 Ubisoft 官方產品，亦未獲 Ubisoft 官方贊助或背書。
2. 分析結果均基於公開數據與數學算式，僅供社群參考與異常風險提醒，**不作為遊戲內直接停權或懲處之正式依據**。
