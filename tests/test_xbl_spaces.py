from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from src.models import Platform
from src.providers.ubi_provider import UbiServicesProvider
from src.storage.cache_db import CacheDB
from web.app import app


def test_xbl_username_with_spaces_audit_and_og_url(monkeypatch, tmp_path):
    """驗證含空格之 XBL 玩家名稱（如 Master Chief）在查詢與分享連結中保留中間空格"""
    import src.core.ubi_client as ubi_client_mod
    import web.routes as web_routes

    db = CacheDB(db_path=str(tmp_path / "xbl_spaces.db"))
    client = ubi_client_mod.UbisoftClient(cache_db=db, use_mock=True)
    monkeypatch.setattr(ubi_client_mod, "_global_client", client)
    monkeypatch.setattr(web_routes, "get_ubi_client", lambda: client)

    with TestClient(app) as tc:
        r = tc.post("/api/audit", json={"username": "  Master Chief  ", "platform": "xbl", "mode": "mock"})
        assert r.status_code == 200
        data = r.json()
        assert data["player"]["username"] == "Master Chief"
        assert data["player"]["platform"] == "xbl"

        r_page = tc.get("/?u=Master%20Chief&p=xbl")
        assert r_page.status_code == 200
        assert '"Master Chief"' in r_page.text


@pytest.mark.asyncio
async def test_xbl_fetch_profile_url_encodes_spaces(monkeypatch, tmp_path):
    """驗證打 Ubisoft /v3/profiles 時正確傳遞含空格 XBL 名稱並進行 URL 編碼"""
    db = CacheDB(db_path=str(tmp_path / "xbl_fetch.db"))
    await db.init_db()
    prov = UbiServicesProvider(cache_db=db, session_file=tmp_path / "sess.json", use_sqlite_session=False)
    monkeypatch.setattr(prov, "_throttle", AsyncMock())

    captured = {}

    async def fake_get(url, headers=None, params=None):
        captured["url"] = url
        captured["params"] = params
        req = httpx.Request("GET", url, params=params)
        captured["encoded_url"] = str(req.url)
        return httpx.Response(
            200,
            json={"profiles": [{"profileId": "pid-mc", "nameOnPlatform": "Master Chief", "userId": "uid-mc"}]},
            request=req,
        )

    monkeypatch.setattr(prov.client, "get", fake_get)
    pid, name, uid = await prov._fetch_profile("Master Chief", Platform.XBL, "t", "s")
    await prov.close()

    assert pid == "pid-mc"
    assert name == "Master Chief"
    assert "Master%20Chief" in captured["encoded_url"] or "Master+Chief" in captured["encoded_url"]


@pytest.mark.asyncio
async def test_prune_stale_player_cache_preserves_business_data(tmp_path):
    """驗證 30 天陳年快取清理僅刪除過期 player_cache，絕不刪除舉報與自定義稱號資料"""
    import aiosqlite
    from datetime import datetime, timedelta, timezone
    from src.models import PlayerStats

    db = CacheDB(db_path=str(tmp_path / "prune.db"))
    await db.init_db()
    await db.set_cached_player(PlayerStats(username="FreshAgent", platform=Platform.UPLAY, profile_id="pid-fresh"))
    await db.set_cached_player(PlayerStats(username="OldAgent", platform=Platform.UPLAY, profile_id="pid-old"))
    await db.add_custom_title(
        profile_id="pid-old",
        display_name="OldAgent",
        platform="uplay",
        title_text="測試稱號",
        granted_by="owner",
    )

    old_iso = (datetime.now(timezone.utc) - timedelta(days=35)).isoformat()
    async with aiosqlite.connect(db.db_path) as conn:
        await conn.execute("UPDATE player_cache SET updated_at = ? WHERE profile_id = 'pid-old'", (old_iso,))
        await conn.commit()

    deleted = await db.prune_stale_player_cache(max_age_days=30)
    assert deleted == 1
    assert await db.get_cached_player("FreshAgent", Platform.UPLAY) is not None
    assert await db.get_cached_player("OldAgent", Platform.UPLAY, allow_stale=True) is None
    titles = await db.get_custom_titles_for_profile("pid-old")
    assert len(titles) == 1

