import asyncio
from unittest.mock import AsyncMock

import pytest

from src.core.ubi_client import UbisoftClient
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import PlayerNotFoundError, UbisoftAPIError
from src.storage.cache_db import CacheDB


@pytest.mark.asyncio
async def test_single_flight_coalesces_concurrent_same_player_and_preserves_xbl_spaces(tmp_path):
    """同時間多個請求查詢同一位尚未快取的玩家（含 XBL 中間空白與大小寫差異）應合併為單次上游查詢，且結束後清除 key"""
    db = CacheDB(db_path=str(tmp_path / "sf_coalesce.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)
    prov = client.get_channel_providers()[0]

    call_count = 0
    captured_usernames = []

    async def fake_provider_get(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
        nonlocal call_count
        call_count += 1
        captured_usernames.append(username)
        await asyncio.sleep(0.05)
        return PlayerStats(
            username="Master Chief",
            platform=platform,
            profile_id="pid-master-chief",
            shd_level=1234,
        )

    prov.get_player_stats = fake_provider_get  # type: ignore[method-assign]

    results = await asyncio.gather(
        client.get_player_stats("Master Chief", Platform.XBL, mode="live"),
        client.get_player_stats("  master chief  ", Platform.XBL, mode="live"),
        client.get_player_stats("MASTER CHIEF", Platform.XBL, mode="live"),
        client.get_player_stats("master chief", Platform.XBL, mode="live"),
    )

    assert call_count == 1
    assert len(results) == 4
    assert all(r.profile_id == "pid-master-chief" for r in results)
    assert client._inflight_queries == {}
    # 確認沒有把中間空白錯誤移除（不同空白數應視為不同 ID）
    assert client._normalize_single_flight_key(Platform.XBL, "  Master Chief  ") == ("xbl", "master chief")
    assert client._normalize_single_flight_key(Platform.XBL, "MasterChief") == ("xbl", "masterchief")

    await client.close()


@pytest.mark.asyncio
async def test_single_flight_cleans_up_key_on_exception(tmp_path):
    """上游查詢發生例外時，所有等待者都應收到例外，且 finally 必須正確清除 _inflight_queries key 供後續重試"""
    db = CacheDB(db_path=str(tmp_path / "sf_error.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)
    prov = client.get_channel_providers()[0]

    attempts = 0

    async def fake_provider_get(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
        nonlocal attempts
        attempts += 1
        await asyncio.sleep(0.03)
        if attempts == 1:
            raise UbisoftAPIError(f"上游暫時錯誤 {username}")
        return PlayerStats(username=username, platform=platform, profile_id="pid-recovered")

    prov.get_player_stats = fake_provider_get  # type: ignore[method-assign]

    res = await asyncio.gather(
        client.get_player_stats("GhostAgent", Platform.UPLAY, mode="live"),
        client.get_player_stats("ghostagent", Platform.UPLAY, mode="live"),
        return_exceptions=True,
    )

    assert attempts == 1
    assert all(isinstance(item, UbisoftAPIError) for item in res)
    assert client._inflight_queries == {}

    # 清除後再次查詢應可正常重新發起上游請求
    recovered = await client.get_player_stats("GhostAgent", Platform.UPLAY, mode="live")
    assert attempts == 2
    assert recovered.profile_id == "pid-recovered"
    assert client._inflight_queries == {}

    await client.close()


@pytest.mark.asyncio
async def test_upstream_semaphore_limits_concurrency_to_11_and_cache_hits_bypass(tmp_path):
    """不同新玩家高併發查詢時上游同時最多 11 個；已命中 4 小時 SQLite 快取的請求絕不受 Semaphore 阻擋"""
    db = CacheDB(db_path=str(tmp_path / "sf_sem.db"))
    await db.init_db()

    # 預先寫入一位已快取玩家
    cached_player = PlayerStats(username="CachedVIP", platform=Platform.UPLAY, profile_id="pid-vip", shd_level=5000)
    await db.set_cached_player(cached_player)

    client = UbisoftClient(cache_db=db, use_mock=False)
    prov = client.get_channel_providers()[0]
    max_conc = client._max_upstream_concurrency

    active_upstream = 0
    peak_upstream = 0
    all_entered = asyncio.Event()
    release_upstream = asyncio.Event()

    async def fake_provider_get(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
        nonlocal active_upstream, peak_upstream
        active_upstream += 1
        peak_upstream = max(peak_upstream, active_upstream)
        if active_upstream >= max_conc:
            all_entered.set()
        await release_upstream.wait()
        active_upstream -= 1
        return PlayerStats(username=username, platform=platform, profile_id=f"pid-{username}")

    prov.get_player_stats = fake_provider_get  # type: ignore[method-assign]

    # 同時發出 22 個不同未快取玩家的查詢
    uncached_tasks = [
        asyncio.create_task(client.get_player_stats(f"NewAgent_{i}", Platform.UPLAY, mode="live"))
        for i in range(22)
    ]

    # 等待所有上游許可被佔滿
    await asyncio.wait_for(all_entered.wait(), timeout=2.0)
    await asyncio.sleep(0.02)
    assert active_upstream == max_conc
    assert peak_upstream == max_conc

    # 在上游許可全滿的當下，已快取玩家必須立即命中回傳，不被 Semaphore 卡住
    vip_result = await asyncio.wait_for(
        client.get_player_stats("CachedVIP", Platform.UPLAY, mode="live"),
        timeout=0.5,
    )
    assert vip_result.profile_id == "pid-vip"

    # 放行所有上游查詢
    release_upstream.set()
    uncached_results = await asyncio.gather(*uncached_tasks)

    assert len(uncached_results) == 22
    assert peak_upstream == max_conc
    assert active_upstream == 0
    assert client._inflight_queries == {}

    await client.close()


@pytest.mark.asyncio
async def test_cache_db_sets_wal_and_per_connection_busy_timeout(tmp_path):
    """每次透過 CacheDB._connect() 開啟新連線時，皆須啟用 WAL 模式與 busy_timeout >= 5000ms"""
    db = CacheDB(db_path=str(tmp_path / "wal_timeout.db"))
    await db.init_db()

    async with db._connect() as conn:
        async with conn.execute("PRAGMA journal_mode;") as cur:
            journal_mode = (await cur.fetchone())[0]
        async with conn.execute("PRAGMA busy_timeout;") as cur:
            busy_timeout = int((await cur.fetchone())[0])

    assert str(journal_mode).lower() == "wal"
    assert busy_timeout >= 5000
