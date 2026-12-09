"""單元測試：假 ID Negative Cache、/batch 批次防洗版與 /api/card/ PNG 快取及限流保護"""

import asyncio
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import httpx
import pytest

from src.core.ubi_client import UbisoftClient
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import PlayerNotFoundError, UbisoftAPIError
from src.storage.cache_db import CacheDB
from web.app import app
import web.routes as routes_mod


@pytest.mark.asyncio
async def test_negative_cache_hits_and_bounded_lru(tmp_path):
    """確定查無此人應寫入短時效 Negative Cache（保留 XBL 空白），並受最大容量上限淘汰"""
    db = CacheDB(db_path=str(tmp_path / "neg_hit.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)
    client._negative_cache_max_size = 3
    prov = client.get_channel_providers()[0]

    call_count = 0

    async def fake_not_found(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
        nonlocal call_count
        call_count += 1
        raise PlayerNotFoundError(f"找不到特工 [{username}]")

    prov.get_player_stats = fake_not_found  # type: ignore[method-assign]

    with pytest.raises(PlayerNotFoundError):
        await client.get_player_stats("Fake Agent One", Platform.XBL, mode="live")
    assert call_count == 1

    # 第二次查詢相同 XBL ID（含大小寫差異與前後空白）應直接命中 Negative Cache，不再打上游
    with pytest.raises(PlayerNotFoundError):
        await client.get_player_stats("  fake agent one  ", Platform.XBL, mode="live")
    assert call_count == 1

    # 塞入超過上限 (3) 的假 ID，驗證容量受限且最舊項目會被淘汰
    for idx in range(4):
        with pytest.raises(PlayerNotFoundError):
            await client.get_player_stats(f"GhostUser{idx}", Platform.UPLAY, mode="live")

    assert len(client._negative_cache) == 3
    assert client.get_negative_cached_error(Platform.XBL, "Fake Agent One") is None

    await client.close()


@pytest.mark.asyncio
async def test_negative_cache_does_not_cache_upstream_errors(tmp_path):
    """網路逾時、429 或 5xx 等上游異常絕不可寫入 Negative Cache"""
    db = CacheDB(db_path=str(tmp_path / "neg_err.db"))
    await db.init_db()
    client = UbisoftClient(cache_db=db, use_mock=False)
    prov = client.get_channel_providers()[0]

    call_count = 0

    async def fake_upstream_error(username, platform=Platform.UPLAY, debug_raw=False, force_refresh=False):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise httpx.ConnectTimeout("SOCKS5 timeout")
        if call_count == 2:
            raise UbisoftAPIError("HTTP 429 Too Many Requests")
        raise UbisoftAPIError("HTTP 503 Service Unavailable")

    prov.get_player_stats = fake_upstream_error  # type: ignore[method-assign]

    for expected_calls in (1, 2, 3):
        client._query_cooldown_until.clear()
        with pytest.raises((httpx.ConnectTimeout, UbisoftAPIError)):
            await client.get_player_stats("RealOrFlakyUser", Platform.UPLAY, mode="live")
        assert call_count == expected_calls
        assert client.get_negative_cached_error(Platform.UPLAY, "RealOrFlakyUser") is None

    await client.close()


def test_batch_dedup_limit_and_rate_limit(monkeypatch, tmp_path):
    """/api/audit/batch 應支援單批上限、單批自動去重，以及未命中快取時之 5 分鐘 IP 限流"""
    db_path = tmp_path / "test_batch_guard.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("DEPLOY_MODE", "cloud")
    monkeypatch.setenv("MOCK_MODE", "false")
    monkeypatch.setenv("BATCH_MAX_IDS_CLOUD", "3")

    import src.core.ubi_client as uc
    uc._ubi_client = None
    routes_mod._batch_ip_rate_limiter.reset()
    routes_mod._ip_rate_limiter.reset()

    client_inst = uc.get_ubi_client()
    asyncio.run(client_inst.cache_db.init_db())

    # 超過單批上限 (3) -> 400
    with TestClient(app) as tc:
        r_over = tc.post("/api/audit/batch", json={"usernames": ["a", "b", "c", "d"], "platform": "uplay"})
        assert r_over.status_code == 400

    # Mock _execute_single_audit 以觀察去重次數與限流行為
    executed = []

    async def fake_single_audit(request, raw_name, platform, mode):
        executed.append(raw_name)
        return {"player": {"username": raw_name}, "scoring": {"total_score": 10.0}}

    monkeypatch.setattr(routes_mod, "_execute_single_audit", fake_single_audit)
    monkeypatch.setattr(routes_mod, "BATCH_LIVE_LIMIT_PER_5MIN", 2)

    with TestClient(app) as tc:
        # 單批內含大小寫與平台前綴重複，應自動去重為 2 筆執行
        r1 = tc.post(
            "/api/audit/batch",
            json={"usernames": ["xbl:Master Chief", "XBL:master chief", "AgentB"], "platform": "auto"},
        )
        assert r1.status_code == 200
        assert r1.json()["count"] == 2
        assert executed == ["xbl:Master Chief", "AgentB"]

        # 第 2 次即時批次 -> 200
        r2 = tc.post("/api/audit/batch", json={"usernames": ["AgentC"], "platform": "uplay"})
        assert r2.status_code == 200

        # 第 3 次即時批次超過 5 分鐘上限 (2) -> 429
        r3 = tc.post("/api/audit/batch", json={"usernames": ["AgentD"], "platform": "uplay"})
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers


def test_card_png_cache_reuse_and_rate_limit(monkeypatch, tmp_path):
    """/api/card/ 應複用有界 PNG 記憶體快取，並在超過單 IP 速率限制時回傳 429"""
    db_path = tmp_path / "test_card_guard.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("DEPLOY_MODE", "cloud")

    import src.core.ubi_client as uc
    uc._ubi_client = None
    routes_mod._card_png_cache.clear()
    routes_mod._card_ip_rate_limiter.reset()

    async def _seed():
        db = uc.get_ubi_client().cache_db
        await db.init_db()
        await db.set_cached_player(
            PlayerStats(
                username="CardCacheAgent",
                profile_id="pid-card-cache",
                platform=Platform.UPLAY,
                shd_level=1000,
                commendation_score=3000,
                total_playtime_hours=80.0,
                npc_kills=9000,
                real_hs_hit_rate=15.0,
                headshots_per_hour=150.0,
                kills_per_hour=112.5,
                raw_data={"_test": True},
            )
        )

    asyncio.run(_seed())

    render_calls = 0

    def fake_render_share_card(**kwargs):
        nonlocal render_calls
        render_calls += 1
        return b"\x89PNG\r\n\x1a\nFAKEPNGDATA"

    monkeypatch.setattr(routes_mod, "render_share_card_png", fake_render_share_card)
    monkeypatch.setattr(routes_mod, "fetch_avatar_bytes", AsyncMock(return_value=None))
    monkeypatch.setattr(routes_mod, "CARD_RATE_LIMIT_PER_MIN", 3)

    with TestClient(app) as tc:
        r1 = tc.get("/api/card/uplay/CardCacheAgent.png")
        assert r1.status_code == 200
        assert r1.headers["content-type"].startswith("image/png")
        assert render_calls == 1

        # 第二次請求同一玩家圖卡應命中 PNG 記憶體快取，不重繪
        r2 = tc.get("/api/card/uplay/CardCacheAgent.png")
        assert r2.status_code == 200
        assert r2.content == r1.content
        assert render_calls == 1

        # 第三次請求仍在限額內 (3/min)
        r3 = tc.get("/api/card/uplay/CardCacheAgent.png")
        assert r3.status_code == 200

        # 第四次請求超過單 IP 限額 -> 429
        r4 = tc.get("/api/card/uplay/CardCacheAgent.png")
        assert r4.status_code == 429
        assert "Retry-After" in r4.headers
