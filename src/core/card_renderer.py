"""
SHD-Audit 1200x630 Pillow 戰報分享預覽圖生成器
- 專供 Open Graph (og:image) 與外部 Bot (card_image_url) 使用
- 與前端 2x 完整戰報匯出功能完全獨立
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps
import httpx

# 專案根目錄與靜態底圖路徑
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_TEMPLATE_PATH = _PROJECT_ROOT / "web" / "static" / "assets" / "card_template.png"
_PHOENIX_PATH = _PROJECT_ROOT / "web" / "static" / "shd-phoenix.png"

# 輕量記憶體 PNG 與頭貼快取（避免重複爬蟲與抓圖耗費 CPU/網路）
_CARD_RENDER_VERSION = "v3"
_PNG_CACHE_MAX = 256
_AVATAR_CACHE_MAX = 256
_png_cache: OrderedDict[Tuple[str, ...], bytes] = OrderedDict()
_avatar_cache: OrderedDict[str, bytes] = OrderedDict()
_base_template_rgba: Optional[Image.Image] = None
_phoenix_icon_rgba: Optional[Image.Image] = None

# 色彩定義
_RISK_STYLES: Dict[str, Tuple[str, str, Tuple[int, int, int]]] = {
    "CLEAN": ("正常 CLEAN", "各項核心數據皆位於正常基準區間", (16, 185, 129)),
    "WATCHLIST": ("觀察 WATCHLIST", "部分數據偏高，建議納入觀察並人工複核", (245, 158, 11)),
    "SUSPICIOUS": ("疑似異常 SUSPICIOUS", "多項指標明顯偏離正常玩家基準", (255, 107, 0)),
    "HIGH_RISK": ("高風險 HIGH RISK", "偵測到極端異常數據，建議優先人工審查", (239, 68, 68)),
}

_PLATFORM_LABELS: Dict[str, str] = {
    "uplay": "PC / UPLAY",
    "psn": "PSN",
    "xbl": "XBOX",
}

_VERIFIED_BADGES: Dict[str, Tuple[str, Tuple[int, int, int]]] = {
    "confirmed_cheater": ("人工複核：確認作弊", (239, 68, 68)),
    "cheater_companion": ("人工複核：外掛同夥", (239, 68, 68)),
    "watchlist": ("人工複核：觀察名單", (245, 158, 11)),
    "verified_clean": ("人工複核：已排除", (16, 185, 129)),
}


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """載入明確支援繁體中文與英文的無襯線字型（優先 Noto Sans CJK TC）"""
    candidates: List[Tuple[str, int]] = []
    if bold:
        candidates.extend([
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 3),
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
            ("C:/Windows/Fonts/msjhbd.ttc", 0),
            ("C:/Windows/Fonts/NotoSansTC-Bold.ttf", 0),
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
        ])
    else:
        candidates.extend([
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 3),
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
            ("C:/Windows/Fonts/msjh.ttc", 0),
            ("C:/Windows/Fonts/NotoSansTC-Regular.ttf", 0),
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
        ])

    for path_str, idx in candidates:
        p = Path(path_str)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size, index=idx)
            except Exception:
                continue
    return ImageFont.load_default()


def _get_base_template() -> Image.Image:
    """讀取並快取 1200x630 無字霧面底圖"""
    global _base_template_rgba
    if _base_template_rgba is None:
        if _TEMPLATE_PATH.exists():
            im = Image.open(_TEMPLATE_PATH).convert("RGBA")
            if im.size != (1200, 630):
                im = im.resize((1200, 630), Image.Resampling.LANCZOS)
            _base_template_rgba = im
        else:
            _base_template_rgba = Image.new("RGBA", (1200, 630), (14, 17, 22, 255))
    return _base_template_rgba.copy()


def _get_phoenix_icon() -> Optional[Image.Image]:
    """讀取並快取左上角區塊用的 SHD 鳳凰圖示"""
    global _phoenix_icon_rgba
    if _phoenix_icon_rgba is None and _PHOENIX_PATH.exists():
        try:
            im = Image.open(_PHOENIX_PATH).convert("RGBA")
            im.thumbnail((116, 116), Image.Resampling.LANCZOS)
            _phoenix_icon_rgba = im
        except Exception:
            _phoenix_icon_rgba = None
    return _phoenix_icon_rgba


def _truncate_to_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> str:
    """若文字寬度超過 max_width，自動截斷並加上省略號"""
    if not text:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while len(trimmed) > 1 and draw.textlength(trimmed + ellipsis, font=font) > max_width:
        trimmed = trimmed[:-1]
    return trimmed + ellipsis


def _fit_font_size(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int,
    bold: bool = True,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """自動縮放字體大小以容納長 ID 或稱號"""
    for sz in range(start_size, min_size - 1, -2):
        f = _load_font(sz, bold=bold)
        if draw.textlength(text, font=f) <= max_width:
            return f
    return _load_font(min_size, bold=bold)


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fg: Tuple[int, int, int],
    bg: Tuple[int, int, int, int],
    border: Tuple[int, int, int, int],
    pad_x: int = 16,
    pad_y: int = 7,
    min_height: int = 36,
) -> int:
    """繪製圓角膠囊標籤，並依可視筆畫邊界 (textbbox) 進行精準視覺中心對齊"""
    x, y = xy
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    w = tw + pad_x * 2
    h = max(min_height, th + pad_y * 2)
    draw.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=bg, outline=border, width=2)
    pill_center_x = x + w / 2.0
    pill_center_y = y + h / 2.0
    tx = pill_center_x - tw / 2.0 - bbox[0]
    ty = pill_center_y - th / 2.0 - bbox[1]
    draw.text((tx, ty), text, font=font, fill=fg)
    return x + w


def _strip_unsupported_emoji(text: str) -> str:
    """移除 Noto Sans CJK 不支援的彩色 Emoji 與變體選擇符，避免出現方塊亂碼"""
    cleaned = re.sub(r"[\U00010000-\U0010FFFF\u2600-\u27BF\uFE00-\uFE0F\u200D]+", "", str(text or ""))
    return cleaned.strip()


def _pick_representative_title(playstyle_tags: List[Dict[str, Any]], commendation_score: int) -> Tuple[str, str]:
    """
    從已解鎖稱號挑選代表性 1 個（優先專屬稱號或第一個稱號）；
    若無稱號則回退顯示功勳分數。
    """
    if playstyle_tags:
        for tag in playstyle_tags:
            if isinstance(tag, dict) and tag.get("is_custom") and tag.get("label"):
                lbl = _strip_unsupported_emoji(str(tag["label"]))
                if lbl:
                    return "特工稱號", lbl
        first = playstyle_tags[0]
        if isinstance(first, dict) and first.get("label"):
            lbl = _strip_unsupported_emoji(str(first["label"]))
            if lbl:
                return "特工稱號", lbl
        if isinstance(first, str) and first.strip():
            lbl = _strip_unsupported_emoji(first)
            if lbl:
                return "特工稱號", lbl
    return "功勳分數", f"{int(commendation_score or 0):,}"


async def fetch_avatar_bytes(avatar_url: str, timeout_seconds: float = 2.5) -> Optional[bytes]:
    """非同步下載玩家 Ubisoft 頭貼（短 timeout 2.5s + 記憶體快取，失敗優雅回傳 None）"""
    url = (avatar_url or "").strip()
    if not url or not url.startswith(("http://", "https://")):
        return None
    if url in _avatar_cache:
        _avatar_cache.move_to_end(url)
        return _avatar_cache[url]
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and resp.content:
                data = resp.content
                # 驗證為合法圖片後再快取
                with Image.open(BytesIO(data)) as test_im:
                    test_im.verify()
                _avatar_cache[url] = data
                if len(_avatar_cache) > _AVATAR_CACHE_MAX:
                    _avatar_cache.popitem(last=False)
                return data
    except Exception:
        return None
    return None


def _build_rounded_avatar(avatar_bytes: bytes, size: int = 148, radius: int = 12) -> Optional[Image.Image]:
    """將頭貼 bytes 以 cover 模式縮放裁切並套用圓角遮罩"""
    try:
        im = Image.open(BytesIO(avatar_bytes)).convert("RGBA")
        fitted = ImageOps.fit(im, (size, size), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        mask = Image.new("L", (size, size), 0)
        mask_draw = ImageDraw.Draw(mask)
        mask_draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
        out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        out.paste(fitted, (0, 0), mask)
        return out
    except Exception:
        return None


def render_share_card_png(
    *,
    username: str,
    platform: str,
    total_score: float,
    risk_level: str,
    total_playtime_hours: float,
    real_hs_hit_rate: float,
    kills_per_hour: float,
    headshots_per_hour: float,
    commendation_score: int = 0,
    playstyle_tags: Optional[List[Dict[str, Any]]] = None,
    hs_anomaly_level: Optional[str] = None,
    verified_type: Optional[str] = None,
    updated_at: Optional[datetime] = None,
    avatar_bytes: Optional[bytes] = None,
) -> bytes:
    """
    繪製 1200x630 SHD-Audit 戰報分享預覽圖（PNG bytes）。
    - hs_anomaly_level: None | "suspect" | "cheater"（直接由後端 Scoring 旗標傳入）
    - avatar_bytes: 玩家真實頭貼 bytes（若為 None 或無效則優雅退回 SHD 鳳凰圖示）
    """
    ts_obj = updated_at or datetime.now(timezone.utc)
    ts_iso = ts_obj.isoformat()
    has_avatar = "1" if avatar_bytes else "0"
    cache_key = (
        _CARD_RENDER_VERSION,
        str(platform).lower(),
        str(username),
        f"{total_score:.1f}",
        str(risk_level),
        str(hs_anomaly_level or ""),
        str(verified_type or ""),
        has_avatar,
        ts_iso[:16],
    )
    if cache_key in _png_cache:
        _png_cache.move_to_end(cache_key)
        return _png_cache[cache_key]

    canvas = _get_base_template()
    overlay = Image.new("RGBA", (1200, 630), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 左上角頭像方框 (x=46..202, y=29..185)：優先繪製玩家真實頭貼，失敗退回 SHD 鳳凰徽章
    rounded_avatar = _build_rounded_avatar(avatar_bytes, size=148, radius=12) if avatar_bytes else None
    if rounded_avatar is not None:
        overlay.paste(rounded_avatar, (50, 33), rounded_avatar)
    else:
        phoenix = _get_phoenix_icon()
        if phoenix is not None:
            px = 46 + (156 - phoenix.width) // 2
            py = 29 + (156 - phoenix.height) // 2
            overlay.paste(phoenix, (px, py), phoenix)

    # 頂部資訊區：玩家 ID + 平台標籤 + 風險等級徽章（避開右上角鳳凰 x>=965）
    name_font = _fit_font_size(draw, username, max_width=700, start_size=46, min_size=28, bold=True)
    display_name = _truncate_to_width(draw, username, name_font, 700)
    draw.text((228, 42), display_name, font=name_font, fill=(255, 255, 255, 255))

    pill_font = _load_font(19, bold=True)
    plat_label = _PLATFORM_LABELS.get(str(platform).lower(), str(platform).upper())
    next_x = _draw_pill(
        draw,
        (228, 122),
        plat_label,
        pill_font,
        fg=(226, 232, 240),
        bg=(30, 36, 46, 230),
        border=(90, 102, 122, 200),
    )

    rk_key = str(risk_level or "CLEAN").upper()
    rk_label, rk_desc, rk_rgb = _RISK_STYLES.get(rk_key, _RISK_STYLES["CLEAN"])
    _draw_pill(
        draw,
        (next_x + 14, 122),
        rk_label,
        pill_font,
        fg=rk_rgb,
        bg=(rk_rgb[0], rk_rgb[1], rk_rgb[2], 38),
        border=(rk_rgb[0], rk_rgb[1], rk_rgb[2], 190),
    )

    # 中間左側：綜合風險評分 + 10 格分段式進度條（框區 x=46..578, y=233..513）
    lbl_font = _load_font(22, bold=True)
    sub_font = _load_font(18, bold=False)
    draw.text((78, 258), "綜合風險評分", font=lbl_font, fill=(148, 163, 184, 255))

    score_font = _load_font(66, bold=True)
    score_str = f"{float(total_score):.1f}"
    draw.text((78, 298), score_str, font=score_font, fill=(255, 255, 255, 255))
    score_w = int(draw.textlength(score_str, font=score_font))
    denom_font = _load_font(28, bold=True)
    draw.text((78 + score_w + 10, 334), "/ 100", font=denom_font, fill=(125, 136, 152, 255))

    # 10 格分段式進度條
    seg_x0 = 78
    seg_y = 404
    seg_w = 40
    seg_h = 22
    seg_gap = 7
    filled_count = max(0, min(10, int(round(float(total_score) / 10.0))))
    if float(total_score) > 0 and filled_count == 0:
        filled_count = 1
    for idx in range(10):
        sx = seg_x0 + idx * (seg_w + seg_gap)
        color = (*rk_rgb, 245) if idx < filled_count else (36, 42, 52, 220)
        draw.rounded_rectangle([sx, seg_y, sx + seg_w, seg_y + seg_h], radius=4, fill=color)

    draw.text((78, 452), _truncate_to_width(draw, rk_desc, sub_font, 468), font=sub_font, fill=(184, 194, 207, 255))

    # 中間右側：2×2 數據區（框區 x=618..1150, y=233..513）
    cell_lbl_font = _load_font(18, bold=False)
    cell_val_font_lg = _load_font(34, bold=True)

    # 欄位 1（正常顯示稱號/功勳；若每小時爆頭異常則動態替換並高對比凸顯）
    if hs_anomaly_level in ("cheater", "suspect"):
        alert_rgb = (255, 77, 79) if hs_anomaly_level == "cheater" else (255, 107, 0)
        draw.rounded_rectangle(
            [622, 237, 878, 370],
            radius=8,
            fill=(alert_rgb[0], alert_rgb[1], alert_rgb[2], 32),
            outline=(*alert_rgb, 235),
            width=2,
        )
        draw.rounded_rectangle([645, 272, 655, 330], radius=4, fill=(*alert_rgb, 255))
        c1_label = "每小時爆頭數（異常）"
        c1_val = f"{headshots_per_hour:,.0f} 爆頭/h"
        c1_lbl_color = (*alert_rgb, 255)
        c1_val_color = (*alert_rgb, 255)
    else:
        c1_label, c1_val = _pick_representative_title(playstyle_tags or [], commendation_score)
        c1_lbl_color = (148, 163, 184, 255)
        c1_val_color = (255, 255, 255, 255)

    c1_val_font = _fit_font_size(draw, c1_val, max_width=195, start_size=30, min_size=19, bold=True)
    draw.text((670, 266), c1_label, font=cell_lbl_font, fill=c1_lbl_color)
    draw.text((670, 298), _truncate_to_width(draw, c1_val, c1_val_font, 195), font=c1_val_font, fill=c1_val_color)

    # 欄位 2：遊玩時數
    draw.text((936, 266), "遊玩時數", font=cell_lbl_font, fill=(148, 163, 184, 255))
    draw.text((936, 298), f"{float(total_playtime_hours):.1f} h", font=cell_val_font_lg, fill=(255, 255, 255, 255))

    # 欄位 3：真實爆頭率
    draw.text((670, 398), "真實爆頭率", font=cell_lbl_font, fill=(148, 163, 184, 255))
    draw.text((670, 430), f"{float(real_hs_hit_rate):.1f}%", font=cell_val_font_lg, fill=(255, 255, 255, 255))

    # 欄位 4：擊殺效率
    draw.text((936, 398), "擊殺效率", font=cell_lbl_font, fill=(148, 163, 184, 255))
    draw.text((936, 430), f"{float(kills_per_hour):.1f} 殺/h", font=cell_val_font_lg, fill=(255, 255, 255, 255))

    # 底部資訊列（y=576..615）
    footer_font = _load_font(18, bold=True)
    if verified_type and verified_type in _VERIFIED_BADGES:
        v_text, v_rgb = _VERIFIED_BADGES[verified_type]
        _draw_pill(
            draw,
            (46, 576),
            v_text,
            footer_font,
            fg=v_rgb,
            bg=(v_rgb[0], v_rgb[1], v_rgb[2], 34),
            border=(v_rgb[0], v_rgb[1], v_rgb[2], 190),
            pad_x=14,
            pad_y=4,
            min_height=30,
        )

    tz_taipei = timezone(timedelta(hours=8))
    ts_local = ts_obj.astimezone(tz_taipei) if ts_obj.tzinfo else ts_obj.replace(tzinfo=timezone.utc).astimezone(tz_taipei)
    watermark = f"資料更新：{ts_local.strftime('%Y-%m-%d %H:%M')} (UTC+8)  |  shd-audit1.com"
    wm_font = _load_font(17, bold=False)
    wm_w = draw.textlength(watermark, font=wm_font)
    draw.text((1150 - wm_w, 584), watermark, font=wm_font, fill=(148, 163, 184, 230))

    merged = Image.alpha_composite(canvas, overlay).convert("RGB")
    buf = BytesIO()
    merged.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    _png_cache[cache_key] = png_bytes
    if len(_png_cache) > _PNG_CACHE_MAX:
        _png_cache.popitem(last=False)
    return png_bytes


def render_fallback_card_png(username: str, platform: str, message: str = "尚無快取戰績資料，請點擊連結進行即時稽核") -> bytes:
    """查無快取或空帳號時回傳乾淨的 1200x630 預設提示卡（絕不回傳 500）"""
    canvas = _get_base_template()
    overlay = Image.new("RGBA", (1200, 630), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    phoenix = _get_phoenix_icon()
    if phoenix is not None:
        px = 46 + (156 - phoenix.width) // 2
        py = 29 + (156 - phoenix.height) // 2
        overlay.paste(phoenix, (px, py), phoenix)

    name_font = _fit_font_size(draw, username or "SHD Agent", max_width=700, start_size=46, min_size=28, bold=True)
    draw.text((228, 42), _truncate_to_width(draw, username or "SHD Agent", name_font, 700), font=name_font, fill=(255, 255, 255, 255))

    pill_font = _load_font(19, bold=True)
    plat_label = _PLATFORM_LABELS.get(str(platform).lower(), str(platform).upper())
    _draw_pill(draw, (228, 122), plat_label, pill_font, fg=(226, 232, 240), bg=(30, 36, 46, 230), border=(90, 102, 122, 200))

    msg_font = _load_font(26, bold=True)
    draw.text((78, 320), message, font=msg_font, fill=(226, 232, 240, 255))
    sub_font = _load_font(19, bold=False)
    draw.text((78, 372), "前往 shd-audit1.com 取得最新 Ubisoft 官方統計與四項風險評估", font=sub_font, fill=(148, 163, 184, 255))

    wm_font = _load_font(17, bold=False)
    wm = "shd-audit1.com"
    draw.text((1150 - draw.textlength(wm, font=wm_font), 584), wm, font=wm_font, fill=(148, 163, 184, 230))

    merged = Image.alpha_composite(canvas, overlay).convert("RGB")
    buf = BytesIO()
    merged.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
