"""
SHD-Audit v2.2 近期活躍區間（Delta）運算引擎與紅／黃／綠三燈號判定模組 (src/core/delta_monitor.py)
嚴格遵守：
- 全模組比率一律走 safe_div() 防除零，規則遇 None 一律視為 False
- 舊快照 hits 缺失防呆 (LEGACY_HITS_MISSING)
- 負增量提前短路 (ROLLBACK_ANOMALY)
- 168h 滑動視窗全域事件防呆 (POSSIBLE_GLOBAL_EVENT_SPIKE)
- 雙模式分流：模式 A (WHITELIST_SPOTCHECK) / 模式 B (APPEAL_WATCH, SILENT_OBSERVE)
"""

from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Optional, Set, Tuple

from src.storage.cache_db import parse_utc_iso, utc_now_iso

YELLOW_FORCING_FLAGS = frozenset({
    "ROLLBACK_ANOMALY",
    "LEGACY_HITS_MISSING",
    "SINGLE_SLICE_EXTREME_SPIKE",
    "HIGH_ROF_LOW_HS_RATE",
    "POSSIBLE_GLOBAL_EVENT_SPIKE",
    "POSSIBLE_SANDBAGGING",
})


def safe_div(num: Optional[float], den: Optional[float]) -> Optional[float]:
    """安全除法：分母為 None 或 <= 0、或分子為 None 時回傳 None，嚴禁拋出 ZeroDivisionError / TypeError。"""
    if num is None or den is None:
        return None
    try:
        d = float(den)
        if d <= 0.0:
            return None
        return float(num) / d
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _snap_val(snap: Any, key: str, default: Any = 0) -> Any:
    if isinstance(snap, dict):
        val = snap.get(key, default)
        return default if val is None else val
    val = getattr(snap, key, default)
    return default if val is None else val


def _snap_optional_int(snap: Any, key: str) -> Optional[int]:
    val = snap.get(key) if isinstance(snap, dict) else getattr(snap, key, None)
    if val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _snap_playtime(snap: Any) -> float:
    if isinstance(snap, dict):
        val = snap.get("playtime_hours")
        if val is None or float(val) == 0.0:
            val = snap.get("total_playtime_hours", 0.0)
        return float(val or 0.0)
    return float(getattr(snap, "total_playtime_hours", 0.0) or 0.0)


def _snap_hits(snap: Any) -> int:
    if isinstance(snap, dict):
        return int(snap.get("hits", snap.get("weapon_hits", 0)) or 0)
    return int(getattr(snap, "weapon_hits", 0) or 0)


def _snap_headshots(snap: Any) -> int:
    if isinstance(snap, dict):
        return int(snap.get("headshots", snap.get("headshot_hits", 0)) or 0)
    return int(getattr(snap, "headshot_hits", 0) or 0)


def _snap_ow_xp(snap: Any) -> int:
    if isinstance(snap, dict):
        return int(snap.get("open_world_xp", snap.get("xp_ow", 0)) or 0)
    return int(getattr(snap, "xp_ow", 0) or 0)


def _snap_clan_xp(snap: Any) -> int:
    if isinstance(snap, dict):
        return int(snap.get("clan_xp", 0) or 0)
    return int(getattr(snap, "clan_xp", 0) or 0)


def _snap_kills(snap: Any) -> int:
    if isinstance(snap, dict):
        return int(snap.get("npc_kills", 0) or 0)
    return int(getattr(snap, "npc_kills", 0) or 0)


def _snap_dt(snap: Any) -> Optional[datetime]:
    raw = snap.get("captured_at") or snap.get("recorded_at") if isinstance(snap, dict) else None
    return parse_utc_iso(raw)


def _snap_date_str(snap: Any) -> str:
    raw = str((snap.get("captured_at") or snap.get("recorded_at") or "") if isinstance(snap, dict) else "").strip()
    if len(raw) >= 10:
        return raw[:10]
    dt = _snap_dt(snap)
    return dt.strftime("%Y-%m-%d") if dt else ""


def is_stale_poll(prev_snapshot: Dict[str, Any], curr_stats: Any) -> bool:
    """
    偵測 Ubisoft API 舊快取（ΔPlaytime == 0）：
    回傳 True 代表本次輪詢時數毫無變動，應跳過快照寫入並延後下次輪詢；
    若 curr_pt < prev_pt 屬倒退異常 (ROLLBACK_ANOMALY)，非舊快取，回傳 False 交由評估引擎紀錄。
    """
    prev_pt = _snap_playtime(prev_snapshot)
    curr_pt = _snap_playtime(curr_stats)
    if curr_pt < prev_pt - 1e-6:
        return False
    return abs(curr_pt - prev_pt) < 1e-6


def _round_opt(val: Optional[float], digits: int = 2) -> Optional[float]:
    if val is None:
        return None
    return round(float(val), digits)


def _detect_global_event_window(
    ordered_snaps: List[Dict[str, Any]],
    total_d_pt: float,
    total_d_hs: int,
    total_d_kills: int,
    total_d_ow_xp: int,
) -> Optional[Tuple[int, int]]:
    """
    全域事件 7 天（<= 168h）滑動視窗防呆：
    掃描所有連續合併且時間跨距 <= 168h 之子區間 [i, j]，若該子區間佔總時數 <= 45%
    卻貢獻 > 50% 的 ΔHS / ΔKills / ΔOW_XP，且扣除後剩餘 >= 10h 的 ΔHS/h < 700 與 ΔKills/h < 500，
    回傳命中的區間索引 (i, j)。
    """
    n = len(ordered_snaps)
    if n < 3 or total_d_pt <= 0.0:
        return None

    dts = [_snap_dt(s) for s in ordered_snaps]
    pts = [_snap_playtime(s) for s in ordered_snaps]
    hss = [_snap_headshots(s) for s in ordered_snaps]
    kills = [_snap_kills(s) for s in ordered_snaps]
    ow_xps = [_snap_ow_xp(s) for s in ordered_snaps]

    for i in range(n - 1):
        if dts[i] is None:
            continue
        for j in range(i + 1, n):
            if dts[j] is None:
                continue
            span_hours = (dts[j] - dts[i]).total_seconds() / 3600.0
            if span_hours > 168.0 + 1e-6:
                break
            win_pt = pts[j] - pts[i]
            if win_pt <= 0.0:
                continue
            pt_share = safe_div(win_pt, total_d_pt)
            if pt_share is None or pt_share > 0.45:
                continue

            win_hs = hss[j] - hss[i]
            win_kills = kills[j] - kills[i]
            win_ow = ow_xps[j] - ow_xps[i]

            hs_share = safe_div(win_hs, total_d_hs) if total_d_hs > 0 else None
            kills_share = safe_div(win_kills, total_d_kills) if total_d_kills > 0 else None
            ow_share = safe_div(win_ow, total_d_ow_xp) if total_d_ow_xp > 0 else None

            high_contrib = (
                (hs_share is not None and hs_share > 0.50)
                or (kills_share is not None and kills_share > 0.50)
                or (ow_share is not None and ow_share > 0.50)
            )
            if not high_contrib:
                continue

            rem_pt = total_d_pt - win_pt
            if rem_pt < 10.0:
                continue
            rem_hs_ph = safe_div(total_d_hs - win_hs, rem_pt)
            rem_kills_ph = safe_div(total_d_kills - win_kills, rem_pt)
            if (
                rem_hs_ph is not None
                and rem_hs_ph < 700.0
                and rem_kills_ph is not None
                and rem_kills_ph < 500.0
            ):
                return (i, j)
    return None


def evaluate_delta(
    t0_snapshot: Dict[str, Any],
    snapshots: List[Dict[str, Any]],
    mode: str = "APPEAL_WATCH",
    target_min_hours: float = 20.0,
    target_min_days: int = 14,
    target_distinct_active_days: int = 5,
    spotcheck_min_delta_hours: float = 10.0,
) -> Dict[str, Any]:
    """
    計算區間 Delta 與三燈號結果（回傳精簡 < 4 KB dict，供存入 monitored_targets.last_delta_json）。
    snapshots 可含或不含 t0_snapshot；函式會自動去重並確保以 t0_snapshot 為起點依序排列。
    """
    ordered: List[Dict[str, Any]] = [t0_snapshot]
    t0_id = t0_snapshot.get("id")
    for s in snapshots or []:
        if t0_id is not None and s.get("id") == t0_id:
            continue
        ordered.append(s)

    t0 = ordered[0]
    tn = ordered[-1]

    t0_dt = _snap_dt(t0)
    tn_dt = _snap_dt(tn)
    elapsed_days = 0.0
    if t0_dt is not None and tn_dt is not None:
        elapsed_days = max(0.0, round((tn_dt - t0_dt).total_seconds() / 86400.0, 2))

    # 計算防掛機跨日活躍天數 (active_days_count)
    active_dates: Set[str] = set()
    for idx in range(1, len(ordered)):
        prev_s = ordered[idx - 1]
        curr_s = ordered[idx]
        seg_pt = _snap_playtime(curr_s) - _snap_playtime(prev_s)
        seg_hits = _snap_hits(curr_s) - _snap_hits(prev_s)
        seg_kills = _snap_kills(curr_s) - _snap_kills(prev_s)
        if seg_pt >= 0.25 and (seg_hits >= 150 or seg_kills >= 10):
            d_str = _snap_date_str(curr_s)
            if d_str:
                active_dates.add(d_str)
    active_days_count = len(active_dates)

    # 原始增量
    t0_pt, tn_pt = _snap_playtime(t0), _snap_playtime(tn)
    t0_hs, tn_hs = _snap_headshots(t0), _snap_headshots(tn)
    t0_hits, tn_hits = _snap_hits(t0), _snap_hits(tn)
    t0_kills, tn_kills = _snap_kills(t0), _snap_kills(tn)
    t0_ow, tn_ow = _snap_ow_xp(t0), _snap_ow_xp(tn)
    t0_clan, tn_clan = _snap_clan_xp(t0), _snap_clan_xp(tn)
    t0_items = _snap_optional_int(t0, "items_looted")
    tn_items = _snap_optional_int(tn, "items_looted")

    d_pt = round(tn_pt - t0_pt, 4)
    d_hs = tn_hs - t0_hs
    d_hits = tn_hits - t0_hits
    d_kills = tn_kills - t0_kills
    d_ow_xp = tn_ow - t0_ow
    d_clan_xp = tn_clan - t0_clan
    d_items = (tn_items - t0_items) if (t0_items is not None and tn_items is not None) else None

    # 負增量提前短路 (ROLLBACK_ANOMALY)
    has_rollback = (
        d_pt < -1e-6
        or d_hs < 0
        or d_hits < 0
        or d_kills < 0
        or d_ow_xp < 0
        or d_clan_xp < 0
        or (d_items is not None and d_items < 0)
    )
    if has_rollback:
        return {
            "mode": mode,
            "data_quality": "ROLLBACK_ANOMALY",
            "traffic_light": "YELLOW",
            "window_complete": False,
            "early_red_alert": False,
            "should_advance_t0": False,
            "sample_points": len(ordered),
            "elapsed_days": elapsed_days,
            "active_days_count": active_days_count,
            "delta_playtime_hours": round(d_pt, 2),
            "delta_headshots": d_hs,
            "delta_hits": d_hits,
            "delta_kills": d_kills,
            "delta_ow_xp": d_ow_xp,
            "delta_clan_xp": d_clan_xp,
            "delta_items": d_items,
            "delta_hs_per_hour": None,
            "delta_hits_per_hour": None,
            "delta_hs_rate_pct": None,
            "delta_bs_to_hs_ratio": None,
            "delta_kills_per_hour": None,
            "delta_ow_xp_per_hour": None,
            "delta_clan_xp_per_hour": None,
            "delta_xp_per_hour": None,
            "delta_items_per_hour": None,
            "delta_loot_per_kill": None,
            "delta_xp_per_kill": None,
            "flags": ["ROLLBACK_ANOMALY"],
            "triggered_rules": [],
            "window_start": t0.get("captured_at") or "",
            "window_end": tn.get("captured_at") or "",
        }

    flags: List[str] = []
    triggered_rules: List[str] = []

    # 舊快照 hits 缺失防呆 (LEGACY_HITS_MISSING)
    legacy_hits_missing = (t0_hits <= 0) or (tn_hits <= 0) or (d_hits < d_hs)
    if legacy_hits_missing:
        flags.append("LEGACY_HITS_MISSING")

    d_bodyshots = max(0, d_hits - d_hs) if not legacy_hits_missing else 0
    d_xp = max(d_ow_xp, d_clan_xp)

    window_complete = (
        mode in ("APPEAL_WATCH", "SILENT_OBSERVE")
        and d_pt >= float(target_min_hours)
        and elapsed_days >= float(target_min_days)
        and active_days_count >= int(target_distinct_active_days)
    )

    if d_pt < 1.0:
        return {
            "mode": mode,
            "data_quality": "INSUFFICIENT_DATA",
            "traffic_light": "PENDING",
            "window_complete": False,
            "early_red_alert": False,
            "should_advance_t0": False,
            "sample_points": len(ordered),
            "elapsed_days": elapsed_days,
            "active_days_count": active_days_count,
            "delta_playtime_hours": round(d_pt, 2),
            "delta_headshots": d_hs,
            "delta_hits": d_hits,
            "delta_kills": d_kills,
            "delta_ow_xp": d_ow_xp,
            "delta_clan_xp": d_clan_xp,
            "delta_items": d_items,
            "delta_hs_per_hour": None,
            "delta_hits_per_hour": None,
            "delta_hs_rate_pct": None,
            "delta_bs_to_hs_ratio": None,
            "delta_kills_per_hour": None,
            "delta_ow_xp_per_hour": None,
            "delta_clan_xp_per_hour": None,
            "delta_xp_per_hour": None,
            "delta_items_per_hour": None,
            "delta_loot_per_kill": None,
            "delta_xp_per_kill": None,
            "flags": flags,
            "triggered_rules": [],
            "window_start": t0.get("captured_at") or "",
            "window_end": tn.get("captured_at") or "",
        }

    # 計算速率與比例（全部經 safe_div 防除零）
    d_hs_ph = safe_div(d_hs, d_pt)
    d_hits_ph = safe_div(d_hits, d_pt)
    d_hs_rate_raw = None if legacy_hits_missing else safe_div(d_hs, d_hits)
    d_hs_rate_pct = (d_hs_rate_raw * 100.0) if d_hs_rate_raw is not None else None
    d_bs_to_hs = None if legacy_hits_missing else safe_div(d_bodyshots, d_hs)
    d_kills_ph = safe_div(d_kills, d_pt)
    d_ow_xp_ph = safe_div(d_ow_xp, d_pt)
    d_clan_xp_ph = safe_div(d_clan_xp, d_pt)
    d_xp_ph = safe_div(d_xp, d_pt)
    d_items_ph = safe_div(d_items, d_pt) if d_items is not None else None
    d_loot_per_kill = safe_div(d_items, d_kills) if d_items is not None else None
    d_xp_per_kill = safe_div(d_xp, d_kills)

    # 全域事件 168h 滑動視窗防呆
    ge_window = _detect_global_event_window(ordered, d_pt, d_hs, d_kills, d_ow_xp)
    if ge_window is not None:
        flags.append("POSSIBLE_GLOBAL_EVENT_SPIKE")

    # 短時極端暴衝鎖定 (SINGLE_SLICE_EXTREME_SPIKE；WHITELIST_SPOTCHECK 停用)
    if mode != "WHITELIST_SPOTCHECK":
        for idx in range(1, len(ordered)):
            if ge_window is not None and ge_window[0] <= idx - 1 and idx <= ge_window[1]:
                continue
            seg_pt = _snap_playtime(ordered[idx]) - _snap_playtime(ordered[idx - 1])
            if seg_pt <= 0.0:
                continue
            seg_hs = _snap_headshots(ordered[idx]) - _snap_headshots(ordered[idx - 1])
            seg_hs_ph = safe_div(seg_hs, seg_pt)
            cond_a = seg_pt >= 1.5 and seg_hs_ph is not None and seg_hs_ph >= 1300.0
            cond_b = seg_hs >= 2500 and (
                (seg_hs_ph is not None and seg_hs_ph >= 900.0) or seg_pt <= 3.0
            )
            if cond_a or cond_b:
                flags.append("SINGLE_SLICE_EXTREME_SPIKE")
                break

    # 演戲擺爛偵測 (POSSIBLE_SANDBAGGING)
    t0_life_hs_ph = safe_div(t0_hs, t0_pt)
    t0_life_hits_ph = safe_div(t0_hits, t0_pt)
    if (
        t0_life_hs_ph is not None
        and t0_life_hs_ph >= 1000.0
        and d_pt >= 10.0
        and d_hs_ph is not None
        and d_hs_ph < 300.0
        and t0_life_hits_ph is not None
        and t0_life_hits_ph > 0.0
        and d_hits_ph is not None
        and d_hits_ph < (0.35 * t0_life_hits_ph)
    ):
        flags.append("POSSIBLE_SANDBAGGING")

    # v2.1 特殊過濾對齊
    is_skill_hit_inflation = (
        d_hs_rate_pct is not None
        and d_hs_rate_pct < 1.5
        and d_bs_to_hs is not None
        and d_bs_to_hs > 100.0
    )
    if is_skill_hit_inflation:
        flags.append("DELTA_SKILL_HIT_INFLATION")

    is_afk_kill_farm = (
        d_kills_ph is not None
        and d_kills_ph >= 1000.0
        and d_loot_per_kill is not None
        and d_loot_per_kill < 0.05
        and d_hs_rate_pct is not None
        and d_hs_rate_pct < 2.0
    )
    if is_afk_kill_farm:
        flags.append("DELTA_AFK_KILL_FARM")

    # 核心紅燈規則集（共 6 條，遇 None 一律視為 False）
    rule0 = d_hs_ph is not None and d_hs_ph >= 2200.0
    rule1 = (
        d_hs_ph is not None
        and d_hs_ph >= 1600.0
        and d_hs_rate_pct is not None
        and d_hs_rate_pct >= 20.0
    )
    if (
        d_hs_ph is not None
        and 1600.0 <= d_hs_ph < 2200.0
        and d_hs_rate_pct is not None
        and d_hs_rate_pct < 20.0
    ):
        flags.append("HIGH_ROF_LOW_HS_RATE")

    rule2 = (
        d_hs_ph is not None
        and d_hs_ph >= 900.0
        and d_hs_rate_pct is not None
        and d_hs_rate_pct >= 26.0
    )
    rule3 = (
        d_hs_ph is not None
        and d_hs_ph >= 1300.0
        and d_hs_rate_pct is not None
        and d_hs_rate_pct >= 20.0
        and (not is_skill_hit_inflation)
        and (
            (d_kills_ph is not None and d_kills_ph >= 500.0)
            or (d_ow_xp_ph is not None and d_ow_xp_ph >= 2_000_000.0)
            or (d_clan_xp_ph is not None and d_clan_xp_ph >= 10_000_000.0)
        )
    )
    rule4 = is_afk_kill_farm
    rule5 = (
        d_pt >= 15.0
        and d_xp_ph is not None
        and d_xp_ph >= 12_000_000.0
        and (
            (d_kills_ph is not None and d_kills_ph < 30.0)
            or (d_xp_per_kill is not None and d_xp_per_kill >= 250_000.0)
        )
    )

    if rule0:
        triggered_rules.append("RULE_0_ABS_CEILING")
    if rule1:
        triggered_rules.append("RULE_1_HIGH_FREQ_HARD_RED")
    if rule2:
        triggered_rules.append("RULE_2_MICRO_AIMBOT")
    if rule3:
        triggered_rules.append("RULE_3_COMPOSITE_RED")
    if rule4:
        triggered_rules.append("RULE_4_AFK_KILL_FARM")
    if rule5:
        triggered_rules.append("RULE_5_EXTREME_XP")

    # 全域事件降級：僅將規則 2/3 之 900–1599 邊界紅燈降為 YELLOW，絕不豁免規則 0 或規則 1
    ge_downgraded = (
        ge_window is not None
        and (not rule0)
        and (not rule1)
        and (not rule4)
        and (not rule5)
        and (rule2 or rule3)
        and d_hs_ph is not None
        and 900.0 <= d_hs_ph < 1600.0
    )
    any_effective_red = bool(triggered_rules) and (not ge_downgraded)

    early_red_alert = False
    should_advance_t0 = False

    if mode == "WHITELIST_SPOTCHECK":
        # 模式 A：抽檢專用路徑（跳過 5 天達標與 early_red_alert）
        if d_pt < float(spotcheck_min_delta_hours):
            traffic_light = "PENDING"
        elif any_effective_red:
            traffic_light = "RED"
        else:
            traffic_light = "GREEN"
            should_advance_t0 = True
    else:
        # 模式 B：APPEAL_WATCH / SILENT_OBSERVE
        early_red_alert = (d_pt >= 5.0) and (active_days_count >= 2) and any_effective_red
        if (not window_complete) and (not early_red_alert):
            traffic_light = "PENDING"
        elif any_effective_red:
            traffic_light = "RED"
        else:
            has_yellow_flag = any(f in YELLOW_FORCING_FLAGS for f in flags)
            is_yellow_metric = (
                (d_hs_ph is not None and 450.0 <= d_hs_ph < 2200.0)
                or (d_hs_rate_pct is not None and d_hs_rate_pct >= 22.0)
                or (d_kills_ph is not None and d_kills_ph >= 500.0)
                or (d_ow_xp_ph is not None and d_ow_xp_ph >= 2_000_000.0)
                or (d_clan_xp_ph is not None and d_clan_xp_ph >= 10_000_000.0)
                or (d_hits_ph is None or d_hits_ph < 400.0)
                or (d_kills_ph is None or d_kills_ph < 20.0)
            )
            if has_yellow_flag or is_yellow_metric:
                traffic_light = "YELLOW"
            else:
                traffic_light = "GREEN"

    return {
        "mode": mode,
        "data_quality": "VALID",
        "traffic_light": traffic_light,
        "window_complete": window_complete,
        "early_red_alert": early_red_alert,
        "should_advance_t0": should_advance_t0,
        "sample_points": len(ordered),
        "elapsed_days": elapsed_days,
        "active_days_count": active_days_count,
        "delta_playtime_hours": round(d_pt, 2),
        "delta_headshots": d_hs,
        "delta_hits": d_hits,
        "delta_kills": d_kills,
        "delta_ow_xp": d_ow_xp,
        "delta_clan_xp": d_clan_xp,
        "delta_items": d_items,
        "delta_hs_per_hour": _round_opt(d_hs_ph, 1),
        "delta_hits_per_hour": _round_opt(d_hits_ph, 1),
        "delta_hs_rate_pct": _round_opt(d_hs_rate_pct, 2),
        "delta_bs_to_hs_ratio": _round_opt(d_bs_to_hs, 2),
        "delta_kills_per_hour": _round_opt(d_kills_ph, 1),
        "delta_ow_xp_per_hour": _round_opt(d_ow_xp_ph, 0),
        "delta_clan_xp_per_hour": _round_opt(d_clan_xp_ph, 0),
        "delta_xp_per_hour": _round_opt(d_xp_ph, 0),
        "delta_items_per_hour": _round_opt(d_items_ph, 1),
        "delta_loot_per_kill": _round_opt(d_loot_per_kill, 4),
        "delta_xp_per_kill": _round_opt(d_xp_per_kill, 1),
        "flags": flags,
        "triggered_rules": triggered_rules,
        "window_start": t0.get("captured_at") or "",
        "window_end": tn.get("captured_at") or "",
    }


def serialize_delta_evaluation(eval_result: Dict[str, Any]) -> str:
    """序列化 DeltaEvaluation 為精簡 JSON（保證 < 4 KB）。"""
    raw = json.dumps(eval_result, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) <= 4096:
        return raw
    trimmed = dict(eval_result)
    trimmed["flags"] = list(eval_result.get("flags") or [])[:10]
    trimmed["triggered_rules"] = list(eval_result.get("triggered_rules") or [])[:10]
    return json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))


def compute_public_timeline_summary(
    public_snapshots: List[Dict[str, Any]],
    min_hours: float = 10.0,
) -> Optional[Dict[str, Any]]:
    """
    僅從 get_public_snapshots() 回傳的公開快照（passive_24h / manual）計算 timeline_summary：
    當累積有效區間 >= min_hours（預設 10.0h）且無倒退時輸出精簡摘要；否則一律回傳 None。
    """
    if not public_snapshots or len(public_snapshots) < 2:
        return None
    first = public_snapshots[0]
    latest = public_snapshots[-1]
    d_pt = _snap_playtime(latest) - _snap_playtime(first)
    if d_pt < float(min_hours):
        return None

    d_hs = _snap_headshots(latest) - _snap_headshots(first)
    d_hits = _snap_hits(latest) - _snap_hits(first)
    first_sn = first.get("sum_npc_kills") if isinstance(first, dict) else None
    latest_sn = latest.get("sum_npc_kills") if isinstance(latest, dict) else None
    if first_sn is not None and latest_sn is not None:
        d_kills = int(latest_sn) - int(first_sn)
        kills_source = "sum_npc_kills"
    else:
        d_kills = _snap_kills(latest) - _snap_kills(first)
        kills_source = "legacy_npc_kills"
    if d_hs < 0 or d_hits < 0 or d_kills < 0:
        return None

    t0_hits, tn_hits = _snap_hits(first), _snap_hits(latest)
    legacy_missing = (t0_hits <= 0) or (tn_hits <= 0) or (d_hits < d_hs)
    d_body = max(0, d_hits - d_hs) if not legacy_missing else 0

    d_hs_ph = safe_div(d_hs, d_pt)
    d_hits_ph = safe_div(d_hits, d_pt)
    d_hs_rate = None if legacy_missing else safe_div(d_hs, d_hits)
    d_hs_rate_pct = (d_hs_rate * 100.0) if d_hs_rate is not None else None
    d_bs_to_hs = None if legacy_missing else safe_div(d_body, d_hs)
    d_kills_ph = safe_div(d_kills, d_pt)

    return {
        "window_start": first.get("captured_at") or utc_now_iso(_snap_dt(first)),
        "window_end": latest.get("captured_at") or utc_now_iso(_snap_dt(latest)),
        "delta_hours": round(d_pt, 2),
        "delta_hs_per_hour": _round_opt(d_hs_ph, 1),
        "delta_hits_per_hour": _round_opt(d_hits_ph, 1),
        "delta_hs_rate_pct": _round_opt(d_hs_rate_pct, 2),
        "delta_bs_to_hs_ratio": _round_opt(d_bs_to_hs, 2),
        "delta_kills_per_hour": _round_opt(d_kills_ph, 1),
        "kills_source": kills_source,
        "sample_points": len(public_snapshots),
    }
