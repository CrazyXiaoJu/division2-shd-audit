"""
公開評分常數與門檻單一真相來源 (SSOT) 模組 (src/core/score_meta.py)
動態自 AuditScorer (config/weights.yaml) 萃取前後端共用的風險分級區間、HS/h 與擊殺率標色門檻、
軌道滿分與異常旗標元資料，供 HTML 模板 (window.SHD_SCORE_META)、PNG 繪圖與公開 API 統一引用。
絕不包含任何私密監控參數或內部實測閾值。
"""

from typing import Any, Dict

from src.core.scoring import get_scorer

RISK_LEVEL_COLORS: Dict[str, str] = {
    "CLEAN": "#10B981",
    "WATCHLIST": "#F59E0B",
    "SUSPICIOUS": "#FF6B00",
    "HIGH_RISK": "#EF4444",
    "WHITELIST": "#10B981",
}

FILTER_FLAG_META: Dict[str, Dict[str, str]] = {
    "TOXIC_DZ_PVE_FILTERED": {
        "color": "blue",
        "zh_tw": "毒性暗區",
        "zh_cn": "毒性暗区",
        "en": "Toxic DZ",
    },
    "SKILL_HIT_INFLATION": {
        "color": "blue",
        "zh_tw": "電工防誤判",
        "zh_cn": "电工防误判",
        "en": "Skill/Oxi Shield",
    },
    "LOW_PLAYTIME_EXEMPT": {
        "color": "blue",
        "zh_tw": "低時數豁免",
        "zh_cn": "低时长豁免",
        "en": "Low Playtime Exempt",
    },
    "LOW_PLAYTIME_WATCHLIST": {
        "color": "amber",
        "zh_tw": "新手期保護",
        "zh_cn": "新手期保护",
        "en": "New-Player Cap",
    },
    "WHITELIST_OVERRIDE": {
        "color": "emerald",
        "zh_tw": "認證白名單",
        "zh_cn": "认证白名单",
        "en": "Whitelisted",
    },
    "AFK_KILL_FARM": {
        "color": "amber",
        "zh_tw": "掛機刷怪特徵",
        "zh_cn": "挂机刷怪特征",
        "en": "AFK Farm Pattern",
    },
    "DATA_INTEGRITY_ANOMALY": {
        "color": "amber",
        "zh_tw": "數據倒掛",
        "zh_cn": "数据倒挂",
        "en": "Counter Anomaly",
    },
    "HEADSHOT_RATE_SUSPECT": {
        "color": "amber",
        "zh_tw": "爆頭偏高",
        "zh_cn": "爆头偏高",
        "en": "HS Elevated",
    },
    "HEADSHOT_RATE_CHEATER": {
        "color": "red",
        "zh_tw": "高風險紅線",
        "zh_cn": "高风险红线",
        "en": "High-Risk Redline",
    },
    "EXTREME_XP_ANOMALY": {
        "color": "red",
        "zh_tw": "極端經驗異常",
        "zh_cn": "极端经验异常",
        "en": "Extreme XP",
    },
}


def get_public_score_meta() -> Dict[str, Any]:
    """從目前生效的 AuditScorer 設定組裝公開評分門檻與旗標元資料（支援熱重載即時同步）。"""
    scorer = get_scorer()
    weights: Dict[str, Any] = getattr(scorer, "_weights", None) or {}

    risk_cfg = weights.get("risk_levels") or {}
    clean_lt = float(risk_cfg.get("clean_lt", 25.0))
    watchlist_lt = float(risk_cfg.get("watchlist_lt", 45.0))
    suspicious_lt = float(risk_cfg.get("suspicious_lt", 65.0))

    lp_cfg = weights.get("low_playtime_protection") or {}
    tier1_exempt_h = float(lp_cfg.get("tier1_exempt_hours", 10.0))
    tier2_cap_h = float(lp_cfg.get("tier2_watchlist_hours", 30.0))

    tracks_cfg = weights.get("tracks") or {}
    t1 = tracks_cfg.get("track1_headshot_and_hits") or {}
    t1_hs = t1.get("headshots_per_hour") or {}
    t1_ho = t1.get("hard_overrides") or {}
    t2 = tracks_cfg.get("track2_xp_rate") or {}
    t3 = tracks_cfg.get("track3_kill_and_loot_efficiency") or {}
    t4 = tracks_cfg.get("track4_real_pvp") or {}
    filters_cfg = weights.get("filters") or {}
    afk_cfg = filters_cfg.get("afk_kill_farm") or {}

    t3_tiers = sorted(
        [float(x.get("min_kills_per_hour", 0.0)) for x in (t3.get("npc_kills_per_hour_tiers") or []) if float(x.get("min_kills_per_hour", 0.0)) > 0],
    )
    kills_warn = t3_tiers[0] if len(t3_tiers) >= 1 else 500.0
    kills_danger = t3_tiers[-1] if len(t3_tiers) >= 2 else 1000.0

    return {
        "version": str(weights.get("version") or "2.1"),
        "risk_levels": {
            "clean_lt": clean_lt,
            "watchlist_lt": watchlist_lt,
            "suspicious_lt": suspicious_lt,
            "high_risk_min": suspicious_lt,
            "colors": dict(RISK_LEVEL_COLORS),
        },
        "low_playtime_protection": {
            "tier1_exempt_hours": tier1_exempt_h,
            "tier2_watchlist_hours": tier2_cap_h,
            "watchlist_cap_score": round(watchlist_lt - 0.1, 1),
        },
        "headshots_per_hour": {
            "borderline_min": float(t1_hs.get("tier_600_min", 600.0)),
            "warn_min": float(t1_hs.get("tier_700_min", 700.0)),
            "elevated_min": float(t1_hs.get("tier_1000_min", 1000.0)),
            "danger_min": float(t1_hs.get("tier_1300_min", 1300.0)),
            "redline_min": float(t1_ho.get("rule1_hs_per_hour_min", 1600.0)),
        },
        "kills_per_hour": {
            "warn_min": kills_warn,
            "danger_min": kills_danger,
        },
        "floors": {
            "hard_override_floor": float(t1_ho.get("floor_score", 85.0)),
            "afk_farm_floor": float(afk_cfg.get("floor_score", 50.0)),
        },
        "track_max_scores": {
            "1": float(t1.get("max_score", 45.0)),
            "2": float(t2.get("max_score", 20.0)),
            "3": float(t3.get("max_score", 30.0)),
            "4": float(t4.get("max_score", 10.0)),
        },
        "filter_flags": dict(FILTER_FLAG_META),
    }
