import asyncio
import time
import pytest
from fastapi.testclient import TestClient

from src.core.ubi_client import EXTRA_CHANNEL_SPECS, MAX_UPSTREAM_CONCURRENCY, UbisoftClient
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import UbiServicesProvider, _GLOBAL_OUTBOUND_THROTTLE
from src.storage.cache_db import CacheDB
from web.app import app


@pytest.mark.asyncio
async def test_per_channel_throttle_is_independent_across_channels():
    """不同通道的出站節流互不阻塞，同通道仍嚴格遵守最小間隔。"""
    _GLOBAL_OUTBOUND_THROTTLE.reset()
    try:
        # 預熱 3 個不同通道各打 1 筆，應幾乎同時完成（< 0.12s）
        t0 = time.monotonic()
        await asyncio.gather(
            _GLOBAL_OUTBOUND_THROTTLE.wait_turn(0.20, channel_name="acc_1_jp"),
            _GLOBAL_OUTBOUND_THROTTLE.wait_turn(0.20, channel_name="acc_2_tw"),
            _GLOBAL_OUTBOUND_THROTTLE.wait_turn(0.20, channel_name="acc_12_tw2"),
        )
        cross_channel_elapsed = time.monotonic() - t0
        assert cross_channel_elapsed < 0.12

        # 同一通道連續打第 2 筆，應等待滿 0.20s 間隔
        t1 = time.monotonic()
        await _GLOBAL_OUTBOUND_THROTTLE.wait_turn(0.20, channel_name="acc_1_jp")
        same_channel_elapsed = time.monotonic() - t1
        assert same_channel_elapsed >= 0.14
    finally:
        _GLOBAL_OUTBOUND_THROTTLE.reset()


@pytest.mark.asyncio
async def test_provider_throttle_passes_channel_name(monkeypatch, tmp_path):
    """UbiServicesProvider._throttle 應將自身 channel_name 傳入節流器。"""
    seen = []

    async def fake_wait_turn(min_interval: float, channel_name: str = "default"):
        seen.append((min_interval, channel_name))

    monkeypatch.setattr(_GLOBAL_OUTBOUND_THROTTLE, "wait_turn", fake_wait_turn)
    prov = UbiServicesProvider(
        cache_db=CacheDB(db_path=tmp_path / "c.db"),
        channel_name="acc_12_tw2",
        session_file=tmp_path / "sess12.json",
        use_sqlite_session=False,
    )
    await prov._throttle()
    assert len(seen) == 1
    assert seen[0][1] == "acc_12_tw2"


def test_tw_channels_have_relaxed_default_timeouts_and_env_override(monkeypatch, tmp_path):
    """TW 通道預設逾時應放寬至 >= 4.0s / 10.0s，且支援 .env 覆寫。"""
    spec_map = {name: (conn, read) for name, _, conn, read in EXTRA_CHANNEL_SPECS}
    assert spec_map["acc_2_tw"][0] >= 4.0
    assert spec_map["acc_2_tw"][1] >= 10.0
    assert spec_map["acc_12_tw2"][0] >= 4.0
    assert spec_map["acc_12_tw2"][1] >= 10.0
    assert MAX_UPSTREAM_CONCURRENCY == 12

    monkeypatch.setenv("UBI_ACC2_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC2_SESSION_PATH", str(tmp_path / "sess2.json"))
    monkeypatch.setenv("UBI_ACC12_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC12_SESSION_PATH", str(tmp_path / "sess12.json"))

    fake_client = UbisoftClient(cache_db=CacheDB(db_path=tmp_path / "c.db"), use_mock=False)
    monkeypatch.setenv("UBI_ACC12_CONNECT_TIMEOUT", "5.5")
    monkeypatch.setenv("UBI_ACC12_READ_TIMEOUT", "12.0")

    client = UbisoftClient(cache_db=CacheDB(db_path=tmp_path / "c.db"), use_mock=False)
    provs = {p.channel_name: p for p in client.get_channel_providers()}
    assert provs["acc_2_tw"].connect_timeout == 4.0
    assert provs["acc_2_tw"].read_timeout == 10.0
    assert provs["acc_12_tw2"].connect_timeout == 5.5
    assert provs["acc_12_tw2"].read_timeout == 12.0


def test_max_upstream_concurrency_supports_env_override(monkeypatch, tmp_path):
    """MAX_UPSTREAM_CONCURRENCY 預設為 12，並支援從 .env 覆寫。"""
    monkeypatch.delenv("MAX_UPSTREAM_CONCURRENCY", raising=False)
    c_default = UbisoftClient(cache_db=CacheDB(db_path=tmp_path / "c1.db"), use_mock=False)
    assert c_default._max_upstream_concurrency == 12

    monkeypatch.setenv("MAX_UPSTREAM_CONCURRENCY", "10")
    c_override = UbisoftClient(cache_db=CacheDB(db_path=tmp_path / "c2.db"), use_mock=False)
    assert c_override._max_upstream_concurrency == 10


@pytest.mark.asyncio
async def test_uniform_round_robin_preserved_across_all_channels(monkeypatch, tmp_path):
    """所有健康通道（含 TW/SG/US/JP）仍維持 1:1 均勻 Round-Robin 輪詢。"""
    for i in range(2, 13):
        monkeypatch.setenv(f"UBI_ACC{i}_ENABLED", "true")
        monkeypatch.setenv(f"UBI_ACC{i}_SESSION_PATH", str(tmp_path / f"sess{i}.json"))

    client = UbisoftClient(cache_db=CacheDB(db_path=tmp_path / "c.db"), use_mock=False)
    providers = client.get_channel_providers()
    assert len(providers) == 12

    picked = []
    for p in providers:
        ch = p.channel_name

        async def _fake_stats(username, platform=Platform.UPLAY, debug_raw=True, force_refresh=True, _ch=ch):
            picked.append(_ch)
            return PlayerStats(username=username, platform=platform, profile_id="pid-1")

        monkeypatch.setattr(p, "get_player_stats", _fake_stats)

    for idx in range(12):
        await client.get_player_stats(f"Agent{idx}", Platform.UPLAY)

    assert picked == [p.channel_name for p in providers]


def test_health_endpoint_maps_node_12_tw_region(monkeypatch, tmp_path):
    """/health 應為 acc_12_tw2（節點 12）正確回傳 TW 地區標示，且不洩漏內部代號。"""
    monkeypatch.setenv("UBI_ACC2_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC2_SESSION_PATH", str(tmp_path / "sess2.json"))
    monkeypatch.setenv("UBI_ACC12_ENABLED", "true")
    monkeypatch.setenv("UBI_ACC12_SESSION_PATH", str(tmp_path / "sess12.json"))

    fake_client = UbisoftClient(cache_db=CacheDB(db_path=tmp_path / "c.db"), use_mock=False)
    monkeypatch.setattr(
        fake_client,
        "get_channels_health",
        lambda: {
            "acc_1_jp": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_2_tw": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_3_jp2": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_4_jp3": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_5_jp4": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_6_jp5": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_7_jp6": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_8_jp7": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_9_jp8": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_10_sg": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_11_us": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
            "acc_12_tw2": {"ready": True, "remaining_seconds": 3600, "has_remember_me": True, "consecutive_failures": 0},
        },
    )
    import web.routes as routes_mod
    monkeypatch.setattr(routes_mod, "get_ubi_client", lambda: fake_client)
    monkeypatch.setenv("ADMIN_SYNC_KEY", "node-12-admin-key")

    with TestClient(app) as tc:
        # 公開請求不暴露節點與地區
        pub_resp = tc.get("/health")
        assert pub_resp.status_code == 200
        pub_data = pub_resp.json()
        assert "channels" not in pub_data
        assert pub_data["channels_total"] == 12
        assert pub_data["channels_active"] == 12

        # 帶管理員金鑰才回傳節點與地區標示，且不洩漏內部代號
        resp = tc.get("/health", headers={"X-Admin-Key": "node-12-admin-key"})
        assert resp.status_code == 200
        data = resp.json()
        ch_by_id = {c["id"]: c for c in data["channels"]}
        assert ch_by_id[2]["region"] == "TW"
        assert ch_by_id[10]["region"] == "SG"
        assert ch_by_id[11]["region"] == "US"
        assert ch_by_id[12]["label"] == "節點 12"
        assert ch_by_id[12]["region"] == "TW"
        assert "acc_12_tw2" not in resp.text
