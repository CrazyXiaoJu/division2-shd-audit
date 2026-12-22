"""
Oracle Cloud 1GB 24/7 雙模式架構與防刷穩定性完整測試套件
涵蓋：
1. DEPLOY_MODE=cloud 訪客免登入存取、維護中友善降級與 /health 檢查
2. X-Admin-Key 管理保護與 POST /api/admin/sync-session 同步寫入
3. 本機一鍵推送憑證至雲端流程（push_session_to_cloud）
4. SQLite WAL 模式與 12 小時快取 TTL / 歷史快取備援
5. 單 IP 每分鐘 10 次即時查詢限流（快取命中與 Mock 豁免）與雲端批次 15 ID 上限
6. 全域非同步出站排隊限流（3 秒間隔，不並發突刺）
"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import time
import aiosqlite
from fastapi.testclient import TestClient
import httpx
import pytest

import src.config as app_config
import src.core.browser_auth as browser_auth_mod
import src.core.ubi_client as ubi_client_mod
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import _GLOBAL_OUTBOUND_THROTTLE
from src.storage.cache_db import CacheDB
import web.routes as web_routes
from web.app import app


def _setup_isolated_env(monkeypatch, tmp_path: Path, deploy_mode: str = "cloud", admin_key: str = "test-admin-secret"):
    """建立完全隔離的 SQLite DB、Session 檔與 RateLimiter，避免污染本機資料"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEPLOY_MODE", deploy_mode)
    monkeypatch.setenv("ADMIN_SYNC_KEY", admin_key)
    monkeypatch.delenv("UBI_SERVICE_EMAIL", raising=False)
    monkeypatch.delenv("UBI_SERVICE_PASSWORD", raising=False)
    monkeypatch.delenv("UBI_REMEMBER_ME_TICKET", raising=False)

    db_path = str(tmp_path / "cloud_test.db")
    session_file = tmp_path / "local_session.json"
    token_file = tmp_path / "token_cache.json"
    profile_dir = tmp_path / "ubi_profile"

    monkeypatch.setenv("CACHE_DB_PATH", db_path)
    cache_db = CacheDB(db_path=db_path)
    client = ubi_client_mod.UbisoftClient(cache_db=cache_db, token_cache_path=token_file, use_mock=False)
    auth_mgr = browser_auth_mod.BrowserAuthManager(
        session_file=session_file,
        profile_dir=profile_dir,
    )

    monkeypatch.setattr(ubi_client_mod, "_global_client", client)
    monkeypatch.setattr(browser_auth_mod, "_browser_auth_manager", auth_mgr)
    monkeypatch.setattr(web_routes, "get_ubi_client", lambda: client)
    monkeypatch.setattr(web_routes, "get_browser_auth_manager", lambda: auth_mgr)
    web_routes._ip_rate_limiter.reset()
    _GLOBAL_OUTBOUND_THROTTLE.reset()

    return client, auth_mgr, cache_db


@pytest.mark.asyncio
async def test_sqlite_wal_mode_and_4h_default_ttl(monkeypatch, tmp_path):
    """驗證 SQLite 啟用 WAL 模式與預設 4 小時 (240 分鐘) 快取 TTL / 歷史快取備援"""
    monkeypatch.delenv("CACHE_TTL_HOURS", raising=False)
    monkeypatch.delenv("CACHE_TTL_MINUTES", raising=False)
    assert app_config.get_cache_ttl_minutes() == 240
    assert app_config.get_outbound_min_interval_seconds() == 3.0

    db_file = tmp_path / "wal_check.db"
    db = CacheDB(db_path=str(db_file))
    await db.init_db()

    async with aiosqlite.connect(db_file) as conn:
        async with conn.execute("PRAGMA journal_mode;") as cursor:
            row = await cursor.fetchone()
            assert row is not None and row[0].lower() == "wal"

    sample = PlayerStats(
        profile_id="wal-uuid-001",
        username="WalAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=120.0,
    )
    await db.set_cached_player(sample)

    # 設為 180 分鐘前：仍在 240 分鐘 (4 小時) 有效 TTL 內
    three_hours_ago = (datetime.now(timezone.utc) - timedelta(minutes=180)).isoformat()
    async with aiosqlite.connect(db_file) as conn:
        await conn.execute(
            "UPDATE player_cache SET updated_at = ? WHERE profile_id = ?",
            (three_hours_ago, sample.profile_id),
        )
        await conn.commit()

    valid_hit = await db.get_cached_player("WalAgent", Platform.UPLAY)
    assert valid_hit is not None
    assert valid_hit[0].username == "WalAgent"

    # 設為 250 分鐘前：一般查詢視同過期，allow_stale=True 仍可取回歷史備援
    over_four_hours_ago = (datetime.now(timezone.utc) - timedelta(minutes=250)).isoformat()
    async with aiosqlite.connect(db_file) as conn:
        await conn.execute(
            "UPDATE player_cache SET updated_at = ? WHERE profile_id = ?",
            (over_four_hours_ago, sample.profile_id),
        )
        await conn.commit()

    assert await db.get_cached_player("WalAgent", Platform.UPLAY, allow_stale=False) is None
    stale_hit = await db.get_cached_player("WalAgent", Platform.UPLAY, allow_stale=True)
    assert stale_hit is not None
    assert stale_hit[0].profile_id == "wal-uuid-001"


@pytest.mark.asyncio
async def test_force_refresh_3min_cooldown_and_bypass_cache(monkeypatch, tmp_path):
    """驗證手動強制更新 (force_refresh=True)：未滿 3 分鐘 (180s) 擋回 429；超過 3 分鐘繞過快取直連更新"""
    client, _, cache_db = _setup_isolated_env(monkeypatch, tmp_path, deploy_mode="cloud")
    await cache_db.init_db()

    # 1. 預先寫入一筆 30 秒前剛抓取的快取
    old_stats = PlayerStats(
        profile_id="refresh-uuid-01",
        username="RefreshAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=100.0,
        shd_level=1000,
    )
    await cache_db.set_cached_player(old_stats)

    live_calls = {"count": 0}

    async def fake_live_fetch(username: str, platform: Platform = Platform.UPLAY, debug_raw: bool = True, force_refresh: bool = False):
        if not force_refresh:
            hit = await cache_db.get_cached_player(username, platform)
            if hit:
                return hit[0]
        live_calls["count"] += 1
        fresh = PlayerStats(
            profile_id="refresh-uuid-01",
            username="RefreshAgent",
            platform=platform,
            total_playtime_hours=105.0,
            shd_level=1050,
        )
        await cache_db.set_cached_player(fresh)
        return fresh

    monkeypatch.setattr(client._ubi_provider, "get_player_stats", fake_live_fetch)

    with TestClient(app) as tc:
        # 未滿 3 分鐘強制刷新 -> 回傳 429 冷卻提示，不觸發即時抓取
        r_cool = tc.post("/api/audit", json={"username": "RefreshAgent", "platform": "uplay", "force_refresh": True})
        assert r_cool.status_code == 429
        assert "剛剛已更新" in r_cool.json()["detail"]
        assert live_calls["count"] == 0

        # 將快取時間調回 200 秒前（超過 180 秒冷卻，但仍在 30 分鐘快取期內）
        past_ts = (datetime.now(timezone.utc) - timedelta(seconds=200)).isoformat()
        async with aiosqlite.connect(cache_db.db_path) as conn:
            await conn.execute(
                "UPDATE player_cache SET updated_at = ? WHERE profile_id = ?",
                (past_ts, "refresh-uuid-01"),
            )
            await conn.commit()

        # 超過 3 分鐘強制刷新 -> 成功繞過快取拉取最新數據 (SHD 1050)
        r_ok = tc.post(
            "/api/audit",
            json={"username": "RefreshAgent", "platform": "uplay", "force_refresh": True},
            headers={"CF-Connecting-IP": "203.0.113.77", "X-Real-IP": "127.0.0.1"},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert live_calls["count"] == 1
        assert body["player"]["shd_level"] == 1050
        assert body["force_refreshed"] is True
        assert body["refresh_cooldown_seconds"] > 150
        assert "203.0.113.77" in web_routes._ip_rate_limiter._hits


def test_cloud_mode_guest_access_protection_and_sync_session(monkeypatch, tmp_path):
    """驗證 cloud 模式訪客頁面、/health、X-Admin-Key 保護與 /api/admin/sync-session"""
    _setup_isolated_env(monkeypatch, tmp_path, deploy_mode="cloud", admin_key="oracle-sync-secret")

    with TestClient(app) as tc:
        # 1. 訪客免登入開啟首頁、批次與唯讀權重頁
        r_index = tc.get("/")
        assert r_index.status_code == 200
        assert "目前全部通道離線，暫時僅供查詢歷史紀錄" in r_index.text
        assert 'id="nav-auth-link"' not in r_index.text

        r_batch = tc.get("/batch")
        assert r_batch.status_code == 200
        assert "15" in r_batch.text

        r_weights = tc.get("/weights")
        assert r_weights.status_code == 200
        assert "唯讀" in r_weights.text
        assert 'id="btn-save"' not in r_weights.text

        # 2. 訪客或無密鑰禁止存取管理與寫入端點
        assert tc.get("/auth").status_code == 403
        assert tc.get("/auth", headers={"X-Admin-Key": "wrong"}).status_code == 403
        assert tc.get("/auth", headers={"X-Admin-Key": "oracle-sync-secret"}).status_code == 200
        assert tc.post("/api/auth/launch", json={"is_refresh": False}).status_code == 403
        assert tc.post("/api/auth/service-account", json={"email": "a@b.com", "password": "pw"}).status_code == 403
        assert tc.post("/api/weights", json={"yaml": "tracks: {}"}).status_code == 403

        # 3. 尚未同步憑證前，/health 公開回應顯示 degraded 且不暴露遙測；帶管理員金鑰才回傳記憶體遙測
        h1 = tc.get("/health").json()
        assert h1["deploy_mode"] == "cloud"
        assert h1["credential_valid"] is False
        assert h1["status"] == "degraded"
        assert "memory_rss_mb" not in h1
        h1_admin = tc.get("/health", headers={"X-Admin-Key": "oracle-sync-secret"}).json()
        assert h1_admin["memory_rss_mb"] >= 0

        # 4. /api/admin/sync-session 驗證金鑰並寫入雲端 session
        bad_sync = tc.post(
            "/api/admin/sync-session",
            json={"ticket": "abc", "session_id": "sid"},
            headers={"X-Admin-Key": "invalid"},
        )
        assert bad_sync.status_code == 403

        exp_iso = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
        good_sync = tc.post(
            "/api/admin/sync-session",
            json={
                "ticket": "Ubi_v1 t=cloud_ticket_xyz",
                "session_id": "cloud_sid_001",
                "expiration": exp_iso,
                "profile_id": "prof-1",
            },
            headers={"X-Admin-Key": "oracle-sync-secret"},
        )
        assert good_sync.status_code == 200
        assert (tmp_path / "local_session.json").exists()

        h2 = tc.get("/health").json()
        assert h2["credential_valid"] is True
        assert h2["status"] == "ok"
        assert "has_remember_me" not in h2
        h2_admin = tc.get("/health", headers={"X-Admin-Key": "oracle-sync-secret"}).json()
        assert "has_remember_me" in h2_admin


@pytest.mark.asyncio
async def test_cloud_rm_v1_single_rolling_renewal_and_stop_on_failure(monkeypatch, tmp_path):
    """驗證雲端模式：距離到期 < 20 分鐘或遇 401 時以 rm_v1 單次滾動續票；若 rm_v1 失敗立即停止不重試並切為維護中"""
    from src.providers.ubi_provider import CloudCredentialMaintenanceError

    client, auth_mgr, cache_db = _setup_isolated_env(monkeypatch, tmp_path, deploy_mode="cloud")
    await cache_db.init_db()
    monkeypatch.setattr("src.providers.ubi_provider.REQUEST_THROTTLE_SECONDS", 0.0)

    # 1. 設定即將到期（剩餘 10 分鐘）且帶有 rememberMeTicket 與特定 Ubi-AppId 的憑證
    soon_exp = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    auth_mgr.save_session(
        ticket="old_ticket_soon",
        session_id="old_sid",
        expiration=soon_exp,
        ubi_app_id="f35adcb5-1911-440c-b1c9-48fdc1701c68",
        remember_me_ticket="rm_initial_token",
    )

    new_exp = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    calls = {"sessions": 0, "auth_headers": [], "app_ids": []}

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/profiles/sessions":
            calls["sessions"] += 1
            calls["auth_headers"].append(request.headers.get("Authorization"))
            calls["app_ids"].append(request.headers.get("Ubi-AppId"))
            return httpx.Response(
                200,
                json={
                    "ticket": "rolled_ticket_new",
                    "sessionId": "rolled_sid_new",
                    "expiration": new_exp,
                    "profileId": "cloud-prof",
                    "rememberMeTicket": "rm_rolled_next",
                },
            )
        return httpx.Response(404)

    client._ubi_provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))

    ticket, sid, _ = await client._ubi_provider.get_valid_session()
    assert ticket == "rolled_ticket_new"
    assert sid == "rolled_sid_new"
    assert calls["sessions"] == 1
    assert calls["auth_headers"][0] == "rm_v1 t=rm_initial_token"
    assert calls["app_ids"][0] == "f35adcb5-1911-440c-b1c9-48fdc1701c68"
    assert auth_mgr.get_remember_me_ticket() == "rm_rolled_next"

    # 2. 若 rm_v1 換票失敗 (401)，立即清除 rememberMeTicket、最多嘗試 1 次並拋出維護中錯誤
    expired_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    auth_mgr.save_session(
        ticket="dead_ticket",
        session_id="dead_sid",
        expiration=expired_iso,
        remember_me_ticket="rm_revoked_token",
    )
    async with aiosqlite.connect(cache_db.db_path) as conn:
        await conn.execute("DELETE FROM ubi_session")
        await conn.commit()

    fail_calls = {"sessions": 0}

    def fail_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/profiles/sessions":
            fail_calls["sessions"] += 1
            return httpx.Response(401, json={"errorCode": 3, "message": "Invalid rememberMeTicket"})
        return httpx.Response(404)

    client._ubi_provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))

    with pytest.raises(CloudCredentialMaintenanceError):
        await client._ubi_provider.get_valid_session()

    assert fail_calls["sessions"] == 1
    assert auth_mgr.get_remember_me_ticket() == ""
    await client.close()


@pytest.mark.asyncio
async def test_cloud_mode_stale_fallback_and_maintenance_503(monkeypatch, tmp_path):
    """驗證雲端憑證失效時：已存在之歷史快取仍可秒回；無快取則友善回傳 503，絕不觸發登入"""
    client, _, cache_db = _setup_isolated_env(monkeypatch, tmp_path, deploy_mode="cloud")
    await cache_db.init_db()

    # 預先寫入一筆已過期的歷史快取
    old_stats = PlayerStats(
        profile_id="stale-player-uuid",
        username="StaleVeteran",
        platform=Platform.UPLAY,
        total_playtime_hours=300.0,
        npc_kills=50000,
        weapon_hits=1000000,
        headshot_hits=120000,
    )
    await cache_db.set_cached_player(old_stats)
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=36)).isoformat()
    async with aiosqlite.connect(cache_db.db_path) as conn:
        await conn.execute(
            "UPDATE player_cache SET updated_at = ? WHERE profile_id = ?",
            (old_ts, old_stats.profile_id),
        )
        await conn.commit()

    called_login = False

    async def fail_if_called(*args, **kwargs):
        nonlocal called_login
        called_login = True
        raise AssertionError("cloud mode must never trigger automatic login!")

    monkeypatch.setattr(client._ubi_provider, "_acquire_session_automatically", fail_if_called)

    with TestClient(app) as tc:
        # 1. 有歷史快取的 ID 仍可成功查詢並標註 _stale_fallback
        res_hit = tc.post("/api/audit", json={"username": "StaleVeteran", "platform": "uplay", "mode": "live"})
        assert res_hit.status_code == 200
        payload = res_hit.json()
        assert payload["is_cached"] is True
        assert payload["is_stale_fallback"] is True
        assert payload["cache_updated_at"] is not None

        # 2. 無快取的陌生 ID 友善回傳 503 維護提示，且未呼叫登入 API
        res_miss = tc.post("/api/audit", json={"username": "UnknownStranger999", "platform": "uplay", "mode": "live"})
        assert res_miss.status_code == 503
        assert "系統憑證維護中" in res_miss.json()["detail"]

    assert called_login is False


@pytest.mark.asyncio
async def test_cloud_batch_limit_and_ip_rate_limiter(monkeypatch, tmp_path):
    """驗證雲端 /api/audit/batch 15 個上限與單一 IP 每分鐘 10 次即時查詢限流（快取命中豁免）"""
    client, _, cache_db = _setup_isolated_env(monkeypatch, tmp_path, deploy_mode="cloud")
    await cache_db.init_db()

    # 讓 provider.get_player_stats 模擬回傳即時數據（模擬耗用上游額度）
    async def fake_live_fetch(username: str, platform: Platform = Platform.UPLAY, debug_raw: bool = True, force_refresh: bool = False):
        return PlayerStats(
            profile_id=f"uuid-{username}",
            username=username,
            platform=platform,
            total_playtime_hours=100.0,
            npc_kills=20000,
            weapon_hits=300000,
            headshot_hits=30000,
        )

    monkeypatch.setattr(client._ubi_provider, "get_player_stats", fake_live_fetch)

    with TestClient(app) as tc:
        # 1. 批次超過 15 個 ID 遭拒絕 (400)
        too_many = [f"agent_{i}" for i in range(16)]
        r_batch = tc.post("/api/audit/batch", json={"usernames": too_many, "platform": "uplay", "mode": "auto"})
        assert r_batch.status_code == 400
        assert "15" in r_batch.json()["detail"]

        # 2. 同一 IP 連查 10 筆未命中快取之即時 ID 皆成功
        ip_headers = {"X-Forwarded-For": "198.51.100.42"}
        for i in range(10):
            r = tc.post("/api/audit", json={"username": f"LiveAgent{i}", "platform": "uplay", "mode": "live"}, headers=ip_headers)
            assert r.status_code == 200

        # 第 11 筆未命中快取的新查詢被限流為 429
        r_limited = tc.post("/api/audit", json={"username": "LiveAgent10", "platform": "uplay", "mode": "live"}, headers=ip_headers)
        assert r_limited.status_code == 429
        assert "Retry-After" in r_limited.headers

        # 已存在 12h 快取的 ID 命中直通，不受 IP 限流阻擋
        cached_stats = PlayerStats(
            profile_id="cached-exempt-id",
            username="CachedFriend",
            platform=Platform.UPLAY,
            total_playtime_hours=80.0,
        )
        await cache_db.set_cached_player(cached_stats)
        r_cached = tc.post("/api/audit", json={"username": "CachedFriend", "platform": "uplay", "mode": "live"}, headers=ip_headers)
        assert r_cached.status_code == 200
        assert r_cached.json()["is_cached"] is True


@pytest.mark.asyncio
async def test_global_outbound_throttle_serializes_concurrent_requests():
    """驗證全域出站排隊限流嚴格序列化請求，相鄰請求不小於設定間隔"""
    _GLOBAL_OUTBOUND_THROTTLE.reset()
    timestamps = []

    async def worker():
        await _GLOBAL_OUTBOUND_THROTTLE.wait_turn(0.15)
        timestamps.append(time.monotonic())

    await asyncio.gather(worker(), worker(), worker())
    assert len(timestamps) == 3
    timestamps.sort()
    assert timestamps[1] - timestamps[0] >= 0.13
    assert timestamps[2] - timestamps[1] >= 0.13
    _GLOBAL_OUTBOUND_THROTTLE.reset()


@pytest.mark.asyncio
async def test_local_push_session_to_cloud_e2e(monkeypatch, tmp_path):
    """驗證本機端 push_session_to_cloud 可將 Ticket 推送至雲端 /api/admin/sync-session 並即時生效"""
    # 設定雲端端環境
    _setup_isolated_env(monkeypatch, tmp_path / "cloud", deploy_mode="cloud", admin_key="sync-key-123")

    # 設定本機端 BrowserAuthManager 並先寫入本機憑證
    local_mgr = browser_auth_mod.BrowserAuthManager(
        session_file=tmp_path / "local" / "local_session.json",
        profile_dir=tmp_path / "local" / "ubi_profile",
    )
    exp_iso = (datetime.now(timezone.utc) + timedelta(hours=10)).isoformat()
    local_mgr.save_session(
        ticket="local-captured-ticket-777",
        session_id="local-sid-777",
        expiration=exp_iso,
        profile_id="local-prof-777",
    )
    monkeypatch.setenv("CLOUD_SYNC_URL", "http://cloud.test")
    monkeypatch.setenv("ADMIN_SYNC_KEY", "sync-key-123")

    # 將 httpx.AsyncClient 導向本測試之 FastAPI app (ASGITransport)
    orig_async_client = httpx.AsyncClient

    def asgi_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.ASGITransport(app=app)
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", asgi_client_factory)

    res = await local_mgr.push_session_to_cloud()
    assert res["status"] == "ok"

    with TestClient(app) as tc:
        health = tc.get("/health").json()
        assert health["credential_valid"] is True
        assert health["status"] == "ok"


def test_isac_v2_full_telemetry_extraction():
    """驗證 SHD-Audit 全欄位（Account / Combat / Analysis）皆能從 Ubisoft Statscards 正確解析與計算"""
    from src.providers.ubi_provider import UbiServicesProvider

    provider = UbiServicesProvider()
    stats_dict = {
        "totalabsoluteplaytime": "1704415",
        "totalplaytimedarkzone": "29380",
        "totalplaytimerogue": "1182",
        "maxroguetime": "220",
        "latestlevel.ranktype.darkzonexp": "29",
        "latestlevel.ranktype.organizedpvpxp": "0",
        "sumitemslooted": "38231",
        "totalxpow": "9793095",
        "totalxpclan": "3588587",
        "totalxppvp": "0",
        "totalxpdz": "137507",
        "latestcommendationscore": "1725",
        "latestgearscore": "0",
        "latestwalletbalancesplit.currencyname.e-credits": "1049478",
        "crafteditemsexotic.itemquality.9": "219",
        "sumbountymissionscompleted.missionstate.completed": "883",
        "sumnpckills": "37023",
        "sumpvekills": "32763",
        "sumdzkills": "560",
        "sumpvpkills": "2",
        "headshotkills": "56218",
        "sumskillkills": "2277",
        "ensnarekills": "1058",
        "burningkills": "4563",
        "bleedingkills": "1575",
        "shockedkills": "1756",
        "weaponnamekills.weaponname.player_grenade_landing": "42",
        "specializationkills.playerspecialization.playerspecialization_demolitionist": "2112",
        "specializationkills.playerspecialization.playerspecialization_survivalist": "2147",
        "specializationkills.playerspecialization.playerspecialization_sharpshooter": "11726",
        "specializationequipcount.name.playerspecialization_demolitionist": "10",
        "specializationequipcount.name.playerspecialization_gunner": "148",
        "specializationequipcount.name.playerspecialization_survivalist": "120",
        "specializationequipcount.name.playerspecialization_sharpshooter": "45",
        "specializationequipcount.name.playerspecialization_flamethrower": "7",
        "specializationequipcount.name.playerspecialization_technician": "9",
        "factionkills.npcfaction.endgame": "10625",
        "factionkills.npcfaction.militia": "9136",
        "factionkills.npcfaction.cultists": "6796",
        "factionkills.npcfaction.blackbloc": "6417",
        "sumhits": "1693722",
        "sumheadshots": "187392",
        "sumcriticalhits": "750898",
    }

    p = provider._build_player_stats("uuid-test", "case_isac_sample", Platform.UPLAY, stats_dict, {})
    assert p.total_playtime_sec == 1704415.0
    assert p.longest_rogue_sec == 220.0
    assert p.dz_level == 29
    assert p.clan_xp == 3588587
    assert p.e_credits == 1049478
    assert p.crafted_exotics == 219
    assert p.bounties_completed == 883
    assert p.ensnare_kills == 1058
    assert p.burn_kills == 4563
    assert p.bleed_kills == 1575
    assert p.shock_kills == 1756
    assert p.grenade_kills == 42
    assert p.demolitionist_kills == 2112
    assert p.gunner_kills == 0
    assert p.survivalist_kills == 2147
    assert p.sharpshooter_kills == 11726
    assert p.firewall_kills == 0
    assert p.technician_kills == 0
    assert p.black_tusk_kills == 10625
    assert p.true_sons_kills == 9136
    assert p.outcasts_kills == 6796
    assert p.hyenas_kills == 6417
    assert p.bodyshots == 1693722 - 187392
    assert p.critical_hits_per_hour > 1500
    assert p.bodyshot_pct == round((p.bodyshots / 1693722) * 100.0, 2)
    assert p.bs_to_hs_ratio == round(p.bodyshots / 187392, 2)
    assert p.hs_to_bs_ratio == round(187392 / p.bodyshots, 2)
