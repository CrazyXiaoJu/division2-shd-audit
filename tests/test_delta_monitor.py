"""
SHD-Audit v2.2 Phase 1 單元測試 (tests/test_delta_monitor.py)
涵蓋：
1. safe_div 防除零與 LEGACY_HITS_MISSING 防呆
2. ROLLBACK_ANOMALY 負增量提前短路
3. 規則 0–5、三燈號分流、演戲擺爛、短時極端暴衝與 168h 全域事件滑動視窗
4. WHITELIST_SPOTCHECK 單切片命中紅燈 -> NEEDS_REVIEW（絕不自動撤銷白名單）與清白抽檢推進 t0
5. 提前核准白名單 COALESCE 防空值炸庫與狀態機轉移
6. player_snapshots Trigger 防誤刪保護與 get_public_snapshots() 嚴格隔離
7. bg_poller 連續 404 3 次自動 PAUSED 熔斷、stale poll 延後、跨表撤銷白名單同步關閉抽檢
8. write_cache=False 零觸碰 player_cache.updated_at 且 known_profile_id 僅發起 1 次 stats 請求
9. 反代標頭拒收 X-Internal-Admin-Token、RBAC 隱藏 SILENT_OBSERVE、Bot Key 403 與現存 Bug 修復回歸
"""

from datetime import datetime, timedelta, timezone
import sqlite3
from unittest.mock import AsyncMock

import aiosqlite
import pytest
from starlette.testclient import TestClient

from src.core.alerts import COLOR_CREDENTIAL_ALERT, build_channel_paused_embed, get_owner_alert_notifier
from src.core.bg_poller import poll_single_target
from src.core.delta_monitor import evaluate_delta, is_stale_poll, safe_div
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import PlayerNotFoundError, UbiServicesProvider
from src.storage.cache_db import CacheDB, utc_now_iso
from tests.test_community_reports import _setup_test_env
from web.app import app


def _make_snap(
    snap_id: int,
    day_offset: float,
    pt: float,
    hs: int,
    hits: int,
    kills: int,
    ow_xp: int = 0,
    clan_xp: int = 0,
    items_looted=1000,
    source_type: str = "appeal_poll",
) -> dict:
    base = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc) + timedelta(days=day_offset)
    return {
        "id": snap_id,
        "profile_id": "pid-test-001",
        "username": "TestAgent",
        "platform": "uplay",
        "playtime_hours": pt,
        "total_playtime_hours": pt,
        "headshots": hs,
        "hits": hits,
        "npc_kills": kills,
        "open_world_xp": ow_xp,
        "clan_xp": clan_xp,
        "items_looted": items_looted,
        "source_type": source_type,
        "captured_at": utc_now_iso(base),
    }


def test_safe_div_and_legacy_hits_missing():
    """驗證 safe_div 防除零，以及舊快照 hits=0 / ΔHits < ΔHS 標記 LEGACY_HITS_MISSING 且不噴例外。"""
    assert safe_div(100, 0) is None
    assert safe_div(100, -5) is None
    assert safe_div(100, None) is None
    assert safe_div(None, 10) is None
    assert safe_div(100, 4) == 25.0

    # 舊快照 T0 hits=0，但觀察 20h / 15 天 / 5 活躍日
    snaps = [
        _make_snap(1, 0, 100.0, 10000, 0, 10000),
        _make_snap(2, 3, 104.0, 10800, 5000, 10400),
        _make_snap(3, 6, 108.0, 11600, 10000, 10800),
        _make_snap(4, 9, 112.0, 12400, 15000, 11200),
        _make_snap(5, 12, 116.0, 13200, 20000, 11600),
        _make_snap(6, 15, 120.0, 14000, 25000, 12000),
    ]
    res = evaluate_delta(
        t0_snapshot=snaps[0],
        snapshots=snaps,
        mode="APPEAL_WATCH",
        target_min_hours=15.0,
        target_min_days=14,
        target_distinct_active_days=5,
    )
    assert res["data_quality"] == "VALID"
    assert "LEGACY_HITS_MISSING" in res["flags"]
    assert res["delta_hs_rate_pct"] is None
    assert res["delta_bs_to_hs_ratio"] is None
    assert res["traffic_light"] == "YELLOW"


def test_rollback_anomaly_short_circuit():
    """任一累積計數器倒退時立即短路回傳 ROLLBACK_ANOMALY、YELLOW，且抽檢不推進 t0。"""
    t0 = _make_snap(1, 0, 200.0, 50000, 300000, 20000)
    t1 = _make_snap(2, 5, 212.0, 49000, 310000, 21000)  # headshots 倒退
    res = evaluate_delta(t0, [t0, t1], mode="WHITELIST_SPOTCHECK")
    assert res["data_quality"] == "ROLLBACK_ANOMALY"
    assert res["traffic_light"] == "YELLOW"
    assert "ROLLBACK_ANOMALY" in res["flags"]
    assert res["should_advance_t0"] is False


def test_delta_rules_green_yellow_red_and_global_event_168h_window():
    """驗證三燈號規則 0–5、演戲擺爛、以及 168h 全域事件視窗僅降級規則 2/3 不豁免規則 0/1。"""
    # 1. 正常乾淨玩家 -> GREEN
    clean_snaps = [
        _make_snap(1, 0, 100.0, 20000, 200000, 10000),
        _make_snap(2, 3, 104.0, 21000, 210000, 10300),
        _make_snap(3, 6, 108.0, 22000, 220000, 10600),
        _make_snap(4, 9, 112.0, 23000, 230000, 10900),
        _make_snap(5, 12, 116.0, 24000, 240000, 11200),
        _make_snap(6, 16, 120.0, 25000, 250000, 11500),  # ΔPT=20, ΔHS/h=250, ΔHS%=10%, ΔHits/h=2500, ΔKills/h=75
    ]
    res_clean = evaluate_delta(clean_snaps[0], clean_snaps, mode="APPEAL_WATCH", target_min_hours=15.0, target_min_days=14)
    assert res_clean["window_complete"] is True
    assert res_clean["traffic_light"] == "GREEN"
    assert res_clean["flags"] == []

    # 2. 規則 0 (ΔHS/h >= 2200，即使 ΔHS% < 20% 仍無條件 RED)
    r0_snaps = [
        _make_snap(1, 0, 100.0, 10000, 100000, 5000),
        _make_snap(2, 1, 103.0, 17000, 170000, 5500),
        _make_snap(3, 2, 106.0, 24000, 240000, 6000),  # ΔPT=6, ΔHS=14000 -> 2333.3/h, ΔHS%=10%
    ]
    res_r0 = evaluate_delta(r0_snaps[0], r0_snaps, mode="APPEAL_WATCH", target_min_hours=20.0, target_min_days=14)
    assert res_r0["early_red_alert"] is True
    assert res_r0["traffic_light"] == "RED"
    assert "RULE_0_ABS_CEILING" in res_r0["triggered_rules"]

    # 3. 高射速低爆頭率 (1600 <= ΔHS/h < 2200 且 ΔHS% < 20%) -> HIGH_ROF_LOW_HS_RATE 降為 YELLOW
    rof_snaps = [
        _make_snap(1, 0, 100.0, 10000, 100000, 5000),
        _make_snap(2, 3, 104.0, 17200, 160000, 5400),
        _make_snap(3, 6, 108.0, 24400, 220000, 5800),
        _make_snap(4, 9, 112.0, 31600, 280000, 6200),
        _make_snap(5, 12, 116.0, 38800, 340000, 6600),
        _make_snap(6, 15, 120.0, 46000, 400000, 7000),  # ΔPT=20, ΔHS=36000 -> 1800/h, ΔHits=300000 -> HS%=12%
    ]
    res_rof = evaluate_delta(rof_snaps[0], rof_snaps, mode="APPEAL_WATCH", target_min_hours=15.0, target_min_days=14)
    assert "HIGH_ROF_LOW_HS_RATE" in res_rof["flags"]
    assert res_rof["traffic_light"] == "YELLOW"

    # 4. 168h 全域事件滑動視窗：6 天內貢獻 >50% ΔHS（佔時 <=45%），其餘 >=10h 正常 -> 規則 2 邊界紅燈降 YELLOW
    ge_snaps = [
        _make_snap(1, 0, 100.0, 10000, 100000, 5000),
        _make_snap(2, 2, 103.0, 15400, 118000, 5600),   # 黃金子彈前 3 天：+3h, +5400 HS
        _make_snap(3, 5, 106.0, 21000, 136000, 6200),   # 黃金子彈後 3 天：合計 6 天(<=168h), +6h (30%), +11000 HS (61%)
        _make_snap(4, 8, 110.0, 23000, 146000, 6600),   # 平常日：+4h, +2000 HS
        _make_snap(5, 12, 115.0, 25500, 158000, 7100),  # 平常日：+5h, +2500 HS
        _make_snap(6, 16, 120.0, 28000, 168000, 7600),  # 總計 ΔPT=20h, ΔHS=18000 -> 900/h, ΔHits=68000 -> 26.47% (命中 Rule 2)
    ]
    res_ge = evaluate_delta(ge_snaps[0], ge_snaps, mode="APPEAL_WATCH", target_min_hours=15.0, target_min_days=14)
    assert "POSSIBLE_GLOBAL_EVENT_SPIKE" in res_ge["flags"]
    assert "RULE_2_MICRO_AIMBOT" in res_ge["triggered_rules"]
    assert "SINGLE_SLICE_EXTREME_SPIKE" not in res_ge["flags"]
    assert res_ge["traffic_light"] == "YELLOW"


def test_spotcheck_single_slice_red_no_5day_wait():
    """模式 A (WHITELIST_SPOTCHECK)：1 個切片 (>=10h) 命中紅燈立即判 RED，不需等待 5 個活躍日。"""
    t0 = _make_snap(1, 0, 500.0, 100000, 800000, 50000, source_type="t0_lock")
    t1 = _make_snap(2, 20, 512.0, 120000, 860000, 54000, source_type="spot_check")  # ΔPT=12h, ΔHS/h=1666.7, ΔHS%=33.3%
    res = evaluate_delta(t0, [t0, t1], mode="WHITELIST_SPOTCHECK", spotcheck_min_delta_hours=10.0)
    assert res["traffic_light"] == "RED"
    assert "RULE_1_HIGH_FREQ_HARD_RED" in res["triggered_rules"]
    assert res["should_advance_t0"] is False


@pytest.mark.asyncio
async def test_db_trigger_public_isolation_and_early_approve_coalesce(tmp_path):
    """驗證防誤刪 Trigger、get_public_snapshots() 嚴格隔離，以及提前核准白名單 COALESCE 防空值炸庫。"""
    db = CacheDB(db_path=str(tmp_path / "test.db"))
    await db.init_db()

    p0 = PlayerStats(
        username="ZeroAgent",
        profile_id="pid-zero-001",
        platform=Platform.UPLAY,
        total_playtime_hours=100.0,
        headshot_hits=20000,
        weapon_hits=200000,
        npc_kills=15000,
        items_looted=5000,
    )
    # 寫入 passive_24h 與 t0_lock 快照
    passive_id = await db.insert_player_snapshot(p0, source_type="passive_24h")
    tgt = await db.create_monitored_target_atomic(player=p0, mode="SILENT_OBSERVE", enrolled_by="owner")
    assert tgt["t0_snapshot_id"] == tgt["last_snapshot_id"]
    t0_id = tgt["t0_snapshot_id"]

    # 1. Trigger 阻止刪除受保護快照 (t0_lock)，但允許刪除 passive_24h
    async with aiosqlite.connect(str(tmp_path / "test.db")) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="Cannot delete protected audit snapshot"):
            await conn.execute("DELETE FROM player_snapshots WHERE id = ?", (t0_id,))
        await conn.execute("DELETE FROM player_snapshots WHERE id = ?", (passive_id,))
        await conn.commit()

    # 2. get_public_snapshots() 絕不回傳 t0_lock / appeal_poll / spot_check
    p1 = p0.model_copy(update={"total_playtime_hours": 115.0, "headshot_hits": 23000, "weapon_hits": 230000})
    await db.insert_player_snapshot(p1, source_type="appeal_poll")
    await db.insert_player_snapshot(p1, source_type="spot_check")
    public_snaps = await db.get_public_snapshots("pid-zero-001")
    assert public_snaps == []

    # 3. 提前核准白名單（尚未有任何後續輪詢，last_snapshot_id == t0_snapshot_id）：COALESCE 正常運作且轉為 WHITELIST_SPOTCHECK + ACTIVE
    approved = await db.decide_approve_whitelist(
        target_id=tgt["target_id"],
        actor="key:owner",
        signature_name="站長",
        admin_note="提前核准測試",
    )
    assert approved is not None
    assert approved["mode"] == "WHITELIST_SPOTCHECK"
    assert approved["status"] == "ACTIVE"
    assert approved["t0_snapshot_id"] == t0_id
    assert approved["traffic_light"] == "PENDING"
    assert approved["last_delta_json"] == "{}"
    assert await db.is_profile_verified_clean("pid-zero-001") is True

    # 4. extend_watch 與 reject_appeal 狀態機
    extended = await db.decide_extend_watch(tgt["target_id"], extra_hours=10.0, extra_days=7)
    assert extended["extended_count"] == 1
    assert extended["status"] == "ACTIVE"
    assert extended["traffic_light"] == "PENDING"

    rejected = await db.decide_reject_appeal(tgt["target_id"], cooldown_days=30)
    assert rejected["status"] == "REJECTED"
    assert rejected["cooldown_until"] is not None


@pytest.mark.asyncio
async def test_bg_poller_404_pause_stale_postpone_and_spotcheck_flow(monkeypatch, tmp_path):
    """驗證 bg_poller：404 連錯 3 次自動 PAUSED、stale poll 不寫快照、抽檢紅燈標 NEEDS_REVIEW 不撤銷白名單、清白推進 t0。"""
    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-bg-test")
    await db.init_db()

    p0 = PlayerStats(
        username="GhostAgent",
        profile_id="pid-ghost-404",
        platform=Platform.UPLAY,
        total_playtime_hours=100.0,
        headshot_hits=10000,
        weapon_hits=100000,
        npc_kills=8000,
    )
    tgt_404 = await db.create_monitored_target_atomic(player=p0, mode="SILENT_OBSERVE", enrolled_by="owner")

    async def fake_404(username, platform=Platform.UPLAY, profile_id=None):
        raise PlayerNotFoundError("404 not found")

    paused_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(client, "fetch_player_stats_silent", fake_404)
    monkeypatch.setattr(get_owner_alert_notifier(), "notify_monitor_target_paused", paused_mock)

    t_base = datetime(2026, 2, 1, 0, 0, 0, tzinfo=timezone.utc)
    r1 = await poll_single_target(client, tgt_404, now_dt=t_base)
    assert r1["status"] == "ACTIVE" and r1["consecutive_errors"] == 1
    r2 = await poll_single_target(client, await db.get_monitored_target(tgt_404["target_id"]), now_dt=t_base + timedelta(hours=7))
    assert r2["status"] == "ACTIVE" and r2["consecutive_errors"] == 2
    r3 = await poll_single_target(client, await db.get_monitored_target(tgt_404["target_id"]), now_dt=t_base + timedelta(hours=20))
    assert r3["status"] == "PAUSED" and r3["consecutive_errors"] == 3 and r3["newly_paused"] is True
    assert paused_mock.await_count == 1

    # 測試 Stale Poll（ΔPlaytime == 0 不寫快照）與抽檢紅燈 / 清白推進
    p_wl = PlayerStats(
        username="CleanWhitelistAgent",
        profile_id="pid-wl-001",
        platform=Platform.UPLAY,
        total_playtime_hours=300.0,
        headshot_hits=60000,
        weapon_hits=600000,
        npc_kills=40000,
        items_looted=20000,
    )
    tgt_wl = await db.create_monitored_target_atomic(player=p_wl, mode="APPEAL_WATCH", enrolled_by="owner")
    tgt_wl = await db.decide_approve_whitelist(tgt_wl["target_id"], actor="key:owner", signature_name="站長")
    old_t0_id = tgt_wl["t0_snapshot_id"]

    # A. Stale poll -> 不寫快照
    monkeypatch.setattr(client, "fetch_player_stats_silent", AsyncMock(return_value=p_wl))
    r_stale = await poll_single_target(client, tgt_wl, now_dt=t_base)
    assert r_stale["action"] == "stale_postponed"
    snaps_after_stale = await db.get_snapshots_for_monitoring("pid-wl-001", old_t0_id)
    assert len(snaps_after_stale) == 1

    # B. 清白抽檢 (>=10h 正常數據) -> 推進 t0_snapshot_id 並重設髒狀態
    p_wl_clean = p_wl.model_copy(update={
        "total_playtime_hours": 312.0,
        "headshot_hits": 63000,
        "weapon_hits": 630000,
        "npc_kills": 41200,
    })
    monkeypatch.setattr(client, "fetch_player_stats_silent", AsyncMock(return_value=p_wl_clean))
    r_clean = await poll_single_target(client, await db.get_monitored_target(tgt_wl["target_id"]), now_dt=t_base + timedelta(days=20))
    assert r_clean["action"] == "polled"
    assert r_clean["advanced_t0"] is True
    after_clean = await db.get_monitored_target(tgt_wl["target_id"])
    assert after_clean["t0_snapshot_id"] == r_clean["new_snapshot_id"]
    assert after_clean["t0_snapshot_id"] > old_t0_id
    assert after_clean["traffic_light"] == "PENDING"
    assert after_clean["status"] == "ACTIVE"

    # C. 抽檢命中紅燈 (>=10h 極端爆頭) -> NEEDS_REVIEW + 發私密通知，絕不自動撤銷白名單
    p_wl_red = p_wl_clean.model_copy(update={
        "total_playtime_hours": 324.0,
        "headshot_hits": 90000,  # +27000 HS in 12h = 2250/h (Rule 0)
        "weapon_hits": 700000,
        "npc_kills": 46000,
    })
    review_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(client, "fetch_player_stats_silent", AsyncMock(return_value=p_wl_red))
    monkeypatch.setattr(get_owner_alert_notifier(), "notify_spotcheck_review_needed", review_mock)
    r_red = await poll_single_target(client, after_clean, now_dt=t_base + timedelta(days=40))
    assert r_red["traffic_light"] == "RED"
    assert r_red["status"] == "NEEDS_REVIEW"
    assert review_mock.await_count == 1
    assert await db.is_profile_verified_clean("pid-wl-001") is True  # 絕不自動撤銷白名單！


@pytest.mark.asyncio
async def test_silent_provider_skips_cache_and_profile_lookup(monkeypatch, tmp_path):
    """驗證 write_cache=False 絕不寫入 player_cache，且 known_profile_id 僅呼叫 _fetch_stats_data 一次。"""
    db = CacheDB(db_path=str(tmp_path / "silent.db"))
    await db.init_db()
    prov = UbiServicesProvider(cache_db=db, channel_name="acc_1_jp")

    fetch_profile_mock = AsyncMock(side_effect=AssertionError("_fetch_profile should NOT be called"))
    fetch_stats_mock = AsyncMock(return_value=({"timeplayed": 360000, "headshots": 5000, "shotsHit": 50000}, {}))
    monkeypatch.setattr(prov, "get_valid_session", AsyncMock(return_value=("tkt", "sid", "aid")))
    monkeypatch.setattr(prov, "_fetch_profile", fetch_profile_mock)
    monkeypatch.setattr(prov, "_fetch_stats_data", fetch_stats_mock)

    stats = await prov.get_player_stats(
        username="SilentAgent",
        platform=Platform.UPLAY,
        force_refresh=True,
        write_cache=False,
        known_profile_id="pid-known-123",
    )
    assert stats.profile_id == "pid-known-123"
    assert fetch_stats_mock.await_count == 1
    assert fetch_profile_mock.await_count == 0
    assert await db.get_cached_player("SilentAgent", Platform.UPLAY, allow_stale=True) is None


def test_internal_admin_token_proxy_guard_rbac_and_bugfixes(monkeypatch, tmp_path):
    """驗證反代標頭拒收 X-Internal-Admin-Token、RBAC 隱藏 SILENT_OBSERVE、舊撤銷同步關抽檢、以及既有 Bug 修復。"""
    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-sec-1")
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "loopback-cli-secret-999")
    monkeypatch.setenv("TEST_REVIEW_KEY", "reviewer-sec-1")
    monkeypatch.setenv("TEST_REVIEW_KEY_ROLE", "reviewer")
    monkeypatch.setenv("BOT_API_KEYS", "anna:bot-sec-1")

    # 1. 驗證 alerts.py L147 COLOR_OUTAGE 修復
    embed = build_channel_paused_embed("acc_1_jp", 2, "test reason")
    assert embed["color"] == COLOR_CREDENTIAL_ALERT

    sample_stats = PlayerStats(
        username="TargetZero",
        profile_id="pid-target-zero",
        platform=Platform.UPLAY,
        total_playtime_hours=250.0,
        headshot_hits=80000,
        weapon_hits=500000,
        npc_kills=30000,
    )
    monkeypatch.setattr(client, "fetch_player_stats_silent", AsyncMock(return_value=sample_stats))

    with TestClient(app, client=("127.0.0.1", 50000)) as tc:
        # 2. 帶反代標頭時拒收 X-Internal-Admin-Token (403)
        for bad_hdr in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
            r_proxy = tc.post(
                "/api/admin/monitoring/targets",
                json={"username": "TargetZero", "platform": "uplay", "mode": "SILENT_OBSERVE"},
                headers={"X-Internal-Admin-Token": "loopback-cli-secret-999", bad_hdr: "203.0.113.5"},
            )
            assert r_proxy.status_code == 403

        # 3. Bot Key 存取 /api/admin/monitoring/* 一律 403
        assert tc.get("/api/admin/monitoring/targets", headers={"X-Bot-Api-Key": "bot-sec-1"}).status_code == 403

        # 4. 本機直連無反代標頭 + 正確 X-Internal-Admin-Token -> 200 鎖定 T0
        r_ok = tc.post(
            "/api/admin/monitoring/targets",
            json={"username": "TargetZero", "platform": "uplay", "mode": "SILENT_OBSERVE", "admin_note": "zero sample"},
            headers={"X-Internal-Admin-Token": "loopback-cli-secret-999"},
        )
        assert r_ok.status_code == 200
        tid = r_ok.json()["target"]["target_id"]

        # 5. 重複鎖定同一目標 -> 409 (非 500)
        r_dup = tc.post(
            "/api/admin/monitoring/targets",
            json={"username": "TargetZero", "platform": "uplay", "mode": "SILENT_OBSERVE"},
            headers={"X-Internal-Admin-Token": "loopback-cli-secret-999"},
        )
        assert r_dup.status_code == 409

        # 6. reviewer 看不到 SILENT_OBSERVE 且直連 snapshots / decision 皆 403
        rev_hdr = {"X-Admin-Key": "reviewer-sec-1"}
        r_rev_list = tc.get("/api/admin/monitoring/targets", headers=rev_hdr)
        assert r_rev_list.status_code == 200
        assert r_rev_list.json()["targets"] == []
        assert tc.get("/api/admin/monitoring/targets?mode=SILENT_OBSERVE", headers=rev_hdr).status_code == 403
        assert tc.get(f"/api/admin/monitoring/targets/{tid}/snapshots", headers=rev_hdr).status_code == 403
        assert tc.post(
            f"/api/admin/monitoring/targets/{tid}/decision",
            json={"action": "approve_whitelist"},
            headers=rev_hdr,
        ).status_code == 403

        # 7. owner 核准白名單 -> 透過舊 DELETE /api/admin/verified/{pid} 撤銷 -> 同步關閉 WHITELIST_SPOTCHECK
        own_hdr = {"X-Admin-Key": "owner-sec-1"}
        r_app = tc.post(
            f"/api/admin/monitoring/targets/{tid}/decision",
            json={"action": "approve_whitelist", "admin_note": "人工核准"},
            headers=own_hdr,
        )
        assert r_app.status_code == 200
        assert r_app.json()["target"]["mode"] == "WHITELIST_SPOTCHECK"
        assert r_app.json()["target"]["status"] == "ACTIVE"

        r_del = tc.delete("/api/admin/verified/pid-target-zero", headers=own_hdr)
        assert r_del.status_code == 200
        r_check = tc.get(f"/api/admin/monitoring/targets/{tid}/snapshots", headers=own_hdr)
        assert r_check.status_code == 200
        assert r_check.json()["target"]["status"] == "REJECTED"

        # 8. 驗證 web/routes.py L2835 & L2989 修復：對白名單申訴單執行 triage 與 reject 不再拋 AttributeError
        import asyncio
        from src.core.discord_auth import DISCORD_SESSION_COOKIE_NAME, sign_payload

        monkeypatch.setenv("SESSION_SECRET", "phase1-bugfix-sec")

        async def _bind_bugcheck():
            await db.upsert_discord_user(
                discord_user_id="dc-bugcheck", username="bugcheck", global_name="BugCheck", avatar="", guild_id="", guild_nickname=""
            )
            await db.complete_claim_profile(
                ubi_profile_id="pid-bugcheck", ubi_username="AppealBugCheck", platform="uplay", discord_user_id="dc-bugcheck", guild_id=""
            )

        asyncio.run(_bind_bugcheck())
        tc.cookies.set(DISCORD_SESSION_COOKIE_NAME, sign_payload({"uid": "dc-bugcheck", "gid": ""}, ttl_seconds=3600))
        r_rep = tc.post(
            "/api/reports",
            json={
                "target_username": "AppealBugCheck",
                "platform": "uplay",
                "category": "核查結果申覆／白名單申請",
                "description": "測試申訴單初審與駁回",
                "evidence_urls": [],
            },
        )
        assert r_rep.status_code == 200
        rep_id = r_rep.json()["report_id"]
        assert tc.post(
            f"/api/admin/reports/{rep_id}/triage",
            json={"triage_note": "初審備註測試"},
            headers=own_hdr,
        ).status_code == 200
        assert tc.post(
            f"/api/admin/reports/{rep_id}/reject",
            json={"admin_note": "駁回測試"},
            headers=own_hdr,
        ).status_code == 200


def test_admin_reports_phase2_ui_taipei_time_and_delta_monitor_tab(monkeypatch, tmp_path):
    """驗證 Phase 2 後台頁面：formatTaipeiTime 全頁覆蓋、無舊版 toLocaleString、警示橫幅與監測分頁元素齊全。"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-phase2-ui")
    with TestClient(app) as tc:
        assert tc.post("/api/admin/login", json={"admin_key": "owner-phase2-ui"}).status_code == 200
        resp = tc.get("/admin/reports")
        assert resp.status_code == 200
        html = resp.text

        # 1. 安全版 formatTaipeiTime() 存在，且既有 8 處舊版 toLocaleString('zh-TW', {hour12:false}) 已全數清除
        assert "function formatTaipeiTime(raw)" in html
        assert "Number.isNaN(d.getTime())" in html
        assert "(UTC+8)" in html
        assert "toLocaleString('zh-TW', {hour12:false})" not in html

        # 2. 置頂警示橫幅與監測分頁元素齊全
        assert 'id="spotcheck-alert-banner"' in html
        assert 'id="tab-btn-delta-monitor"' in html
        assert 'id="tab-panel-delta-monitor"' in html
        assert 'id="dm-enroll-form"' in html
        assert "prior_t0_snapshot" in html
        assert "approve_whitelist" in html
        assert "extend_watch" in html
        assert "reject_appeal" in html
        assert "revoke_whitelist" in html
        assert "確認清白並恢復抽檢" in html
        assert "t.status === 'NEEDS_REVIEW' || t.status === 'PAUSED'" in html


@pytest.mark.asyncio
async def test_direct_stats_only_404_5xx_timeout_raises_and_no_zero_snapshot(monkeypatch, tmp_path):
    """回歸測試 [P0]：direct_stats_only 遇 404/5xx/逾時必拋錯，不回全零 PlayerStats、不汙染快照，且 3 次 404 觸發 PAUSED。"""
    import httpx
    from src.providers.ubi_provider import PlayerNotFoundError, UbisoftAPIError, UbiServicesProvider

    db = CacheDB(str(tmp_path / "direct_stats_err.db"))
    await db.init_db()

    prov = UbiServicesProvider(cache_db=db, channel_name="acc_1_jp")
    monkeypatch.setattr(prov, "get_valid_session", AsyncMock(return_value=("tkt", "sid", "app")))
    monkeypatch.setattr(prov, "_throttle", AsyncMock(return_value=None))

    class _FakeResp:
        def __init__(self, code: int, text: str = ""):
            self.status_code = code
            self.text = text

        def json(self):
            return {}

    # 1. HTTP 404 -> PlayerNotFoundError（不回全零 PlayerStats）
    monkeypatch.setattr(prov.client, "get", AsyncMock(return_value=_FakeResp(404, "not found")))
    with pytest.raises(PlayerNotFoundError):
        await prov.get_player_stats(
            "GhostAgent",
            Platform.UPLAY,
            force_refresh=True,
            write_cache=False,
            known_profile_id="pid-ghost-404",
        )

    # 2. HTTP 503 -> UbisoftAPIError
    monkeypatch.setattr(prov.client, "get", AsyncMock(return_value=_FakeResp(503, "unavailable")))
    with pytest.raises(UbisoftAPIError):
        await prov.get_player_stats(
            "GhostAgent",
            Platform.UPLAY,
            force_refresh=True,
            write_cache=False,
            known_profile_id="pid-ghost-503",
        )

    # 3. httpx.ReadTimeout -> UbisoftAPIError
    monkeypatch.setattr(prov.client, "get", AsyncMock(side_effect=httpx.ReadTimeout("timeout")))
    with pytest.raises(UbisoftAPIError):
        await prov.get_player_stats(
            "GhostAgent",
            Platform.UPLAY,
            force_refresh=True,
            write_cache=False,
            known_profile_id="pid-ghost-timeout",
        )

    # 4. 串接 bg_poller：連 3 次 404 -> 自動 PAUSED，且不會寫入假零快照或誤標 ROLLBACK_ANOMALY
    from types import SimpleNamespace

    monkeypatch.setattr(prov.client, "get", AsyncMock(return_value=_FakeResp(404, "not found")))
    p0 = PlayerStats(
        profile_id="pid-ghost-404",
        username="GhostAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=200.0,
        headshot_hits=40000,
        weapon_hits=400000,
        npc_kills=25000,
    )
    t0_dt = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    tgt = await db.create_monitored_target_atomic(p0, mode="SILENT_OBSERVE", captured_at=t0_dt)

    async def _silent_call(username, platform, profile_id=None):
        return await prov.get_player_stats(
            username=username,
            platform=platform,
            force_refresh=True,
            write_cache=False,
            known_profile_id=profile_id,
        )

    fake_client = SimpleNamespace(
        cache_db=db,
        fetch_player_stats_silent=AsyncMock(side_effect=_silent_call),
    )

    for idx in range(1, 4):
        cur_tgt = await db.get_monitored_target(tgt["target_id"])
        res = await poll_single_target(fake_client, cur_tgt, now_dt=t0_dt + timedelta(hours=24 * idx))
        assert res["action"] == "error"
        assert res["is_404"] is True
        assert res["consecutive_errors"] == idx

    final_tgt = await db.get_monitored_target(tgt["target_id"])
    assert final_tgt["status"] == "PAUSED"
    assert final_tgt["traffic_light"] == "PENDING"
    snaps = await db.get_snapshots_for_monitoring("pid-ghost-404", tgt["t0_snapshot_id"])
    assert len(snaps) == 1  # 僅有原始 t0_lock，無任何假零快照
    await prov.close()


@pytest.mark.asyncio
async def test_legacy_approve_report_overwriting_whitelist_closes_spotcheck(monkeypatch, tmp_path):
    """回歸測試 [P2]：透過舊舉報核准端點將白名單改標為作弊者時，應同步關閉進行中的 WHITELIST_SPOTCHECK。"""
    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-legacy-sync")
    await db.init_db()

    p = PlayerStats(
        profile_id="pid-wl-overwrite",
        username="FormerWhiteAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=300.0,
        headshot_hits=60000,
        weapon_hits=600000,
        npc_kills=35000,
    )
    tgt = await db.create_monitored_target_atomic(p, mode="APPEAL_WATCH")
    approved = await db.decide_approve_whitelist(
        target_id=tgt["target_id"], actor="key:owner", signature_name="Owner"
    )
    assert approved["mode"] == "WHITELIST_SPOTCHECK"
    assert approved["status"] == "ACTIVE"

    rep = await db.create_community_report(
        target_username="FormerWhiteAgent",
        platform="uplay",
        profile_id="pid-wl-overwrite",
        category="實戰外掛（自瞄／改射速／透視）",
        evidence_urls=["https://example.com/clip1"],
        description="實戰錄影異常",
        reporter_note="",
        reporter_ip_hash="hash-1",
    )

    with TestClient(app) as tc:
        r = tc.post(
            f"/api/admin/reports/{rep['id']}/approve",
            json={
                "record_type": "confirmed_cheater",
                "profile_id": "pid-wl-overwrite",
                "summary": "改標為確認外掛",
            },
            headers={"X-Admin-Key": "owner-legacy-sync"},
        )
        assert r.status_code == 200

    after_tgt = await db.get_monitored_target(tgt["target_id"])
    assert after_tgt["status"] == "REJECTED"


