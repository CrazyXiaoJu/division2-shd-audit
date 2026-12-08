import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pyotp
import pytest

from src.core.alerts import build_weekly_health_report_embed, get_owner_alert_notifier
from src.core.browser_auth import BrowserAuthManager, atomic_write_json
from src.core.ubi_client import UbisoftClient
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import UbiServicesProvider
from src.storage.cache_db import CacheDB
from web.routes import build_weekly_health_summary


def test_atomic_write_json_and_session_save(tmp_path):
    target = tmp_path / "local_session_acc4.json"
    atomic_write_json(target, {"ticket": "t1", "remember_me_ticket": "rm1"})
    assert target.exists()
    assert list(tmp_path.glob("*.tmp")) == []
    assert json.loads(target.read_text(encoding="utf-8"))["ticket"] == "t1"

    mgr = BrowserAuthManager(session_file=target, sync_global_mirrors=False)
    mgr.save_session(
        ticket="t2",
        session_id="sid2",
        expiration=(datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(),
        remember_me_ticket="rm2",
    )
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["ticket"] == "t2"
    assert saved["remember_me_ticket"] == "rm2"
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.asyncio
async def test_layer2_2fa_pure_http_relogin_and_safe_skip(monkeypatch, tmp_path):
    secret = pyotp.random_base32()
    session_file = tmp_path / "local_session_acc4.json"
    db = CacheDB(db_path=str(tmp_path / "acc4.db"))
    await db.init_db()

    # 未填帳密時應安全跳過第 2 層
    prov_no_creds = UbiServicesProvider(
        cache_db=db,
        channel_name="acc_4_jp3",
        session_file=session_file,
        use_sqlite_session=False,
        env_remember_me_var="UBI_ACC4_REMEMBER_ME_TICKET",
    )
    assert await prov_no_creds.relogin_with_credentials_and_2fa() is None

    # 設定帳密與 TOTP_SECRET 後，模擬 Basic Auth -> 2FA Challenge -> ubi_2fa_v1 + Ubi-2faCode 成功補登
    monkeypatch.setenv("UBI_ACC4_EMAIL", "agent4@example.com")
    monkeypatch.setenv("UBI_ACC4_PASSWORD", "pass1234")
    monkeypatch.setenv("UBI_ACC4_TOTP_SECRET", secret)

    calls = []

    async def fake_post(url, headers=None, json=None):
        calls.append({"url": url, "headers": headers or {}, "json": json})
        req = httpx.Request("POST", url)
        if len(calls) == 1:
            assert headers["Authorization"].startswith("Basic ")
            return httpx.Response(
                200,
                json={"twoFactorAuthenticationTicket": "twofa-temp-ticket"},
                request=req,
            )
        assert headers["Authorization"] == "ubi_2fa_v1 t=twofa-temp-ticket"
        assert pyotp.TOTP(secret).verify(headers["Ubi-2faCode"], valid_window=1)
        return httpx.Response(
            200,
            json={
                "ticket": "fresh-ubi-ticket",
                "sessionId": "fresh-sid",
                "expiration": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(),
                "rememberMeTicket": "fresh-rm-ticket",
            },
            request=req,
        )

    prov = UbiServicesProvider(
        cache_db=db,
        channel_name="acc_4_jp3",
        session_file=session_file,
        use_sqlite_session=False,
        env_remember_me_var="UBI_ACC4_REMEMBER_ME_TICKET",
    )
    monkeypatch.setattr(prov.client, "post", fake_post)
    monkeypatch.setattr(prov, "_throttle", AsyncMock())

    res = await prov.relogin_with_credentials_and_2fa()
    assert res is not None
    assert res[0] == "fresh-ubi-ticket"
    saved = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved["remember_me_ticket"] == "fresh-rm-ticket"
    assert await db.get_kv("channel_last_renew:acc_4_jp3") is not None


@pytest.mark.asyncio
async def test_auth_two_strike_paused_breaker_and_discord_alert(monkeypatch, tmp_path):
    monkeypatch.setenv("UBI_ACC2_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC2_SESSION_PATH", str(tmp_path / "local_session_acc2.json"))
    db = CacheDB(db_path=str(tmp_path / "paused.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)

    prov2 = client._ubi_provider_acc2
    assert prov2 is not None
    monkeypatch.setattr(prov2, "renew_via_remember_me", AsyncMock(return_value=None))
    monkeypatch.setattr(prov2, "relogin_with_credentials_and_2fa", AsyncMock(return_value=None))

    paused_alerts = []

    async def fake_paused_alert(channel_name, consecutive_failures, reason):
        paused_alerts.append((channel_name, consecutive_failures, reason))
        return True

    monkeypatch.setattr(get_owner_alert_notifier(), "notify_channel_paused", fake_paused_alert)

    # 第 1 次失敗尚未 PAUSED
    assert await client.renew_channel_two_layer(prov2, force=True) is False
    assert client.is_channel_paused("acc_2_tw") is False
    assert len(paused_alerts) == 0

    # 第 2 次連續失敗立即標記 PAUSED 並發送警報
    assert await client.renew_channel_two_layer(prov2, force=True) is False
    assert client.is_channel_paused("acc_2_tw") is True
    assert len(paused_alerts) == 1
    assert paused_alerts[0][0] == "acc_2_tw"

    # 已 PAUSED 後不再重複打外部請求
    prov2.renew_via_remember_me.reset_mock()
    assert await client.renew_channel_two_layer(prov2, force=True) is False
    prov2.renew_via_remember_me.assert_not_called()


@pytest.mark.asyncio
async def test_429_exponential_backoff_isolation_and_recovery(monkeypatch, tmp_path):
    monkeypatch.setenv("UBI_ACC2_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC2_SESSION_PATH", str(tmp_path / "local_session_acc2.json"))
    db = CacheDB(db_path=str(tmp_path / "cooldown.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)
    client._rr_index = 0

    prov1, prov2 = client.get_channel_providers()

    async def fail_429(*args, **kwargs):
        raise httpx.ReadTimeout("429 / timeout")

    async def ok_stats(username, platform=Platform.UPLAY, **kwargs):
        return PlayerStats(username=username, platform=platform, profile_id="pid-ok")

    monkeypatch.setattr(prov1, "get_player_stats", fail_429)
    monkeypatch.setattr(prov2, "get_player_stats", AsyncMock(side_effect=ok_stats))

    # 第一次查詢：acc_1_jp 失敗後自動切換至 acc_2_tw 成功，且 acc_1_jp 進入 15 分鐘冷卻
    res = await client.get_player_stats("AgentA", force_refresh=True)
    assert res.profile_id == "pid-ok"
    assert client.is_channel_in_cooldown("acc_1_jp") is True
    assert client._query_backoff_level["acc_1_jp"] == 1

    # 第二次查詢應跳過冷卻中的 acc_1_jp，直接使用 acc_2_tw
    monkeypatch.setattr(prov1, "get_player_stats", AsyncMock(side_effect=ok_stats))
    await client.get_player_stats("AgentB", force_refresh=True)
    prov1.get_player_stats.assert_not_called()

    # 冷卻期滿自動探測復原
    client._query_cooldown_until["acc_1_jp"] = 1.0
    assert client.is_channel_in_cooldown("acc_1_jp") is False
    await client.get_player_stats("AgentC", force_refresh=True)
    assert client._query_backoff_level["acc_1_jp"] == 0


@pytest.mark.asyncio
async def test_weekly_report_nine_channels_overview(tmp_path):
    db = CacheDB(db_path=str(tmp_path / "weekly9.db"))
    await db.init_db()
    await db.record_telemetry_event("channel_query", "acc_1_jp")
    await db.record_telemetry_event("rate_limit_429", "acc_2_tw")
    await db.set_kv("channel_last_renew:acc_1_jp", datetime.now(timezone.utc).isoformat())

    client = UbisoftClient(cache_db=db, use_mock=False)
    summary = await build_weekly_health_summary(client)
    assert len(summary["channels"]) == 11
    assert summary["channels"][0]["queries_7d"] == 1
    assert summary["channels"][1]["rate_limit_429_7d"] == 1

    embed = build_weekly_health_report_embed(summary, is_test=True)
    field_names = [f["name"] for f in embed["fields"]]
    assert "📡 11 通道詳細總覽 (UTC+8)" in field_names
    overview_val = next(f["value"] for f in embed["fields"] if f["name"].startswith("📡"))
    assert "通道 1" in overview_val
    assert "通道 11" in overview_val


@pytest.mark.asyncio
async def test_eleven_channel_acc11_us_loading_and_health(monkeypatch, tmp_path):
    monkeypatch.setenv("UBI_ACC11_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC11_PROXY_URL", "socks5://127.0.0.1:10818")
    monkeypatch.setenv("UBI_ACC11_SESSION_PATH", str(tmp_path / "local_session_acc11.json"))

    db = CacheDB(db_path=str(tmp_path / "acc11.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)

    channel_names = [p.channel_name for p in client._providers]
    assert "acc_11_us" in channel_names
    health = client.get_channels_health()
    assert "acc_11_us" in health
