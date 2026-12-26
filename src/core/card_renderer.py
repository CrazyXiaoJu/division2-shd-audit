"""
SHD-Audit 1200x630 Pillow 戰報分享預覽圖生成器
- 專供 Open Graph (og:image) 與外部 Bot (card_image_url) 使用
- 英數字採用 Inter（Regular / Medium / SemiBold / Bold），繁體中文採用 Noto Sans CJK TC，並透過基線 (anchor="ls") 分字元混排對齊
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

# 專案根目錄與靜態資源路徑
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_TEMPLATE_PATH = _PROJECT_ROOT / "web" / "static" / "assets" / "card_template.png"
_PHOENIX_PATH = _PROJECT_ROOT / "web" / "static" / "shd-phoenix.png"
_FONTS_DIR = _PROJECT_ROOT / "web" / "static" / "fonts"

# 輕量記憶體 PNG 與頭貼快取（避免重複爬蟲與抓圖耗費 CPU/網路）
CARD_TEMPLATE_VERSION = "6"
_CARD_RENDER_VERSION = f"v{CARD_TEMPLATE_VERSION}"
_PNG_CACHE_MAX = 256
_AVATAR_CACHE_MAX = 256
_png_cache: OrderedDict[Tuple[str, ...], bytes] = OrderedDict()
_avatar_cache: OrderedDict[str, bytes] = OrderedDict()
_base_template_rgba: Optional[Image.Image] = None
_phoenix_icon_rgba: Optional[Image.Image] = None
_font_cache: Dict[Tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_DEFAULT_HOLO = ("#7DD3FC", "#C084FC", "#F472B6")


def clear_share_card_cache() -> None:
    """清空記憶體中之 PNG 戰報卡片快取（例如稱號或名稱特效變更後立即生效）"""
    _png_cache.clear()


def _hex_to_rgb(hex_color: str, fallback: Tuple[int, int, int] = (255, 255, 255)) -> Tuple[int, int, int]:
    c = (hex_color or "").strip()
    if not _HEX_RE.match(c):
        return fallback
    return (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16))


def _resolve_name_effect(
    playstyle_tags: Optional[List[Dict[str, Any]]],
    fallback_name_effect: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str, str, str]]:
    """從 playstyle_tags 解析最新頒發（或第一順位）有設定 name_style != 'none' 的玩家 ID 特效（管理員專屬稱號優先於認領自訂）"""
    custom_tags = [t for t in (playstyle_tags or []) if isinstance(t, dict) and t.get("is_custom")]
    admin_tags = [t for t in custom_tags if not t.get("is_claimed")]
    claimed_tags = [t for t in custom_tags if t.get("is_claimed")]
    for t in list(reversed(admin_tags)) + list(reversed(claimed_tags)):
        st = str(t.get("name_style") or "none").strip().lower()
        if st not in ("solid", "gradient", "holographic"):
            continue
        c1 = str(t.get("name_color_primary") or "").strip().upper()
        c2 = str(t.get("name_color_secondary") or "").strip().upper()
        c3 = str(t.get("name_color_tertiary") or "").strip().upper()
        if st == "solid" and _HEX_RE.match(c1):
            return ("solid", c1, "", "")
        if st == "gradient" and _HEX_RE.match(c1) and _HEX_RE.match(c2):
            return ("gradient", c1, c2, "")
        if st == "holographic":
            c1 = c1 if _HEX_RE.match(c1) else _DEFAULT_HOLO[0]
            c2 = c2 if _HEX_RE.match(c2) else _DEFAULT_HOLO[1]
            c3 = c3 if _HEX_RE.match(c3) else _DEFAULT_HOLO[2]
            return ("holographic", c1, c2, c3)
    if isinstance(fallback_name_effect, dict):
        st = str(fallback_name_effect.get("style") or "none").strip().lower()
        c1 = str(fallback_name_effect.get("primary") or "").strip().upper()
        c2 = str(fallback_name_effect.get("secondary") or "").strip().upper()
        c3 = str(fallback_name_effect.get("tertiary") or "").strip().upper()
        if st == "solid" and _HEX_RE.match(c1):
            return ("solid", c1, "", "")
        if st == "gradient" and _HEX_RE.match(c1) and _HEX_RE.match(c2):
            return ("gradient", c1, c2, "")
        if st == "holographic":
            c1 = c1 if _HEX_RE.match(c1) else _DEFAULT_HOLO[0]
            c2 = c2 if _HEX_RE.match(c2) else _DEFAULT_HOLO[1]
            c3 = c3 if _HEX_RE.match(c3) else _DEFAULT_HOLO[2]
            return ("holographic", c1, c2, c3)
    return None


def _draw_styled_username(
    overlay: Image.Image,
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    size: int,
    name_effect: Optional[Tuple[str, str, str, str]],
) -> None:
    """繪製玩家 ID（支援預設白字、純色、雙色漸層與三色全息漸層文字遮罩）"""
    if not name_effect:
        _draw_mixed_text(draw, xy, text, size, weight="bold", fill=(255, 255, 255, 255))
        return

    style, c1, c2, c3 = name_effect
    if style == "solid":
        rgb = _hex_to_rgb(c1)
        _draw_mixed_text(draw, xy, text, size, weight="bold", fill=(rgb[0], rgb[1], rgb[2], 255))
        return

    # gradient / holographic：建立文字 Alpha 遮罩並合成水平多色漸層圖層
    text_w = max(2, int(_measure_mixed_width(draw, text, size, "bold")) + 12)
    pad_top = 12
    box_h = size + pad_top * 2
    mask = Image.new("L", (text_w, box_h), 0)
    mask_draw = ImageDraw.Draw(mask)
    _draw_mixed_text(mask_draw, (0, pad_top), text, size, weight="bold", fill=255)

    stops: List[Tuple[int, int, int]] = (
        [_hex_to_rgb(c1), _hex_to_rgb(c2)]
        if style == "gradient"
        else [_hex_to_rgb(c1), _hex_to_rgb(c2), _hex_to_rgb(c3)]
    )

    grad_row = Image.new("RGBA", (text_w, 1))
    px = grad_row.load()
    n_seg = len(stops) - 1
    denom = max(1, text_w - 1)
    for x in range(text_w):
        t_pos = (x / denom) * n_seg
        idx = min(n_seg - 1, int(t_pos))
        local_t = t_pos - idx
        r0, g0, b0 = stops[idx]
        r1, g1, b1 = stops[idx + 1]
        px[x, 0] = (
            int(round(r0 + (r1 - r0) * local_t)),
            int(round(g0 + (g1 - g0) * local_t)),
            int(round(b0 + (b1 - b0) * local_t)),
            255,
        )
    grad_img = grad_row.resize((text_w, box_h), Image.Resampling.NEAREST)
    overlay.paste(grad_img, (xy[0], xy[1] - pad_top), mask)

# 色彩定義 (SHD-Audit v2.1)
_RISK_STYLES: Dict[str, Tuple[str, str, Tuple[int, int, int]]] = {
    "CLEAN": ("正常 CLEAN", "各項核心數據皆位於正常基準區間", (16, 185, 129)),
    "WATCHLIST": ("數據偏高 WATCHLIST", "單項表現突出，常見於頂尖老手或農夫", (245, 158, 11)),
    "SUSPICIOUS": ("數據異常 SUSPICIOUS", "單項大幅超標或多項指標偏離常態，建議人工覆核", (255, 107, 0)),
    "HIGH_RISK": ("高風險 HIGH RISK", "觸發極端統計門檻或多項異常特徵", (239, 68, 68)),
}

_WHITELIST_STYLE: Tuple[str, str, Tuple[int, int, int]] = (
    "認證白名單 WHITELISTED",
    "經人工／實戰覆核排除",
    (16, 185, 129),
)

_PLATFORM_LABELS: Dict[str, str] = {
    "uplay": "PC / UPLAY",
    "psn": "PSN",
    "xbl": "XBOX",
}

_VERIFIED_BADGES: Dict[str, Tuple[str, Tuple[int, int, int]]] = {
    "confirmed_cheater": ("人工覆核：確認作弊", (239, 68, 68)),
    "cheater_companion": ("人工覆核：外掛同夥", (239, 68, 68)),
    "watchlist": ("人工覆核：觀察名單", (245, 158, 11)),
    "verified_clean": ("認證白名單", (16, 185, 129)),
}


def _load_inter_font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """載入 Inter 無襯線英數字型（支援 regular / medium / semibold / bold）"""
    w_key = weight.lower()
    cache_key = (f"inter_{w_key}", size)
    if cache_key in _font_cache:
        return _font_cache[cache_key]

    file_map = {
        "regular": "Inter-Regular.ttf",
        "medium": "Inter-Medium.ttf",
        "semibold": "Inter-SemiBold.ttf",
        "bold": "Inter-Bold.ttf",
    }
    p = _FONTS_DIR / file_map.get(w_key, "Inter-Regular.ttf")
    if p.exists():
        try:
            font = ImageFont.truetype(str(p), size=size)
            _font_cache[cache_key] = font
            return font
        except Exception:
            pass
    return _load_cjk_font(size, bold=(w_key in ("semibold", "bold")))


def _load_cjk_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """載入繁體中文無襯線字型（優先 Noto Sans CJK TC index=3）"""
    cache_key = (f"cjk_{'bold' if bold else 'reg'}", size)
    if cache_key in _font_cache:
        return _font_cache[cache_key]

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
                font = ImageFont.truetype(str(p), size=size, index=idx)
                _font_cache[cache_key] = font
                return font
            except Exception:
                continue
    return ImageFont.load_default()


def _is_latin_char(ch: str) -> bool:
    """判斷字元是否走 Inter（ASCII / 拉丁字母 / 數字 / 半形標點）"""
    return ord(ch) < 0x2E80


def _split_script_runs(text: str) -> List[Tuple[bool, str]]:
    """將混合字串拆分為連續的 (is_latin, substring) 片段"""
    if not text:
        return []
    runs: List[Tuple[bool, str]] = []
    cur_latin = _is_latin_char(text[0])
    buf: List[str] = [text[0]]
    for ch in text[1:]:
        is_lat = _is_latin_char(ch)
        if is_lat == cur_latin:
            buf.append(ch)
        else:
            runs.append((cur_latin, "".join(buf)))
            cur_latin = is_lat
            buf = [ch]
    runs.append((cur_latin, "".join(buf)))
    return runs


def _get_run_font(is_latin: bool, size: int, weight: str) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if is_latin:
        return _load_inter_font(size, weight=weight)
    return _load_cjk_font(size, bold=(weight in ("semibold", "bold")))


def _measure_mixed_width(draw: ImageDraw.ImageDraw, text: str, size: int, weight: str = "regular") -> float:
    """計算混排文字總寬度"""
    total = 0.0
    for is_lat, seg in _split_script_runs(text):
        f = _get_run_font(is_lat, size, weight)
        total += float(draw.textlength(seg, font=f))
    return total


def _mixed_text_bbox(
    draw: ImageDraw.ImageDraw,
    text: str,
    size: int,
    weight: str = "regular",
) -> Tuple[float, float, float, float]:
    """回傳以 (0, baseline=0) 為原點的混排可視邊界 (left, top, right, bottom)"""
    runs = _split_script_runs(text)
    if not runs:
        return (0.0, -float(size), 0.0, 0.0)
    cursor_x = 0.0
    min_x = float("inf")
    min_y = float("inf")
    max_x = float("-inf")
    max_y = float("-inf")
    for is_lat, seg in runs:
        f = _get_run_font(is_lat, size, weight)
        try:
            bx0, by0, bx1, by1 = draw.textbbox((cursor_x, 0), seg, font=f, anchor="ls")
        except Exception:
            bx0, by0, bx1, by1 = draw.textbbox((cursor_x, 0), seg, font=f)
        min_x = min(min_x, float(bx0))
        min_y = min(min_y, float(by0))
        max_x = max(max_x, float(bx1))
        max_y = max(max_y, float(by1))
        cursor_x += float(draw.textlength(seg, font=f))
    return (min_x, min_y, max_x, max_y)


def _draw_mixed_text(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[float, float],
    text: str,
    size: int,
    weight: str = "regular",
    fill: Tuple[int, ...] = (255, 255, 255, 255),
    anchor: str = "lt",
) -> float:
    """
    以基線對齊繪製中英數混排文字：
    - anchor="ls": xy[1] 即為基線 y
    - anchor="lt": xy[1] 為視覺上緣，依混排 bbox 自動換算基線 y
    回傳繪製後的右緣 x 座標。
    """
    runs = _split_script_runs(text)
    if not runs:
        return float(xy[0])
    cursor_x = float(xy[0])
    if anchor == "ls":
        baseline_y = float(xy[1])
    else:
        _, min_y, _, _ = _mixed_text_bbox(draw, text, size, weight)
        baseline_y = float(xy[1]) - min_y

    for is_lat, seg in runs:
        f = _get_run_font(is_lat, size, weight)
        try:
            draw.text((cursor_x, baseline_y), seg, font=f, fill=fill, anchor="ls")
        except Exception:
            draw.text((cursor_x, xy[1]), seg, font=f, fill=fill)
        cursor_x += float(draw.textlength(seg, font=f))
    return cursor_x


def _truncate_mixed(draw: ImageDraw.ImageDraw, text: str, size: int, weight: str, max_width: int) -> str:
    """若混排文字寬度超過 max_width，自動截斷並加上省略號"""
    if not text:
        return ""
    if _measure_mixed_width(draw, text, size, weight) <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while len(trimmed) > 1 and _measure_mixed_width(draw, trimmed + ellipsis, size, weight) > max_width:
        trimmed = trimmed[:-1]
    return trimmed + ellipsis


def _fit_mixed_size(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int,
    weight: str = "bold",
) -> int:
    """自動縮放混排字級以容納長 ID 或稱號"""
    for sz in range(start_size, min_size - 1, -2):
        if _measure_mixed_width(draw, text, sz, weight) <= max_width:
            return sz
    return min_size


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


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    font_size: int,
    weight: str,
    fg: Tuple[int, int, int],
    bg: Tuple[int, int, int, int],
    border: Tuple[int, int, int, int],
    pad_x: int = 18,
    pad_y: int = 8,
    min_height: int = 38,
) -> int:
    """繪製圓角膠囊標籤，並依混排可視邊界 (textbbox) 進行精準視覺中心對齊"""
    x, y = xy
    bx0, by0, bx1, by1 = _mixed_text_bbox(draw, text, font_size, weight)
    tw = bx1 - bx0
    th = by1 - by0
    w = int(round(tw)) + pad_x * 2
    h = max(min_height, int(round(th)) + pad_y * 2)
    draw.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=bg, outline=border, width=2)
    pill_center_x = x + w / 2.0
    pill_center_y = y + h / 2.0
    tx = pill_center_x - tw / 2.0 - bx0
    ty = pill_center_y - th / 2.0 - by0
    _draw_mixed_text(draw, (tx, ty), text, font_size, weight=weight, fill=fg, anchor="ls")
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
    is_whitelisted: bool = False,
    updated_at: Optional[datetime] = None,
    avatar_bytes: Optional[bytes] = None,
    name_effect: Optional[Dict[str, Any]] = None,
) -> bytes:
    """
    繪製 1200x630 SHD-Audit 戰報分享預覽圖（PNG bytes）。
    - hs_anomaly_level: None | "suspect" | "cheater"（直接由後端 Scoring 旗標傳入）
    - avatar_bytes: 玩家真實頭貼 bytes（若為 None 或無效則優雅退回 SHD 鳳凰圖示）
    """
    ts_obj = updated_at or datetime.now(timezone.utc)
    ts_iso = ts_obj.isoformat()
    has_avatar = "1" if avatar_bytes else "0"
    resolved_name_effect = _resolve_name_effect(playstyle_tags, fallback_name_effect=name_effect)
    effect_key = "|".join(resolved_name_effect) if resolved_name_effect else ""
    wl_active = bool(is_whitelisted or verified_type == "verified_clean")
    cache_key = (
        _CARD_RENDER_VERSION,
        str(platform).lower(),
        str(username),
        f"{total_score:.1f}",
        str(risk_level),
        str(hs_anomaly_level or ""),
        str(verified_type or ""),
        "1" if wl_active else "0",
        has_avatar,
        effect_key,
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

    # 頂部資訊區：玩家 ID (48px Bold) + 平台與風險膠囊 (16px SemiBold, 高 38px)
    name_size = _fit_mixed_size(draw, username, max_width=700, start_size=48, min_size=30, weight="bold")
    display_name = _truncate_mixed(draw, username, name_size, "bold", 700)
    _draw_styled_username(overlay, draw, (228, 42), display_name, name_size, resolved_name_effect)

    plat_label = _PLATFORM_LABELS.get(str(platform).lower(), str(platform).upper())
    next_x = _draw_pill(
        draw,
        (228, 120),
        plat_label,
        font_size=16,
        weight="semibold",
        fg=(226, 232, 240),
        bg=(30, 36, 46, 230),
        border=(90, 102, 122, 200),
        pad_x=18,
        pad_y=8,
        min_height=38,
    )

    rk_key = str(risk_level or "CLEAN").upper()
    if wl_active:
        rk_label, rk_desc, rk_rgb = _WHITELIST_STYLE
    else:
        rk_label, rk_desc, rk_rgb = _RISK_STYLES.get(rk_key, _RISK_STYLES["CLEAN"])
    _draw_pill(
        draw,
        (next_x + 14, 120),
        rk_label,
        font_size=16,
        weight="semibold",
        fg=rk_rgb,
        bg=(rk_rgb[0], rk_rgb[1], rk_rgb[2], 38),
        border=(rk_rgb[0], rk_rgb[1], rk_rgb[2], 190),
        pad_x=18,
        pad_y=8,
        min_height=38,
    )

    # 中間左側：綜合風險評分 (23px Bold #E2E8F0) + 主分數 (72px Bold) / 100 (28px SemiBold) + 10 格進度條 + 說明 (20px SemiBold #CBD5E1)
    _draw_mixed_text(draw, (78, 254), "綜合風險評分", 23, weight="bold", fill=(226, 232, 240, 255))

    score_str = f"{float(total_score):.1f}"
    score_end_x = _draw_mixed_text(draw, (78, 300), score_str, 72, weight="bold", fill=(255, 255, 255, 255))
    _draw_mixed_text(draw, (score_end_x + 12, 336), "/ 100", 28, weight="semibold", fill=(168, 179, 197, 255))

    # 10 格分段式進度條
    seg_x0 = 78
    seg_y = 406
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

    desc_trimmed = _truncate_mixed(draw, rk_desc, 20, "semibold", 468)
    _draw_mixed_text(draw, (78, 452), desc_trimmed, 20, weight="semibold", fill=(203, 213, 225, 255))

    # 中間右側：2×2 數據區（標題 21px SemiBold #CBD5E1，數值 33px Bold，與左側橘色豎條對齊）
    lbl_color = (203, 213, 225, 255)
    val_color = (255, 255, 255, 255)

    # 欄位 1（正常顯示稱號/功勳；若每小時爆頭異常且非白名單則動態替換並高對比凸顯）
    if not wl_active and hs_anomaly_level in ("cheater", "suspect"):
        alert_rgb = (255, 77, 79) if hs_anomaly_level == "cheater" else (255, 107, 0)
        draw.rounded_rectangle(
            [622, 237, 878, 370],
            radius=8,
            fill=(alert_rgb[0], alert_rgb[1], alert_rgb[2], 32),
            outline=(*alert_rgb, 235),
            width=2,
        )
        draw.rounded_rectangle([645, 268, 655, 334], radius=4, fill=(*alert_rgb, 255))
        c1_label = "每小時爆頭數（異常）"
        c1_val = f"{headshots_per_hour:,.0f}次/h"
        c1_lbl_color = (*alert_rgb, 255)
        c1_val_color = (*alert_rgb, 255)
    else:
        c1_label, c1_val = _pick_representative_title(playstyle_tags or [], commendation_score)
        c1_lbl_color = lbl_color
        c1_val_color = val_color

    c1_lbl_size = _fit_mixed_size(draw, c1_label, max_width=198, start_size=21, min_size=18, weight="semibold")
    c1_val_size = _fit_mixed_size(draw, c1_val, max_width=198, start_size=33, min_size=22, weight="bold")
    c1_val_trimmed = _truncate_mixed(draw, c1_val, c1_val_size, "bold", 198)
    _draw_mixed_text(draw, (670, 267), c1_label, c1_lbl_size, weight="semibold", fill=c1_lbl_color)
    _draw_mixed_text(draw, (670, 297), c1_val_trimmed, c1_val_size, weight="bold", fill=c1_val_color)

    # 欄位 2：遊玩時數
    c2_val = f"{float(total_playtime_hours):.1f} h"
    c2_val_size = _fit_mixed_size(draw, c2_val, max_width=200, start_size=33, min_size=24, weight="bold")
    _draw_mixed_text(draw, (936, 267), "遊玩時數", 21, weight="semibold", fill=lbl_color)
    _draw_mixed_text(draw, (936, 297), c2_val, c2_val_size, weight="bold", fill=val_color)

    # 欄位 3：真實爆頭率
    c3_val = f"{float(real_hs_hit_rate):.2f}%"
    c3_val_size = _fit_mixed_size(draw, c3_val, max_width=198, start_size=33, min_size=24, weight="bold")
    _draw_mixed_text(draw, (670, 400), "真實爆頭率", 21, weight="semibold", fill=lbl_color)
    _draw_mixed_text(draw, (670, 430), c3_val, c3_val_size, weight="bold", fill=val_color)

    # 欄位 4：擊殺效率
    c4_val = f"{float(kills_per_hour):.1f} 殺/h"
    c4_val_size = _fit_mixed_size(draw, c4_val, max_width=200, start_size=33, min_size=24, weight="bold")
    _draw_mixed_text(draw, (936, 400), "擊殺效率", 21, weight="semibold", fill=lbl_color)
    _draw_mixed_text(draw, (936, 430), c4_val, c4_val_size, weight="bold", fill=val_color)

    # 底部資訊列（y=574..615）
    if verified_type and verified_type in _VERIFIED_BADGES:
        v_text, v_rgb = _VERIFIED_BADGES[verified_type]
        _draw_pill(
            draw,
            (46, 574),
            v_text,
            font_size=17,
            weight="semibold",
            fg=v_rgb,
            bg=(v_rgb[0], v_rgb[1], v_rgb[2], 34),
            border=(v_rgb[0], v_rgb[1], v_rgb[2], 190),
            pad_x=18,
            pad_y=6,
            min_height=36,
        )

    tz_taipei = timezone(timedelta(hours=8))
    ts_local = ts_obj.astimezone(tz_taipei) if ts_obj.tzinfo else ts_obj.replace(tzinfo=timezone.utc).astimezone(tz_taipei)
    watermark = f"資料更新：{ts_local.strftime('%Y-%m-%d %H:%M')} (UTC+8)  |  shd-audit1.com"
    wm_w = _measure_mixed_width(draw, watermark, 18, "medium")
    _draw_mixed_text(draw, (1150 - wm_w, 582), watermark, 18, weight="medium", fill=(168, 179, 197, 255))

    merged = None
    buf = None
    try:
        merged = Image.alpha_composite(canvas, overlay).convert("RGB")
        buf = BytesIO()
        merged.save(buf, format="PNG", optimize=True)
        png_bytes = buf.getvalue()
    finally:
        if buf is not None:
            buf.close()
        if merged is not None:
            merged.close()
        overlay.close()
        canvas.close()

    _png_cache[cache_key] = png_bytes
    if len(_png_cache) > _PNG_CACHE_MAX:
        _png_cache.popitem(last=False)
    return png_bytes


def render_fallback_card_png(username: str, platform: str, message: str = "尚無此特工的查詢紀錄，請點擊連結立即查詢") -> bytes:
    """查無快取或空帳號時回傳乾淨的 1200x630 預設提示卡（絕不回傳 500）"""
    canvas = _get_base_template()
    overlay = Image.new("RGBA", (1200, 630), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    phoenix = _get_phoenix_icon()
    if phoenix is not None:
        px = 46 + (156 - phoenix.width) // 2
        py = 29 + (156 - phoenix.height) // 2
        overlay.paste(phoenix, (px, py), phoenix)

    display_u = username or "SHD Agent"
    name_size = _fit_mixed_size(draw, display_u, max_width=700, start_size=48, min_size=30, weight="bold")
    _draw_mixed_text(
        draw,
        (228, 42),
        _truncate_mixed(draw, display_u, name_size, "bold", 700),
        name_size,
        weight="bold",
        fill=(255, 255, 255, 255),
    )

    plat_label = _PLATFORM_LABELS.get(str(platform).lower(), str(platform).upper())
    _draw_pill(
        draw,
        (228, 120),
        plat_label,
        font_size=16,
        weight="semibold",
        fg=(226, 232, 240),
        bg=(30, 36, 46, 230),
        border=(90, 102, 122, 200),
        pad_x=18,
        pad_y=8,
        min_height=38,
    )

    _draw_mixed_text(draw, (78, 316), message, 26, weight="bold", fill=(226, 232, 240, 255))
    fb_sub = "前往shd-audit1.com查看最新Ubisoft官方統計與風險評估"
    fb_sub_size = _fit_mixed_size(draw, fb_sub, max_width=468, start_size=19, min_size=15, weight="medium")
    _draw_mixed_text(
        draw,
        (78, 368),
        _truncate_mixed(draw, fb_sub, fb_sub_size, "medium", 468),
        fb_sub_size,
        weight="medium",
        fill=(203, 213, 225, 255),
    )

    wm = "shd-audit1.com"
    wm_w = _measure_mixed_width(draw, wm, 18, "medium")
    _draw_mixed_text(draw, (1150 - wm_w, 582), wm, 18, weight="medium", fill=(168, 179, 197, 255))

    merged = None
    buf = None
    try:
        merged = Image.alpha_composite(canvas, overlay).convert("RGB")
        buf = BytesIO()
        merged.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    finally:
        if buf is not None:
            buf.close()
        if merged is not None:
            merged.close()
        overlay.close()
        canvas.close()
