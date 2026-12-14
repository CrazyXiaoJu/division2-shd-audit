"""
單元測試：外部 Discord Bot 專屬串接 API (/api/bot/player/{username}, /api/bot/reports)
涵蓋：X-Bot-Api-Key 驗證、權限嚴格隔離、快取／即時雙軌限流、舉報提交與重複目標歸併
"""

import pytest
from starlette.testclient import TestClient

from src.models import Platform, PlayerStats
from tests.test_community_reports import _setup_test_env
from web.app import app
import web.routes as web_routes


def _reset_bot_limiters():
    web_routes._bot_live_rate_limiter.reset()
    web_routes._bot_cache_rate_limiter.reset()
    web_routes._bot_report_rate_limiter.reset()


def test_bot_api_auth_and_strict_permission_isolation(monkeypatch, tmp_path):
    """驗證 X-Bot-Api-Key 驗證與嚴格權限隔離（禁止存取任何 /api/admin/* 或 /api/weights）"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-secret-xyz")
    monkeypatch.setenv("BOT_API_KEYS", "anna:anna-super-secret-token-64hex")
    _reset_bot_limiters()

    with TestClient(app) as tc:
        # 1. 缺少或錯誤 Key -> 401
        assert tc.get("/api/bot/player/TestAgent").status_code == 401
        assert tc.get("/api/bot/player/TestAgent", headers={"X-Bot-Api-Key": "wrong-key"}).status_code == 401
        assert tc.post(
            "/api/bot/reports",
            json={"target_player": "A", "evidence_url": "https://youtu.be/1", "reason": "test"},
        ).status_code == 401

        # 2. Bot Key 嚴禁存取 /api/admin/* 與修改 /api/weights（即使放在 X-Admin-Key 或 X-Bot-Api-Key 皆 403）
        bot_hdrs = {
            "X-Bot-Api-Key": "anna-super-secret-token-64hex",
            "X-Admin-Key": "anna-super-secret-token-64hex",
        }
        assert tc.get("/api/admin/reports", headers=bot_hdrs).status_code == 403
        assert tc.get("/api/admin/keys", headers=bot_hdrs).status_code == 403
        assert tc.get("/api/admin/audit-logs", headers=bot_hdrs).status_code == 403
        assert tc.post("/api/weights", json={"yaml": "tracks: {}"}, headers=bot_hdrs).status_code == 403
        assert tc.post(
            "/api/admin/verified",
            json={"username": "X", "profile_id": "p1", "record_type": "verified_clean"},
            headers=bot_hdrs,
        ).status_code == 403


def test_bot_player_query_and_rate_limits(monkeypatch, tmp_path):
    """驗證 GET /api/bot/player/{username} 回傳結構、快取命中與 15/min 穿透限流"""
    client, _ = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-secret-bot")
    monkeypatch.setenv("BOT_API_KEYS", "anna:anna-live-secret-123")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.com")
    _reset_bot_limiters()

    pid = "bot-player-uuid-0001"

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return PlayerStats(
            username="AnnaTestAgent",
            profile_id=pid,
            platform=platform,
            total_playtime_hours=100.0,
            dz_playtime_sec=36000.0,  # 10.0h
            shd_level=40,
            headshot_hits=20000,
            weapon_hits=150000,
            npc_kills=25000,
        )

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)
    hdr = {"X-Bot-Api-Key": "anna-live-secret-123"}

    with TestClient(app) as tc:
        # 1. 查詢成功並檢查乾淨 JSON 結構與直達網址
        r = tc.get("/api/bot/player/AnnaTestAgent?platform=uplay", headers=hdr)
        assert r.status_code == 200
        data = r.json()
        assert data["source"] == "bot:anna"
        assert data["player"]["username"] == "AnnaTestAgent"
        assert data["player"]["pve_playtime_hours"] == 90.0
        assert data["player"]["dz_playtime_hours"] == 10.0
        assert data["risk"]["risk_level"] == "CLEAN"
        assert data["risk"]["risk_label_zh"] == "正常"
        assert len(data["risk"]["tracks"]) == 4
        assert data["verification"]["status"] == "none"
        assert data["report_url"] == "https://example.com/?player=AnnaTestAgent"

        # 2. 無效平台 -> 422
        assert tc.get("/api/bot/player/AnnaTestAgent?platform=switch", headers=hdr).status_code == 422

        # 3. 驗證穿透即時查詢 15/min 限流（第 1 次已消耗，再打 14 次皆 200，第 16 次回傳 429 + Retry-After）
        for _ in range(14):
            assert tc.get("/api/bot/player/AnnaTestAgent", headers=hdr).status_code == 200
        r_limit = tc.get("/api/bot/player/AnnaTestAgent", headers=hdr)
        assert r_limit.status_code == 429
        assert "Retry-After" in r_limit.headers


def test_bot_report_submission_merge_and_rate_limit(monkeypatch, tmp_path):
    """驗證 POST /api/bot/reports 建單、bot:anna 來源標記、重複目標歸併與 10/min 限流"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-secret-rep")
    monkeypatch.setenv("BOT_API_KEYS", "anna:anna-report-secret-456")
    _reset_bot_limiters()

    hdr = {"X-Bot-Api-Key": "anna-report-secret-456"}

    with TestClient(app) as tc:
        # 1. 無效佐證網址 -> 422
        bad_url = tc.post(
            "/api/bot/reports",
            headers=hdr,
            json={
                "target_player": "CheaterBotTarget",
                "evidence_url": "not-a-valid-url",
                "reason": "無效連結測試",
            },
        )
        assert bad_url.status_code == 422

        # 2. 第一筆正常舉報 -> status == "created", pending_group_count == 1
        r1 = tc.post(
            "/api/bot/reports",
            headers=hdr,
            json={
                "target_player": "CheaterBotTarget",
                "evidence_url": "https://youtu.be/botclip01",
                "reason": "暗區鎖頭瞬殺",
                "reporter_name": "DiscordMember01",
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["status"] == "created"
        assert d1["source"] == "bot:anna"
        assert d1["pending_group_count"] == 1

        # 3. 同目標第二筆舉報 -> status == "merged", pending_group_count == 2
        r2 = tc.post(
            "/api/bot/reports",
            headers=hdr,
            json={
                "target_player": "cheaterbottarget",
                "evidence_url": "https://imgur.com/a/botclip02",
                "reason": "第二次目擊穿牆",
                "reporter_name": "DiscordMember02",
            },
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["status"] == "merged"
        assert d2["pending_group_count"] == 2

        # 確認後台看到的舉報來源標記包含 [bot:anna] 且狀態為 pending
        assert tc.post("/api/admin/login", json={"admin_key": "owner-secret-rep"}).status_code == 200
        admin_reps = tc.get("/api/admin/reports").json()["reports"]
        assert len(admin_reps) == 2
        assert all(rep["status"] == "pending" for rep in admin_reps)
        assert any("[bot:anna] DiscordMember01" in rep["reporter_note"] for rep in admin_reps)

        # 4. 驗證每分鐘 10 筆舉報防洗版限流（前 3 次請求已消耗額度，再送 7 次成功，第 11 次 429）
        for i in range(7):
            ok_more = tc.post(
                "/api/bot/reports",
                headers=hdr,
                json={
                    "target_player": f"SpamTarget_{i}",
                    "evidence_url": f"https://youtu.be/clip_{i}",
                    "reason": "限流測試",
                },
            )
            assert ok_more.status_code == 200
        r_rl = tc.post(
            "/api/bot/reports",
            headers=hdr,
            json={
                "target_player": "SpamTarget_Over",
                "evidence_url": "https://youtu.be/clip_over",
                "reason": "應觸發 429",
            },
        )
        assert r_rl.status_code == 429
        assert "Retry-After" in r_rl.headers


@pytest.mark.asyncio
async def test_smart_auto_platform_detection_web_and_bot(monkeypatch, tmp_path):
    """驗證 platform=auto 智慧偵測（快取優先、空白鍵直查 Xbox、PC→PSN→Xbox 依序探測）與 /api/bot/ 預設 uplay 向下相容"""
    from src.core.ubi_client import PlayerNotFoundError
    from src.models import Platform, PlayerStats

    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="auto-plat-owner")
    await cache_db.init_db()
    _reset_bot_limiters()
    monkeypatch.setenv("BOT_API_KEYS", "testbot:bot-auto-secret-key")
    monkeypatch.setattr("web.routes.is_cloud_mode", lambda: True)

    calls = []

    async def fake_get_player_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        calls.append((username, platform.value))
        # 1. 含空白鍵 Xbox Gamertag
        if username == "Dark Stars 96" and platform == Platform.XBL:
            ps = PlayerStats(profile_id="xbl-dark-96", username="Dark Stars 96", platform=Platform.XBL, total_playtime_hours=120.5)
            await cache_db.set_cached_player(ps)
            return ps
        # 2. PSN 玩家（uplay 查無，psn 有實質時數）
        if username == "PsnAgent_01" and platform == Platform.PSN:
            ps = PlayerStats(profile_id="psn-agent-01", username="PsnAgent_01", platform=Platform.PSN, total_playtime_hours=88.0)
            await cache_db.set_cached_player(ps)
            return ps
        # 3. 一般 PC 玩家
        if username == "PcAgent_01" and platform == Platform.UPLAY:
            ps = PlayerStats(profile_id="pc-agent-01", username="PcAgent_01", platform=Platform.UPLAY, total_playtime_hours=210.0)
            await cache_db.set_cached_player(ps)
            return ps
        raise PlayerNotFoundError(f"not found on {platform.value}")

    monkeypatch.setattr(client, "get_player_stats", fake_get_player_stats)

    with TestClient(app) as tc:
        # A. 含空白 ID + platform=auto -> 直接只查 xbl，完全不浪費查 uplay / psn
        calls.clear()
        r_xbl = tc.post("/api/audit", json={"username": "Dark Stars 96", "platform": "auto"})
        assert r_xbl.status_code == 200
        assert r_xbl.json()["player"]["platform"] == "xbl"
        assert calls == [("Dark Stars 96", "xbl")]

        # B. PSN 玩家 + platform=auto -> uplay 404 後自動續查 psn 命中
        calls.clear()
        r_psn = tc.post("/api/audit", json={"username": "PsnAgent_01", "platform": "auto"})
        assert r_psn.status_code == 200
        assert r_psn.json()["player"]["platform"] == "psn"
        assert calls == [("PsnAgent_01", "uplay"), ("PsnAgent_01", "psn")]

        # C. 第二次查同一位 PSN 玩家（已在 SQLite 4h 快取）-> 先命中 psn 快取，不再重查 uplay！
        calls.clear()
        r_psn_cached = tc.post("/api/audit", json={"username": "PsnAgent_01", "platform": "auto"})
        assert r_psn_cached.status_code == 200
        assert r_psn_cached.json()["player"]["platform"] == "psn"
        assert calls == [("PsnAgent_01", "psn")]

        # D. /api/bot/player/{username} 未帶 platform 或空值時自動偵測跨平台（命中 psn）
        hdr = {"X-Bot-Api-Key": "bot-auto-secret-key"}
        calls.clear()
        r_bot_default = tc.get("/api/bot/player/PsnAgent_01", headers=hdr)
        assert r_bot_default.status_code == 200
        assert r_bot_default.json()["player"]["platform"] == "psn"
        assert "/api/card/psn/PsnAgent_01.png" in r_bot_default.json()["card_image_url"]
        assert "platform=psn" in r_bot_default.json()["report_url"]
        assert calls == [("PsnAgent_01", "psn")]

        calls.clear()
        r_bot_empty = tc.get("/api/bot/player/PsnAgent_01?platform=", headers=hdr)
        assert r_bot_empty.status_code == 200
        assert r_bot_empty.json()["player"]["platform"] == "psn"

        # E. /api/bot/player/{username}?platform=auto 正常支援並命中快取且不改動 JSON 欄位
        calls.clear()
        r_bot_auto = tc.get("/api/bot/player/Dark%20Stars%2096?platform=auto", headers=hdr)
        assert r_bot_auto.status_code == 200
        body = r_bot_auto.json()
        assert body["player"]["platform"] == "xbl"
        assert set(["source", "player", "risk", "verification", "playstyle_tags", "population_pr", "snapshot_delta", "cache", "report_url"]).issubset(body.keys())
        assert calls == [("Dark Stars 96", "xbl")]


@pytest.mark.asyncio
async def test_bot_api_timeline_summary_additive_and_zero_leakage(monkeypatch, tmp_path):
    """驗證 /api/bot/player/{username} 10+1 頂層欄位完全向下相容，timeline_summary 僅讀公開快照且零洩漏靜默監測。"""
    from datetime import datetime, timedelta, timezone

    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="bot-zero-leak-owner")
    await db.init_db()
    _reset_bot_limiters()
    monkeypatch.setenv("BOT_API_KEYS", "anna:anna-zero-leak-key")

    pid = "pid-bot-timeline-001"
    p_base = PlayerStats(
        username="TimelineAgent",
        profile_id=pid,
        platform=Platform.UPLAY,
        total_playtime_hours=200.0,
        headshot_hits=40000,
        weapon_hits=400000,
        npc_kills=20000,
    )
    p_secret_later = p_base.model_copy(update={
        "total_playtime_hours": 225.0,
        "headshot_hits": 70000,
        "weapon_hits": 500000,
        "npc_kills": 26000,
    })

    # 建立 SILENT_OBSERVE 任務與秘密快照（t0_lock + appeal_poll + spot_check）
    t0_dt = datetime(2026, 3, 1, 0, 0, 0, tzinfo=timezone.utc)
    await db.create_monitored_target_atomic(player=p_base, mode="SILENT_OBSERVE", enrolled_by="owner", captured_at=t0_dt)
    await db.insert_player_snapshot(p_secret_later, captured_at=t0_dt + timedelta(days=5), source_type="appeal_poll")
    await db.insert_player_snapshot(p_secret_later, captured_at=t0_dt + timedelta(days=10), source_type="spot_check")

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return p_secret_later

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)
    hdr = {"X-Bot-Api-Key": "anna-zero-leak-key"}

    with TestClient(app) as tc:
        # 1. 僅有秘密快照、無公開快照 -> timeline_summary 必須為 null，且絕不洩漏任何監測字樣
        r1 = tc.get("/api/bot/player/TimelineAgent?platform=uplay", headers=hdr)
        assert r1.status_code == 200
        d1 = r1.json()
        expected_keys = {
            "source", "player", "risk", "verification", "playstyle_tags",
            "population_pr", "snapshot_delta", "timeline_summary", "cache",
            "report_url", "card_image_url",
        }
        assert set(d1.keys()) == expected_keys
        assert d1["risk"]["risk_level"] in ("CLEAN", "WATCHLIST", "SUSPICIOUS", "HIGH_RISK")
        assert d1["timeline_summary"] is None
        for forbidden in ("SILENT_OBSERVE", "WHITELIST_SPOTCHECK", "APPEAL_WATCH", "next_poll_at", "last_polled_at", "traffic_light"):
            assert forbidden not in r1.text

        # 2. 寫入兩筆 >= 10h 的公開快照 (passive_24h) -> timeline_summary 正常輸出且 sample_points == 2（不受秘密快照膨脹）
        await db.insert_player_snapshot(p_base, captured_at=t0_dt + timedelta(days=1), source_type="passive_24h")
        p_pub_later = p_base.model_copy(update={
            "total_playtime_hours": 212.0,
            "headshot_hits": 43600,   # +3600 HS in 12h -> 300/h
            "weapon_hits": 436000,    # +36000 Hits -> 3000/h, HS%=10%
            "npc_kills": 21200,       # +1200 Kills -> 100/h
        })
        await db.insert_player_snapshot(p_pub_later, captured_at=t0_dt + timedelta(days=6), source_type="passive_24h")
        web_routes.clear_audit_response_cache()

        r2 = tc.get("/api/bot/player/TimelineAgent?platform=uplay", headers=hdr)
        assert r2.status_code == 200
        ts = r2.json()["timeline_summary"]
        assert ts is not None
        assert ts["delta_hours"] == 12.0
        assert ts["delta_hs_per_hour"] == 300.0
        assert ts["delta_hits_per_hour"] == 3000.0
        assert ts["delta_hs_rate_pct"] == 10.0
        assert ts["delta_kills_per_hour"] == 100.0
        assert ts["sample_points"] == 2
        for forbidden in ("SILENT_OBSERVE", "WHITELIST_SPOTCHECK", "APPEAL_WATCH", "next_poll_at", "last_polled_at"):
            assert forbidden not in r2.text

