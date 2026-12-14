# SHD-Audit 外部 Discord Bot／自動化串接 API 規格文件

本文件供外部 Discord Bot 或自動化工作流（如自製社群 Bot、Webhook／n8n 等）對接 SHD-Audit 使用，提供「玩家即時戰績與風險查詢」及「即時提交待審舉報」兩項專屬端點。

- **Base URL**：`https://your-domain.example`（本機測試為 `http://localhost:8000`）
- **Content-Type**：`application/json; charset=utf-8`
- **權限範圍**：外部 Bot API Key 嚴格隔離為 **「唯讀查詢」** 與 **「提交待審舉報」**，無法存取 `/admin`、不可核准／駁回舉報，亦不可修改白名單或系統權重。

---

## 1. 驗證方式（Authentication）

所有 `/api/bot/*` 端點皆須於 HTTP Header 帶入專屬金鑰：

```http
X-Bot-Api-Key: <由 SHD-Audit 站長核發之專屬金鑰>
```

- 後端以常數時間比對（`hmac.compare_digest`）驗證金鑰，並自動於日誌與舉報來源標記呼叫方名稱（如 `bot:mybot`）。
- 驗證失敗或缺少 Header 時回傳 **`401 Unauthorized`**。
- 請將金鑰妥善保存於 Bot 的環境變數或機密設定中，**切勿寫死在程式碼或公開至 GitHub**。

---

## 2. 端點一：玩家戰績與風險查詢

### `GET /api/bot/player/{username}`

> **v2.1 100% 向下相容說明**：v2.1 僅於 `risk` 物件新增選用欄位（`is_whitelisted`、`raw_score`）與 `filter_tags` 代碼，所有既有欄位名稱、型別、`CLEAN / WATCHLIST / SUSPICIOUS / HIGH_RISK` enum 與回應結構完全不變。

查詢指定《全境封鎖 2》特工的公開統計數據、四項判斷標準風險評分、社群認證狀態（白名單／黑名單）與近期快照趨勢。

#### Path & Query 參數

| 參數 | 位置 | 必填 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- | :--- |
| `username` | Path | 是 | — | Ubisoft 特工 ID（1–64 字元，建議 URL-encode） |
| `platform` | Query | 否 | `auto` | 遊戲平台：省略或留空預設為 `auto`（自動偵測跨平台：優先命中 4 小時快取、含空白鍵 Gamertag 直查 `xbl`，其餘依序 `uplay` → `psn` → `xbl`）；亦可明確指定 `uplay`（PC）、`psn`（PlayStation）或 `xbl`（Xbox） |
| `refresh` | Query | 否 | `false` | `false` 優先讀取 4 小時 SQLite 快取；`true` 強制穿透抓取最新數據（單一特工受 180 秒冷卻限制） |

#### 速率限制（Rate Limit）

- **快取命中查詢**：每組 Bot Key 每分鐘上限 **60 次**。
- **穿透 Ubisoft 即時查詢**（未命中快取或 `refresh=true`）：每組 Bot Key 每分鐘上限 **15 次**。
- 單一特工 `refresh=true` 冷卻時間：**180 秒（3 分鐘）**。
- 超限時回傳 **`429 Too Many Requests`**，並於 HTTP Header 附上 `Retry-After: <秒數>`。

#### 請求範例

```bash
curl -sS "https://your-domain.example/api/bot/player/AgentName_01?platform=auto&refresh=false" \
  -H "X-Bot-Api-Key: YOUR_BOT_API_KEY"
```

#### 成功回應範例（`200 OK`）

```json
{
  "source": "bot:mybot",
  "player": {
    "username": "AgentName_01",
    "profile_id": "11111111-2222-3333-4444-555555555555",
    "platform": "uplay",
    "avatar_url": "https://ubisoft-avatars.akamaized.net/11111111-2222-3333-4444-555555555555/default_256_256.png",
    "level": 40,
    "total_playtime_hours": 489.7,
    "pve_playtime_hours": 481.54,
    "dz_playtime_hours": 8.16,
    "npc_kills": 124500,
    "pvp_kills": 12,
    "rogue_kills": 3,
    "headshot_hits": 45600,
    "weapon_hits": 250000,
    "real_hs_hit_rate": 18.24,
    "headshots_per_hour": 93.1,
    "kills_per_hour": 254.2,
    "xp_per_hour": 312000.0,
    "clan_xp_per_hour": 450000.0
  },
  "risk": {
    "total_score": 0.0,
    "raw_score": 0.0,
    "is_whitelisted": false,
    "risk_level": "CLEAN",
    "risk_label_zh": "正常",
    "tracks": [
      {
        "track_id": 1,
        "name": "每小時爆頭數與爆頭表現",
        "score": 0.0,
        "max_score": 45.0,
        "indicator_value": "93.1 爆頭/h ｜ 18.2%",
        "reason": "時均爆頭 93.1/hr (<600 正常)；真實爆頭率 18.24%（判斷依據 1 得分: 0/45）"
      }
    ],
    "triggers": [],
    "toxic_dz_filtered": false,
    "data_integrity_anomaly": false,
    "filter_tags": []
  },
  "verification": {
    "status": "none",
    "label_zh": "無紀錄",
    "is_whitelisted": false,
    "is_confirmed_blacklist": false,
    "verifier_name": "",
    "verified_date": "",
    "summary": "",
    "evidence_urls": [],
    "matched_via_old_name": null
  },
  "playstyle_tags": [
    {
      "code": "ALL_RED_STRIKER",
      "label": "💥 全火輸出手",
      "description": "暴擊率 42.5%、時均 NPC 擊殺 254/h，高火力暴擊輸出流",
      "color": "teal"
    }
  ],
  "population_pr": {
    "sample_size": 250,
    "metrics": {
      "playtime_hours": { "value": 489.7, "pr": 68 }
    }
  },
  "snapshot_delta": null,
  "cache": {
    "cached": true,
    "stale_fallback": false,
    "updated_at": "2026-12-01T07:30:00+00:00",
    "refresh_cooldown_seconds": 120
  },
  "report_url": "https://your-domain.example/?player=AgentName_01",
  "card_image_url": "https://your-domain.example/api/card/uplay/AgentName_01.png?v=1796110200&tv=4"
}
```

#### 核心回應欄位說明

| 欄位路徑 | 型別 | 說明 |
| :--- | :--- | :--- |
| `player.username` / `profile_id` | `string` | 官方特工名稱與永久不變之 Ubisoft UUID |
| `player.avatar_url` | `string` | 官方 256×256 頭貼網址，可直接作為 Discord Embed `thumbnail` |
| `player.level` | `int` | 角色等級（Level，非 SHD 手錶等級） |
| `player.total_playtime_hours` / `pve_playtime_hours` / `dz_playtime_hours` | `float` | 總遊玩、PvE 與暗區時數（小時） |
| `risk.total_score` | `float` | 綜合風險總分（`0.0` – `100.0`；白名單玩家覆寫為 `0.0`） |
| `risk.raw_score` | `float` | 覆寫前原始計算分數（白名單玩家仍保留完整計算出的 `raw_score`） |
| `risk.is_whitelisted` | `bool` | 是否套用 `WHITELIST_OVERRIDE` 認證白名單覆寫 |
| `risk.risk_level` / `risk_label_zh` | `string` | `CLEAN`（`< 25` 正常）、`WATCHLIST`（`25–44.9` 數據偏高）、`SUSPICIOUS`（`45–64.9` 數據異常）、`HIGH_RISK`（`>= 65` 高風險）；白名單為 `認證白名單` |
| `risk.tracks` | `array` | 四項主要判斷標準明細（`track_id` 1–4、得分、滿分、關鍵數值與原因） |
| `risk.toxic_dz_filtered` | `bool` | 是否觸發「毒性暗區 PvE 誤記過濾器」（觸發時依據 4 自動歸零） |
| `risk.data_integrity_anomaly` | `bool` | 是否觸發「爆頭擊殺倒掛／資料源異常」標記 |
| `risk.filter_tags` | `array` | 防誤判與特殊標記陣列（含 `SKILL_HIT_INFLATION`、`AFK_KILL_FARM`、`WHITELIST_OVERRIDE`、`EXTREME_XP_ANOMALY` 等代碼） |
| `verification.status` | `string` | `none`、`verified_clean`（認證白名單）、`confirmed_cheater`（確認作弊者）、`cheater_companion`（外掛同夥）、`watchlist`（社群觀察名單） |
| `verification.is_whitelisted` / `is_confirmed_blacklist` | `bool` | 快速判斷是否已人工確認清白或確認黑名單 |
| `playstyle_tags` | `array` | 依戰績自動推斷之特工流派／資歷稱號（最多 18 項），並合併管理員頒發之「永久專屬稱號」（含 `code`、`label`、`description`、`color`，專屬稱號另含 `is_custom`、`badge_style`、`name_style` 等欄位） |
| `population_pr` | `object \| null` | 與本站快取母體對比之玩家數據百分位排行（PR 值與樣本數） |
| `snapshot_delta` | `object \| null` | 若資料庫累積 2 筆以上快照且時數差 `>= 1.0h`，回傳近期區間增量（Bot 端點預設不啟用暴衝警告旗標） |
| `cache.cached` / `updated_at` | `bool` / `string` | 是否命中快取與資料更新時間（ISO-8601 UTC） |
| `report_url` | `string` | 網頁完整報告直達連結（`https://your-domain.example/?player=...`；非 PC 平台會自動附加 `&platform=psn\|xbl`） |
| `card_image_url` | `string` | 後端 Pillow 生成之 `1200×630` PNG 戰報分享預覽卡直達網址（含 `v` 與 `tv` 快取版本參數），可直接作為 Discord Embed `image` |

---

## 3. 端點二：Discord 彈窗即時提交舉報

### `POST /api/bot/reports`

供 Discord Bot 透過 Modal 彈窗收集玩家舉報並即時送入 SHD-Audit 的 `pending` 待審佇列，支援重複目標自動歸併並同步觸發管理員 Discord Webhook 通知。

#### 速率限制（Rate Limit）

- 每組 Bot Key 每分鐘上限 **10 筆**舉報（防洗版）；超限回傳 **`429 Too Many Requests`** 與 `Retry-After` Header。

#### Request JSON Body

| 欄位 | 型別 | 必填 | 說明 |
| :--- | :--- | :--- | :--- |
| `target_player` | `string` | 是 | 被舉報特工 ID（1–64 字元） |
| `evidence_url` | `string` | 是 | 有效的外部佐證連結（僅接受 `http://` 或 `https://`，不可含空白，建議 YouTube / Imgur / Streamable / Bilibili 影片或截圖連結） |
| `reason` | `string` | 是 | 舉報原因與情況說明（1–500 字元） |
| `platform` | `string` | 否 | 遊戲平台，預設 `uplay`（支援 `uplay` / `psn` / `xbl`） |
| `category` | `string` | 否 | 違規分類，預設 `實戰外掛（自瞄／改射速／透視）`；亦支援 `確認坐掛車／外掛同夥`、`異常刷經驗／代刷`、`其他違規` |
| `reporter_name` | `string` | 否 | Discord 舉報者暱稱或 ID（便於後台追溯來源，後端會自動加上 `[bot:mybot]` 前綴） |

#### 請求範例

```bash
curl -sS -X POST "https://your-domain.example/api/bot/reports" \
  -H "Content-Type: application/json" \
  -H "X-Bot-Api-Key: YOUR_BOT_API_KEY" \
  -d '{
    "target_player": "SuspectAgent_99",
    "platform": "uplay",
    "evidence_url": "https://youtu.be/example123",
    "reason": "暗區隔牆瞬殺，影片 0:25–0:40 有明顯鎖頭畫面",
    "reporter_name": "DiscordUser#1234"
  }'
```

#### 成功回應範例（`200 OK`）

```json
{
  "status": "created",
  "report_id": 58,
  "target_player": "SuspectAgent_99",
  "pending_group_count": 1,
  "source": "bot:mybot",
  "message": "已建立待審舉報 #58（目標：SuspectAgent_99），將由管理員人工核實佐證後處理。"
}
```

- 若該目標在待審佇列中已有未結案舉報，`status` 會回傳 `"merged"` 並於 `pending_group_count` 顯示累計筆數，管理員於後台核准時會一併合併所有佐證連結。

---

## 4. 常見錯誤碼對照表

所有錯誤皆回傳標準 FastAPI JSON：`{"detail": "繁體中文錯誤訊息"}`。

| HTTP 狀態碼 | 意義 | 建議 Discord Bot 處理方式 |
| :--- | :--- | :--- |
| `401` | 缺少或無效的 `X-Bot-Api-Key` | 檢查 Bot 設定的金鑰是否正確 |
| `404` | 查無此特工 ID | 提示使用者檢查拼字（特別留意 `I / l / 1`、`O / 0`）與平台是否選錯 |
| `422` | 請求欄位缺失、長度超限、無效平台或佐證網址格式錯誤 | 回覆使用者修正表單欄位（例如確認佐證連結為 `https://...`） |
| `429` | 觸發查詢／舉報頻率上限，或 `refresh=true` 處於 180 秒冷卻中 | 讀取 `Retry-After` Header 或 `detail` 訊息，以 ephemeral 訊息提示稍後再試 |
| `502` / `503` | Ubisoft 上游 API 異常或雲端憑證維護中（無歷史快取可備援） | 提示「Ubisoft 查詢服務暫時維護或異常，請稍後再試」 |

---

## 5. Discord Bot 對接建議（Slash Command + Modal）

1. **先 `defer()` 再呼叫查詢 API**：穿透 Ubisoft 即時查詢可能耗時 3–6 秒（因全域 3 秒防風控佇列），建議 Slash Command（如 `/audit <player>`）先呼叫 `interaction.response.defer()`，避免超過 Discord 3 秒回覆時限。
2. **預設不要帶 `refresh=true`**：一般查詢請保持預設 `refresh=false` 優先命中 4 小時快取（回應 < 100ms 且額度高達 60 次/分鐘）；僅在 Embed 底下附一顆「🔄 更新最新戰績」按鈕，讓使用者主動點擊時才帶 `refresh=true`。
3. **Modal 彈窗提交舉報**：建議以 Slash Command 或查詢結果上的「🚩 舉報此特工」按鈕彈出 Discord Modal（收集 `target_player`、`evidence_url`、`reason`），並將 `interaction.user.name`（或 `f"{user.name} ({user.id})"`）帶入 `reporter_name`，回覆結果設為 `ephemeral=True` 保護舉報人隱私。
4. **Embed 顏色建議**：
   - 若 `verification.is_whitelisted == true` 或 `risk.is_whitelisted == true`：綠色 `#10B981`（標註「認證白名單」與驗證日期）
   - 若 `verification.is_confirmed_blacklist == true` 或 `risk.risk_level == "HIGH_RISK"`：紅色 `#EF4444`（高風險）
   - `SUSPICIOUS`（數據異常）：橘色 `#FF6B00`；`WATCHLIST`（數據偏高）：琥珀色 `#F59E0B`；`CLEAN`（正常）：綠色 `#10B981`。
