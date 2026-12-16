"""
今日戰鬥升級目標掉落（Escalation Targeted Loot）快取與解析服務：
- 禮貌定時抓取 https://prototrack.gg/target-loot/target-loot.php（TTL 2 小時）
- 本機快取圖標至 web/static/icons/loot/（禁止 Hotlinking）
- 嚴格對齊 data/division2_zh_tw.json 繁體中文譯名（未收錄者原樣保留英文，絕不猜測翻譯）
"""
from __future__ import annotations

import asyncio
import hashlib
import html as html_lib
import json
import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import httpx

logger = logging.getLogger("shd_audit.targeted_loot")

PROTOTRACK_URL = "https://prototrack.gg/target-loot/target-loot.php"
PROTOTRACK_BASE = "https://prototrack.gg"
CACHE_TTL_SECONDS = 45 * 60  # 常態穩定時段快取 45 分鐘（兼顧人工事後修正自動同步與低請求頻率）
CACHE_RETRY_TTL_SECONDS = 5 * 60  # 重置寬容期或資料尚未完整時，每 5 分鐘重試一次
GRACE_CONFIRMED_TTL_SECONDS = 10 * 60  # 16:01–18:01 寬容期內已取得今日完整資料時，每 10 分鐘巡檢一次補齊/修正
RESET_RETRY_WINDOW_SECONDS = 2 * 3600  # 重置寬容期持續 2 小時（16:01–18:01 UTC+8）
ERROR_BACKOFF_BASE_SECONDS = 5 * 60  # 抓取失敗初始退避 5 分鐘
ERROR_BACKOFF_MAX_SECONDS = 30 * 60  # 連續失敗最大退避 30 分鐘
TW_TZ = timezone(timedelta(hours=8))
USER_AGENT = "SHD-Audit/1.0 (+https://shd-audit1.com)"

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DICT_PATH = BASE_DIR / "data" / "division2_zh_tw.json"
META_PATH = BASE_DIR / "data" / "meta_loot.json"
CACHE_FILE_PATH = BASE_DIR / "data" / "targeted_loot_cache.json"
ICON_DIR = BASE_DIR / "web" / "static" / "icons" / "loot"

_fetch_lock = asyncio.Lock()
_mem_cache: Optional[Dict[str, Any]] = None
_mem_cache_ts: float = 0.0
_retry_after_ts: float = 0.0
_consecutive_errors: int = 0
_dict_cache: Optional[Dict[str, Dict[str, str]]] = None
_meta_cache: Optional[Dict[str, Dict[str, str]]] = None


def _norm_key(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _load_zh_dict() -> Dict[str, Dict[str, str]]:
    global _dict_cache
    if _dict_cache is not None:
        return _dict_cache
    mapping: Dict[str, Dict[str, str]] = {}
    try:
        raw = json.loads(DICT_PATH.read_text(encoding="utf-8"))
        for cat, items in raw.items():
            if isinstance(items, dict):
                cat_map: Dict[str, str] = {}
                for k, v in items.items():
                    cat_map[_norm_key(k)] = str(v)
                    # 同時建立去標點別名（如 "Ortiz: Exuro" -> "ortiz exuro"）
                    no_punct = re.sub(r"[:.,'\"()]+", "", _norm_key(k))
                    no_punct = re.sub(r"\s+", " ", no_punct).strip()
                    if no_punct:
                        cat_map.setdefault(no_punct, str(v))
                mapping[cat] = cat_map
    except Exception as exc:
        logger.warning("Failed to load division2_zh_tw.json: %s", exc)
    _dict_cache = mapping
    return mapping


def translate_term(name_en: str, categories: List[str]) -> str:
    """依序從指定分類精準對照繁體中文；未收錄者一律原樣回傳英文。"""
    clean = str(name_en or "").strip()
    if not clean:
        return ""
    dicts = _load_zh_dict()
    nk = _norm_key(clean)
    nk_np = re.sub(r"\s+", " ", re.sub(r"[:.,'\"()]+", "", nk)).strip()
    for cat in categories:
        cat_map = dicts.get(cat, {})
        if nk in cat_map:
            return cat_map[nk]
        if nk_np in cat_map:
            return cat_map[nk_np]
    return clean


def _load_meta_dict() -> Dict[str, Dict[str, str]]:
    global _meta_cache
    if _meta_cache is not None:
        return _meta_cache
    mapping: Dict[str, Dict[str, str]] = {}
    try:
        raw = json.loads(META_PATH.read_text(encoding="utf-8"))
        for cat in ("gear_sets", "brand_sets"):
            items = raw.get(cat)
            if isinstance(items, dict):
                for k, info in items.items():
                    if not isinstance(info, dict):
                        continue
                    entry = {
                        "tip_zh": str(info.get("tip_zh") or ""),
                        "tip_en": str(info.get("tip_en") or ""),
                    }
                    nk = _norm_key(k)
                    mapping[nk] = entry
                    no_punct = re.sub(r"\s+", " ", re.sub(r"[:.,'\"()]+", "", nk)).strip()
                    if no_punct:
                        mapping.setdefault(no_punct, entry)
    except Exception as exc:
        logger.warning("Failed to load meta_loot.json: %s", exc)
    _meta_cache = mapping
    return mapping


def lookup_meta_loot(name_en: str) -> Optional[Dict[str, str]]:
    clean = str(name_en or "").strip()
    if not clean:
        return None
    meta = _load_meta_dict()
    nk = _norm_key(clean)
    if nk in meta:
        return meta[nk]
    nk_np = re.sub(r"\s+", " ", re.sub(r"[:.,'\"()]+", "", nk)).strip()
    return meta.get(nk_np)


def _enrich_meta_flags(payload: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return payload
    for section in ("missions", "caches"):
        for item in payload.get(section) or []:
            info = lookup_meta_loot(item.get("loot_en", ""))
            if info:
                item["is_meta"] = True
                item["meta_tip_zh"] = info["tip_zh"]
                item["meta_tip_en"] = info["tip_en"]
            else:
                item["is_meta"] = False
                item["meta_tip_zh"] = ""
                item["meta_tip_en"] = ""
    return payload


def _slugify(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s or "item"


def _parse_days_ago(raw: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*day", str(raw or ""), re.I)
    if m:
        return int(m.group(1))
    if re.search(r"\btoday\b", str(raw or ""), re.I):
        return 0
    return None


def _parse_appearances(raw: str) -> Optional[int]:
    m = re.search(r"(\d+)", str(raw or ""))
    return int(m.group(1)) if m else None


def _extract_loot_block(loot_html: str) -> tuple[str, str]:
    loot_en = ""
    loot_icon_src = ""
    img_m = re.search(r'<img[^>]*src="([^"]+)"', loot_html, re.I)
    if img_m:
        loot_icon_src = html_lib.unescape(img_m.group(1)).strip()
    cleaned_html = re.sub(
        r'<span[^>]*class="[^"]*tl-set-sr[^"]*"[^>]*>.*?</span>',
        "",
        loot_html,
        flags=re.S | re.I,
    )
    span_m = re.search(r"<span[^>]*>(.*?)</span>", cleaned_html, re.S | re.I)
    if span_m:
        loot_en = html_lib.unescape(re.sub(r"<[^>]+>", "", span_m.group(1))).strip()
    if not loot_en:
        data_loot_m = re.search(r'data-loot="([^"]+)"', loot_html, re.I)
        if data_loot_m:
            loot_en = html_lib.unescape(data_loot_m.group(1)).strip()
    return loot_en, loot_icon_src


def _extract_history_metrics(block_html: str) -> tuple[Optional[int], Optional[int]]:
    app_m = re.search(
        r"<span>\s*Appearances\s*</span>\s*<strong[^>]*>([^<]+)</strong>",
        block_html,
        re.S | re.I,
    )
    appearances = _parse_appearances(html_lib.unescape(app_m.group(1))) if app_m else None
    seen_m = re.search(r'<strong[^>]*class="[^"]*tl-last-seen[^"]*"[^>]*>([^<]+)</strong>', block_html, re.I)
    last_seen_days = _parse_days_ago(html_lib.unescape(seen_m.group(1))) if seen_m else None
    return appearances, last_seen_days


def parse_prototrack_html(html: str) -> Optional[Dict[str, Any]]:
    """解析 ProtoTrack.gg 頁面中的日期、本週戰鬥升級任務與原型箱子。"""
    if not html:
        return None

    date_str = ""
    m_date = re.search(r"Escalation Target Loot\s*·\s*(\d{4}-\d{2}-\d{2})", html)
    if not m_date:
        m_date = re.search(r"Date:\s*(\d{4}-\d{2}-\d{2})", html)
    if m_date:
        date_str = m_date.group(1)

    missions: List[Dict[str, Any]] = []
    tbody_m = re.search(
        r'<table[^>]*class="[^"]*tl-overview-table[^"]*"[^>]*>.*?<tbody>(.*?)</tbody>',
        html,
        re.S | re.I,
    )
    if tbody_m:
        rows = re.findall(r"<tr([^>]*)>(.*?)</tr>", tbody_m.group(1), re.S | re.I)
        for tr_attrs, tr_body in rows:
            is_priority = "priority-row" in tr_attrs or "priority-mark" in tr_body

            # Mission & Faction
            fac_m = re.search(
                r'<img[^>]*class="[^"]*tl-faction-icon[^"]*"[^>]*src="([^"]+)"[^>]*alt="([^"]*)"',
                tr_body,
                re.S | re.I,
            )
            if not fac_m:
                fac_m = re.search(
                    r'<img[^>]*alt="([^"]*faction[^"]*)"[^>]*src="([^"]+)"',
                    tr_body,
                    re.S | re.I,
                )
                faction_icon_src = html_lib.unescape(fac_m.group(2)) if fac_m else ""
                faction_alt = html_lib.unescape(fac_m.group(1)) if fac_m else ""
            else:
                faction_icon_src = html_lib.unescape(fac_m.group(1))
                faction_alt = html_lib.unescape(fac_m.group(2))
            faction_en = re.sub(r"\s*faction\s*$", "", faction_alt, flags=re.I).strip()

            mis_m = re.search(
                r'data-label="Mission".*?<span>([^<]+)</span>',
                tr_body,
                re.S | re.I,
            )
            mission_en = html_lib.unescape(mis_m.group(1)).strip() if mis_m else ""

            # Target Loot
            loot_td_m = re.search(
                r'data-label="Target Loot".*?<div class="tl-loot">(.*?)</div>',
                tr_body,
                re.S | re.I,
            )
            loot_en, loot_icon_src = _extract_loot_block(loot_td_m.group(1)) if loot_td_m else ("", "")
            appearances, last_seen_days = _extract_history_metrics(tr_body)

            if mission_en and loot_en:
                missions.append(
                    {
                        "mission_en": mission_en,
                        "mission_zh": translate_term(mission_en, ["missions"]),
                        "faction_en": faction_en,
                        "faction_zh": translate_term(faction_en, ["factions"]),
                        "faction_icon_src": faction_icon_src,
                        "loot_en": loot_en,
                        "loot_zh": translate_term(loot_en, ["brand_sets", "gear_sets", "weapons", "gear_slots"]),
                        "loot_icon_src": loot_icon_src,
                        "appearances": appearances,
                        "last_seen_days": last_seen_days,
                        "is_priority": bool(is_priority),
                    }
                )

    caches: List[Dict[str, Any]] = []
    cards = re.findall(r'<article[^>]*class="[^"]*tl-vendor-card[^"]*"[^>]*>(.*?)</article>', html, re.S | re.I)
    for card_body in cards:
        type_m = re.search(r'<span[^>]*class="[^"]*tl-cache-type[^"]*"[^>]*>([^<]+)</span>', card_body, re.I)
        cache_label = html_lib.unescape(type_m.group(1)).strip() if type_m else ""
        cache_kind = "gear" if "gear" in cache_label.lower() else ("weapon" if "weapon" in cache_label.lower() else "other")

        loot_m = re.search(r'<div class="tl-loot">(.*?)</div>', card_body, re.S | re.I)
        loot_en, loot_icon_src = _extract_loot_block(loot_m.group(1)) if loot_m else ("", "")
        appearances, last_seen_days = _extract_history_metrics(card_body)

        if loot_en:
            caches.append(
                {
                    "cache_kind": cache_kind,
                    "loot_en": loot_en,
                    "loot_zh": translate_term(loot_en, ["gear_slots", "weapons", "brand_sets", "gear_sets"]),
                    "loot_icon_src": loot_icon_src,
                    "appearances": appearances,
                    "last_seen_days": last_seen_days,
                }
            )

    schematic_caches: List[Dict[str, Any]] = []
    schem_sec_m = re.search(
        r'<section[^>]*class="[^"]*tl-schematic-caches[^"]*"[^>]*>(.*?)</section>',
        html,
        re.S | re.I,
    )
    if schem_sec_m:
        for grp_title, ul_body in re.findall(
            r'<h4>([^<]+)</h4>\s*<ul[^>]*class="[^"]*tl-schematic-list[^"]*"[^>]*>(.*?)</ul>',
            schem_sec_m.group(1),
            re.S | re.I,
        ):
            group_en = html_lib.unescape(grp_title).strip()
            low_grp = group_en.lower()
            schematic_kind = "talent" if "talent" in low_grp else ("attribute" if "attribute" in low_grp else "other")
            for row_body in re.findall(
                r'<li[^>]*class="[^"]*tl-schematic-row[^"]*"[^>]*>(.*?)</li>',
                ul_body,
                re.S | re.I,
            ):
                loot_m = re.search(r'<div class="tl-loot">(.*?)</div>', row_body, re.S | re.I)
                loot_en, loot_icon_src = _extract_loot_block(loot_m.group(1)) if loot_m else ("", "")
                appearances, last_seen_days = _extract_history_metrics(row_body)
                if loot_en:
                    schematic_caches.append(
                        {
                            "schematic_kind": schematic_kind,
                            "group_en": group_en,
                            "loot_en": loot_en,
                            "loot_zh": translate_term(loot_en, ["schematics"]),
                            "loot_icon_src": loot_icon_src,
                            "appearances": appearances,
                            "last_seen_days": last_seen_days,
                        }
                    )

    if not missions and not caches and not schematic_caches:
        return None

    return {
        "date": date_str,
        "missions": missions,
        "caches": caches,
        "schematic_caches": schematic_caches,
    }


async def _ensure_local_icon(
    client: httpx.AsyncClient,
    raw_src: str,
    prefix: str,
    slug_name: str,
) -> Optional[str]:
    """檢查並僅在尚未快取時下載一次圖標至 web/static/icons/loot/。"""
    src = str(raw_src or "").strip()
    if not src or src.startswith("data:"):
        return None

    url_path = src.split("?")[0].lower()
    ext = ".png"
    for cand in (".webp", ".svg", ".png", ".jpg", ".jpeg"):
        if url_path.endswith(cand):
            ext = cand
            break

    ICON_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{prefix}-{_slugify(slug_name)}{ext}"
    local_path = ICON_DIR / filename
    public_url = f"/static/icons/loot/{filename}"

    if local_path.exists() and local_path.stat().st_size > 0:
        return public_url

    full_url = urljoin(PROTOTRACK_BASE + "/", src.lstrip("/")) if not src.startswith("http") else src
    try:
        resp = await client.get(full_url, timeout=10.0, follow_redirects=True)
        if resp.status_code == 200 and resp.content:
            ctype = (resp.headers.get("content-type") or "").lower()
            if "image/" in ctype or ext in (".png", ".webp", ".svg"):
                local_path.write_bytes(resp.content)
                return public_url
    except Exception as exc:
        logger.debug("Icon fetch failed for %s: %s", full_url, exc)
    return None


def _load_disk_cache() -> Optional[Dict[str, Any]]:
    try:
        if CACHE_FILE_PATH.exists():
            data = json.loads(CACHE_FILE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and (data.get("missions") or data.get("caches") or data.get("schematic_caches")):
                return data
    except Exception:
        pass
    return None


def _save_disk_cache(payload: Dict[str, Any]) -> None:
    try:
        CACHE_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Failed to write targeted loot cache: %s", exc)


def _compute_content_hash(parsed: Dict[str, Any]) -> str:
    sig = {
        "date": parsed.get("date") or "",
        "missions": [(m.get("mission_en"), m.get("loot_en")) for m in (parsed.get("missions") or [])],
        "caches": [(c.get("cache_kind"), c.get("loot_en")) for c in (parsed.get("caches") or [])],
        "schematic_caches": [
            (s.get("schematic_kind"), s.get("loot_en")) for s in (parsed.get("schematic_caches") or [])
        ],
    }
    return hashlib.sha256(json.dumps(sig, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _compute_combo_hash(parsed: Dict[str, Any]) -> str:
    sig = {
        "missions": [(m.get("mission_en"), m.get("loot_en")) for m in (parsed.get("missions") or [])],
        "caches": [(c.get("cache_kind"), c.get("loot_en")) for c in (parsed.get("caches") or [])],
        "schematic_caches": [
            (s.get("schematic_kind"), s.get("loot_en")) for s in (parsed.get("schematic_caches") or [])
        ],
    }
    return hashlib.sha256(json.dumps(sig, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _last_reset_dt_tw(now_ts: float) -> datetime:
    """回傳最近一次每日 16:01:00 (UTC+8) 重置時間點（對應 08:01 UTC）。"""
    tw_now = datetime.fromtimestamp(now_ts, tz=TW_TZ)
    reset_today = tw_now.replace(hour=16, minute=1, second=0, microsecond=0)
    if tw_now >= reset_today:
        return reset_today
    return reset_today - timedelta(days=1)


def _effective_cache_ttl(now_ts: float, cached_payload: Optional[Dict[str, Any]]) -> float:
    """
    兩段式快取 TTL 與寬容視窗策略（對齊台灣時間 16:01 / 08:01 UTC 每日重置）：
    1. 若快取是在最近一次 16:01 重置之前抓取的，立即視為過期（0 秒）以觸發抓取。
    2. 重置寬容期（16:01–18:01 UTC+8）或快取日期尚未更新為今日 / schematic_caches 為空：
       - 若日期尚未更新、設計圖箱為空或尚未偵測到組合異動，使用 5 分鐘短 TTL。
       - 寬容期內即使已取得今日完整資料，仍每 10 分鐘巡檢一次以即時補齊分批更新或修正。
    3. 常態穩定時段（已取得今日完整資料且過了 18:01 UTC+8 寬容期）：
       - 維持 45 分鐘溫和 TTL，兼顧人工事後修正自動同步（靠 content_hash 偵測）與低請求頻率。
    """
    if not cached_payload:
        return 0.0

    last_reset_dt = _last_reset_dt_tw(now_ts)
    last_reset_ts = last_reset_dt.timestamp()
    fetched_ts = float(cached_payload.get("fetched_epoch") or 0.0)
    if fetched_ts < last_reset_ts:
        return 0.0

    today_reset_date_str = last_reset_dt.strftime("%Y-%m-%d")
    cached_date = str(cached_payload.get("date") or "").strip()
    date_is_old = bool(not cached_date or cached_date < today_reset_date_str)
    schematics_missing = not bool(cached_payload.get("schematic_caches"))
    changed_epoch = float(cached_payload.get("content_changed_epoch") or 0.0)
    combo_not_updated = changed_epoch < last_reset_ts

    if date_is_old or schematics_missing or combo_not_updated:
        return float(CACHE_RETRY_TTL_SECONDS)

    in_grace_window = now_ts <= (last_reset_ts + RESET_RETRY_WINDOW_SECONDS)
    if in_grace_window:
        return float(GRACE_CONFIRMED_TTL_SECONDS)

    return float(CACHE_TTL_SECONDS)


def _compute_error_backoff_seconds(error_count: int) -> float:
    exp = max(0, min(error_count - 1, 3))
    return float(min(ERROR_BACKOFF_MAX_SECONDS, ERROR_BACKOFF_BASE_SECONDS * (2 ** exp)))


async def get_targeted_loot(force: bool = False) -> Optional[Dict[str, Any]]:
    """取得今日戰鬥升級目標掉落（兩段式 TTL：寬容期／缺漏 5–10 分鐘、常態 45 分鐘；異常採指數退避並沿用舊快取）。"""
    global _mem_cache, _mem_cache_ts, _retry_after_ts, _consecutive_errors

    now = time.time()
    if (
        not force
        and _mem_cache is not None
        and (now < _retry_after_ts or (now - _mem_cache_ts) < _effective_cache_ttl(now, _mem_cache))
    ):
        return _enrich_meta_flags(_mem_cache)

    async with _fetch_lock:
        now = time.time()
        if (
            not force
            and _mem_cache is not None
            and (now < _retry_after_ts or (now - _mem_cache_ts) < _effective_cache_ttl(now, _mem_cache))
        ):
            return _enrich_meta_flags(_mem_cache)

        if not force and _mem_cache is None:
            disk = _load_disk_cache()
            if disk is not None:
                fetched_ts = float(disk.get("fetched_epoch") or 0.0)
                if fetched_ts and (now - fetched_ts) < _effective_cache_ttl(now, disk):
                    _mem_cache = _enrich_meta_flags(disk)
                    _mem_cache_ts = fetched_ts
                    return _mem_cache

        prev_cache = _mem_cache or _load_disk_cache()
        prev_combo_hash = (
            prev_cache.get("combo_hash") or _compute_combo_hash(prev_cache)
            if isinstance(prev_cache, dict)
            else None
        )
        prev_changed_epoch = float(prev_cache.get("content_changed_epoch") or 0.0) if isinstance(prev_cache, dict) else 0.0

        headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
        try:
            async with httpx.AsyncClient(headers=headers, timeout=15.0) as client:
                resp = await client.get(PROTOTRACK_URL, follow_redirects=True)
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                parsed = parse_prototrack_html(resp.text)
                if not parsed:
                    raise RuntimeError("Parsed empty targeted loot")

                last_reset_dt = _last_reset_dt_tw(now)
                last_reset_ts = last_reset_dt.timestamp()
                today_reset_date_str = last_reset_dt.strftime("%Y-%m-%d")

                new_hash = _compute_content_hash(parsed)
                new_combo_hash = _compute_combo_hash(parsed)
                parsed_date = str(parsed.get("date") or "").strip()
                date_is_old = bool(parsed_date and parsed_date < today_reset_date_str)

                if date_is_old:
                    changed_epoch = prev_changed_epoch if prev_changed_epoch < last_reset_ts else 0.0
                elif prev_combo_hash and new_combo_hash == prev_combo_hash:
                    changed_epoch = prev_changed_epoch
                else:
                    changed_epoch = now

                for m in parsed["missions"]:
                    m["faction_icon"] = await _ensure_local_icon(
                        client, m.pop("faction_icon_src", ""), "faction", m["faction_en"]
                    )
                    m["loot_icon"] = await _ensure_local_icon(
                        client, m.pop("loot_icon_src", ""), "loot", m["loot_en"]
                    )
                for c in parsed["caches"]:
                    c["loot_icon"] = await _ensure_local_icon(
                        client, c.pop("loot_icon_src", ""), "loot", c["loot_en"]
                    )
                for s in parsed.get("schematic_caches") or []:
                    s["loot_icon"] = await _ensure_local_icon(
                        client, s.pop("loot_icon_src", ""), "schematic", s["loot_en"]
                    )

                payload = {
                    "source": "ProtoTrack.gg",
                    "source_url": PROTOTRACK_URL,
                    "date": parsed["date"],
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "fetched_epoch": now,
                    "content_hash": new_hash,
                    "combo_hash": new_combo_hash,
                    "content_changed_epoch": changed_epoch,
                    "stale": False,
                    "missions": parsed["missions"],
                    "caches": parsed["caches"],
                    "schematic_caches": parsed.get("schematic_caches") or [],
                }
                _mem_cache = _enrich_meta_flags(payload)
                _mem_cache_ts = now
                _retry_after_ts = 0.0
                _consecutive_errors = 0
                _save_disk_cache(_mem_cache)
                return _mem_cache
        except Exception as exc:
            _consecutive_errors += 1
            backoff_sec = _compute_error_backoff_seconds(_consecutive_errors)
            logger.warning(
                "ProtoTrack.gg fetch failed (attempt #%d, backoff %.0fs), falling back to cache: %s",
                _consecutive_errors,
                backoff_sec,
                exc,
            )
            _retry_after_ts = now + backoff_sec
            fallback = _mem_cache or _load_disk_cache()
            if fallback is not None:
                fallback_copy = _enrich_meta_flags(dict(fallback))
                fallback_copy["stale"] = True
                _mem_cache = fallback_copy
                return fallback_copy
            return None
