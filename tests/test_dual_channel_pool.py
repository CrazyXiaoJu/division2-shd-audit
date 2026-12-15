"""
單元測試：雙 IP 雙帳號憑證池（輪詢分流、短逾時 Failover、獨立狀態檔與 /health 安全輸出）
"""

import httpx
import pytest
from starlette.testclient import TestClient

from src.core.ubi_client import UbisoftClient
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import CircuitBreakerError, PlayerNotFoundError
from src.storage.cache_db import CacheDB
from tests.test_community_reports import _setup_test_env
from web.app import app


@pytest.mark.asyncio
async def test_dual_channel_round_robin_and_seamless_failover(monkeypatch, tmp_path):
    """驗證雙通道輪詢分流、代理斷線／429 立即無縫 Failover，且 404 不誤切備援"""
    acc2_file = tmp_path / "local_session_acc2.json"
    monkeypatch.setenv("UBI_ACC2_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC2_PROXY_URL", "socks5://127.0.0.1:10810")
    monkeypatch.setenv("UBI_ACC2_SESSION_PATH", str(acc2_file))
    monkeypatch.setenv("UBI_ACC2_CONNECT_TIMEOUT", "2.5")

    db = CacheDB(db_path=str(tmp_path / "dual_pool.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)

    providers = client.get_channel_providers()
    assert [p.channel_name for p in providers] == ["acc_1_jp", "acc_2_tw"]
    assert providers[0].proxy_url is None
    assert providers[1].proxy_url == "socks5://127.0.0.1:10810"
    assert providers[1].connect_timeout == 2.5
    assert providers[1].use_sqlite_session is False

    call_log = []

    async def fake_acc1(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
        call_log.append(("acc_1_jp", username))
        if username == "MissingAgent":
            raise PlayerNotFoundError("not found")
        return PlayerStats(username=username, profile_id=f"pid-{username}", platform=platform, total_playtime_hours=100.0)

    fail_acc2 = {"mode": None}

    async def fake_acc2(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
        call_log.append(("acc_2_tw", username))
        if fail_acc2["mode"] == "timeout":
            raise httpx.ConnectTimeout("proxy timeout")
        if fail_acc2["mode"] == "429":
            raise CircuitBreakerError("query:acc_2_tw", 60, "HTTP 429")
        return PlayerStats(username=username, profile_id=f"pid-{username}", platform=platform, total_playtime_hours=120.0)

    monkeypatch.setattr(providers[0], "get_player_stats", fake_acc1)
    monkeypatch.setattr(providers[1], "get_player_stats", fake_acc2)

    # 1. 正常輪詢：第 1 筆走 acc_1_jp，第 2 筆走 acc_2_tw
    s1 = await client.get_player_stats("AgentOne", Platform.UPLAY, mode="live", force_refresh=True)
    s2 = await client.get_player_stats("AgentTwo", Platform.UPLAY, mode="live", force_refresh=True)
    assert s1.username == "AgentOne"
    assert s2.username == "AgentTwo"
    assert call_log == [("acc_1_jp", "AgentOne"), ("acc_2_tw", "AgentTwo")]

    # 2. acc_2_tw 代理短逾時 -> 立即無縫切換回 acc_1_jp 重試成功
    call_log.clear()
    fail_acc2["mode"] = "timeout"
    client._rr_index = 1  # 強制先選 acc_2_tw
    s3 = await client.get_player_stats("AgentThree", Platform.UPLAY, mode="live", force_refresh=True)
    assert s3.username == "AgentThree"
    assert call_log == [("acc_2_tw", "AgentThree"), ("acc_1_jp", "AgentThree")]

    # 3. acc_2_tw 遇 429 -> 立即無縫切換回 acc_1_jp 重試成功
    call_log.clear()
    client._query_cooldown_until.clear()
    fail_acc2["mode"] = "429"
    client._rr_index = 1
    s4 = await client.get_player_stats("AgentFour", Platform.UPLAY, mode="live", force_refresh=True)
    assert s4.username == "AgentFour"
    assert call_log == [("acc_2_tw", "AgentFour"), ("acc_1_jp", "AgentFour")]

    # 4. 404 PlayerNotFoundError 屬於正常業務回應，絕不切換備援
    call_log.clear()
    client._rr_index = 0
    with pytest.raises(PlayerNotFoundError):
        await client.get_player_stats("MissingAgent", Platform.UPLAY, mode="live", force_refresh=True)
    assert call_log == [("acc_1_jp", "MissingAgent")]

    await client.close()


def test_health_exposes_channel_status_without_secrets(monkeypatch, tmp_path):
    """驗證 /health 公開請求僅回傳必要健康狀態；帶管理員金鑰或 INTERNAL_ADMIN_TOKEN 才回傳詳細遙測與匿名化通道，且絕不暴露內部代號、IP 或密鑰"""
    acc2_file = tmp_path / "local_session_acc2.json"
    monkeypatch.setenv("UBI_ACC2_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC2_PROXY_URL", "socks5://127.0.0.1:10810")
    monkeypatch.setenv("UBI_ACC2_SESSION_PATH", str(acc2_file))
    monkeypatch.setenv("UBI_ACC2_REMEMBER_ME_TICKET", "super-secret-rm-token-xyz")
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "internal-health-token-xyz")

    _setup_test_env(monkeypatch, tmp_path, admin_key="health-test-key")
    with TestClient(app) as tc:
        # 1. 未驗證公開請求：只含最小健康狀態，不含遙測或節點明細
        r_pub = tc.get("/health")
        assert r_pub.status_code == 200
        pub_data = r_pub.json()
        assert pub_data["status"] in ("ok", "degraded")
        assert pub_data["version"] == "2.2.0"
        assert pub_data["channels_total"] == 2
        assert pub_data["channels_active"] == pub_data["channels_online"]
        for hidden_key in (
            "uptime_seconds",
            "memory_rss_mb",
            "credential_remaining_seconds",
            "has_remember_me",
            "channels",
            "cached_players",
        ):
            assert hidden_key not in pub_data

        # 2. 帶管理員金鑰：回傳完整遙測與匿名化通道明細
        r_admin = tc.get("/health", headers={"X-Admin-Key": "health-test-key"})
        assert r_admin.status_code == 200
        text = r_admin.text
        data = r_admin.json()
        assert "channels" in data
        assert isinstance(data["channels"], list)
        assert data["channels_total"] == 2
        assert [c["label"] for c in data["channels"]] == ["節點 01", "節點 02"]
        assert all(c["status"] in ("online", "degraded") for c in data["channels"])
        assert all(isinstance(c["online"], bool) for c in data["channels"])
        for telemetry_key in (
            "uptime_seconds",
            "memory_rss_mb",
            "credential_remaining_seconds",
            "has_remember_me",
            "cached_players",
        ):
            assert telemetry_key in data
        # 嚴格確認不含任何內部通道代號、代理位址、IP 或機密字串
        for forbidden in ("acc_1_jp", "acc_2_tw", "acc_3_jp2", "10810", "socks5", "super-secret-rm-token-xyz"):
            assert forbidden not in text

        # 3. 錯誤金鑰降級為公開回應（不暴露遙測）
        r_bad = tc.get("/health", headers={"X-Admin-Key": "wrong-key"})
        assert r_bad.status_code == 200
        assert "channels" not in r_bad.json()
        assert "cached_players" not in r_bad.json()


@pytest.mark.asyncio
async def test_three_channel_round_robin_and_failover(monkeypatch, tmp_path):
    """驗證三通道 (acc_1_jp + acc_2_tw + acc_3_jp2) 輪詢分流、多重 Failover 與 /health 零外洩"""
    monkeypatch.setenv("UBI_ACC2_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC2_PROXY_URL", "socks5://127.0.0.1:10810")
    monkeypatch.setenv("UBI_ACC2_SESSION_PATH", str(tmp_path / "local_session_acc2.json"))
    monkeypatch.setenv("UBI_ACC3_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC3_PROXY_URL", "socks5://127.0.0.1:10811")
    monkeypatch.setenv("UBI_ACC3_SESSION_PATH", str(tmp_path / "local_session_acc3.json"))
    monkeypatch.setenv("UBI_ACC3_REMEMBER_ME_TICKET", "super-secret-acc3-token")

    db = CacheDB(db_path=str(tmp_path / "tri_pool.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)

    providers = client.get_channel_providers()
    assert [p.channel_name for p in providers] == ["acc_1_jp", "acc_2_tw", "acc_3_jp2"]
    assert providers[2].proxy_url == "socks5://127.0.0.1:10811"
    assert providers[2].use_sqlite_session is False

    call_log = []

    def make_fake(ch_name, should_fail=False):
        async def _fn(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
            call_log.append((ch_name, username))
            if should_fail:
                raise httpx.ConnectTimeout(f"{ch_name} timeout")
            return PlayerStats(username=username, profile_id=f"pid-{username}", platform=platform, total_playtime_hours=80.0)
        return _fn

    monkeypatch.setattr(providers[0], "get_player_stats", make_fake("acc_1_jp"))
    monkeypatch.setattr(providers[1], "get_player_stats", make_fake("acc_2_tw"))
    monkeypatch.setattr(providers[2], "get_player_stats", make_fake("acc_3_jp2"))

    # 三通道依序輪詢
    await client.get_player_stats("A1", Platform.UPLAY, mode="live", force_refresh=True)
    await client.get_player_stats("A2", Platform.UPLAY, mode="live", force_refresh=True)
    await client.get_player_stats("A3", Platform.UPLAY, mode="live", force_refresh=True)
    assert call_log == [("acc_1_jp", "A1"), ("acc_2_tw", "A2"), ("acc_3_jp2", "A3")]

    # acc_2_tw 與 acc_3_jp2 同時故障 -> 自動無縫切換至健康的 acc_1_jp
    call_log.clear()
    monkeypatch.setattr(providers[1], "get_player_stats", make_fake("acc_2_tw", should_fail=True))
    monkeypatch.setattr(providers[2], "get_player_stats", make_fake("acc_3_jp2", should_fail=True))
    client._rr_index = 1
    s = await client.get_player_stats("A4", Platform.UPLAY, mode="live", force_refresh=True)
    assert s.username == "A4"
    assert call_log == [("acc_2_tw", "A4"), ("acc_3_jp2", "A4"), ("acc_1_jp", "A4")]

    # 確認 health dict 完整回報三通道且不含機密
    health = client.get_channels_health()
    assert set(health.keys()) == {"acc_1_jp", "acc_2_tw", "acc_3_jp2"}
    assert health["acc_3_jp2"]["has_remember_me"] is True
    assert "10811" not in str(health)
    assert "super-secret-acc3-token" not in str(health)

    await client.close()
