# `/recruit` 志願者招募頁面範本設定指南（zh-TW / en）

本指南說明如何啟用與自訂可開源的通用版 `/recruit` 志願者招募頁面範本。  
This guide explains how to enable and customize the open-source, YAML-driven `/recruit` volunteer signup template.

---

## 快速啟用（2 步驟） / Quick Setup (2 Steps)

### 步驟 1：複製範本設定檔 / Step 1: Copy the example config

將 [`config/recruit.example.yaml`](../config/recruit.example.yaml) 複製為 `config/recruit.yaml`：

```bash
cp config/recruit.example.yaml config/recruit.yaml
```

> `config/recruit.yaml` 已加入 `.gitignore`，私人設定不會被誤推至 GitHub。  
> `config/recruit.yaml` is listed in `.gitignore`, so your private configuration will not be pushed to GitHub.

### 步驟 2：設定環境變數並重啟服務 / Step 2: Configure `.env` and restart

在 `.env` 加入以下設定後重啟 Web 服務：

```dotenv
RECRUIT_ENABLED=true
RECRUIT_CONFIG_PATH=config/recruit.yaml
```

- 預設關閉（YAML 內 `enabled: false`，且關閉時 `/recruit` 與 `/api/recruit/*` 回傳 `404`、公開導覽列不顯示）。
- Disabled by default (`enabled: false` in YAML; when disabled, `/recruit` and `/api/recruit/*` return `404` and stay hidden from the navigation bar).
- 若要在公開導覽列額外顯示入口，可另設 `RECRUIT_SHOW_NAV=true`。

---

## 欄位速查表 / Configuration Reference

| 欄位 / Field | 說明（繁中） | Description (en) |
| :--- | :--- | :--- |
| `enabled` | 預設 `false`；可由環境變數 `RECRUIT_ENABLED=true/false` 覆寫 | Defaults to `false`; overridden by env var `RECRUIT_ENABLED=true/false` |
| `status` | `open`（開放報名）或 `closed`（顯示額滿／暫停橫幅並鎖定提交） | `open` (accepting signups) or `closed` (shows closed banner and locks submit) |
| `pending_limit` | 待審佇列上限（預設 `30`），超過時暫停收件避免積壓 | Max pending review queue size (default `30`); pauses intake when full |
| `reward_note` | 選填 `{ zh-TW: "", en: "" }`；兩欄皆留空時頁面**完全不渲染**任何獎勵區塊 | Optional `{ zh-TW: "", en: "" }`; when both are empty, all reward UI is omitted |
| `eligibility.allowed_platforms` | 允許平台陣列（如 `[uplay]`、`[uplay, psn, xbl]`）；留空 `[]` 代表不限平台 | Allowed platform list (e.g. `[uplay]`, `[uplay, psn, xbl]`); `[]` means all platforms |
| `eligibility.min_total_hours` | 最低總遊戲時數；設為 `0` 代表不限制（前後端同步生效） | Minimum total playtime in hours; `0` means no limit (shared by frontend and backend) |
| `eligibility.recent_active_days` | 近期活躍天數視窗；設為 `0` 代表不限制（前後端同步生效） | Recent activity window in days; `0` means no limit (shared by frontend and backend) |
| `roles` | 陣列含 `id`、`code`、`quota`、`short.{zh-TW,en}`、`label.{zh-TW,en}`；`quota: 0` 會自動隱藏該角色，總人數由啟用角色動態加總 | List of `{ id, code, quota, short, label }`; `quota: 0` hides the role and total quota is summed dynamically |
| `survey_questions` | 動態調查題目陣列，支援 `single` / `multi` / `text`；接在「① 主力流派」後**自動連號**（② → ③ → ④…）；設為 `[]` 可全部隱藏 | Dynamic survey list supporting `single` / `multi` / `text`; auto-numbered after step 1; `[]` hides all survey questions |

> 頂部摘要文字（總名額、待審上限、角色配額、平台與時數條件）會由 `roles`、`pending_limit` 與 `eligibility` **自動組合**，不需手動重複修改。  
> The hero summary line is automatically composed from `roles`, `pending_limit`, and `eligibility` so copy and validation never drift apart.

---

## `survey_questions` 增刪改範例 / Survey Question Examples

```yaml
survey_questions:
  # 單選題 / Single-choice
  - id: weekly_commitment
    type: single
    required: true
    label:
      zh-TW: "預估每週可上線天數（單選）"
      en: "Estimated days per week (choose one)"
    options:
      - value: "4_days"
        label: { zh-TW: "每週 4 天", en: "4 days/week" }
      - value: "5_plus_days"
        label: { zh-TW: "每週 5～7 天", en: "5–7 days/week" }

  # 複選題 / Multi-choice
  - id: modes
    type: multi
    required: true
    min_select: 1
    label:
      zh-TW: "平常最常打的模式（可複選）"
      en: "Modes you usually play (select at least 1)"
    options:
      - value: "MISSIONS"
        label: { zh-TW: "英雄／傳奇副本", en: "Heroic / Legendary Missions" }
      - value: "OPEN_WORLD"
        label: { zh-TW: "開放世界／控制點", en: "Open World / Control Points" }

  # 簡答題 / Free-text
  - id: play_window
    type: text
    required: false
    label:
      zh-TW: "常用上線時段（選填）"
      en: "Usual play window (optional)"
    placeholder:
      zh-TW: "例如：平日晚上 9 點後"
      en: "e.g. Weeknights after 9 PM"
```

---

## 常見情境短範例 / Common Scenarios

### 情境 1：純無償志願者測試（不限平台與時數） / Open Unpaid Volunteer Testing

```yaml
enabled: true
status: open
pending_limit: 50
reward_note:
  zh-TW: ""
  en: ""
eligibility:
  allowed_platforms: []
  min_total_hours: 0
  recent_active_days: 0
survey_questions: []
```

### 情境 2：僅限 PC 特定流派招募 / PC-Only Specific Roles

```yaml
enabled: true
status: open
pending_limit: 20
reward_note:
  zh-TW: ""
  en: ""
eligibility:
  allowed_platforms:
    - uplay
  min_total_hours: 100
  recent_active_days: 30
roles:
  - id: dps
    code: ALL_RED_DPS
    short: { zh-TW: "全火輸出", en: "All-Red DPS" }
    label: { zh-TW: "全火輸出", en: "All-Red DPS" }
    quota: 5
  - id: sniper
    code: HEADHUNTER_SNIPER
    short: { zh-TW: "狙擊流", en: "Sniper" }
    label: { zh-TW: "狙擊流", en: "Sniper" }
    quota: 5
  - id: healer_cc
    code: HEALER_CC_SUPPORT
    short: { zh-TW: "輔助", en: "Support" }
    label: { zh-TW: "輔助", en: "Support" }
    quota: 0   # quota=0 自動隱藏 / hidden automatically
```
