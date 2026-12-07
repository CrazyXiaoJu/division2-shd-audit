from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.core import targeted_loot as tl


def _make_html(date_str: str, mission: str, loot: str) -> str:
    return f"""
    <html><body>
      <div>Escalation Target Loot · {date_str}</div>
      <table class="tl-overview-table">
        <tbody>
          <tr>
            <td><img class="tl-faction-icon" src="/f.png" alt="Hyenas faction"></td>
            <td data-label="Mission"><span>{mission}</span></td>
            <td data-label="Target Loot"><div class="tl-loot"><img src="/l.png"><span>{loot}</span></div></td>
          </tr>
        </tbody>
      </table>
    </body></html>
    """


def test_official_zh_tw_brand_translations():
    tl._dict_cache = None
    assert tl.translate_term("China Light Industries", ["brand_sets"]) == "中國輕工業公司"
    assert tl.translate_term("China Light Industries Corporation", ["brand_sets"]) == "中國輕工業公司"
    assert tl.translate_term("China Light", ["brand_sets"]) == "中國輕工業公司"
    assert tl.translate_term("Brazos de Arcabuz", ["brand_sets"]) == "鉤銃軍備"
    assert tl.translate_term("Electrique", ["brand_sets"]) == "電氣工坊"
    assert tl.translate_term("Habsburg Guard", ["brand_sets"]) == "哈布斯堡衛隊"


def test_effective_cache_ttl_reset_and_retry_window():
    t_1555 = datetime(2026, 12, 7, 15, 55, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1600 = datetime(2026, 12, 7, 16, 0, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1601 = datetime(2026, 12, 7, 16, 1, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1605 = datetime(2026, 12, 7, 16, 5, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1705 = datetime(2026, 12, 7, 17, 5, 0, tzinfo=tl.TW_TZ).timestamp()
    t_yesterday = datetime(2026, 12, 6, 16, 5, 0, tzinfo=tl.TW_TZ).timestamp()

    # 1. Pre-reset cache queried after 16:00 -> immediately expired (0.0)
    pre_reset_payload = {
        "fetched_epoch": t_1555,
        "content_changed_epoch": t_yesterday,
    }
    assert tl._effective_cache_ttl(t_1601, pre_reset_payload) == 0.0

    # 2. Fetched after 16:00, but still old combo (changed_epoch < 16:00) -> 5-min retry window
    unconfirmed_payload = {
        "fetched_epoch": t_1601,
        "content_changed_epoch": t_yesterday,
    }
    assert tl._effective_cache_ttl(t_1605, unconfirmed_payload) == float(tl.CACHE_RETRY_TTL_SECONDS)

    # 3. Fetched after 16:00 and confirmed new combo (changed_epoch >= 16:00) -> 2-hour cache
    confirmed_payload = {
        "fetched_epoch": t_1601,
        "content_changed_epoch": t_1601,
    }
    assert tl._effective_cache_ttl(t_1605, confirmed_payload) == float(tl.CACHE_TTL_SECONDS)

    # 4. After 60-minute retry window (17:05) -> 2-hour cache
    assert tl._effective_cache_ttl(t_1705, unconfirmed_payload) == float(tl.CACHE_TTL_SECONDS)
    assert t_1600 <= t_1601


@pytest.mark.asyncio
async def test_get_targeted_loot_retries_every_5_min_when_combo_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "CACHE_FILE_PATH", tmp_path / "targeted_loot_cache.json")
    monkeypatch.setattr(tl, "ICON_DIR", tmp_path / "icons")
    tl._mem_cache = None
    tl._mem_cache_ts = 0.0
    tl._retry_after_ts = 0.0

    t_1555 = datetime(2026, 12, 7, 15, 55, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1601 = datetime(2026, 12, 7, 16, 1, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1603 = datetime(2026, 12, 7, 16, 3, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1606 = datetime(2026, 12, 7, 16, 6, 30, tzinfo=tl.TW_TZ).timestamp()
    t_1620 = datetime(2026, 12, 7, 16, 20, 0, tzinfo=tl.TW_TZ).timestamp()

    old_html = _make_html("2026-12-06", "Wall Street", "China Light Industries")
    new_html = _make_html("2026-12-07", "Wall Street", "Brazos de Arcabuz")

    responses = [
        MagicMock(status_code=200, text=old_html),  # 15:55 fetch
        MagicMock(status_code=200, text=old_html),  # 16:01 fetch (source not switched yet)
        MagicMock(status_code=200, text=new_html),  # 16:06:30 fetch (source switched!)
    ]
    call_count = 0

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            nonlocal call_count
            if url == tl.PROTOTRACK_URL:
                resp = responses[call_count]
                call_count += 1
                return resp
            return MagicMock(status_code=404, content=b"", headers={})

    current_time = t_1555
    monkeypatch.setattr(tl.time, "time", lambda: current_time)
    monkeypatch.setattr(tl.httpx, "AsyncClient", DummyClient)

    # 15:55: initial fetch gets old_html
    res1 = await tl.get_targeted_loot()
    assert res1["missions"][0]["loot_en"] == "China Light Industries"
    assert res1["missions"][0]["loot_zh"] == "中國輕工業公司"
    assert call_count == 1

    # 16:01: pre-reset cache invalidated immediately, fetches again, still old_html
    current_time = t_1601
    res2 = await tl.get_targeted_loot()
    assert res2["missions"][0]["loot_en"] == "China Light Industries"
    assert call_count == 2

    # 16:03: within 5-min retry window, serves cache without hitting upstream
    current_time = t_1603
    res3 = await tl.get_targeted_loot()
    assert res3["missions"][0]["loot_en"] == "China Light Industries"
    assert call_count == 2

    # 16:06:30: 5-min retry window elapsed, fetches new_html and locks 2-hour cache
    current_time = t_1606
    res4 = await tl.get_targeted_loot()
    assert res4["missions"][0]["loot_en"] == "Brazos de Arcabuz"
    assert call_count == 3

    # 16:20: confirmed new combo -> stays cached for 2 hours, no extra fetch
    current_time = t_1620
    res5 = await tl.get_targeted_loot()
    assert res5["missions"][0]["loot_en"] == "Brazos de Arcabuz"
    assert call_count == 3


def test_targeted_loot_endpoint_sets_no_store_cache_control(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from web.routes import router

    async def _fake_loot():
        return {"date": "2026-12-07", "missions": [], "caches": []}

    monkeypatch.setattr(tl, "get_targeted_loot", _fake_loot)
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    resp = client.get("/api/targeted-loot")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store, max-age=0"
    assert resp.json()["available"] is True
