# Changelog

本文件記錄 SHD-Audit 公開開源版本的重要功能更新、介面優化與修正。

## [Unreleased]

### Added
- **管理後台與全站 Full Light / Dark 雙主題**：新增 [`web/static/admin_theme.css`](web/static/admin_theme.css) 語意 CSS 變數，完整支援深色與淺色模式切換。
- **防外流浮水印亮色自動調色**：升級 `web/static/admin_guard.js` 監聽主題切換，於淺色模式自動調整浮水印透明度／色階與頂部內部審核警語橫幅樣式。
- **`zh-TW` / `en` i18n 完整對齊與即時熱切換**：補齊管理後台、Custom Title 徽章與 ID 配色預覽及公開頁面雙語翻譯鍵，切換語系免重整即時套用。
- **可設定通用版 `/recruit` 志願者招募範本（預設關閉）**：新增 YAML 驅動範本 [`config/recruit.example.yaml`](config/recruit.example.yaml)、設定載入器 `src/core/recruit_config.py` 與雙語設定指南 [`docs/recruit_setup.md`](docs/recruit_setup.md)；預設 `RECRUIT_ENABLED=false`（關閉時 `/recruit` 回傳 `404` 並隱藏導覽列入口），`config/recruit.yaml` 已加入 `.gitignore`。

### Fixed
- **導覽列 `nav.*` 翻譯防呆與重複頁尾修復**：於 `web/templates/base.html` 補齊 `nav.*` 雙語預設回退，並修正重複頁尾結構問題。

## [v2.3.2] - 2026-12-27

### Added
- **全站雙語 `zh-TW` / `en` 補齊**：
  - 補齊 `/methodology?lang=en`、`/weights?lang=en` 與首頁 `/?lang=en` 的動態雙語 OG Meta 標籤與 CTA 翻譯鍵。
  - 補齊 `/admin/reports` 完整英文管理介面與語系即時切換連動。
- **管理後台 `/admin/reports` Linear 深藍灰 UI 升級**：
  - 採用深藍灰（Linear 風格）與 SHD 語意色系、1800px 寬版工作區、分組導覽列（審核作業／系統治理）與動態服務通道狀態徽章。
  - 升級待審舉報與白名單申覆為高密度收合式佇列，並新增 `report_review_notes` 多筆記審核時間軸（支援新增、編輯、刪除與舊版 `triage_note` 無損相容）。
- **公開版防外洩浮水印與放大版頂部警語（預設開啟）**：
  - 新增 `ADMIN_WATERMARK_ENABLED=true`（可於 `.env` 關閉）與 `ADMIN_WATERMARK_SECRET`（未設定時自動於行程啟動產生隨機臨時密鑰，無固定鹽值），透過 `/api/admin/watermark-config` 與 `web/static/admin_guard.js` 渲染對角低透明度畫布浮水印與放大版頂部內部審核警語。

### Fixed
- **手機版 Discord OAuth2 導向修正**：將使用者瀏覽器授權導向網址由 `discord.com/api/oauth2/authorize` 修正為 `discord.com/oauth2/authorize`（後端 token 交換端點維持 `discord.com/api/v10/oauth2/token` 不變）。
- **公開分享圖卡與行動端 RWD 修正**：
  - 確認 `Data: ProtoTrack.gg` 僅出現在每日／每週目標戰利品與 Guide Widget，移除一般特工查核分享圖卡的誤植來源標示。
  - 補齊 Pillow 影像物件與 `BytesIO` 緩衝區的 `try...finally` 記憶體釋放。
  - 修正長玩家 ID 在手機版最近查詢列表中的橫向破版與截斷問題。
- **相容性確認**：`/api/bot/*` 所有既有 JSON 欄位、型別、URL 與 `CLEAN / WATCHLIST / SUSPICIOUS / HIGH_RISK` 風險列舉維持 100% 向下相容。

## [v2.3.0] - 2026-12-25

- 多項效能及代碼重構、優化。
- 首頁新增可分享直連網址（`?u=&p=`）、本地 12 筆查詢歷史與釘選收藏、雙人數據並排對比（Compare）。
- 批次掃描（`/batch`）支援欄位排序、風險篩選、Discord Markdown 摘要複製、CSV 匯出與分批節流進度條。
- 精簡介面語系切換為繁體中文／English 雙語，並優化行動端操作體驗。
