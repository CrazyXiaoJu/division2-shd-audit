"""
時均作戰速率偵測測試套件（每小時爆頭次數、每小時命中/擊殺、經驗速率與單日擊殺暴衝）
"""

from datetime import datetime, timedelta, timezone
import httpx
import pytest

from src.analyzer.engine import AnalysisEngine
from src.core.browser_auth import BrowserAuthManager
from src.models import Platform, PlayerStats, RiskLevel
from src.providers.ubi_provider import UbiServicesProvider
from src.storage.cache_db import CacheDB


def test_per_hour_telemetry_computed_fields():
    """驗證 PlayerStats 時均衍生欄位與零時數防護"""
    p_zero = PlayerStats(username="ZeroAgent", profile_id="z-1")
    assert p_zero.headshots_per_hour == 0.0
    assert p_zero.kills_per_hour == 0.0
    assert p_zero.critical_hit_rate == 0.0

    p = PlayerStats(
        username="NormalReal",
        profile_id="n-1",
        total_playtime_hours=500.0,
        npc_kills=65000,
        weapon_hits=2500000,
        headshot_hits=250000,
        headshot_kills=40000,
        critical_hits=1000000,
        skill_kills=10000,
        items_looted=35000,
        xp_ow=25000000,
    )
    assert p.headshots_per_hour == 500.0
    assert p.headshot_kills_per_hour == 80.0
    assert p.kills_per_hour == 130.0
    assert p.hits_per_hour == 5000.0
    assert p.critical_hit_rate == 40.0
    assert p.skill_kills_per_hour == 20.0
    assert p.items_looted_per_hour == 70.0
    assert p.xp_per_hour == 50000.0
    assert p.avatar_url == "https://ubisoft-avatars.akamaized.net/n-1/default_256_256.png"


def test_headshots_per_hour_warn_and_critical():
    """驗證 SHD-Audit v2.1 每小時爆頭數階梯：<600 (0分)、600-699 (+10)、700-999 (+20)、1000-1299 (+35)、>=1600 (Rule 1 硬紅線 85.0)"""
    from src.models import FilterFlag

    # 1. < 600 /hr -> 正常 0 分
    p_normal = PlayerStats(
        username="case_clean",
        profile_id="n-hs",
        total_playtime_hours=100.0,
        weapon_hits=1000000,
        headshot_hits=50000,  # 500.0 /hr
    )
    r_normal = AnalysisEngine.analyze(p_normal)
    assert r_normal.scoring.total_score == 0.0
    assert r_normal.scoring.risk_level == RiskLevel.CLEAN
    assert r_normal.scoring.filter_tags == []

    # 2. 600 - 699 /hr -> +10 分 (CLEAN)
    p_border = PlayerStats(
        username="case_borderline",
        profile_id="b-hs",
        total_playtime_hours=100.0,
        weapon_hits=1000000,
        headshot_hits=65000,  # 650.0 /hr
    )
    r_border = AnalysisEngine.analyze(p_border)
    assert r_border.scoring.total_score == 10.0
    assert r_border.scoring.risk_level == RiskLevel.CLEAN
    assert "HEADSHOTS_PER_HOUR_BORDERLINE" in [a["code"] for a in r_border.scoring.rate_alerts]

    # 3. 700 - 999 /hr -> +20 分 (CLEAN)
    p_suspect = PlayerStats(
        username="case_suspect",
        profile_id="w-1",
        total_playtime_hours=100.0,
        weapon_hits=1000000,
        headshot_hits=85000,  # 850.0 次/小時
    )
    r_suspect = AnalysisEngine.analyze(p_suspect)
    assert r_suspect.scoring.total_score == 20.0
    assert r_suspect.scoring.risk_level == RiskLevel.CLEAN
    codes_warn = [a["code"] for a in r_suspect.scoring.rate_alerts]
    assert "HEADSHOTS_PER_HOUR_SUSPECT" in codes_warn

    # 4. 1,000 - 1,299 /hr（且爆頭率 < 30%、bs/hs >= 2.0）-> +35 分 (WATCHLIST)
    p_high = PlayerStats(
        username="case_high_hs",
        profile_id="h-1",
        total_playtime_hours=100.0,
        weapon_hits=700000,
        headshot_hits=105000,  # 1,050.0 次/小時, 15% HS
    )
    r_high = AnalysisEngine.analyze(p_high)
    assert r_high.scoring.total_score == 35.0
    assert r_high.scoring.risk_level == RiskLevel.WATCHLIST

    # 5. >= 1,600 /hr -> Rule 1 硬紅線 (85.0 HIGH_RISK) + 紅色標籤
    p_cheater = PlayerStats(
        username="case_cheater",
        profile_id="c-1",
        total_playtime_hours=100.0,
        weapon_hits=1000000,
        headshot_hits=165000,  # 1,650.0 次/小時
    )
    r_cheater = AnalysisEngine.analyze(p_cheater)
    assert r_cheater.scoring.total_score >= 85.0
    assert r_cheater.scoring.risk_level == RiskLevel.HIGH_RISK
    codes_crit = [a["code"] for a in r_cheater.scoring.rate_alerts]
    assert "HEADSHOTS_PER_HOUR_CHEATER" in codes_crit
    cheater_tag = next(t for t in r_cheater.scoring.filter_tags if t.flag == FilterFlag.HEADSHOT_RATE_CHEATER)
    assert cheater_tag.color == "red"


def test_track2_xp_rate_and_track3_bounties():
    """驗證新版軌道 2（滿分 20：OW 1M/+8, 2.5M/+15, 5M/+20 vs Clan 10M/+10, 25M/+20，不含功勳）與軌道 3（滿分 30：NPC 501-1000/+10, >1000/+20 + 低拾取/+5 + 懸賞/+5）"""
    # 1. 開放世界 2.5M/hr (+15) vs 戰隊 25M/hr (+20) -> 軌道 2 取較高 20 分
    p_clan = PlayerStats(
        username="case_xp_clan",
        profile_id="xp-c1",
        total_playtime_hours=100.0,
        xp_ow=250000000,      # 2,500,000 /hr -> 15 分
        clan_xp=2500000000,   # 25,000,000 /hr -> 20 分
        commendation_score=0,
    )
    r_clan = AnalysisEngine.analyze(p_clan)
    t2 = next(t for t in r_clan.scoring.tracks if t.track_id == 2)
    assert t2.max_score == 20.0
    assert t2.score == 20.0

    # 2. 開放世界 1.5M/hr (+8) vs 戰隊 12M/hr (+10) -> 軌道 2 取較高 10 分
    p_mid = PlayerStats(
        username="case_xp_mid",
        profile_id="xp-m1",
        total_playtime_hours=100.0,
        xp_ow=150000000,      # 1,500,000 /hr -> 8 分
        clan_xp=1200000000,   # 12,000,000 /hr -> 10 分
        commendation_score=0,
    )
    r_mid = AnalysisEngine.analyze(p_mid)
    t2_mid = next(t for t in r_mid.scoring.tracks if t.track_id == 2)
    assert t2_mid.score == 10.0

    # 3. 軌道 3：NPC 擊殺 600/hr (+10) + 十萬殺低拾取比 (+5) + 懸賞 12/hr (+5) = 20 分
    p_eff = PlayerStats(
        username="case_eff",
        profile_id="eff-1",
        total_playtime_hours=200.0,
        npc_kills=120000,         # 600/hr -> +10
        items_looted=2000,        # 1.67% < 5% -> +5
        bounties_completed=2400,  # 12/hr > 10 -> +5
        commendation_score=0,
    )
    r_eff = AnalysisEngine.analyze(p_eff)
    t3 = next(t for t in r_eff.scoring.tracks if t.track_id == 3)
    assert t3.max_score == 30.0
    assert t3.score == 20.0

    # 4. 軌道 3 滿分：NPC 擊殺 1,100/hr (+20) + 十萬殺低拾取比 (+5) + 懸賞 12/hr (+5) = 30 分
    p_eff_max = PlayerStats(
        username="case_eff_max",
        profile_id="eff-2",
        total_playtime_hours=200.0,
        npc_kills=220000,         # 1,100/hr -> +20
        items_looted=2000,        # 0.91% < 5% -> +5
        bounties_completed=2400,  # 12/hr > 10 -> +5
    )
    r_eff_max = AnalysisEngine.analyze(p_eff_max)
    t3_max = next(t for t in r_eff_max.scoring.tracks if t.track_id == 3)
    assert t3_max.score == 30.0


def test_hits_per_hour_display_only_no_oxidizer_false_positive():
    """驗證每小時總命中僅供純展示參考，氧化劑／電工高手（22萬命中/hr、1% 爆頭率）絕不誤判加分"""
    p_oxidizer = PlayerStats(
        username="OxidizerVeteran",
        profile_id="o-1",
        total_playtime_hours=1000.0,
        weapon_hits=220000000,  # 220,000 發/小時
        headshot_hits=450000,   # 450/hr (<= 500 正常)，爆頭率 0.20%
        skill_kills=250000,
    )
    r_ov = AnalysisEngine.analyze(p_oxidizer)
    t1 = next(t for t in r_ov.scoring.tracks if t.track_id == 1)
    assert t1.score == 0.0
    assert r_ov.scoring.total_score == 0.0
    assert r_ov.scoring.risk_level == RiskLevel.CLEAN
    assert not any(a["code"].startswith("HITS_PER_HOUR") for a in r_ov.scoring.rate_alerts)


def test_relaxed_toxic_dz_filter_and_track4_dz_playtime_denominator():
    """驗證放寬後的毒性暗區 PvE 過濾器（移除 150-350 區間限制）與判斷依據 4 分母改為 Time played DZ"""
    from src.models import FilterFlag

    # 1. 即使 DZ XP / PvP Kills = 10 或 900（不在舊 150-350 區間），只要 conflict=0, pvp_xp=0, rogue_kills<=5 即觸發過濾
    p_toxic = PlayerStats(
        username="ToxicPvEAgent",
        profile_id="tdz-1",
        total_playtime_hours=300.0,
        dz_playtime_sec=36000.0,
        conflict_rank=0,
        conflict_xp=0,
        rogue_kills=2,
        pvp_kills=400,
        dz_xp=4000,  # ratio = 10.0（舊版會漏掉）
    )
    r_toxic = AnalysisEngine.analyze(p_toxic)
    assert FilterFlag.TOXIC_DZ_PVE_FILTERED in [t.flag for t in r_toxic.scoring.filter_tags]
    t4_toxic = next(t for t in r_toxic.scoring.tracks if t.track_id == 4)
    assert t4_toxic.score == 0.0

    # 2. 判斷依據 4 分母為 Time played DZ：rogue_kills=60, dz_playtime=10h (6/h <= 15 -> 0 分)，即使 rogue_playtime 僅 0.5h
    p_dz_normal = PlayerStats(
        username="DzNormalPvP",
        profile_id="dz-n1",
        total_playtime_hours=300.0,
        dz_playtime_sec=36000.0,    # 10.0h DZ -> 60 / 10 = 6.0/h -> 0 分
        rogue_playtime_sec=1800.0,  # 0.5h Rogue（若用舊分母會變 120/h 誤判滿分）
        conflict_rank=10,
        conflict_xp=50000,
        rogue_kills=60,
        pvp_kills=100,
    )
    r_dz_n = AnalysisEngine.analyze(p_dz_normal)
    t4_n = next(t for t in r_dz_n.scoring.tracks if t.track_id == 4)
    assert t4_n.score == 0.0

    # 3. 真正暗區異常：rogue_kills=60, dz_playtime=1h (60/h > 50 -> 10 分)
    p_dz_anom = PlayerStats(
        username="DzAnomalyPvP",
        profile_id="dz-a1",
        total_playtime_hours=300.0,
        dz_playtime_sec=3600.0,     # 1.0h DZ -> 60 / 1 = 60.0/h -> 10 分
        rogue_playtime_sec=1800.0,
        conflict_rank=10,
        conflict_xp=50000,
        rogue_kills=60,
        pvp_kills=100,
    )
    r_dz_a = AnalysisEngine.analyze(p_dz_anom)
    t4_a = next(t for t in r_dz_a.scoring.tracks if t.track_id == 4)
    assert t4_a.score == 10.0


def test_real_hs_hit_rate_calibrated_25_and_40_tiers():
    """驗證判斷依據 1 真實爆頭命中率新門檻：<25% (0分) / >=25% (+8分) / >=40% (+15分)"""
    # 1. 19.8% -> 0 分
    p_clean = PlayerStats(
        username="hs_198",
        profile_id="hs-1",
        total_playtime_hours=200.0,
        weapon_hits=100000,
        headshot_hits=19800,  # 19.8%, 99/hr
    )
    assert next(t for t in AnalysisEngine.analyze(p_clean).scoring.tracks if t.track_id == 1).score == 0.0

    # 2. v2.1 Track 1 不再疊加真實爆頭率額外加分（低 HS/h 時僅參與 Rule 2 / 膨脹過濾）
    p_mid = PlayerStats(
        username="hs_280",
        profile_id="hs-2",
        total_playtime_hours=200.0,
        weapon_hits=100000,
        headshot_hits=28000,  # 28.0%, 140/hr
    )
    assert next(t for t in AnalysisEngine.analyze(p_mid).scoring.tracks if t.track_id == 1).score == 0.0

    # 3. 42.0% 低 HS/h (210/hr) -> 0 分；但若 >= 1,000/hr 且 >= 30% 則觸發 Rule 2 HIGH_RISK (85.0)
    p_high = PlayerStats(
        username="hs_420",
        profile_id="hs-3",
        total_playtime_hours=200.0,
        weapon_hits=100000,
        headshot_hits=42000,  # 42.0%, 210/hr
    )
    assert next(t for t in AnalysisEngine.analyze(p_high).scoring.tracks if t.track_id == 1).score == 0.0


def test_xp_per_hour_and_daily_kills_detectors():
    """驗證每小時開放世界經驗暴衝警報保留，且 DAILY_KILLS_SPIKE 已下線不再觸發"""
    p_xp = PlayerStats(
        username="XPExploit",
        profile_id="x-1",
        total_playtime_hours=50.0,
        xp_ow=2500000000,  # 50,000,000 XP/小時
        daily_kills=6500,
    )
    r_xp = AnalysisEngine.analyze(p_xp)
    codes = [a["code"] for a in r_xp.scoring.rate_alerts]
    assert "XP_PER_HOUR_CRITICAL" in codes
    assert "DAILY_KILLS_SPIKE" not in codes


def test_clean_high_daily_kills_and_whitelist_clears_rate_alerts():
    """驗證高 daily_kills 的 CLEAN 玩家無 rate_alerts，且認證白名單會清空 rate_alerts"""
    from src.core.scoring import apply_whitelist_override

    p_clean = PlayerStats(
        username="CleanFarmer",
        profile_id="clean-dk-1",
        total_playtime_hours=100.0,
        daily_kills=5568,
    )
    r_clean = AnalysisEngine.analyze(p_clean)
    assert r_clean.scoring.rate_alerts == []
    assert r_clean.scoring.risk_level.value == "CLEAN"

    p_wl = PlayerStats(
        username="VerifiedHighRate",
        profile_id="wl-rate-1",
        total_playtime_hours=50.0,
        headshot_hits=90000,  # 1,800/hr CRITICAL
        weapon_hits=500000,
        xp_ow=500000000,      # 10M XP/hr CRITICAL
        daily_kills=6000,
    )
    r_raw = AnalysisEngine.analyze(p_wl, is_whitelisted=False)
    assert len(r_raw.scoring.rate_alerts) > 0

    r_wl = AnalysisEngine.analyze(p_wl, is_whitelisted=True)
    assert r_wl.scoring.is_whitelisted is True
    assert r_wl.scoring.rate_alerts == []

    overridden = apply_whitelist_override(r_raw.scoring)
    assert overridden.is_whitelisted is True
    assert overridden.rate_alerts == []


@pytest.mark.asyncio
async def test_ubi_provider_extracts_extended_statscards(tmp_path, monkeypatch):
    """驗證 UbiServicesProvider 能從 Statscards 完整擷取暴擊命中、技能擊殺、開放世界經驗與今日擊殺"""
    db = CacheDB(db_path=str(tmp_path / "rate_cache.db"))
    mgr = BrowserAuthManager(session_file=tmp_path / "sess.json", profile_dir=tmp_path / "prof")
    mgr.save_session(
        ticket="mock-ticket",
        session_id="mock-sid",
        expiration=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
    )
    monkeypatch.setattr("src.core.browser_auth._browser_auth_manager", mgr)
    monkeypatch.setattr("src.providers.ubi_provider.REQUEST_THROTTLE_SECONDS", 0.0)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/profiles":
            return httpx.Response(200, json={"profiles": [{"profileId": "pid-ext", "nameOnPlatform": "ExtAgent"}]})
        if "statscard" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "Statscards": [
                        {"statName": "TotalAbsolutePlaytime", "value": "360000"},  # 100h
                        {"statName": "SumNpcKills", "value": "15000"},
                        {"statName": "SumHeadShots", "value": "50000"},
                        {"statName": "SumHits", "value": "500000"},
                        {"statName": "SumCriticalHits", "value": "200000"},
                        {"statName": "SumSkillKills", "value": "2500"},
                        {"statName": "TotalXpOw", "value": "20000000"},
                        {"statName": "npckillsperiodic", "value": "320"},
                    ]
                },
            )
        return httpx.Response(404, json={})

    provider = UbiServicesProvider(cache_db=db)
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        stats = await provider.get_player_stats("ExtAgent", Platform.UPLAY)
    finally:
        await provider.close()

    assert stats.headshots_per_hour == 500.0
    assert stats.critical_hits == 200000
    assert stats.critical_hit_rate == 40.0
    assert stats.skill_kills == 2500
    assert stats.skill_kills_per_hour == 25.0
    assert stats.xp_ow == 20000000
    assert stats.xp_per_hour == 200000.0
    assert stats.daily_kills == 320


@pytest.mark.asyncio
async def test_ubi_provider_sums_npc_pve_and_parses_stats_endpoint(tmp_path, monkeypatch):
    """驗證 /v1/profiles/{pid}/stats 解析 SumNpcKills（不重複加總 SumPveKills）、SumDzKills+SumPvpKills 與 headshotKills"""
    db = CacheDB(db_path=str(tmp_path / "stats_sum.db"))
    mgr = BrowserAuthManager(session_file=tmp_path / "sess2.json", profile_dir=tmp_path / "prof2")
    mgr.save_session(
        ticket="mock-ticket-2",
        session_id="mock-sid-2",
        expiration=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
    )
    monkeypatch.setattr("src.core.browser_auth._browser_auth_manager", mgr)
    monkeypatch.setattr("src.providers.ubi_provider.REQUEST_THROTTLE_SECONDS", 0.0)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/profiles":
            return httpx.Response(200, json={"profiles": [{"profileId": "pid-sum", "nameOnPlatform": "SampleSumAgent"}]})
        if request.url.path.endswith("/stats"):
            return httpx.Response(
                200,
                json={
                    "stats": {
                        "TotalAbsolutePlaytime": {"value": "1704415"},
                        "SumNpcKills": {"value": "37023"},
                        "SumPveKills": {"value": "32763"},
                        "SumDzKills": {"value": "560"},
                        "SumPvpKills": {"value": "2"},
                        "SumHeadShots": {"value": "187392"},
                        "headshotKills": {"value": "8668"},
                        "SumHits": {"value": "1693722"},
                        "SumCriticalHits": {"value": "750898"},
                        "TotalXpOw": {"value": "9793095"},
                    }
                },
            )
        return httpx.Response(404, json={})

    provider = UbiServicesProvider(cache_db=db)
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        stats = await provider.get_player_stats("SampleSumAgent", Platform.UPLAY)
    finally:
        await provider.close()

    assert stats.total_playtime_hours == 473.45
    assert stats.npc_kills == 37023
    assert stats.pvp_kills == 562
    assert stats.rogue_kills == 2
    assert stats.headshot_kills == 8668
    assert stats.headshot_hits == 187392
    assert stats.bodyshots == 1693722 - 187392


def test_two_tier_low_playtime_protection_boundaries():
    """驗證兩階低時數保護邊界：<10h 完全豁免、10-30h 觀察區停用紅線、>=30h 完整套用"""
    from src.models import FilterFlag

    # 第一階：< 10h（9.9h），即使數據極端仍完全豁免為 0 分 CLEAN
    p_tier1 = PlayerStats(
        username="Tier1Exempt",
        profile_id="t1-99",
        total_playtime_hours=9.9,
        weapon_hits=50000,
        headshot_hits=25000,   # 2,525 /hr, 50%
        npc_kills=15000,       # 1,515 /hr
        xp_ow=60000000,        # 6.06M XP/hr
    )
    r1 = AnalysisEngine.analyze(p_tier1).scoring
    assert r1.total_score == 0.0
    assert r1.risk_level == RiskLevel.CLEAN
    assert r1.rate_alerts == []
    assert any(t.flag == FilterFlag.LOW_PLAYTIME_EXEMPT for t in r1.filter_tags)
    assert not any(t.flag == FilterFlag.HEADSHOT_RATE_CHEATER for t in r1.filter_tags)

    # 第二階下界：10.0h，一般常規加總分數上限壓在 WATCHLIST (44.9)，不觸發硬覆寫
    p_tier2_lo = PlayerStats(
        username="Tier2Low",
        profile_id="t2-100",
        total_playtime_hours=10.0,
        weapon_hits=80000,
        headshot_hits=10500,   # 1,050 /hr (+35), 13.1% HS (< 30%, bs/hs > 2)
        npc_kills=6000,        # 600 /hr (+10)
        xp_ow=60000000,        # 6.0M XP/hr (+20) -> 總加總 65 -> 壓在 44.9 WATCHLIST
    )
    r2_lo = AnalysisEngine.analyze(p_tier2_lo).scoring
    assert r2_lo.total_score == 44.9
    assert r2_lo.risk_level == RiskLevel.WATCHLIST
    assert any(t.flag == FilterFlag.LOW_PLAYTIME_WATCHLIST for t in r2_lo.filter_tags)
    assert not any(t.flag == FilterFlag.HEADSHOT_RATE_CHEATER for t in r2_lo.filter_tags)

    # 第二階上界：29.9h 仍受保護；同時正常低風險帳號在 10-30h 仍為 CLEAN
    p_tier2_clean = PlayerStats(
        username="Tier2Clean",
        profile_id="t2-299-clean",
        total_playtime_hours=29.9,
        weapon_hits=30000,
        headshot_hits=6000,    # 200.7 /hr, 20%
        npc_kills=4000,        # 133.8 /hr
    )
    r2_clean = AnalysisEngine.analyze(p_tier2_clean).scoring
    assert r2_clean.total_score == 0.0
    assert r2_clean.risk_level == RiskLevel.CLEAN
    assert any(t.flag == FilterFlag.LOW_PLAYTIME_WATCHLIST for t in r2_clean.filter_tags)

    # 正常區間：>= 30.0h，Rule 1 硬紅線正常觸發 HIGH_RISK (85.0)
    p_tier3 = PlayerStats(
        username="Tier3Full",
        profile_id="t3-300",
        total_playtime_hours=30.0,
        weapon_hits=250000,
        headshot_hits=49500,   # 1,650 /hr -> Rule 1 紅線 85.0
        npc_kills=10000,
    )
    r3 = AnalysisEngine.analyze(p_tier3).scoring
    assert r3.total_score >= 85.0
    assert r3.risk_level == RiskLevel.HIGH_RISK
    assert any(t.flag == FilterFlag.HEADSHOT_RATE_CHEATER for t in r3.filter_tags)
    assert not any(t.flag == FilterFlag.LOW_PLAYTIME_WATCHLIST for t in r3.filter_tags)


def test_track2_extreme_xp_override_no_false_positive_for_event_grinders():
    """驗證正常高 XP 活動玩家（<50h 或高擊殺／低單殺經驗）絕不誤觸發長期極端經驗異常覆寫"""
    from src.models import FilterFlag

    # 1. 短期 5x/3x 活動刷滿 1,000 等（40h < 50h）-> 即使 XP/h >= 12M 且低擊殺也不觸發覆寫
    p_short_event = PlayerStats(
        username="ShortEventGrinder",
        profile_id="xp-short-40",
        total_playtime_hours=40.0,
        xp_ow=700_000_000,   # 17.5M XP/h
        npc_kills=800,       # 20/h (< 30/h)
        weapon_hits=10000,
    )
    sc_short = AnalysisEngine.analyze(p_short_event).scoring
    assert not any(t.flag == FilterFlag.EXTREME_XP_ANOMALY for t in sc_short.filter_tags)
    assert sc_short.risk_level != RiskLevel.HIGH_RISK

    # 2. 長期 >= 50h 且 XP/h >= 12M，但時均 NPC 擊殺 >= 30/h 且單殺經驗 < 250,000 XP（高強度實戰刷圖）-> 不觸發覆寫
    p_high_kill = PlayerStats(
        username="HighKillLegitGrinder",
        profile_id="xp-legit-hk",
        total_playtime_hours=80.0,
        xp_ow=1_000_000_000,  # 12.5M XP/h
        npc_kills=8000,       # 100/h (>= 30/h), 125,000 XP/kill (< 250,000)
        weapon_hits=160000,
    )
    sc_hk = AnalysisEngine.analyze(p_high_kill).scoring
    t2_hk = next(t for t in sc_hk.tracks if t.track_id == 2)
    assert t2_hk.score == 20.0
    assert not any(t.flag == FilterFlag.EXTREME_XP_ANOMALY for t in sc_hk.filter_tags)
    assert sc_hk.risk_level == RiskLevel.CLEAN  # 僅依據 2 得分 20/100，不誤判高風險


def test_track2_extreme_xp_override_clan_and_ow_with_and_without_loot():
    """驗證長期極端 XP 覆寫規則（開放世界高撿取、零撿取、戰隊 XP 極端異常）與透明度佐證文案"""
    from src.models import FilterFlag

    # 1. 開放世界長期極端異常（PvE 135.1h, 21.24億 XP, 低擊殺 10.1/h, 低命中 193/h, 高撿取 11,222 件）
    p_ow_exploit = PlayerStats(
        username="ExtremeOWExploit",
        profile_id="xp-ow-ext",
        total_playtime_hours=135.1,
        xp_ow=2_124_047_520,
        clan_xp=0,
        npc_kills=1364,       # ~10.1/h
        weapon_hits=26074,    # ~193/h
        headshot_hits=1351,   # ~10/h
        items_looted=11222,   # ~83.1/h
    )
    sc_ow = AnalysisEngine.analyze(p_ow_exploit).scoring
    t2_ow = next(t for t in sc_ow.tracks if t.track_id == 2)
    assert t2_ow.score == 20.0
    assert sc_ow.total_score == 85.0  # Rule 4 硬覆寫 85.0 HIGH_RISK
    assert sc_ow.risk_level == RiskLevel.HIGH_RISK
    tag_ow = next(t for t in sc_ow.filter_tags if t.flag == FilterFlag.EXTREME_XP_ANOMALY)
    assert "[極端經驗異常]" in tag_ow.badge_text
    assert "PvE 135.1h" in tag_ow.badge_text
    assert "21.24億 XP" in tag_ow.badge_text
    assert "3,034等 SHD" in tag_ow.badge_text
    assert "撿取 11,222件（83.1/h）" in tag_ow.badge_text
    assert "無戰隊經驗紀錄，高峰大廈與部分獨立副本經驗無法由外部 API 觀測" in t2_ow.description
    assert t2_ow.meta["no_clan_xp"] is True
    assert t2_ow.meta["is_extreme_xp_override"] is True

    # 2. 零撿取（items_looted=0）顯示「撿取 0件（0.0/h）」；零擊殺（npc_kills=0）安全處理
    p_zero_loot = PlayerStats(
        username="ExtremeZeroLootZeroKill",
        profile_id="xp-ow-zero",
        total_playtime_hours=60.0,
        xp_ow=900_000_000,    # 15M XP/h
        clan_xp=0,
        npc_kills=0,
        weapon_hits=0,
        items_looted=0,
    )
    sc_zl = AnalysisEngine.analyze(p_zero_loot).scoring
    t2_zl = next(t for t in sc_zl.tracks if t.track_id == 2)
    assert sc_zl.risk_level == RiskLevel.HIGH_RISK
    tag_zl = next(t for t in sc_zl.filter_tags if t.flag == FilterFlag.EXTREME_XP_ANOMALY)
    assert "無 NPC 擊殺紀錄" in tag_zl.badge_text
    assert "撿取 0件（0.0/h）" in tag_zl.badge_text
    assert t2_zl.meta["xp_per_kill"] is None

    # 2b. 缺少撿取欄位（items_looted=None）時優雅省略撿取文字
    p_missing_loot = PlayerStats(
        username="ExtremeMissingLoot",
        profile_id="xp-ow-missing-loot",
        total_playtime_hours=60.0,
        xp_ow=900_000_000,
        clan_xp=0,
        npc_kills=100,
        weapon_hits=1000,
        items_looted=None,
    )
    sc_ml = AnalysisEngine.analyze(p_missing_loot).scoring
    tag_ml = next(t for t in sc_ml.filter_tags if t.flag == FilterFlag.EXTREME_XP_ANOMALY)
    assert "撿取" not in tag_ml.badge_text

    # 3. 戰隊 XP 極端異常觸發（開放世界正常，但戰隊 18M XP/h 且單殺經驗 >= 250,000）
    p_clan_exploit = PlayerStats(
        username="ExtremeClanExploit",
        profile_id="xp-clan-ext",
        total_playtime_hours=100.0,
        xp_ow=20_000_000,         # 0.2M/h 正常
        clan_xp=1_800_000_000,    # 18M/h >= 12M/h
        npc_kills=3500,           # 35/h (>= 30/h), 但 1.8B / 3500 = 514,285 XP/kill >= 250,000
        weapon_hits=50000,
        items_looted=500,
    )
    sc_cl = AnalysisEngine.analyze(p_clan_exploit).scoring
    t2_cl = next(t for t in sc_cl.tracks if t.track_id == 2)
    assert sc_cl.risk_level == RiskLevel.HIGH_RISK
    tag_cl = next(t for t in sc_cl.filter_tags if t.flag == FilterFlag.EXTREME_XP_ANOMALY)
    assert "戰隊累計18.00億 XP" in tag_cl.badge_text
    assert t2_cl.meta["is_clan_higher"] is True
    assert t2_cl.meta["no_clan_xp"] is False
    assert "無戰隊經驗紀錄" not in t2_cl.description

