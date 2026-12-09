"""
單元測試：玩家戰鬥風格中性標籤 (playstyle_tags) 與正常玩家母體 PR 百分位數統計 (population_pr)
"""

import asyncio
import pytest
from starlette.testclient import TestClient

from src.analyzer.engine import AnalysisEngine
from src.core.benchmarks import PopulationBenchmarkCache, detect_playstyle_tags
from src.models import Platform, PlayerStats
from src.storage.cache_db import CacheDB
from tests.test_community_reports import _setup_test_env
from web.app import app
import web.routes as web_routes


def test_playstyle_tag_detection_and_zero_score_impact():
    """驗證電工／氧化劑中性風格標籤觸發條件，且絕不影響風險評分"""
    # 1. Weapon Hits/hr >= 30,000 且 Headshot Hit % < 5%
    ox_player = PlayerStats(
        username="OxidizerPlayer",
        profile_id="ox-001",
        total_playtime_hours=100.0,
        weapon_hits=3500000,   # 35,000 hits/h
        headshot_hits=35000,   # 350/h (正常), real_hs_hit_rate = 1.0% (< 5%)
        npc_kills=20000,
    )
    tags_ox = detect_playstyle_tags(ox_player)
    assert len(tags_ox) == 1
    assert tags_ox[0]["label"] == "⚡ 技能電工"
    assert tags_ox[0]["color"] == "cyan"
    assert AnalysisEngine.analyze(ox_player).scoring.total_score == 0.0

    # 2. Skill Kills / NPC Kills >= 15%
    turret_player = PlayerStats(
        username="TurretPlayer",
        profile_id="tur-001",
        total_playtime_hours=100.0,
        weapon_hits=200000,
        headshot_hits=20000,
        npc_kills=20000,
        skill_kills=6000,  # 30%
    )
    tags_tur = detect_playstyle_tags(turret_player)
    assert len(tags_tur) == 1
    assert tags_tur[0]["label"] == "⚡ 技能電工"

    # 3. 一般槍械玩家不觸發
    normal_gun = PlayerStats(
        username="NormalGunner",
        profile_id="gun-001",
        total_playtime_hours=100.0,
        weapon_hits=500000,
        headshot_hits=80000,
        npc_kills=20000,
        skill_kills=1000,  # 5%
    )
    assert detect_playstyle_tags(normal_gun) == []

    # 4. 未滿 20 小時不觸發任何稱號
    newbie = PlayerStats(
        username="NewbieAgent",
        profile_id="new-001",
        total_playtime_hours=15.0,
        weapon_hits=600000,
        headshot_hits=6000,
        npc_kills=5000,
        skill_kills=2000,
        burn_kills=1000,
    )
    assert detect_playstyle_tags(newbie) == []


def test_agent_build_titles_all_rules_and_priority_cap():
    """驗證完整 18 項特工戰鬥流派稱號全部回傳（不截斷）、CLEAN 限制與電工／全火可同時取得"""
    # 1. 全能老手同時達成全部 18 項稱號 => 完整回傳全部 18 項（依優先順序）
    multi_clean = PlayerStats(
        username="VeteranBuild",
        profile_id="vet-001",
        total_playtime_hours=2500.0,
        dz_playtime_sec=120 * 3600,
        rogue_playtime_sec=6 * 3600,    # 6h (> 5h)
        rogue_kills=200,
        pvp_kills=250,
        dz_xp=5000000,
        conflict_rank=80,               # >= 50
        commendation_score=6500,        # >= 5,000
        bounties_completed=600,         # >= 500
        grenade_kills=1200,             # >= 1,000
        crafted_exotics=350,            # >= 300
        black_tusk_kills=20000,         # >= 10,000
        true_sons_kills=15000,          # >= 10,000
        outcasts_kills=12000,           # >= 10,000
        hyenas_kills=18000,             # >= 10,000
        npc_kills=1100000,              # >= 1,000,000 (440 kills/h >= 80)
        burn_kills=90000,               # 8.2% status (>= 6%)
        headshot_kills=220000,          # 20% hsk (>= 18%)
        weapon_hits=4000000,
        headshot_hits=600000,           # 15% hs hit, 240/h (CLEAN)
        critical_hits=1600000,          # 40% crit (>= 30%)
        skill_kills=220000,             # 20% (>= 15%，與全火輸出手不互斥)
        items_looted=220000,            # 20% loot (>= 15%)
    )
    tags = detect_playstyle_tags(multi_clean)
    assert len(tags) == 18
    labels_by_code = {t["code"]: t["label"] for t in tags}
    assert labels_by_code["FACTION_BLACK_TUSK"] == "🦅 潮汐鎮壓者"
    assert labels_by_code["FACTION_TRUE_SONS"] == "🛡️ 國會光復者"
    assert labels_by_code["FACTION_OUTCASTS"] == "☣️ 隔離區封鎖者"
    assert labels_by_code["FACTION_HYENAS"] == "🐺 街頭清道夫"
    assert [t["code"] for t in tags] == [
        "SKILL_BUILD_OXIDIZER",
        "STATUS_EFFECT_ECLIPSE",
        "HEADHUNTER_SNIPER",
        "ALL_RED_STRIKER",
        "ROGUE_AGENT_REDACTED",
        "DZ_VETERAN_HUNTER",
        "CONFLICT_VETERAN",
        "FACTION_BLACK_TUSK",
        "FACTION_TRUE_SONS",
        "FACTION_OUTCASTS",
        "FACTION_HYENAS",
        "MILLION_NPC_SLAYER",
        "WASHINGTON_FOSSIL",
        "COMMENDATION_COLLECTOR",
        "BOUNTY_HUNTER",
        "GRENADE_MANIAC",
        "EXOTIC_CRAFTER",
        "LOOT_HOARDER",
    ]

    # 2. 異常作弊帳號（非 CLEAN）絕不給獵頭狙擊手或全火突襲手，但保留純客觀稱號（如華盛頓活化石）
    cheater = PlayerStats(
        username="SuspectSniper",
        profile_id="sus-001",
        total_playtime_hours=2100.0,
        npc_kills=600000,
        headshot_kills=200000,
        weapon_hits=3000000,
        headshot_hits=2500000,   # 1,190/h -> HIGH_RISK
        critical_hits=1500000,
        items_looted=150000,
    )
    ch_tags = detect_playstyle_tags(cheater)
    ch_codes = [t["code"] for t in ch_tags]
    assert "HEADHUNTER_SNIPER" not in ch_codes
    assert "ALL_RED_STRIKER" not in ch_codes
    assert "LOOT_HOARDER" in ch_codes
    assert "WASHINGTON_FOSSIL" in ch_codes

    # 3. 暗區老獵人（正常暗區玩家觸發；毒性暗區過濾者不觸發）
    dz_hunter = PlayerStats(
        username="DZHunter",
        profile_id="dz-001",
        total_playtime_hours=300.0,
        dz_playtime_sec=150 * 3600,
        rogue_kills=180,
        pvp_kills=200,
        dz_xp=5000000,           # 25,000 DZ XP / PvP (低於 100,000 毒性暗區過濾門檻)
        npc_kills=30000,
        weapon_hits=400000,
        headshot_hits=30000,
    )
    dz_codes = [t["code"] for t in detect_playstyle_tags(dz_hunter)]
    assert "DZ_VETERAN_HUNTER" in dz_codes


def test_parse_platform_prefix_syntax():
    """驗證批次查詢前綴語法 psn:/xbl:/pc:（不分大小寫）覆蓋預設平台"""
    assert web_routes.parse_platform_prefix("psn:PTT_evaeva1028", "uplay") == ("psn", "PTT_evaeva1028")
    assert web_routes.parse_platform_prefix("XBL: XboxAgent ", "auto") == ("xbl", "XboxAgent")
    assert web_routes.parse_platform_prefix("PC:MyPcAgent", "psn") == ("uplay", "MyPcAgent")
    assert web_routes.parse_platform_prefix("PlainAgent", "auto") == ("auto", "PlainAgent")


@pytest.mark.asyncio
async def test_population_pr_filters_and_percentiles(tmp_path):
    """驗證有效正常母體過濾（>=30h、CLEAN、排除黑名單、分平台獨立計算）與 4 項核心指標 PR 計算"""
    db = CacheDB(db_path=str(tmp_path / "bench.db"))
    await db.init_db()

    # 寫入 10 名 PC (uplay) 正常玩家（>= 30h, CLEAN）
    for i in range(1, 11):
        p = PlayerStats(
            username=f"CleanPlayer_{i}",
            profile_id=f"clean-pid-{i}",
            platform=Platform.UPLAY,
            total_playtime_hours=100.0,
            weapon_hits=100000,
            headshot_hits=i * 1000,   # 10..100 /h
            npc_kills=i * 2000,       # 20..200 /h
            xp_ow=i * 5000000,        # 50,000..500,000 XP/h
        )
        await db.set_cached_player(p)

    # 應被排除 1a：未滿 10 小時
    await db.set_cached_player(PlayerStats(
        username="Newbie", profile_id="newbie-pid", total_playtime_hours=5.0,
        weapon_hits=5000, headshot_hits=500, npc_kills=200,
    ))
    # 應被排除 1b：10–30h 新手觀察保護區（25h < 30h 不可納入 PR 母體）
    await db.set_cached_player(PlayerStats(
        username="Tier2Newbie", profile_id="tier2-pid", total_playtime_hours=25.0,
        weapon_hits=50000, headshot_hits=20000, npc_kills=5000,
    ))
    # 應被隔離（不同平台）：PSN 正常玩家不可混入 PC (uplay) PR 母體
    await db.set_cached_player(PlayerStats(
        username="PsnClean", profile_id="psn-clean-pid", platform=Platform.PSN,
        total_playtime_hours=120.0, weapon_hits=120000, headshot_hits=12000, npc_kills=12000,
    ))
    # 應被排除 2：高危外掛（>= 1000 hs/h -> HIGH_RISK）
    await db.set_cached_player(PlayerStats(
        username="CheaterHigh", profile_id="cheat-pid", total_playtime_hours=100.0,
        weapon_hits=200000, headshot_hits=150000, npc_kills=120000,
    ))
    # 應被排除 3：雖為 CLEAN 但已被人工標記 confirmed_cheater
    await db.set_cached_player(PlayerStats(
        username="BlacklistedClean", profile_id="bl-pid", total_playtime_hours=100.0,
        weapon_hits=100000, headshot_hits=5000, npc_kills=10000,
    ))
    await db.upsert_verified_record(
        profile_id="bl-pid",
        current_username="BlacklistedClean",
        platform="uplay",
        record_type="confirmed_cheater",
        evidence_urls=["https://youtu.be/test"],
        summary="人工確認外掛",
    )

    bench = PopulationBenchmarkCache(ttl_seconds=3600)
    target = PlayerStats(
        username="QueryAgent",
        profile_id="query-pid",
        total_playtime_hours=100.0,
        weapon_hits=100000,
        headshot_hits=8500,   # 85/h -> 高於前 8 名 (PR 80%)
        npc_kills=11000,      # 110/h (中位數為 110/h -> 1.0x)
        xp_ow=27500000,       # 275,000 XP/h (中位數)
    )
    res = await bench.evaluate_player_pr(db, target, force_refresh_benchmark=True)
    assert res["sample_size"] == 10
    assert res["is_small_sample"] is True
    assert "母體樣本累積中 (N = 10)" in res["sample_notice"]
    keys = [m["key"] for m in res["metrics"]]
    assert keys == ["headshots_per_hour", "kills_per_hour", "real_hs_hit_rate", "xp_per_hour"]
    hs_m = res["metrics"][0]
    assert hs_m["pr"] == 80
    assert hs_m["p50"] == 55.0
    assert hs_m["ratio_to_median"] == round(85.0 / 55.0, 2)


def test_bot_player_endpoint_includes_playstyle_and_pr_backwards_compatible(monkeypatch, tmp_path):
    """驗證 /api/bot/player/{username} 新增 playstyle_tags 與 population_pr 且維持 100% 向下相容"""
    client, _ = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-bench-key")
    monkeypatch.setenv("BOT_API_KEYS", "anna:anna-bench-secret")
    web_routes._bot_live_rate_limiter.reset()
    web_routes._bot_cache_rate_limiter.reset()

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return PlayerStats(
            username="SkillBotTarget",
            profile_id="bot-skill-pid",
            platform=platform,
            total_playtime_hours=100.0,
            weapon_hits=3200000,  # 32,000 hits/h
            headshot_hits=30000,  # 300/h, 0.94% (< 5%)
            npc_kills=20000,
        )

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)
    with TestClient(app) as tc:
        r = tc.get("/api/bot/player/SkillBotTarget", headers={"X-Bot-Api-Key": "anna-bench-secret"})
        assert r.status_code == 200
        d = r.json()
        # 既有欄位完整保留
        assert d["source"] == "bot:anna"
        assert d["player"]["username"] == "SkillBotTarget"
        assert d["risk"]["risk_level"] == "CLEAN"
        # 新增欄位正確出現
        assert len(d["playstyle_tags"]) == 1
        assert d["playstyle_tags"][0]["label"] == "⚡ 技能電工"
        assert "population_pr" in d
        assert len(d["population_pr"]["metrics"]) == 4


@pytest.mark.asyncio
async def test_weekly_health_summary_population_normal_count_nonzero(monkeypatch, tmp_path):
    """驗證每週系統健康簡報 build_weekly_health_summary 正確統計 >=30h 正常玩家母體 (N) 且不為 0"""
    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-weekly-key")
    await cache_db.init_db()

    # 2 名 >=30h CLEAN 玩家（PC + PSN）與 1 名 <30h 玩家
    await cache_db.set_cached_player(PlayerStats(
        username="PcNormal", profile_id="wk-pc-1", platform=Platform.UPLAY,
        total_playtime_hours=80.0, weapon_hits=100000, headshot_hits=10000, npc_kills=8000,
    ))
    await cache_db.set_cached_player(PlayerStats(
        username="PsnNormal", profile_id="wk-psn-1", platform=Platform.PSN,
        total_playtime_hours=45.0, weapon_hits=50000, headshot_hits=5000, npc_kills=4000,
    ))
    await cache_db.set_cached_player(PlayerStats(
        username="LowHourAgent", profile_id="wk-low-1", platform=Platform.UPLAY,
        total_playtime_hours=20.0, weapon_hits=20000, headshot_hits=2000, npc_kills=1000,
    ))

    summary = await web_routes.build_weekly_health_summary(client)
    assert summary["population_normal_count"] == 2
    assert summary["db_stats"]["total_players"] == 3
