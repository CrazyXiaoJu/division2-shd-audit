# SHD-Audit 戰術導覽角整合規範 v4.1（精緻動態立繪版，供 agy 實作）

## 1. 角色命名與檔案結構
- **女特工：`Kestrel`（紅隼）** — `assets/guide/female_plain/`（頭身分層＋修復 `blink` 右眼）、`assets/guide/female_assault/`（一體化原圖防手部耳機撕裂）
- **男特工：`Warden`（守望）** — `assets/guide/male_plain/`、`assets/guide/male_assault/`（頭身分層）
- 完整保留 v3.5 的 `fullbody.webp` 與 `assets/fullbody_png/`。
- `shd_guide_widget.js`（v4.1）：零相依 Vanilla ES Module `SHDGuideRenderer`，與 v3.x API 完全相容。

## 2. 動畫規格（動態立繪模式）
- 採用零位移頸部樞紐（±4° 自然歪頭、±4.5° 柔和點頭與說話微點頭、微幅透視感）搭配**上半身整體輕微搖曳**，讓頭與身體一體連動、徹底消除漂浮面具感。
- `female_assault` 採一體化立繪渲染（`mode: "unified"`），左手與耳機永不撕裂。
- 保留 18 段胸肩呼吸、自然眨眼、`neutral` 限定口型同步與手錶全息光環；桌機限定（`window.innerWidth >= 1024`）、不破壞 `/api/bot/`。
