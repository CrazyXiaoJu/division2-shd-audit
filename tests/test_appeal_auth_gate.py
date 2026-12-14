"""
SHD-Audit v2.2 Phase 3 單元測試 (tests/test_appeal_auth_gate.py)
涵蓋：
1. 白名單申訴 7 步防灌水與本人綁定閘門（401 未登入、403 未綁定本人、409 已白名單、409 重複申訴、429 駁回冷卻）
2. SILENT_OBSERVE 原地升級 APPEAL_WATCH（不回 409、保留 prior_t0_snapshot_id、重設 T0 與髒狀態、回應零洩漏）
3. 交易外借用 <= 30m 快取 / 失敗直回 503 + Retry-After: 60 且絕不寫入孤兒單
4. 舉報作弊 (cheat_report) 維持 100% 匿名與必填佐證連結
5. /auth/discord/login?next=... 嚴格白名單正則防堵 Open Redirect
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient

from src.core.discord_auth import DISCORD_SESSION_COOKIE_NAME, sign_payload
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import UbisoftAPIError
from src.storage.cache_db import utc_now_iso
from tests.test_community_reports import _setup_test_env
from web.app import app
import web.routes as web_routes

APPEAL_CAT = "核查結果申覆／白名單申請"
CHEAT_CAT = "實戰外掛（自瞄／改射速／透視）"


@pytest.mark.asyncio
async def test_appeal_7_step_gate_and_silent_upgrade(monkeypatch, tmp_path):
    """驗證白名單申訴 7 步閘門、SILENT_OBSERVE 原地升級零洩漏、503 不寫孤兒單與 429 冷卻。"""
    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-appeal-gate")
    await db.init_db()
    monkeypatch.setenv("SESSION_SECRET", "appeal-gate-test-secret-001")

    await db.upsert_discord_user(
        discord_user_id="dc-user-1", username="user1", global_name="User1", avatar="", guild_id="g1", guild_nickname=""
    )
    await db.complete_claim_profile(
        ubi_profile_id="pid-bound-1",
        ubi_username="BoundAgent",
        platform="uplay",
        discord_user_id="dc-user-1",
        guild_id="g1",
    )
    cookie = sign_payload({"uid": "dc-user-1", "gid": "g1"}, ttl_seconds=3600)

    p_t0 = PlayerStats(
        username="BoundAgent",
        profile_id="pid-bound-1",
        platform=Platform.UPLAY,
        total_playtime_hours=400.0,
        headshot_hits=90000,
        weapon_hits=700000,
        npc_kills=50000,
    )

    with TestClient(app) as tc:
        # Step 1: 未登入 Discord -> 401
        r_401 = tc.post(
            "/api/reports",
            json={
                "target_username": "BoundAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "申訴測試",
                "evidence_urls": [],
            },
        )
        assert r_401.status_code == 401

        # 匿名作弊舉報無需 Discord 登入即可送出，且仍強制要求至少 1 條證據連結
        r_cheat_no_url = tc.post(
            "/api/reports",
            json={
                "target_username": "RandomCheater",
                "platform": "uplay",
                "category": CHEAT_CAT,
                "description": "無連結測試",
                "evidence_urls": [],
            },
        )
        assert r_cheat_no_url.status_code == 400
        r_cheat_ok = tc.post(
            "/api/reports",
            json={
                "target_username": "RandomCheater",
                "platform": "uplay",
                "category": CHEAT_CAT,
                "description": "匿名舉報正常送出",
                "evidence_urls": ["https://youtu.be/anon01"],
            },
        )
        assert r_cheat_ok.status_code == 200
        assert r_cheat_ok.json()["is_appeal"] is False

        # Step 2: 已登入 Discord，但申訴非本人綁定帳號 -> 403
        tc.cookies.set(DISCORD_SESSION_COOKIE_NAME, cookie)
        r_403 = tc.post(
            "/api/reports",
            json={
                "target_username": "SomeoneElse",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "冒名申訴應被擋",
                "evidence_urls": [],
            },
        )
        assert r_403.status_code == 403

        # Step 7a: Ubisoft API 失敗 (503 + Retry-After: 60) 且不寫入任何孤兒申訴單或目標
        monkeypatch.setattr(client, "fetch_player_stats_silent", AsyncMock(side_effect=UbisoftAPIError("429 rate limit")))
        r_503 = tc.post(
            "/api/reports",
            json={
                "target_username": "BoundAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "API 失敗應不落庫",
                "evidence_urls": [],
            },
        )
        assert r_503.status_code == 503
        assert r_503.headers.get("Retry-After") == "60"
        assert await db.find_matching_pending_reports(
            profile_id="pid-bound-1", target_username="BoundAgent", platform="uplay", only_category=APPEAL_CAT
        ) == []
        assert await db.get_open_monitored_target("pid-bound-1", "uplay") is None

        # Step 4a: 若該玩家正處於 SILENT_OBSERVE，送出白名單申訴不可回 409，必須原地升級為 APPEAL_WATCH 並備份 prior_t0_snapshot_id
        silent_tgt = await db.create_monitored_target_atomic(player=p_t0, mode="SILENT_OBSERVE", enrolled_by="owner")
        orig_t0_id = silent_tgt["t0_snapshot_id"]

        p_t1 = p_t0.model_copy(update={"total_playtime_hours": 415.0, "headshot_hits": 95000})
        silent_mock = AsyncMock(return_value=p_t1)
        monkeypatch.setattr(client, "fetch_player_stats_silent", silent_mock)

        r_upg = tc.post(
            "/api/reports",
            json={
                "target_username": "BoundAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "正常遊玩申訴（證據連結選填可留空）",
                "evidence_urls": [],
            },
        )
        assert r_upg.status_code == 200
        upg_body = r_upg.json()
        assert upg_body["is_appeal"] is True
        # 回應絕不洩漏 SILENT_OBSERVE 或升級事實
        assert "SILENT_OBSERVE" not in r_upg.text
        assert "prior_t0" not in r_upg.text

        after_tgt = await db.get_monitored_target(silent_tgt["target_id"])
        assert after_tgt["mode"] == "APPEAL_WATCH"
        assert after_tgt["status"] == "ACTIVE"
        assert after_tgt["prior_t0_snapshot_id"] == orig_t0_id
        assert after_tgt["t0_snapshot_id"] > orig_t0_id
        assert after_tgt["last_snapshot_id"] == after_tgt["t0_snapshot_id"]
        assert after_tgt["traffic_light"] == "PENDING"
        assert after_tgt["last_delta_json"] == "{}"

        # Step 4b: 已有進行中 APPEAL_WATCH -> 再次申訴回 409
        r_dup = tc.post(
            "/api/reports",
            json={
                "target_username": "BoundAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "重複申訴應 409",
                "evidence_urls": [],
            },
        )
        assert r_dup.status_code == 409

        # Step 5: 遭駁回後進入冷卻期 -> 429 + Retry-After
        await db.decide_reject_appeal(silent_tgt["target_id"], cooldown_days=30)
        await db.update_community_report_status(upg_body["report_id"], status="rejected", admin_note="test", reviewed_by="owner")
        r_429 = tc.post(
            "/api/reports",
            json={
                "target_username": "BoundAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "冷卻期內申訴應 429",
                "evidence_urls": [],
            },
        )
        assert r_429.status_code == 429
        assert "Retry-After" in r_429.headers


@pytest.mark.asyncio
async def test_appeal_borrows_fresh_cache_within_30m(monkeypatch, tmp_path):
    """驗證 <= 30 分鐘新鮮 player_cache 會被直接借用作為 T0，不額外打 fetch_player_stats_silent。"""
    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-cache-borrow")
    await db.init_db()
    monkeypatch.setenv("SESSION_SECRET", "borrow-cache-sec")

    await db.upsert_discord_user(
        discord_user_id="dc-borrow", username="borrow", global_name="Borrow", avatar="", guild_id="g1", guild_nickname=""
    )
    await db.complete_claim_profile(
        ubi_profile_id="pid-borrow", ubi_username="FreshCachedAgent", platform="uplay", discord_user_id="dc-borrow", guild_id="g1"
    )
    p = PlayerStats(
        username="FreshCachedAgent",
        profile_id="pid-borrow",
        platform=Platform.UPLAY,
        total_playtime_hours=120.0,
        headshot_hits=24000,
        weapon_hits=240000,
        npc_kills=15000,
    )
    await db.set_cached_player(p)

    silent_spy = AsyncMock(side_effect=AssertionError("Should borrow <=30m cache instead of calling silent fetch"))
    monkeypatch.setattr(client, "fetch_player_stats_silent", silent_spy)

    with TestClient(app) as tc:
        tc.cookies.set(DISCORD_SESSION_COOKIE_NAME, sign_payload({"uid": "dc-borrow", "gid": "g1"}, ttl_seconds=3600))
        r = tc.post(
            "/api/reports",
            json={
                "target_username": "FreshCachedAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "借用 30 分鐘快取測試",
                "evidence_urls": [],
            },
        )
        assert r.status_code == 200
        assert silent_spy.await_count == 0


def test_discord_login_next_whitelist_open_redirect_protection(monkeypatch, tmp_path):
    """驗證 /auth/discord/login 的 next 參數嚴格受白名單正則保護，徹底防堵 Open Redirect。"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-oauth-next")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "cid-test")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "csec-test")
    monkeypatch.setenv("SESSION_SECRET", "oauth-next-secret")

    # 1. 白名單路徑通過
    assert web_routes._sanitize_discord_login_next("/report") == "/report"
    assert web_routes._sanitize_discord_login_next("/report?type=whitelist_appeal") == "/report?type=whitelist_appeal"
    assert web_routes._sanitize_discord_login_next("/admin/reports") == "/admin/reports"

    # 2. 惡意外部網址或非白名單路徑一律退回 "/"
    for bad in (
        "https://evil.example.com",
        "//evil.example.com/report",
        "/report?type=evil",
        "/report?type=whitelist_appeal&next=https://evil.com",
        "/api/admin/reports",
        "javascript:alert(1)",
    ):
        assert web_routes._sanitize_discord_login_next(bad) == "/"

    with TestClient(app) as tc:
        r_ok = tc.get("/auth/discord/login?next=%2Freport%3Ftype%3Dwhitelist_appeal", follow_redirects=False)
        assert r_ok.status_code == 302
        state_cookie = r_ok.cookies.get(web_routes.OAUTH_STATE_COOKIE_NAME)
        payload = web_routes.verify_signed_payload(state_cookie)
        assert payload is not None
        assert payload["next"] == "/report?type=whitelist_appeal"

        r_evil = tc.get("/auth/discord/login?next=https%3A%2F%2Fevil.com", follow_redirects=False)
        assert r_evil.status_code == 302
        payload_evil = web_routes.verify_signed_payload(r_evil.cookies.get(web_routes.OAUTH_STATE_COOKIE_NAME))
        assert payload_evil["next"] == "/"


@pytest.mark.asyncio
async def test_monitor_decisions_sync_linked_report_and_allow_reappeal_after_cooldown(monkeypatch, tmp_path):
    """回歸測試 [P1]：reject_appeal / approve_whitelist / revoke_whitelist 同步關閉 linked_report_id，冷卻期滿可再次申訴。"""
    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-sync-link")
    await db.init_db()
    monkeypatch.setenv("SESSION_SECRET", "sync-link-sec")

    await db.upsert_discord_user(
        discord_user_id="dc-sync", username="syncer", global_name="Syncer", avatar="", guild_id="g1", guild_nickname=""
    )
    await db.complete_claim_profile(
        ubi_profile_id="pid-sync", ubi_username="SyncAgent", platform="uplay", discord_user_id="dc-sync", guild_id="g1"
    )
    p = PlayerStats(
        username="SyncAgent",
        profile_id="pid-sync",
        platform=Platform.UPLAY,
        total_playtime_hours=150.0,
        headshot_hits=30000,
        weapon_hits=300000,
        npc_kills=20000,
    )
    monkeypatch.setattr(client, "fetch_player_stats_silent", AsyncMock(return_value=p))

    with TestClient(app) as tc:
        tc.cookies.set(DISCORD_SESSION_COOKIE_NAME, sign_payload({"uid": "dc-sync", "gid": "g1"}, ttl_seconds=3600))

        # 1. 送出申訴 -> 建立 pending report 與 APPEAL_WATCH
        r1 = tc.post(
            "/api/reports",
            json={
                "target_username": "SyncAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "第一次申訴",
                "evidence_urls": [],
            },
        )
        assert r1.status_code == 200
        rep1_id = r1.json()["report_id"]
        tgt1 = await db.get_open_monitored_target("pid-sync", "uplay")
        assert tgt1 is not None and tgt1["linked_report_id"] == rep1_id

        # 2. 透過監測決策 reject_appeal 駁回（不手動更新 community_reports）
        await db.decide_reject_appeal(tgt1["target_id"], actor="key:owner", admin_note="數據仍異常", cooldown_days=30)
        rep1_after = await db.get_community_report(rep1_id)
        assert rep1_after["status"] == "rejected"
        assert rep1_after["reviewed_by"] == "key:owner"
        assert rep1_after["reviewed_at"]

        # 3. 模擬冷卻期滿 -> 重新申訴應成功回 200（不可永久卡 409）
        async with db._connect() as conn:
            await conn.execute(
                "UPDATE monitored_targets SET cooldown_until = '2020-01-01T00:00:00Z' WHERE target_id = ?",
                (tgt1["target_id"],),
            )
            await conn.commit()

        r2 = tc.post(
            "/api/reports",
            json={
                "target_username": "SyncAgent",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "冷卻期滿再次申訴",
                "evidence_urls": [],
            },
        )
        assert r2.status_code == 200
        rep2_id = r2.json()["report_id"]
        tgt2 = await db.get_open_monitored_target("pid-sync", "uplay")
        assert tgt2 is not None and tgt2["linked_report_id"] == rep2_id

        # 4. 透過監測決策 approve_whitelist -> 對應 report 同步轉為 approved
        await db.decide_approve_whitelist(tgt2["target_id"], actor="key:owner", signature_name="Owner", admin_note="通過")
        rep2_after = await db.get_community_report(rep2_id)
        assert rep2_after["status"] == "approved"
        assert rep2_after["reviewed_by"] == "key:owner"
        assert rep2_after["reviewed_at"]

        # 5. 若仍有 linked pending report，revoke_whitelist 亦會同步標為 rejected
        async with db._connect() as conn:
            await conn.execute("UPDATE community_reports SET status = 'pending' WHERE id = ?", (rep2_id,))
            await conn.commit()
        await db.decide_revoke_whitelist(tgt2["target_id"], actor="key:owner", admin_note="撤銷測試")
        rep2_revoked = await db.get_community_report(rep2_id)
        assert rep2_revoked["status"] == "rejected"


@pytest.mark.asyncio
async def test_appeal_skips_mismatched_profile_id_cache_and_uses_silent_fetch(monkeypatch, tmp_path):
    """回歸測試 [P2]：30 分鐘快取撞名但 profile_id 不符時不可借用，必須改走 fetch_player_stats_silent；失敗回 503。"""
    from src.providers.ubi_provider import UbisoftAPIError

    client, db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-cache-mismatch")
    await db.init_db()
    monkeypatch.setenv("SESSION_SECRET", "mismatch-cache-sec")

    await db.upsert_discord_user(
        discord_user_id="dc-mm", username="mm", global_name="MM", avatar="", guild_id="g1", guild_nickname=""
    )
    await db.complete_claim_profile(
        ubi_profile_id="pid-real-owner", ubi_username="CollisionName", platform="uplay", discord_user_id="dc-mm", guild_id="g1"
    )

    # 快取裡是同名稱但不同 profile_id 的「他人」戰績（999 小時）
    other_player = PlayerStats(
        username="CollisionName",
        profile_id="pid-other-stranger",
        platform=Platform.UPLAY,
        total_playtime_hours=999.0,
        headshot_hits=999999,
        weapon_hits=1000000,
        npc_kills=500000,
    )
    await db.set_cached_player(other_player)

    # 1. 若靜默抓取失敗（如 5xx/逾時），不得借用他人快取，必須直回 503 且不落庫
    monkeypatch.setattr(client, "fetch_player_stats_silent", AsyncMock(side_effect=UbisoftAPIError("upstream 503")))
    with TestClient(app) as tc:
        tc.cookies.set(DISCORD_SESSION_COOKIE_NAME, sign_payload({"uid": "dc-mm", "gid": "g1"}, ttl_seconds=3600))
        r_503 = tc.post(
            "/api/reports",
            json={
                "target_username": "CollisionName",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "快取撞名且上游失敗應 503",
                "evidence_urls": [],
            },
        )
        assert r_503.status_code == 503
        assert r_503.headers.get("Retry-After") == "60"
        assert await db.get_open_monitored_target("pid-real-owner", "uplay") is None

        # 2. 靜默抓取回傳本人真實戰績（88.5 小時）-> T0 應鎖定本人數據而非快取的 999 小時
        real_player = PlayerStats(
            username="CollisionName",
            profile_id="pid-real-owner",
            platform=Platform.UPLAY,
            total_playtime_hours=88.5,
            headshot_hits=12000,
            weapon_hits=150000,
            npc_kills=9000,
        )
        silent_mock = AsyncMock(return_value=real_player)
        monkeypatch.setattr(client, "fetch_player_stats_silent", silent_mock)

        r_ok = tc.post(
            "/api/reports",
            json={
                "target_username": "CollisionName",
                "platform": "uplay",
                "category": APPEAL_CAT,
                "description": "快取撞名改走靜默抓取本人 T0",
                "evidence_urls": [],
            },
        )
        assert r_ok.status_code == 200
        assert silent_mock.await_count == 1
        tgt = await db.get_open_monitored_target("pid-real-owner", "uplay")
        assert tgt is not None
        t0_snap = await db.get_snapshot_by_id(tgt["t0_snapshot_id"])
        assert t0_snap["playtime_hours"] == 88.5

