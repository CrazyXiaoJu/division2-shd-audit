"""
方案 C：服務專用空殼小號全自動授權、RememberMe 續期與 401 自動重試測試
使用 httpx.MockTransport 與隔離臨時路徑，不對外部伺服器發送真實登入請求，也不更動本機 .env / session。
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from src.core.browser_auth import BrowserAuthManager
from src.models import Platform
from src.providers.ubi_provider import (
    CircuitBreakerError,
    UbiServicesProvider,
    UbisoftAuthError,
)
from src.storage.cache_db import CacheDB


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """建立隔離的 CacheDB、BrowserAuthManager 與環境變數"""
    db_path = str(tmp_path / "test_cache.db")
    session_file = tmp_path / "local_session.json"
    profile_dir = tmp_path / "ubi_browser_profile"

    mgr = BrowserAuthManager(session_file=session_file, profile_dir=profile_dir)
    monkeypatch.setattr("src.core.browser_auth._browser_auth_manager", mgr)
    monkeypatch.setattr("src.providers.ubi_config.REQUEST_THROTTLE_SECONDS", 0.0)
    monkeypatch.setattr("src.providers.ubi_provider.REQUEST_THROTTLE_SECONDS", 0.0)
    monkeypatch.setenv("UBI_SERVICE_EMAIL", "")
    monkeypatch.setenv("UBI_SERVICE_PASSWORD", "")
    monkeypatch.setenv("UBI_REMEMBER_ME_TICKET", "")
    # 停用測試期間對本機真實 Ubisoft Connect 快取的讀取
    monkeypatch.setattr(mgr, "try_sync_from_launcher", lambda: False)

    return CacheDB(db_path=db_path), mgr


@pytest.mark.asyncio
async def test_service_account_login_and_statscard_parse(isolated_env):
    """驗證未登入時自動使用空殼小號 Basic Auth 取票，並解析真實 Statscards 戰績"""
    db, mgr = isolated_env
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.headers.get("authorization", "")))
        if request.url.path == "/v3/profiles/sessions":
            assert request.headers["authorization"].startswith("Basic ")
            assert request.headers["ubi-appid"] == "f68a4bb5-608a-4ff2-8123-be8ef797e0a6"
            return httpx.Response(
                200,
                json={
                    "ticket": "svc-ticket-001",
                    "sessionId": "svc-session-001",
                    "profileId": "svc-profile-001",
                    "rememberMeTicket": "rm-ticket-001",
                    "expiration": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(),
                },
            )
        if request.url.path == "/v3/profiles":
            assert request.headers["authorization"] == "Ubi_v1 t=svc-ticket-001"
            return httpx.Response(
                200,
                json={"profiles": [{"profileId": "target-uuid-1", "nameOnPlatform": "TestRealAgent"}]},
            )
        if "statscard" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "Statscards": [
                        {"statName": "TotalAbsolutePlaytime", "value": "360000"},
                        {"statName": "SumNpcKills", "value": "25000"},
                        {"statName": "SumHeadShots", "value": "10000"},
                        {"statName": "SumHits", "value": "100000"},
                        {"statName": "LatestCommendationScore", "value": "1500"},
                    ]
                },
            )
        return httpx.Response(404, json={})

    provider = UbiServicesProvider(cache_db=db, email="alt@example.com", password="alt-password")
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    try:
        stats = await provider.get_player_stats("TestRealAgent", Platform.UPLAY)
    finally:
        await provider.close()

    assert stats.username == "TestRealAgent"
    assert stats.total_playtime_hours == 100.0
    assert stats.npc_kills == 25000
    assert stats.headshot_pct == 10.0
    assert stats.commendation_score == 1500
    assert mgr.get_remember_me_ticket() == "rm-ticket-001"
    assert any(c[1] == "/v3/profiles/sessions" for c in calls)


@pytest.mark.asyncio
async def test_401_ticket_expired_auto_renews_via_remember_me(isolated_env):
    """驗證查詢遭遇 401 Ticket Expired 時，自動改用 rm_v1 續期並成功重試查詢一次"""
    db, mgr = isolated_env
    future_exp = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    mgr.save_session(
        ticket="expired-ticket-old",
        session_id="old-sid",
        expiration=future_exp,
        remember_me_ticket="rm-ticket-valid",
    )

    auth_headers_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if request.url.path == "/v3/profiles":
            auth_headers_seen.append(auth)
            if auth == "Ubi_v1 t=expired-ticket-old":
                return httpx.Response(401, json={"message": "Ticket is expired"})
            return httpx.Response(
                200,
                json={"profiles": [{"profileId": "target-uuid-2", "nameOnPlatform": "RenewedAgent"}]},
            )
        if request.url.path == "/v3/profiles/sessions":
            auth_headers_seen.append(auth)
            assert auth == "rm_v1 t=rm-ticket-valid"
            return httpx.Response(
                200,
                json={
                    "ticket": "fresh-ticket-new",
                    "sessionId": "new-sid",
                    "rememberMeTicket": "rm-ticket-rotated",
                    "expiration": future_exp,
                },
            )
        if "statscard" in request.url.path:
            return httpx.Response(
                200,
                json={"Statscards": [{"statName": "TotalAbsolutePlaytime", "value": "72000"}]},
            )
        return httpx.Response(404, json={})

    provider = UbiServicesProvider(cache_db=db)
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    try:
        stats = await provider.get_player_stats("RenewedAgent", Platform.UPLAY)
    finally:
        await provider.close()

    assert stats.username == "RenewedAgent"
    assert stats.total_playtime_hours == 20.0
    assert auth_headers_seen == [
        "Ubi_v1 t=expired-ticket-old",
        "rm_v1 t=rm-ticket-valid",
        "Ubi_v1 t=fresh-ticket-new",
    ]
    assert mgr.get_remember_me_ticket() == "rm-ticket-rotated"


@pytest.mark.asyncio
async def test_2fa_and_bad_credentials_trip_auth_circuit_breaker(isolated_env):
    """驗證遇到 2FA 或帳密錯誤時立刻觸發 auth 熔斷，阻止後續重複登入嘗試"""
    db, _ = isolated_env

    def handler_2fa(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"twoFactorAuthenticationTicket": "2fa-required"})

    provider = UbiServicesProvider(cache_db=db, email="alt2fa@example.com", password="pwd")
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler_2fa))

    try:
        with pytest.raises(UbisoftAuthError, match="2FA"):
            await provider.get_player_stats("AnyPlayer")

        # 熔斷已觸發，第二次不應該發請求，直接拋 CircuitBreakerError
        with pytest.raises(CircuitBreakerError):
            await provider.get_player_stats("AnyPlayer")
    finally:
        await provider.close()


def test_web_service_account_endpoint(isolated_env, monkeypatch, tmp_path):
    """驗證 /api/auth/service-account 與 /api/auth/service-account/clear 路由"""
    from starlette.testclient import TestClient
    from src.core.ubi_client import UbisoftClient
    from web.app import app

    db, mgr = isolated_env
    temp_env = tmp_path / ".env"
    temp_env.write_text("UBI_SERVICE_EMAIL=\nUBI_SERVICE_PASSWORD=\nUBI_REMEMBER_ME_TICKET=\n", encoding="utf-8")
    monkeypatch.setattr(mgr, "_resolve_env_file", lambda: temp_env)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/profiles/sessions":
            return httpx.Response(
                200,
                json={
                    "ticket": "web-svc-ticket",
                    "sessionId": "web-svc-sid",
                    "rememberMeTicket": "web-svc-rm",
                    "expiration": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(),
                },
            )
        return httpx.Response(404, json={})

    test_client = UbisoftClient(cache_db=db, token_cache_path=tmp_path / "token_cache.json")
    test_client._ubi_provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr("web.routes.get_ubi_client", lambda: test_client)

    with TestClient(app) as client:
        r = client.post(
            "/api/auth/service-account",
            json={"email": "team_alt@example.com", "password": "secret"},
        )
        assert r.status_code == 200
        assert "啟用" in r.json()["message"]

        status = client.get("/api/auth/status").json()
        assert status["service_account_configured"] is True
        assert status["service_email_masked"] == "te***t@example.com"
        assert status["has_remember_me"] is True
        # 確保不會回傳明文密碼
        assert "secret" not in json.dumps(status)

        r_clear = client.post("/api/auth/service-account/clear")
        assert r_clear.status_code == 200
        status_after = client.get("/api/auth/status").json()
        assert status_after["service_account_configured"] is False

