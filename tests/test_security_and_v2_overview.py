"""
資安健檢與 V2.0 管理總覽邊界測試：
- /api/admin/v2-overview RBAC (reviewer+ 允許, triage_viewer 拒絕) 與敏感欄位遮蔽
- 自訂稱號 XSS / 控制字元過濾、HEX 色碼嚴格驗證、hidden_system_tags 白名單
- IDOR 越權修改／解除他人綁定防護
- Discord OAuth2 state 防 CSRF 過期與單次消耗防重放
- 異常狀態強制揭露系統流派稱號
- /api/claim/start 長度上限與 IP 限流
"""

import json
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from src.core.discord_auth import OAUTH_STATE_COOKIE_NAME, sign_payload
from tests.test_community_reports import _setup_test_env
from web.app import app
import web.routes as web_routes


@pytest.mark.asyncio
async def test_admin_v2_overview_rbac_and_stats(monkeypatch, tmp_path):
    """驗證 /api/admin/v2-overview 僅允許 reviewer 以上角色檢視，且不洩漏敏感欄位"""
    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-v2-secret")
    await cache_db.init_db()
    monkeypatch.setenv("TEST_REVIEW_KEY", "test-rev-key")

    await cache_db.upsert_discord_user(
        discord_user_id="dc-u1",
        username="alpha_dc",
        global_name="Alpha Agent",
        avatar="",
        guild_id="",
        guild_nickname="",
    )
    await cache_db.create_claim_challenge(
        discord_user_id="dc-u1",
        guild_id="",
        ubi_profile_id="pid-v2-1",
        ubi_username="AlphaUbi",
        platform="uplay",
        verify_channel_id="acc_1",
        verify_account_name="Bot1",
        ttl_minutes=10,
    )
    await cache_db.complete_claim_profile(
        ubi_profile_id="pid-v2-1",
        ubi_username="AlphaUbi",
        platform="uplay",
        discord_user_id="dc-u1",
        guild_id="",
    )
    await cache_db.update_claimed_profile_style(
        ubi_profile_id="pid-v2-1",
        discord_user_id="dc-u1",
        name_style="gradient",
        name_color_primary="#FF6B00",
        name_color_secondary="#38BDF8",
        custom_titles=[{"title_text": "暗區老兵", "badge_style": "gold"}],
        hide_system_tags=True,
    )

    with TestClient(app) as tc:
        # 1. 未登入 -> 403
        assert tc.get("/api/admin/v2-overview").status_code == 403

        # 2. triage_viewer -> 403
        monkeypatch.setenv("TEST_REVIEW_KEY_ROLE", "triage_viewer")
        assert tc.get("/api/admin/v2-overview", headers={"X-Admin-Key": "test-rev-key"}).status_code == 403

        # 3. reviewer -> 200
        monkeypatch.setenv("TEST_REVIEW_KEY_ROLE", "reviewer")
        r_rev = tc.get("/api/admin/v2-overview", headers={"X-Admin-Key": "test-rev-key"})
        assert r_rev.status_code == 200
        data = r_rev.json()
        assert data["kpi"]["users_total"] == 1
        assert data["kpi"]["claimed_profiles_total"] == 1
        assert data["kpi"]["challenges_24h"]["verified"] == 1
        assert data["customization"]["name_effect_enabled_count"] == 1
        assert data["customization"]["name_effect_breakdown"].get("gradient") == 1
        assert data["customization"]["custom_title_profiles_count"] == 1
        assert data["customization"]["hide_system_tags_count"] == 1
        assert len(data["profiles"]) == 1
        assert data["profiles"][0]["ubi_username"] == "AlphaUbi"

        # 確認不洩漏 discord_user_id / token / secret
        raw_dump = json.dumps(data)
        assert "dc-u1" not in raw_dump
        assert "access_token" not in raw_dump
        assert "session_secret" not in raw_dump

        # 4. 搜尋過濾
        r_search = tc.get("/api/admin/v2-overview?q=NoMatchName", headers={"X-Admin-Key": "owner-v2-secret"})
        assert r_search.status_code == 200
        assert r_search.json()["profiles"] == []


@pytest.mark.asyncio
async def test_security_xss_hex_whitelist_and_idor(monkeypatch, tmp_path):
    """驗證 XSS 過濾、HEX 色碼驗證、hidden_system_tags 白名單與 IDOR 越權防護"""
    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-sec-key")
    await cache_db.init_db()
    monkeypatch.setenv("SESSION_SECRET", "unit-test-sec-secret-9999")

    await cache_db.upsert_discord_user(
        discord_user_id="owner-uid", username="owner_dc", global_name="Owner", avatar="", guild_id="", guild_nickname=""
    )
    await cache_db.upsert_discord_user(
        discord_user_id="attacker-uid", username="atk_dc", global_name="Attacker", avatar="", guild_id="", guild_nickname=""
    )
    await cache_db.complete_claim_profile(
        ubi_profile_id="pid-sec-1",
        ubi_username="TargetAgent",
        platform="uplay",
        discord_user_id="owner-uid",
        guild_id="",
    )

    owner_cookie = sign_payload({"uid": "owner-uid", "gid": ""}, ttl_seconds=3600)
    attacker_cookie = sign_payload({"uid": "attacker-uid", "gid": ""}, ttl_seconds=3600)

    with TestClient(app) as tc:
        # 1. IDOR: 攻擊者嘗試修改他人特效或解除綁定 -> 403
        tc.cookies.set(web_routes.DISCORD_SESSION_COOKIE_NAME, attacker_cookie)
        r_idor_put = tc.put(
            "/api/claim/profile/pid-sec-1/style",
            json={"name_style": "solid", "name_color_primary": "#FF6B00"},
        )
        assert r_idor_put.status_code == 403
        r_idor_del = tc.delete("/api/claim/profile/pid-sec-1")
        assert r_idor_del.status_code == 403

        # 2. 非法 HEX 色碼（CSS 注入）-> 400
        tc.cookies.set(web_routes.DISCORD_SESSION_COOKIE_NAME, owner_cookie)
        r_bad_hex = tc.put(
            "/api/claim/profile/pid-sec-1/style",
            json={"name_style": "solid", "name_color_primary": "red;background:url(x)"},
        )
        assert r_bad_hex.status_code == 400

        # 3. 非白名單 hidden_system_tags -> 400
        r_bad_tag = tc.put(
            "/api/claim/profile/pid-sec-1/style",
            json={"name_style": "none", "hidden_system_tags": ["<script>alert(1)</script>"]},
        )
        assert r_bad_tag.status_code == 400

        # 4. 自訂稱號 XSS 標籤剝除
        r_xss = tc.put(
            "/api/claim/profile/pid-sec-1/style",
            json={
                "name_style": "none",
                "custom_titles": [{"title_text": "<script>alert(1)</script>暗區特工<img src=x>", "badge_style": "gold"}],
            },
        )
        assert r_xss.status_code == 200
        saved_title = r_xss.json()["claimed_profile"]["custom_titles"][0]["title_text"]
        assert "<" not in saved_title and ">" not in saved_title
        assert "暗區特工" in saved_title


@pytest.mark.asyncio
async def test_security_oauth_state_replay_and_expiration(monkeypatch, tmp_path):
    """驗證 Discord OAuth2 state 不可過期使用，且單次消耗後不可重放"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-oauth-sec")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "cid")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "csec")
    monkeypatch.setenv("DISCORD_REDIRECT_URI", "http://localhost:8000/auth/discord/callback")
    monkeypatch.setenv("DISCORD_ALLOWED_GUILD_IDS", "")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-oauth-replay-123")
    web_routes._consumed_oauth_states.clear()

    async def fake_exchange(code: str):
        return {"access_token": f"tok-{code}"}

    async def fake_fetch_user(access_token: str):
        return {"id": "777666555", "username": "replay_test", "global_name": "Replay Test", "avatar": ""}

    monkeypatch.setattr(web_routes, "exchange_code_for_token", fake_exchange)
    monkeypatch.setattr(web_routes, "fetch_discord_user", fake_fetch_user)

    with TestClient(app) as tc:
        # 1. 取得合法 state 與 state cookie
        r_login = tc.get("/auth/discord/login", follow_redirects=False)
        state = parse_qs(urlparse(r_login.headers["location"]).query)["state"][0]
        saved_state_cookie = tc.cookies.get(OAUTH_STATE_COOKIE_NAME)
        assert saved_state_cookie

        # 2. 首次回調成功
        r1 = tc.get(f"/auth/discord/callback?code=c1&state={state}", follow_redirects=False)
        assert r1.status_code == 302
        assert "discord_auth=ok" in r1.headers["location"]

        # 3. 攻擊者攜帶同一個 state cookie 與 state 參數重放 -> 必須拒絕
        tc.cookies.set(OAUTH_STATE_COOKIE_NAME, saved_state_cookie)
        r_replay = tc.get(f"/auth/discord/callback?code=c2&state={state}", follow_redirects=False)
        assert r_replay.status_code == 302
        assert "discord_auth_error=invalid_state" in r_replay.headers["location"]

        # 4. 過期 state -> 拒絕
        import time as _time
        expired_cookie = sign_payload({"state": "expired-st"}, ttl_seconds=5)
        future_ts = _time.time() + 60.0
        monkeypatch.setattr("src.core.discord_auth.time.time", lambda: future_ts)
        tc.cookies.set(OAUTH_STATE_COOKIE_NAME, expired_cookie)
        r_exp = tc.get("/auth/discord/callback?code=c3&state=expired-st", follow_redirects=False)
        assert r_exp.status_code == 302
        assert "discord_auth_error=invalid_state" in r_exp.headers["location"]


@pytest.mark.asyncio
async def test_anomaly_forces_reveal_of_system_playstyle_tags(monkeypatch, tmp_path):
    """驗證異常狀態（is_clean_no_anomaly=False）時，即使玩家勾選隱藏系統流派稱號仍強制公開"""
    _, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-anomaly-tag")
    await cache_db.init_db()
    await cache_db.upsert_discord_user(
        discord_user_id="dc-anom", username="anom", global_name="Anom", avatar="", guild_id="", guild_nickname=""
    )
    await cache_db.complete_claim_profile(
        ubi_profile_id="pid-anom-1",
        ubi_username="AnomAgent",
        platform="uplay",
        discord_user_id="dc-anom",
        guild_id="",
    )
    await cache_db.update_claimed_profile_style(
        ubi_profile_id="pid-anom-1",
        discord_user_id="dc-anom",
        hide_system_tags=True,
        hidden_system_tags=["ALL_RED_STRIKER"],
    )

    base_tags = [
        {"code": "ALL_RED_STRIKER", "label": "全紅突襲", "is_custom": False},
        {"code": "HEADHUNTER_SNIPER", "label": "獵頭狙擊", "is_custom": False},
    ]

    clean_merged = await web_routes._merge_custom_and_playstyle_tags(
        cache_db, "pid-anom-1", base_tags, is_clean_no_anomaly=True
    )
    assert [t["code"] for t in clean_merged if not t.get("is_custom")] == ["HEADHUNTER_SNIPER"]

    anom_merged = await web_routes._merge_custom_and_playstyle_tags(
        cache_db, "pid-anom-1", base_tags, is_clean_no_anomaly=False
    )
    assert {t["code"] for t in anom_merged if not t.get("is_custom")} == {"ALL_RED_STRIKER", "HEADHUNTER_SNIPER"}


@pytest.mark.asyncio
async def test_claim_start_length_and_rate_limit(monkeypatch, tmp_path):
    """驗證 /api/claim/start 輸入長度上限與 IP 限流防護"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-rl-key")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-rl-secret-123")
    web_routes._claim_ip_rate_limiter.reset()
    uid_cookie = sign_payload({"uid": "rl-user", "gid": ""}, ttl_seconds=3600)

    with TestClient(app) as tc:
        tc.cookies.set(web_routes.DISCORD_SESSION_COOKIE_NAME, uid_cookie)
        # 超過 64 字元 -> 400
        r_long = tc.post("/api/claim/start", json={"username": "A" * 65, "platform": "uplay"})
        assert r_long.status_code == 400

        # 超過 20 次 -> 429
        for _ in range(19):
            tc.post("/api/claim/start", json={"username": "A" * 65, "platform": "uplay"})
        r_rl = tc.post("/api/claim/start", json={"username": "AgentOK", "platform": "uplay"})
        assert r_rl.status_code == 429


@pytest.mark.asyncio
async def test_ubi_verify_cross_platform_console_uplay_matching(monkeypatch):
    """驗證 PSN/Xbox 玩家送出 Ubisoft Connect 好友邀請時，好友清單回傳 uplay profileId 或 userId 仍可成功比對並拒絕邀請"""
    from src.core.ubi_verify import UbiVerifyClient

    vc = UbiVerifyClient()
    declined_urls = []

    class FakeResp:
        def __init__(self, status_code: int, payload=None):
            self.status_code = status_code
            self._payload = payload or {}

        def json(self):
            return self._payload

    class FakeHttpClient:
        async def get(self, url, headers=None, params=None):
            if "/friends" in url:
                return FakeResp(200, {
                    "friends": [
                        {"pid": "uplay-pid-999", "state": "PendingReceivedInvite"}
                    ]
                })
            if "/v3/profiles" in url and params and "profileIds" in params:
                return FakeResp(200, {
                    "profiles": [
                        {"profileId": "psn-pid-123", "userId": "ubi-user-888", "platformType": "psn"}
                    ]
                })
            if "/v3/profiles" in url and params and "userId" in params:
                return FakeResp(200, {
                    "profiles": [
                        {"profileId": "psn-pid-123", "userId": "ubi-user-888", "platformType": "psn"},
                        {"profileId": "uplay-pid-999", "userId": "ubi-user-888", "platformType": "uplay"},
                    ]
                })
            return FakeResp(404, {})

        async def delete(self, url, headers=None):
            declined_urls.append(url)
            return FakeResp(204, {})

    class FakeProv:
        channel_name = "acc_5_jp4"
        client = FakeHttpClient()

        async def get_valid_session(self):
            return ("tkt", "sess", "app")

        async def _throttle(self):
            return None

        def _get_auth_manager(self):
            class _M:
                def get_session_data(self):
                    return {"profile_id": "verify-bot-pid"}
            return _M()

    class FakeUbiClient:
        def get_verify_channel_provider(self, channel_id=None):
            return FakeProv()

    import src.core.ubi_verify as uv_mod
    monkeypatch.setattr(uv_mod, "get_ubi_client", lambda: FakeUbiClient())

    matched = await vc.is_friend_request_pending("psn-pid-123", channel_id="acc_5_jp4", allow_dev_mock=False)
    assert matched is True

    ok_decline = await vc.decline_friend_request("psn-pid-123", channel_id="acc_5_jp4", allow_dev_mock=False)
    assert ok_decline is True
    assert declined_urls == ["https://public-ubiservices.ubi.com/v3/profiles/verify-bot-pid/friends/uplay-pid-999"]


@pytest.mark.asyncio
async def test_population_benchmark_cache_single_flight_and_pr_consistency(monkeypatch, tmp_path):
    """驗證母體 PR 快取於高併發冷啟動時僅重建一次（Single-Flight），且 PR 計算結果一致"""
    import asyncio
    from src.core.benchmarks import PopulationBenchmarkCache
    from src.models import Platform, PlayerStats

    _, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-pr-test")
    await cache_db.init_db()
    for i in range(5):
        await cache_db.set_cached_player(
            PlayerStats(
                profile_id=f"pr-pid-{i}",
                username=f"PRAgent{i}",
                platform=Platform.UPLAY,
                total_playtime_hours=100.0,
                npc_kills=10000 + i * 2000,
                headshot_hits=4000 + i * 500,
                weapon_hits=40000,
                open_world_xp=5000000 + i * 1000000,
            )
        )

    bench = PopulationBenchmarkCache(ttl_seconds=300)
    db_calls = 0
    orig_loader = cache_db.get_latest_cached_players_for_benchmark

    async def counting_loader():
        nonlocal db_calls
        db_calls += 1
        await asyncio.sleep(0.05)
        return await orig_loader()

    monkeypatch.setattr(cache_db, "get_latest_cached_players_for_benchmark", counting_loader)

    target = PlayerStats(
        profile_id="pr-pid-2",
        username="PRAgent2",
        platform=Platform.UPLAY,
        total_playtime_hours=100.0,
        npc_kills=14000,
        headshot_hits=5000,
        weapon_hits=40000,
        open_world_xp=7000000,
    )
    results = await asyncio.gather(*[bench.evaluate_player_pr(cache_db, target) for _ in range(15)])
    assert db_calls == 1
    first_metrics = results[0]["metrics"]
    for res in results[1:]:
        assert res["metrics"] == first_metrics


@pytest.mark.asyncio
async def test_audit_response_lru_cache_and_invalidation(monkeypatch, tmp_path):
    """驗證 POST /api/audit 短效 LRU 快取命中與 force_refresh 主動失效"""
    from src.analyzer.engine import AnalysisEngine
    from src.models import Platform, PlayerStats

    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-lru-test")
    await cache_db.init_db()
    web_routes.clear_audit_response_cache()
    monkeypatch.setenv("FORCE_REFRESH_COOLDOWN_SECONDS", "0")

    sample = PlayerStats(
        profile_id="lru-pid-1",
        username="LruAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=200.0,
        npc_kills=15000,
    )
    await cache_db.set_cached_player(sample)

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return sample

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)

    analyze_calls = 0
    orig_analyze = AnalysisEngine.analyze

    def counting_analyze(*args, **kwargs):
        nonlocal analyze_calls
        analyze_calls += 1
        return orig_analyze(*args, **kwargs)

    monkeypatch.setattr(AnalysisEngine, "analyze", counting_analyze)

    with TestClient(app) as tc:
        r1 = tc.post("/api/audit", json={"username": "LruAgent", "platform": "uplay", "force_refresh": False})
        assert r1.status_code == 200
        r2 = tc.post("/api/audit", json={"username": "LruAgent", "platform": "uplay", "force_refresh": False})
        assert r2.status_code == 200
        assert analyze_calls == 1  # 第二次直接命中 LRU，跳過重複評分與組裝

        # force_refresh=True 應主動清快取並重算
        r3 = tc.post("/api/audit", json={"username": "LruAgent", "platform": "uplay", "force_refresh": True})
        assert r3.status_code == 200
        assert analyze_calls == 2


@pytest.mark.asyncio
async def test_per_channel_outbound_throttle_concurrent():
    """驗證 12 通道採用 per-channel 獨立節流鎖，不同通道可真正併發不互相卡死"""
    import asyncio
    import time
    from src.providers.ubi_provider import _GlobalOutboundThrottle

    thr = _GlobalOutboundThrottle()
    t0 = time.monotonic()
    # 不同通道併發執行：應僅耗時 ~0.0s（首次皆無須等待），接著各自再打一次應耗時 ~0.25s（而非 0.5s）
    await asyncio.gather(
        thr.wait_turn(0.25, channel_name="acc_1_jp"),
        thr.wait_turn(0.25, channel_name="acc_2_tw"),
    )
    await asyncio.gather(
        thr.wait_turn(0.25, channel_name="acc_1_jp"),
        thr.wait_turn(0.25, channel_name="acc_2_tw"),
    )
    elapsed = time.monotonic() - t0
    assert 0.20 <= elapsed < 0.45


@pytest.mark.asyncio
async def test_audit_bytes_lru_cache_hit_and_invalidation(monkeypatch, tmp_path):
    """驗證 POST /api/audit 預序列化 bytes LRU 命中時跳過 SQLite 查詢，且 set_cached_player 會主動失效"""
    from src.models import Platform, PlayerStats

    _, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-bytes-lru")
    await cache_db.init_db()
    web_routes.clear_audit_response_cache()

    sample = PlayerStats(
        profile_id="bytes-pid-1",
        username="BytesAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=150.0,
        npc_kills=12000,
    )
    await cache_db.set_cached_player(sample)

    db_get_calls = 0
    orig_get_cached = cache_db.get_cached_player

    async def counting_get_cached(*args, **kwargs):
        nonlocal db_get_calls
        db_get_calls += 1
        return await orig_get_cached(*args, **kwargs)

    monkeypatch.setattr(cache_db, "get_cached_player", counting_get_cached)

    with TestClient(app) as tc:
        r1 = tc.post("/api/audit", json={"username": "BytesAgent", "platform": "uplay", "force_refresh": False})
        assert r1.status_code == 200
        calls_after_first = db_get_calls
        assert calls_after_first >= 1

        # 第二次應直接命中預序列化 bytes LRU，不再觸碰 SQLite get_cached_player
        r2 = tc.post("/api/audit", json={"username": "BytesAgent", "platform": "uplay", "force_refresh": False})
        assert r2.status_code == 200
        assert r2.json()["player"]["username"] == "BytesAgent"
        assert db_get_calls == calls_after_first

        # 寫入新快取應主動失效 bytes LRU
        updated = PlayerStats(
            profile_id="bytes-pid-1",
            username="BytesAgent",
            platform=Platform.UPLAY,
            total_playtime_hours=180.0,
            npc_kills=14000,
        )
        await cache_db.set_cached_player(updated)
        r3 = tc.post("/api/audit", json={"username": "BytesAgent", "platform": "uplay", "force_refresh": False})
        assert r3.status_code == 200
        assert r3.json()["player"]["total_playtime_hours"] == 180.0
        assert db_get_calls > calls_after_first




