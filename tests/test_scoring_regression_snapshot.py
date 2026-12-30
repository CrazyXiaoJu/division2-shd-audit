"""
SHD-Audit v2.1 AuditScorer.score_player() 完整回歸快照測試。
鎖死重構前後在所有關鍵情境下的完整 ScoringResult（分數、分級、標籤、軌道明細、警報、摘要與資料異常欄位）。
"""

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

import pytest

from src.core.scoring import AuditScorer
from src.models import Platform, PlayerStats

SNAPSHOT_PATH = Path(__file__).parent / "fixtures" / "scoring_v21_snapshot.json"


def _make_player(
    username: str,
    *,
    hours: float,
    hs_per_hour: float,
    true_hs_rate: float = 15.0,
    kills_per_hour: float = 100.0,
    items_looted_ratio: float = 0.2,
    xp_per_hour: float = 200_000.0,
    clan_xp_per_hour: float = 0.0,
    bounties_per_hour: float = 0.0,
    dz_hours: float = 0.0,
    conflict_rank: int = 0,
    conflict_xp: int = 0,
    pvp_kills: int = 0,
    rogue_kills: int = 0,
    headshot_kills_override: int = 0,
    weapon_hits_override: int | None = None,
    headshot_hits_override: int | None = None,
) -> PlayerStats:
    headshot_hits = (
        headshot_hits_override
        if headshot_hits_override is not None
        else int(round(hs_per_hour * hours))
    )
    if weapon_hits_override is not None:
        weapon_hits = weapon_hits_override
    elif true_hs_rate > 0 and headshot_hits > 0:
        weapon_hits = int(round(headshot_hits / (true_hs_rate / 100.0)))
    elif true_hs_rate == 0:
        weapon_hits = int(round(1000 * hours))
    else:
        weapon_hits = headshot_hits * 10
    npc_kills = int(round(kills_per_hour * hours))
    items_looted = int(round(npc_kills * items_looted_ratio))
    bounties = int(round(bounties_per_hour * hours))
    pve_hours = max(0.0, hours - dz_hours)
    return PlayerStats(
        username=username,
        profile_id="11111111-1111-1111-1111-111111111111",
        platform=Platform.UPLAY,
        total_playtime_hours=hours,
        pve_playtime_hours=pve_hours,
        dz_playtime_hours=dz_hours,
        npc_kills=npc_kills,
        headshot_hits=headshot_hits,
        headshot_kills=headshot_kills_override,
        weapon_hits=weapon_hits,
        items_looted=items_looted,
        xp_ow=int(round(xp_per_hour * hours)),
        clan_xp=int(round(clan_xp_per_hour * hours)),
        bounties_completed=bounties,
        conflict_rank=conflict_rank,
        conflict_xp=conflict_xp,
        pvp_kills=pvp_kills,
        rogue_kills=rogue_kills,
    )


def _build_cases() -> Dict[str, Tuple[PlayerStats, bool]]:
    """回傳 {case_name: (player, is_whitelisted)}。"""
    return {
        "normal_clean": (
            _make_player("SnapNormal", hours=500.0, hs_per_hour=200.0, true_hs_rate=15.0, kills_per_hour=100.0, xp_per_hour=500_000.0),
            False,
        ),
        "track1_599_boundary": (
            _make_player("SnapT1_599", hours=500.0, hs_per_hour=599.9),
            False,
        ),
        "track1_600_boundary": (
            _make_player("SnapT1_600", hours=500.0, hs_per_hour=600.0),
            False,
        ),
        "track1_699_boundary": (
            _make_player("SnapT1_699", hours=500.0, hs_per_hour=699.9),
            False,
        ),
        "track1_700_boundary": (
            _make_player("SnapT1_700", hours=500.0, hs_per_hour=700.0),
            False,
        ),
        "track1_999_boundary": (
            _make_player("SnapT1_999", hours=500.0, hs_per_hour=999.9),
            False,
        ),
        "track1_1000_boundary": (
            _make_player("SnapT1_1000", hours=500.0, hs_per_hour=1000.0, true_hs_rate=15.0),
            False,
        ),
        "track1_1299_boundary": (
            _make_player("SnapT1_1299", hours=500.0, hs_per_hour=1299.9, true_hs_rate=15.0),
            False,
        ),
        "track1_1300_boundary_no_other": (
            _make_player("SnapT1_1300", hours=500.0, hs_per_hour=1300.0, true_hs_rate=15.0),
            False,
        ),
        "track1_1599_boundary_no_other": (
            _make_player("SnapT1_1599", hours=500.0, hs_per_hour=1599.9, true_hs_rate=15.0),
            False,
        ),
        "track2_ow_2m_boundary": (
            _make_player("SnapT2_OW2M", hours=500.0, hs_per_hour=100.0, xp_per_hour=2_000_000.0),
            False,
        ),
        "track2_ow_4m_boundary": (
            _make_player("SnapT2_OW4M", hours=500.0, hs_per_hour=100.0, xp_per_hour=4_000_000.0),
            False,
        ),
        "track2_ow_7m_boundary": (
            _make_player("SnapT2_OW7M", hours=500.0, hs_per_hour=100.0, xp_per_hour=7_000_000.0),
            False,
        ),
        "track2_clan_10m_boundary": (
            _make_player("SnapT2_Clan10M", hours=500.0, hs_per_hour=100.0, clan_xp_per_hour=10_000_000.0),
            False,
        ),
        "track2_clan_25m_boundary": (
            _make_player("SnapT2_Clan25M", hours=500.0, hs_per_hour=100.0, clan_xp_per_hour=25_000_000.0),
            False,
        ),
        "track3_kph_500_normal": (
            _make_player("SnapT3_500", hours=500.0, hs_per_hour=100.0, kills_per_hour=500.0),
            False,
        ),
        "track3_kph_501_loot_bounty": (
            _make_player(
                "SnapT3_501LB",
                hours=500.0,
                hs_per_hour=100.0,
                kills_per_hour=501.0,
                items_looted_ratio=0.02,
                bounties_per_hour=11.0,
            ),
            False,
        ),
        "track3_kph_1001_high": (
            _make_player("SnapT3_1001", hours=500.0, hs_per_hour=100.0, kills_per_hour=1001.0, items_looted_ratio=0.2),
            False,
        ),
        "track4_pvp_15_boundary": (
            _make_player(
                "SnapT4_15",
                hours=500.0,
                hs_per_hour=100.0,
                dz_hours=10.0,
                conflict_rank=5,
                conflict_xp=100_000,
                pvp_kills=200,
                rogue_kills=151,
            ),
            False,
        ),
        "track4_pvp_30_boundary": (
            _make_player(
                "SnapT4_30",
                hours=500.0,
                hs_per_hour=100.0,
                dz_hours=10.0,
                conflict_rank=10,
                conflict_xp=200_000,
                pvp_kills=400,
                rogue_kills=301,
            ),
            False,
        ),
        "track4_pvp_50_boundary": (
            _make_player(
                "SnapT4_50",
                hours=500.0,
                hs_per_hour=100.0,
                dz_hours=10.0,
                conflict_rank=20,
                conflict_xp=500_000,
                pvp_kills=600,
                rogue_kills=501,
            ),
            False,
        ),
        "track4_toxic_dz_pve_filtered": (
            _make_player(
                "SnapT4_ToxicDZ",
                hours=500.0,
                hs_per_hour=100.0,
                dz_hours=10.0,
                conflict_rank=0,
                conflict_xp=0,
                pvp_kills=50,
                rogue_kills=3,
            ),
            False,
        ),
        "skill_hit_inflation_exempt_rule3": (
            _make_player(
                "SnapSkillExempt",
                hours=500.0,
                hs_per_hour=1350.0,
                true_hs_rate=0.8,
                xp_per_hour=2_200_000.0,
            ),
            False,
        ),
        "skill_hit_inflation_no_exempt_rule1": (
            _make_player(
                "SnapSkillRedline",
                hours=1200.0,
                hs_per_hour=1650.0,
                true_hs_rate=0.5,
            ),
            False,
        ),
        "afk_kill_farm_floor_50": (
            _make_player(
                "SnapAfkFarm",
                hours=300.0,
                hs_per_hour=50.0,
                true_hs_rate=1.0,
                kills_per_hour=1200.0,
                items_looted_ratio=0.02,
            ),
            False,
        ),
        "hard_override_rule1_hs1600": (
            _make_player("SnapHO_R1", hours=500.0, hs_per_hour=1600.0, true_hs_rate=15.0),
            False,
        ),
        "hard_override_rule2_hs1000_rate30": (
            _make_player("SnapHO_R2", hours=500.0, hs_per_hour=1000.0, true_hs_rate=30.0),
            False,
        ),
        "hard_override_rule3_hs1300_other8": (
            _make_player("SnapHO_R3", hours=500.0, hs_per_hour=1300.0, true_hs_rate=15.0, xp_per_hour=2_000_000.0),
            False,
        ),
        "hard_override_rule4_extreme_xp": (
            _make_player(
                "SnapHO_R4",
                hours=120.0,
                hs_per_hour=50.0,
                kills_per_hour=15.0,
                xp_per_hour=15_000_000.0,
            ),
            False,
        ),
        "low_playtime_tier1_exempt_under_10h": (
            _make_player("SnapLowT1", hours=8.0, hs_per_hour=2000.0, true_hs_rate=40.0),
            False,
        ),
        "low_playtime_tier2_cap_10_to_30h": (
            _make_player(
                "SnapLowT2",
                hours=20.0,
                hs_per_hour=1000.0,
                true_hs_rate=15.0,
                xp_per_hour=4_000_000.0,
            ),
            False,
        ),
        "low_playtime_tier2_override_bypass": (
            _make_player(
                "SnapLowT2HO",
                hours=20.0,
                hs_per_hour=1350.0,
                true_hs_rate=15.0,
                xp_per_hour=2_200_000.0,
            ),
            False,
        ),
        "whitelist_override_zero": (
            _make_player("SnapWhitelist", hours=500.0, hs_per_hour=1650.0, true_hs_rate=20.0),
            True,
        ),
        "bad_data_ratio_skipped": (
            _make_player(
                "SnapBadData",
                hours=200.0,
                hs_per_hour=1200.0,
                headshot_hits_override=240_000,
                weapon_hits_override=100_000,
            ),
            False,
        ),
        "data_integrity_hsk_gt_total": (
            _make_player(
                "SnapHSKInvert",
                hours=200.0,
                hs_per_hour=200.0,
                kills_per_hour=50.0,
                headshot_kills_override=15_000,
            ),
            False,
        ),
    }


def _collect_actual() -> Dict[str, Dict[str, Any]]:
    scorer = AuditScorer()
    out: Dict[str, Dict[str, Any]] = {}
    for name, (player, is_whitelisted) in _build_cases().items():
        res = scorer.score_player(player, is_whitelisted=is_whitelisted)
        out[name] = res.model_dump(mode="json")
    return out


def test_v21_scoring_regression_snapshot():
    actual = _collect_actual()
    if os.getenv("UPDATE_SCORING_SNAPSHOT") == "1":
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_PATH.write_text(
            json.dumps(actual, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    assert SNAPSHOT_PATH.exists(), f"缺少基準快照檔：{SNAPSHOT_PATH}"
    expected = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert list(actual.keys()) == list(expected.keys())
    for case_name in expected:
        assert actual[case_name] == expected[case_name], f"快照不一致：{case_name}"
