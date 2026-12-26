"""
上游壞資料防呆（SHD-Audit 評分引擎強化）單元測試
驗證 timePlayed <= 0、weaponHits <= 0、headshots > weaponHits 時自動跳過比率型規則，
避免誤判成純自瞄，並透過可選欄位標註資料異常原因。
"""

from src.core.scoring import AuditScorer
from src.models import FilterFlag, Platform, PlayerStats, RiskLevel


def _player(
    *,
    hours: float = 200.0,
    headshot_hits: int = 0,
    weapon_hits: int = 0,
    npc_kills: int = 20_000,
    items_looted: int = 4_000,
    xp_ow: int = 40_000_000,
) -> PlayerStats:
    return PlayerStats(
        username="BadDataAgent",
        profile_id="00000000-0000-0000-0000-000000000099",
        platform=Platform.UPLAY,
        total_playtime_hours=hours,
        pve_playtime_hours=max(0.0, hours),
        npc_kills=npc_kills,
        headshot_hits=headshot_hits,
        weapon_hits=weapon_hits,
        items_looted=items_looted,
        xp_ow=xp_ow,
    )


def test_time_played_non_positive_skips_ratio_rules():
    scorer = AuditScorer()
    p = _player(hours=0.0, headshot_hits=5000, weapon_hits=10000)
    res = scorer.score_player(p)

    assert res.ratio_rules_skipped is True
    assert "time_played_non_positive" in res.data_anomaly_reasons
    assert "weapon_hits_non_positive" not in res.data_anomaly_reasons
    assert res.risk_level == RiskLevel.CLEAN
    assert res.total_score == 0.0
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.HEADSHOT_RATE_CHEATER not in flags
    assert FilterFlag.SKILL_HIT_INFLATION not in flags
    assert FilterFlag.AFK_KILL_FARM not in flags


def test_weapon_hits_zero_with_high_hs_per_hour_does_not_false_trigger_rule2():
    """Ubisoft API 漏掉 weaponHits (=0) 時，bs_to_hs_ratio 會退化為 0.0，不得誤觸發 Rule 2 純自瞄"""
    scorer = AuditScorer()
    # 1100 HS/h, weapon_hits = 0 -> 若無防呆會因 bs_to_hs_ratio == 0.0 < 2.0 誤判 85.0 HIGH_RISK
    p = _player(hours=200.0, headshot_hits=220_000, weapon_hits=0)
    res = scorer.score_player(p)

    assert res.ratio_rules_skipped is True
    assert "weapon_hits_non_positive" in res.data_anomaly_reasons
    assert "headshots_gt_weapon_hits" in res.data_anomaly_reasons
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.HEADSHOT_RATE_CHEATER not in flags
    # 僅保留 Track 1 時均爆頭階梯分數 (1,000–1,299 -> 35.0 WATCHLIST)
    assert res.total_score == 35.0
    assert res.risk_level == RiskLevel.WATCHLIST
    assert "已自動跳過爆頭率／身爆比等比率型規則" in res.tracks[0].formula


def test_headshots_gt_weapon_hits_skips_rule2_and_marks_reason():
    """headshots > weaponHits (爆頭率 > 100%) 時跳過比率型規則，避免誤觸發 Rule 2"""
    scorer = AuditScorer()
    p = _player(hours=200.0, headshot_hits=220_000, weapon_hits=100_000)
    res = scorer.score_player(p)

    assert res.ratio_rules_skipped is True
    assert res.data_anomaly_reasons == ["headshots_gt_weapon_hits"]
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.HEADSHOT_RATE_CHEATER not in flags
    assert res.total_score == 35.0
    assert res.risk_level == RiskLevel.WATCHLIST


def test_bad_data_skips_afk_kill_farm_ratio_check():
    """weaponHits == 0 時 real_hs_hit_rate 退化為 0%，不得用來觸發 AFK_KILL_FARM"""
    scorer = AuditScorer()
    p = _player(
        hours=200.0,
        headshot_hits=0,
        weapon_hits=0,
        npc_kills=220_000,   # 1,100 kills/h
        items_looted=1_000,  # 0.45% loot ratio
    )
    res = scorer.score_player(p)

    assert res.ratio_rules_skipped is True
    assert "weapon_hits_non_positive" in res.data_anomaly_reasons
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.AFK_KILL_FARM not in flags
    # 未跳至 AFK_KILL_FARM (50.0 SUSPICIOUS)，僅保留 Track 3 擊殺速率 (+20.0) 與拾取比 (+5.0) = 25.0
    assert res.total_score == 25.0
    assert res.risk_level == RiskLevel.WATCHLIST


def test_valid_player_still_triggers_rule2_normally():
    """正常欄位齊全的玩家不受防呆影響，Rule 2 仍照常觸發"""
    scorer = AuditScorer()
    # 1100 HS/h, real_hs_hit_rate = 35% >= 30% -> Rule 2 HIGH_RISK (85.0)
    p = _player(hours=200.0, headshot_hits=220_000, weapon_hits=628_571)
    res = scorer.score_player(p)

    assert res.ratio_rules_skipped is False
    assert res.data_anomaly_reasons == []
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.HEADSHOT_RATE_CHEATER in flags
    assert res.total_score == 85.0
    assert res.risk_level == RiskLevel.HIGH_RISK


def test_scoring_result_optional_fields_default_clean():
    """weapon_hits == 0 但 time_played == 0 -> 不會拋出例外且可選欄位正確序列化"""
    scorer = AuditScorer()
    p = _player(hours=100.0, headshot_hits=10_000, weapon_hits=100_000)
    res = scorer.score_player(p)
    dumped = res.model_dump()
    assert dumped["ratio_rules_skipped"] is False
    assert dumped["data_anomaly_reasons"] == []
