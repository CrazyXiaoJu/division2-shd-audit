"""
SHD-Audit v2.1 評分引擎、白名單後端一致化與 /api/bot/ 向下相容測試
"""

import pytest
from fastapi.testclient import TestClient

from src.core.scoring import AuditScorer
from src.models import FilterFlag, Platform, PlayerStats, RiskLevel
from src.storage.cache_db import CacheDB
from web.app import app
import web.routes as web_routes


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
    profile_id: str = "11111111-1111-1111-1111-111111111111",
) -> PlayerStats:
    headshot_hits = int(round(hs_per_hour * hours))
    if true_hs_rate > 0 and headshot_hits > 0:
        weapon_hits = int(round(headshot_hits / (true_hs_rate / 100.0)))
    elif true_hs_rate == 0:
        weapon_hits = int(round(1000 * hours))
    else:
        weapon_hits = headshot_hits * 10
    npc_kills = int(round(kills_per_hour * hours))
    items_looted = int(round(npc_kills * items_looted_ratio))
    return PlayerStats(
        username=username,
        profile_id=profile_id,
        platform=Platform.UPLAY,
        total_playtime_hours=hours,
        pve_playtime_hours=hours,
        npc_kills=npc_kills,
        headshot_hits=headshot_hits,
        weapon_hits=weapon_hits,
        items_looted=items_looted,
        xp_ow=int(round(xp_per_hour * hours)),
        clan_xp=int(round(clan_xp_per_hour * hours)),
    )


def test_v21_case1_example_clean_20():
    """1. ExampleClean20（1,770.3h、927.5 HS/h、14.70% HS）-> CLEAN (20.0)"""
    scorer = AuditScorer()
    p = _make_player("ExampleClean20", hours=1770.3, hs_per_hour=927.5, true_hs_rate=14.70)
    res = scorer.score_player(p)
    assert res.risk_level == RiskLevel.CLEAN
    assert res.total_score == 20.0
    assert res.raw_score == 20.0


def test_v21_case3_example_watchlist_35():
    """3. ExampleWatchlist35（3,061.2h、1,076.5 HS/h、16.59% HS）-> WATCHLIST (35.0)"""
    scorer = AuditScorer()
    p = _make_player("ExampleWatchlist35", hours=3061.2, hs_per_hour=1076.5, true_hs_rate=16.59)
    res = scorer.score_player(p)
    assert res.risk_level == RiskLevel.WATCHLIST
    assert res.total_score == 35.0
    assert res.raw_score == 35.0


@pytest.mark.parametrize(
    "username,hs_ph,hs_rate,expect_skill_inflation",
    [
        ("ExampleRedlineA", 1610.2, 18.0, False),
        ("ExampleRedlineB", 1668.4, 20.0, False),
        ("ExampleSkillRedlineA", 3924.8, 0.56, True),
        ("ExampleSkillRedlineB", 3935.2, 0.46, True),
    ],
)
def test_v21_case4_rule1_high_risk_85_and_skill_inflation_no_exempt(
    username, hs_ph, hs_rate, expect_skill_inflation
):
    """4. ExampleRedline / ExampleSkillRedline -> HIGH_RISK (85.0)，SKILL_HIT_INFLATION 不豁免 Rule 1"""
    scorer = AuditScorer()
    p = _make_player(username, hours=1200.0, hs_per_hour=hs_ph, true_hs_rate=hs_rate)
    res = scorer.score_player(p)
    assert res.risk_level == RiskLevel.HIGH_RISK
    assert res.total_score == 85.0
    flags = {t.flag for t in res.filter_tags}
    if expect_skill_inflation:
        assert FilterFlag.SKILL_HIT_INFLATION in flags
    else:
        assert FilterFlag.SKILL_HIT_INFLATION not in flags


def test_v21_rule3_exempted_by_skill_hit_inflation():
    """驗證 SKILL_HIT_INFLATION 僅豁免 Rule 3（1,300–1,599 HS/h 且 T2+T3+T4 >= 8.0）"""
    scorer = AuditScorer()
    p = _make_player(
        "SkillOxideTest",
        hours=500.0,
        hs_per_hour=1350.0,
        true_hs_rate=0.8,
        xp_per_hour=2_200_000.0,  # T2 = 8.0
    )
    res = scorer.score_player(p)
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.SKILL_HIT_INFLATION in flags
    # 未觸發 Rule 3 硬覆寫 85.0，僅一般加總 45 + 8 = 53.0 (SUSPICIOUS)
    assert res.total_score == 53.0
    assert res.risk_level == RiskLevel.SUSPICIOUS


def test_v21_case5_afk_kill_farm_example():
    """5. ExampleAfkFarm / AFK_KILL_FARM（kills/h >= 1000, loot < 0.05, true_hs_rate < 2.0）-> 至少 SUSPICIOUS (50.0)"""
    scorer = AuditScorer()
    p = _make_player(
        "ExampleAfkFarm",
        hours=300.0,
        hs_per_hour=50.0,
        true_hs_rate=1.2,
        kills_per_hour=1100.0,
        items_looted_ratio=0.01,
    )
    res = scorer.score_player(p)
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.AFK_KILL_FARM in flags
    assert res.total_score >= 50.0
    assert res.risk_level in (RiskLevel.SUSPICIOUS, RiskLevel.HIGH_RISK)


def test_v21_case6_extreme_xp_anomaly_example():
    """6. ExampleExtremeXp（EXTREME_XP_ANOMALY）-> HIGH_RISK (85.0)"""
    scorer = AuditScorer()
    p = _make_player(
        "ExampleExtremeXp",
        hours=100.0,
        hs_per_hour=120.0,
        true_hs_rate=12.0,
        kills_per_hour=15.0,
        xp_per_hour=15_000_000.0,
    )
    res = scorer.score_player(p)
    flags = {t.flag for t in res.filter_tags}
    assert FilterFlag.EXTREME_XP_ANOMALY in flags
    assert res.risk_level == RiskLevel.HIGH_RISK
    assert res.total_score == 85.0


@pytest.mark.asyncio
async def test_v21_case2_and_case7_whitelist_override_and_bot_schema_compat(monkeypatch, tmp_path):
    """2 & 7. ExampleWhitelist01..03 白名單覆寫一致性 + /api/bot/ schema 向下相容"""
    db = CacheDB(str(tmp_path / "v21_whitelist.db"))
    await db.init_db()

    players = [
        _make_player("ExampleWhitelist01", hours=2000.0, hs_per_hour=1800.0, true_hs_rate=22.0, profile_id="aaaa1111-1111-1111-1111-111111111111"),
        _make_player("ExampleWhitelist02", hours=1500.0, hs_per_hour=1700.0, true_hs_rate=25.0, profile_id="bbbb2222-2222-2222-2222-222222222222"),
        _make_player("ExampleWhitelist03", hours=1800.0, hs_per_hour=1650.0, true_hs_rate=20.0, profile_id="cccc3333-3333-3333-3333-333333333333"),
    ]
    for p in players:
        await db.set_cached_player(p)
        await db.upsert_verified_record(
            profile_id=p.profile_id,
            current_username=p.username,
            platform="uplay",
            record_type="verified_clean",
            verifier_name="Admin",
            verified_date="2026-12-14",
            summary="實戰覆核排除",
            evidence_urls=[],
        )

    class _FakeClient:
        use_mock = False

        def __init__(self, cache_db):
            self.cache_db = cache_db

        async def get_player_stats(self, username, platform, mode="public", force_refresh=False):
            for p in players:
                if p.username.lower() == username.lower():
                    return p
            raise ValueError("not found")

    fake_client = _FakeClient(db)
    monkeypatch.setattr(web_routes, "get_ubi_client", lambda: fake_client)
    monkeypatch.setenv("BOT_API_KEYS", "testbot:TEST_BOT_KEY_V21")

    with TestClient(app) as tc:
        for p in players:
            # Web UI /api/audit
            r_audit = tc.post("/api/audit", json={"username": p.username, "platform": "uplay"})
            assert r_audit.status_code == 200
            audit_data = r_audit.json()
            assert audit_data["is_whitelisted"] is True
            assert audit_data["raw_score"] == 85.0
            assert audit_data["scoring"]["risk_level"] == "CLEAN"
            assert audit_data["scoring"]["total_score"] == 0.0
            assert audit_data["scoring"]["is_whitelisted"] is True
            assert audit_data["scoring"]["raw_score"] == 85.0

            # /api/bot/player/{username}
            r_bot = tc.get(
                f"/api/bot/player/{p.username}?platform=uplay",
                headers={"X-Bot-Api-Key": "TEST_BOT_KEY_V21"},
            )
            assert r_bot.status_code == 200
            bot_data = r_bot.json()

            # 驗證既有 schema 100% 向下相容
            for required_top in ("source", "player", "risk", "verification", "playstyle_tags", "cache", "report_url", "card_image_url"):
                assert required_top in bot_data
            assert bot_data["risk"]["risk_level"] in ("CLEAN", "WATCHLIST", "SUSPICIOUS", "HIGH_RISK")
            assert bot_data["risk"]["risk_level"] == "CLEAN"
            assert bot_data["risk"]["total_score"] == 0.0
            assert bot_data["risk"]["is_whitelisted"] is True
            assert bot_data["risk"]["raw_score"] == 85.0
            assert isinstance(bot_data["risk"]["tracks"], list)
            assert isinstance(bot_data["risk"]["triggers"], list)
            assert bot_data["verification"]["is_whitelisted"] is True


def test_track2_xp_rate_v21_thresholds_and_clean_banner():
    """驗證開放世界經驗新門檻（200萬 +8 / 400萬 +15 / 700萬 +20）與 CLEAN 總評隱藏上方黃色警告條"""
    scorer = AuditScorer()

    # 2,575,981 XP/h 且其餘為 0 分 -> 8.0 分 CLEAN
    p = _make_player("ExampleCleanXp08", hours=100.0, hs_per_hour=100.0, xp_per_hour=2_575_981.0)
    res = scorer.score_player(p)
    assert res.total_score == 8.0
    assert res.risk_level == RiskLevel.CLEAN
    t2 = next(t for t in res.tracks if t.track_id == 2)
    assert t2.score == 8.0
    assert "正常基準：開放世界 < 2,000,000 XP/h" in t2.formula
    assert any(a["code"] == "XP_PER_HOUR_WARN" for a in res.rate_alerts)

    # < 2,000,000 XP/h -> 0 分
    p_low = _make_player("LowXpAgent", hours=100.0, hs_per_hour=100.0, xp_per_hour=1_900_000.0)
    r_low = scorer.score_player(p_low)
    assert r_low.total_score == 0.0
    assert not any(a["code"] == "XP_PER_HOUR_WARN" for a in r_low.rate_alerts)

    # 4,500,000 XP/h -> 15 分 CLEAN
    p_mid = _make_player("MidXpAgent", hours=100.0, hs_per_hour=100.0, xp_per_hour=4_500_000.0)
    r_mid = scorer.score_player(p_mid)
    assert r_mid.total_score == 15.0
    assert r_mid.risk_level == RiskLevel.CLEAN

    # 7,500,000 XP/h -> 20 分 + XP_PER_HOUR_CRITICAL
    p_high = _make_player("HighXpAgent", hours=100.0, hs_per_hour=100.0, xp_per_hour=7_500_000.0)
    r_high = scorer.score_player(p_high)
    assert r_high.total_score == 20.0
    assert any(a["code"] == "XP_PER_HOUR_CRITICAL" for a in r_high.rate_alerts)

    # 驗證前端模板在 risk_level === 'CLEAN' 時過濾掉上方 XP_PER_HOUR_WARN 黃色警告條
    from pathlib import Path
    idx_html = (Path(__file__).resolve().parents[1] / "web/templates/index.html").read_text(encoding="utf-8")
    assert "a.code === 'XP_PER_HOUR_WARN' && sc.risk_level === 'CLEAN'" in idx_html
