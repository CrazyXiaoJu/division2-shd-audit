"""
單元測試：管理員操作稽核日誌 (RBAC)、同目標多筆舉報自動合併佐證、歷史快照區間增量與近期暴衝警示
"""

import asyncio
from datetime import datetime, timezone, timedelta
import pytest
from starlette.testclient import TestClient

from src.models import Platform, PlayerStats
from src.storage.cache_db import CacheDB
from tests.test_community_reports import _setup_test_env
from web.app import app


def test_audit_logs_rbac_and_grouped_report_merge(monkeypatch, tmp_path):
    """驗證 senior_admin 可讀稽核日誌而 reviewer 被拒 (403)，以及同目標多筆舉報核准自動合併佐證"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="adv-owner-key")

    with (
        TestClient(app) as tc_owner,
        TestClient(app) as tc_senior,
        TestClient(app) as tc_rev,
        TestClient(app) as tc_tri,
    ):
        assert tc_owner.post("/api/admin/login", json={"admin_key": "adv-owner-key"}).status_code == 200

        k_senior = tc_owner.post(
            "/api/admin/keys",
            json={"label": "高階TiM", "signature_name": "TiM", "role": "senior_admin"},
        )
        k_rev = tc_owner.post(
            "/api/admin/keys",
            json={"label": "協審A", "signature_name": "協審A", "role": "reviewer"},
        )
        k_tri = tc_owner.post(
            "/api/admin/keys",
            json={"label": "觀察員B", "signature_name": "觀察員B", "role": "triage_viewer"},
        )
        assert tc_senior.post("/api/admin/login", json={"admin_key": k_senior.json()["raw_key"]}).status_code == 200
        assert tc_rev.post("/api/admin/login", json={"admin_key": k_rev.json()["raw_key"]}).status_code == 200
        assert tc_tri.post("/api/admin/login", json={"admin_key": k_tri.json()["raw_key"]}).status_code == 200

        # 1. 權限邊界：owner 與 senior_admin 可讀取 /api/admin/audit-logs；reviewer 與 triage_viewer 403
        assert tc_owner.get("/api/admin/audit-logs").status_code == 200
        assert tc_senior.get("/api/admin/audit-logs").status_code == 200
        assert tc_rev.get("/api/admin/audit-logs").status_code == 403
        assert tc_tri.get("/api/admin/audit-logs").status_code == 403

        # 2. 兩位訪客舉報同一位目標 (大小寫不同) 並附上部分重疊與不同的佐證連結
        r1 = tc_owner.post(
            "/api/reports",
            json={
                "target_username": "SameTarget_X",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_urls": ["https://imgur.com/a/ev1", "https://youtu.be/ev2"],
                "description": "第一筆舉報：暗區瞬殺",
            },
            headers={"X-Real-IP": "198.51.100.201"},
        )
        r2 = tc_owner.post(
            "/api/reports",
            json={
                "target_username": "sametarget_x",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_urls": ["https://youtu.be/ev2", "https://imgur.com/a/ev3"],
                "description": "第二筆舉報：衝突戰隔牆鎖頭",
            },
            headers={"X-Real-IP": "198.51.100.202"},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        rep1_id = r1.json()["report_id"]
        rep2_id = r2.json()["report_id"]

        # 3. senior_admin 核准其中一筆 -> 自動合併同目標 2 筆舉報、3 個去重佐證網址並將兩筆都標為 approved
        ap = tc_senior.post(
            f"/api/admin/reports/{rep1_id}/approve",
            json={
                "record_type": "confirmed_cheater",
                "profile_id": "merge-uuid-9999",
                "summary": "合併兩筆實戰錄影確認外掛",
            },
        )
        assert ap.status_code == 200
        ap_data = ap.json()
        assert ap_data["merged_count"] == 2
        assert set(ap_data["merged_report_ids"]) == {rep1_id, rep2_id}
        merged_urls = ap_data["verified_record"]["evidence_urls"]
        assert set(merged_urls) == {
            "https://imgur.com/a/ev1",
            "https://youtu.be/ev2",
            "https://imgur.com/a/ev3",
        }

        # 兩筆舉報皆應已轉為 approved（pending_count == 0）
        rep_list = tc_senior.get("/api/admin/reports").json()
        assert rep_list["pending_count"] == 0

        # 4. 驗證操作稽核日誌有記錄 approve_report 與 create_key，且支援篩選
        logs_senior = tc_senior.get("/api/admin/audit-logs?action=approve_report&actor_signature=TiM").json()
        assert logs_senior["count"] >= 1
        assert logs_senior["logs"][0]["actor_signature"] == "TiM"
        assert logs_senior["logs"][0]["actor_role"] == "senior_admin"
        assert logs_senior["logs"][0]["target_profile_id"] == "merge-uuid-9999"


@pytest.mark.asyncio
async def test_snapshot_delta_recent_spike_and_24h_throttle(tmp_path):
    """驗證 player_snapshots 24 小時節流、區間增量計算與老號近期暴衝警示（不竄改全生涯總分）"""
    db = CacheDB(db_path=str(tmp_path / "snap_delta.db"))
    await db.init_db()
    pid = "veteran-uuid-8888"

    # 1. 測試 24 小時節流：同日連續寫入兩次 set_cached_player 只會新增 1 筆快照
    p_now_a = PlayerStats(
        username="VeteranAgent",
        profile_id=pid,
        platform=Platform.UPLAY,
        total_playtime_hours=1010.0,
        headshot_hits=315000,   # 全生涯 311.9/hr（完全低於 500 正常線）
        weapon_hits=2000000,
        npc_kills=155000,
    )
    await db.set_cached_player(p_now_a)
    await db.set_cached_player(p_now_a)
    snaps = await db.get_recent_snapshots(pid, limit=10)
    assert len(snaps) == 1

    # 2. 補寫一筆 10 天前的基準快照（1000.0h, 300,000 爆頭, 150,000 NPC 擊殺）
    #    => 近 10 天新增 10.0h、+15,000 爆頭（區間 1,500.0/hr >= 1,000）且全生涯仍 < 1,000/hr
    p_old = PlayerStats(
        username="VeteranAgent",
        profile_id=pid,
        platform=Platform.UPLAY,
        total_playtime_hours=1000.0,
        headshot_hits=300000,
        weapon_hits=1950000,
        npc_kills=150000,
    )
    await db.insert_player_snapshot(p_old, captured_at=datetime.now(timezone.utc) - timedelta(days=10))

    delta = await db.compute_snapshot_delta(pid, current_player=p_now_a)
    assert delta is not None
    assert delta["delta_playtime_hours"] == 10.0
    assert delta["delta_headshots_per_hour"] == 1500.0
    assert delta["delta_npc_kills_per_hour"] == 500.0
    assert delta["is_short_interval"] is False
    assert delta["short_interval_note"] == ""
    assert delta["is_recent_spike"] is True
    assert "[近期暴衝警示]" in delta["spike_warning"]
    assert "1,500.0 次/小時" in delta["spike_warning"]


@pytest.mark.asyncio
async def test_snapshot_delta_short_interval_suppresses_spike_warning(tmp_path):
    """驗證區間新增時數未滿 2.0 小時（如 30 分鐘速刷）不觸發橘色警示，改為中性顯示並附短期波動提示"""
    db = CacheDB(db_path=str(tmp_path / "snap_short.db"))
    await db.init_db()
    pid = "short-burst-uuid-7777"

    p_old = PlayerStats(
        username="HeadhunterSpeedrun",
        profile_id=pid,
        platform=Platform.UPLAY,
        total_playtime_hours=500.0,
        headshot_hits=150000,   # 全生涯 300/hr
        weapon_hits=1000000,
        npc_kills=80000,
    )
    p_now = PlayerStats(
        username="HeadhunterSpeedrun",
        profile_id=pid,
        platform=Platform.UPLAY,
        total_playtime_hours=500.5,  # 僅新增 0.5 小時 (30 分鐘)
        headshot_hits=151000,        # +1,000 爆頭 => 換算 2,000/hr（短期速刷波動）
        weapon_hits=1001500,
        npc_kills=80300,
    )
    await db.insert_player_snapshot(p_old, captured_at=datetime.now(timezone.utc) - timedelta(days=2))
    await db.insert_player_snapshot(p_now, captured_at=datetime.now(timezone.utc))

    delta = await db.compute_snapshot_delta(pid, current_player=p_now)
    assert delta is not None
    assert delta["delta_playtime_hours"] == 0.5
    assert delta["delta_headshots_per_hour"] == 2000.0
    assert delta["delta_npc_kills_per_hour"] == 600.0
    assert delta["is_short_interval"] is True
    assert delta["is_recent_spike"] is False
    assert delta["spike_warning"] == ""
    assert delta["short_interval_note"] == "區間新增時數未滿 2 小時，短期波動較大僅供參考"


@pytest.mark.asyncio
async def test_cross_platform_space_ids_and_cache_isolation(tmp_path):
    """驗證 PC/PSN/XBL spaceId 對應、跨平台同名快取隔離，以及 0 時數不寫入快照與 PR 母體"""
    from src.providers.ubi_config import get_space_id_for_platform
    from src.core.benchmarks import PopulationBenchmarkCache

    assert get_space_id_for_platform("uplay") == "60859c37-949d-49e2-8fc8-6d8dc40f1a9e"
    assert get_space_id_for_platform("psn") == "8aecdffb-6372-48b6-a684-8085a288069f"
    assert get_space_id_for_platform("xbl") == "902e9524-f2bb-4039-8dc5-a36f7d261987"

    db = CacheDB(db_path=str(tmp_path / "cross_plat.db"))
    await db.init_db()

    p_pc = PlayerStats(
        username="CrossAgent",
        profile_id="pc-uuid-0001",
        platform=Platform.UPLAY,
        total_playtime_hours=0.0,
        npc_kills=0,
        weapon_hits=0,
    )
    p_psn = PlayerStats(
        username="CrossAgent",
        profile_id="psn-uuid-0002",
        platform=Platform.PSN,
        total_playtime_hours=250.0,
        npc_kills=30000,
        weapon_hits=500000,
        headshot_hits=40000,
    )
    await db.set_cached_player(p_pc)
    await db.set_cached_player(p_psn)

    # 同名玩家在 uplay 與 psn 快取互不覆蓋
    cached_pc = await db.get_cached_player("CrossAgent", Platform.UPLAY)
    cached_psn = await db.get_cached_player("CrossAgent", Platform.PSN)
    assert cached_pc is not None and cached_pc[0].profile_id == "pc-uuid-0001"
    assert cached_pc[0].total_playtime_hours == 0.0
    assert cached_psn is not None and cached_psn[0].profile_id == "psn-uuid-0002"
    assert cached_psn[0].total_playtime_hours == 250.0

    # 0 時數帳號不寫入 player_snapshots，且不納入正常玩家母體 PR 統計
    assert len(await db.get_recent_snapshots("pc-uuid-0001")) == 0
    assert len(await db.get_recent_snapshots("psn-uuid-0002")) == 1
    pop = await PopulationBenchmarkCache().get_population_stats(db, force=True)
    assert pop["sample_size"] == 1
