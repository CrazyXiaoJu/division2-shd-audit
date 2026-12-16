from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.core import targeted_loot as tl


def _make_html(date_str: str, mission: str, loot: str, include_schematics: bool = True) -> str:
    schem_html = (
        """
      <section class="tl-schematic-caches">
        <div class="tl-schematic-group">
          <h4>Talent Schematics</h4>
          <ul class="tl-schematic-list">
            <li class="tl-schematic-row">
              <div class="tl-loot"><img src="/t.png"><span>Backpack Talent Schematic</span></div>
            </li>
          </ul>
        </div>
      </section>
        """
        if include_schematics
        else ""
    )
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
      {schem_html}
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
    t_1805 = datetime(2026, 12, 7, 18, 5, 0, tzinfo=tl.TW_TZ).timestamp()
    t_yesterday = datetime(2026, 12, 6, 16, 5, 0, tzinfo=tl.TW_TZ).timestamp()

    # 1. Pre-reset cache queried after 16:00 -> immediately expired (0.0)
    pre_reset_payload = {
        "date": "2026-12-06",
        "fetched_epoch": t_1555,
        "content_changed_epoch": t_yesterday,
        "schematic_caches": [{"loot_en": "Backpack Talent Schematic"}],
    }
    assert tl._effective_cache_ttl(t_1601, pre_reset_payload) == 0.0

    # 2. Fetched after 16:00, but still old combo (changed_epoch < 16:00) -> 5-min retry window
    unconfirmed_payload = {
        "date": "2026-12-07",
        "fetched_epoch": t_1601,
        "content_changed_epoch": t_yesterday,
        "schematic_caches": [{"loot_en": "Backpack Talent Schematic"}],
    }
    assert tl._effective_cache_ttl(t_1605, unconfirmed_payload) == float(tl.CACHE_RETRY_TTL_SECONDS)

    # 3. Fetched after 16:00 and confirmed complete today's data during 16:00-18:00 grace window -> 10-min TTL
    confirmed_payload = {
        "date": "2026-12-07",
        "fetched_epoch": t_1601,
        "content_changed_epoch": t_1601,
        "schematic_caches": [{"loot_en": "Backpack Talent Schematic"}],
    }
    assert tl._effective_cache_ttl(t_1605, confirmed_payload) == float(tl.GRACE_CONFIRMED_TTL_SECONDS)

    # 4. After 18:00 grace window with complete today's data -> 45-min steady-state TTL
    assert tl._effective_cache_ttl(t_1805, confirmed_payload) == float(tl.CACHE_TTL_SECONDS)

    # 5. Missing schematic_caches or old date -> still 5-min short TTL even after 18:00
    missing_schem_payload = {
        "date": "2026-12-07",
        "fetched_epoch": t_1601,
        "content_changed_epoch": t_1601,
        "schematic_caches": [],
    }
    assert tl._effective_cache_ttl(t_1805, missing_schem_payload) == float(tl.CACHE_RETRY_TTL_SECONDS)
    old_date_payload = {
        "date": "2026-12-06",
        "fetched_epoch": t_1601,
        "content_changed_epoch": t_1601,
        "schematic_caches": [{"loot_en": "Backpack Talent Schematic"}],
    }
    assert tl._effective_cache_ttl(t_1805, old_date_payload) == float(tl.CACHE_RETRY_TTL_SECONDS)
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
    t_1612 = datetime(2026, 12, 7, 16, 12, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1810 = datetime(2026, 12, 7, 18, 10, 0, tzinfo=tl.TW_TZ).timestamp()
    t_1830 = datetime(2026, 12, 7, 18, 30, 0, tzinfo=tl.TW_TZ).timestamp()

    old_html = _make_html("2026-12-06", "Wall Street", "China Light Industries")
    new_html = _make_html("2026-12-07", "Wall Street", "Brazos de Arcabuz")

    responses = [
        MagicMock(status_code=200, text=old_html),  # 15:55 fetch
        MagicMock(status_code=200, text=old_html),  # 16:01 fetch (source not switched yet)
        MagicMock(status_code=200, text=new_html),  # 16:06:30 fetch (source switched!)
        MagicMock(status_code=200, text=new_html),  # 18:10 fetch (after grace window)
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

    # 16:06:30: 5-min retry window elapsed, fetches new_html -> grace window 10-min TTL
    current_time = t_1606
    res4 = await tl.get_targeted_loot()
    assert res4["missions"][0]["loot_en"] == "Brazos de Arcabuz"
    assert call_count == 3

    # 16:12: within 10-min grace confirmed TTL -> stays cached
    current_time = t_1612
    res5 = await tl.get_targeted_loot()
    assert res5["missions"][0]["loot_en"] == "Brazos de Arcabuz"
    assert call_count == 3

    # 18:10: past grace window -> fetches once, then stays cached for 45 min
    current_time = t_1810
    await tl.get_targeted_loot()
    assert call_count == 4
    current_time = t_1830
    await tl.get_targeted_loot()
    assert call_count == 4


@pytest.mark.asyncio
async def test_get_targeted_loot_stale_while_error_and_exponential_backoff(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "CACHE_FILE_PATH", tmp_path / "targeted_loot_cache.json")
    monkeypatch.setattr(tl, "ICON_DIR", tmp_path / "icons")
    tl._mem_cache = None
    tl._mem_cache_ts = 0.0
    tl._retry_after_ts = 0.0
    tl._consecutive_errors = 0

    t0 = datetime(2026, 12, 7, 19, 0, 0, tzinfo=tl.TW_TZ).timestamp()
    good_html = _make_html("2026-12-07", "Wall Street", "Brazos de Arcabuz")
    fail_mode = False
    calls = 0

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            nonlocal calls
            if url == tl.PROTOTRACK_URL:
                calls += 1
                if fail_mode:
                    raise RuntimeError("upstream timeout")
                return MagicMock(status_code=200, text=good_html)
            return MagicMock(status_code=404, content=b"", headers={})

    now_ts = t0
    monkeypatch.setattr(tl.time, "time", lambda: now_ts)
    monkeypatch.setattr(tl.httpx, "AsyncClient", DummyClient)

    res_ok = await tl.get_targeted_loot()
    assert res_ok["stale"] is False
    assert calls == 1

    # Advance past 45-min TTL, upstream fails -> returns stale cache + 5m backoff
    fail_mode = True
    now_ts = t0 + 46 * 60
    res_err1 = await tl.get_targeted_loot()
    assert res_err1["stale"] is True
    assert res_err1["missions"][0]["loot_en"] == "Brazos de Arcabuz"
    assert calls == 2

    # Within 5m backoff -> no upstream call
    now_ts += 3 * 60
    await tl.get_targeted_loot()
    assert calls == 2

    # After 5m backoff -> retries, fails again -> 10m backoff
    now_ts += 3 * 60
    await tl.get_targeted_loot()
    assert calls == 3
    now_ts += 7 * 60
    await tl.get_targeted_loot()
    assert calls == 3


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


def test_alias_mission_and_all_14_schematic_translations():
    tl._dict_cache = None
    assert tl.translate_term("Alps Summit Armament", ["brand_sets"]) == "阿爾卑斯山峰軍事"
    assert tl.translate_term("Alps Summit Armaments", ["brand_sets"]) == "阿爾卑斯山峰軍事"
    assert tl.translate_term("Walker, Harris & Co", ["brand_sets"]) == "沃克與哈里斯企業"
    assert tl.translate_term("Zwiadowka Sp. z o.o", ["brand_sets"]) == "茲維多弗卡有限公司"
    assert tl.translate_term("Ceska Vyroba S.R.O.", ["brand_sets"]) == "捷克出產自律組織"
    assert tl.translate_term("The Art Museum", ["missions"]) == "美術博物館"
    assert tl.translate_term("Tombs", ["missions"]) == "墳墓"
    assert tl.translate_term("The Tombs", ["missions"]) == "墳墓"

    expected_schematics = {
        "General Weapon Talent Schematic": "通用武器天賦設計圖",
        "Assault Rifle Talent Schematic": "突擊步槍天賦設計圖",
        "Submachine Gun Talent Schematic": "衝鋒槍天賦設計圖",
        "Light Machine Gun Talent Schematic": "輕機槍天賦設計圖",
        "Rifle Talent Schematic": "步槍天賦設計圖",
        "Marksman Rifle Talent Schematic": "射手步槍天賦設計圖",
        "Shotgun Talent Schematic": "霰彈槍天賦設計圖",
        "Pistol Talent Schematic": "手槍天賦設計圖",
        "Body Armor Talent Schematic": "胸甲天賦設計圖",
        "Backpack Talent Schematic": "背包天賦設計圖",
        "Advanced Gear Schematic": "進階裝備設計圖",
        "Advanced Weapon Schematic": "進階武器設計圖",
        "Experimental Group A Schematic": "實驗組 A 設計圖",
        "Experimental Group B Schematic": "實驗組 B 設計圖",
    }
    for en, zh in expected_schematics.items():
        assert tl.translate_term(en, ["schematics"]) == zh


def test_parse_prototrack_html_extracts_schematics_and_appearances():
    tl._dict_cache = None
    sample_html = """
    <html><body>
      <div>Escalation Target Loot · 2026-12-11</div>
      <table class="tl-overview-table">
        <tbody>
          <tr>
            <td data-label="Mission"><div class="tl-mission"><img class="tl-faction-icon" src="/f.png" alt="Hyenas faction"><span>Bank Headquarters</span></div></td>
            <td data-label="Target Loot"><div class="tl-loot"><img src="/b.png"><span>Alps Summit Armaments</span></div></td>
            <td><div class="tl-history"><div><span>Appearances</span><strong>17 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">1 day ago</strong></div></div></td>
          </tr>
        </tbody>
      </table>
      <article class="tl-vendor-card">
        <div><span class="tl-cache-type">Prototype Gear Cache</span><div class="tl-loot"><img src="/g.png"><span>Masks</span></div></div>
        <div class="tl-history"><div><span>Appearances</span><strong>45 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">2 days ago</strong></div></div>
      </article>
      <section class="tl-schematic-caches">
        <div class="tl-schematic-group">
          <h4>Talent Schematics</h4>
          <ul class="tl-schematic-list">
            <li class="tl-schematic-row">
              <div class="tl-loot"><img src="/t.png"><span>Backpack Talent Schematic</span></div>
              <div class="tl-history"><div><span>Appearances</span><strong>12 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">1 day ago</strong></div></div>
            </li>
          </ul>
        </div>
        <div class="tl-schematic-group">
          <h4>Attribute Schematics</h4>
          <ul class="tl-schematic-list">
            <li class="tl-schematic-row">
              <div class="tl-loot"><img src="/a.png"><span>Advanced Gear Schematic</span></div>
              <div class="tl-history"><div><span>Appearances</span><strong>9 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">today</strong></div></div>
            </li>
          </ul>
        </div>
      </section>
    </body></html>
    """
    parsed = tl.parse_prototrack_html(sample_html)
    assert parsed is not None
    assert parsed["missions"][0]["mission_zh"] == "銀行總部"
    assert parsed["missions"][0]["loot_zh"] == "阿爾卑斯山峰軍事"
    assert parsed["missions"][0]["appearances"] == 17
    assert parsed["missions"][0]["last_seen_days"] == 1

    assert parsed["caches"][0]["loot_zh"] == "面具"
    assert parsed["caches"][0]["appearances"] == 45
    assert parsed["caches"][0]["last_seen_days"] == 2

    schems = parsed["schematic_caches"]
    assert len(schems) == 2
    assert schems[0]["schematic_kind"] == "talent"
    assert schems[0]["loot_zh"] == "背包天賦設計圖"
    assert schems[0]["appearances"] == 12
    assert schems[0]["last_seen_days"] == 1

    assert schems[1]["schematic_kind"] == "attribute"
    assert schems[1]["loot_zh"] == "進階裝備設計圖"
    assert schems[1]["appearances"] == 9
    assert schems[1]["last_seen_days"] == 0


@pytest.mark.asyncio
async def test_reset_boundary_160030_not_triggered_and_160105_triggered(tmp_path, monkeypatch):
    """驗證每日重置點延後至 16:01:00 (UTC+8)：16:00:30 尚未觸發失效，16:01:05 立即觸發抓取，若資料未更新則每 5 分鐘重試。"""
    monkeypatch.setattr(tl, "CACHE_FILE_PATH", tmp_path / "targeted_loot_cache.json")
    monkeypatch.setattr(tl, "ICON_DIR", tmp_path / "icons")
    tl._mem_cache = None
    tl._mem_cache_ts = 0.0
    tl._retry_after_ts = 0.0
    tl._consecutive_errors = 0

    t_1550 = datetime(2026, 12, 7, 15, 50, 0, tzinfo=tl.TW_TZ).timestamp()
    t_160030 = datetime(2026, 12, 7, 16, 0, 30, tzinfo=tl.TW_TZ).timestamp()
    t_160105 = datetime(2026, 12, 7, 16, 1, 5, tzinfo=tl.TW_TZ).timestamp()
    t_160400 = datetime(2026, 12, 7, 16, 4, 0, tzinfo=tl.TW_TZ).timestamp()
    t_160610 = datetime(2026, 12, 7, 16, 6, 10, tzinfo=tl.TW_TZ).timestamp()

    old_html = _make_html("2026-12-06", "Wall Street", "China Light Industries")
    new_html = _make_html("2026-12-07", "Wall Street", "Brazos de Arcabuz")

    responses = [
        MagicMock(status_code=200, text=old_html),  # 15:50 initial fetch (yesterday's confirmed data? Wait: date is 2026-12-06 == yesterday's reset date)
        MagicMock(status_code=200, text=old_html),  # 16:01:05 first trigger (still old date)
        MagicMock(status_code=200, text=new_html),  # 16:06:10 5-min retry (new data)
    ]
    calls = 0

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            nonlocal calls
            if url == tl.PROTOTRACK_URL:
                resp = responses[calls]
                calls += 1
                return resp
            return MagicMock(status_code=404, content=b"", headers={})

    now_ts = t_1550
    monkeypatch.setattr(tl.time, "time", lambda: now_ts)
    monkeypatch.setattr(tl.httpx, "AsyncClient", DummyClient)

    # 15:50 fetch -> cached with date 2026-12-06 (matches 12-06 16:01 reset date)
    res1 = await tl.get_targeted_loot()
    assert res1["date"] == "2026-12-06"
    assert calls == 1

    # 16:00:30 -> before 16:01:00 reset trigger, still within 45-min steady TTL -> NOT triggered!
    assert tl._effective_cache_ttl(t_160030, res1) == float(tl.CACHE_TTL_SECONDS)
    now_ts = t_160030
    res2 = await tl.get_targeted_loot()
    assert res2["date"] == "2026-12-06"
    assert calls == 1

    # 16:01:05 -> past 16:01:00 reset trigger -> TTL is 0.0 -> triggers fetch!
    assert tl._effective_cache_ttl(t_160105, res1) == 0.0
    now_ts = t_160105
    res3 = await tl.get_targeted_loot()
    assert res3["date"] == "2026-12-06"
    assert calls == 2

    # 16:04:00 -> within 5-min retry window (CACHE_RETRY_TTL_SECONDS = 300) -> serves cache
    assert tl._effective_cache_ttl(t_160400, res3) == float(tl.CACHE_RETRY_TTL_SECONDS)
    now_ts = t_160400
    await tl.get_targeted_loot()
    assert calls == 2

    # 16:06:10 -> 5-min retry elapsed -> fetches new data
    now_ts = t_160610
    res4 = await tl.get_targeted_loot()
    assert res4["date"] == "2026-12-07"
    assert res4["missions"][0]["loot_en"] == "Brazos de Arcabuz"
    assert calls == 3


def test_parse_prototrack_html_nested_set_trigger_and_sr_span():
    html = """
    <html><body>
      <div>Escalation Target Loot · 2026-12-16</div>
      <table class="tl-overview-table">
        <tbody>
          <tr class="">
            <td data-label="Mission"><div class="tl-mission"><img class="tl-faction-icon" src="/assets/division2/factions/cleaners.png" alt="Cleaners faction"><span>Pathway Park</span></div></td>
            <td data-label="Target Loot">
              <div class="tl-loot">
                <button type="button" class="tl-set-trigger" data-set-pop="set-pop-rigger">
                  <img src="/assets/division2/gearsets/rigger.png" data-loot="Rigger" alt="">
                  <span>Rigger<span class="tl-set-sr">, show gear set details</span></span>
                </button>
              </div>
            </td>
            <td data-label="Loot History"><div class="tl-history"><div><span>Appearances</span><strong>13 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">4 days ago</strong></div></div></td>
          </tr>
          <tr class="">
            <td data-label="Mission"><div class="tl-mission"><img class="tl-faction-icon" src="/assets/division2/factions/blacktusks.png" alt="Black Tusk faction"><span>Camp White Oak</span></div></td>
            <td data-label="Target Loot">
              <div class="tl-loot">
                <button type="button" class="tl-set-trigger" data-set-pop="set-pop-umbra-initiative">
                  <img src="/assets/division2/gearsets/umbrainitiative.png" data-loot="Umbra Initiative" alt="">
                  <span>Umbra Initiative<span class="tl-set-sr">, show gear set details</span></span>
                </button>
              </div>
            </td>
            <td data-label="Loot History"><div class="tl-history"><div><span>Appearances</span><strong>15 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">15 days ago</strong></div></div></td>
          </tr>
        </tbody>
      </table>
    </body></html>
    """
    parsed = tl.parse_prototrack_html(html)
    assert parsed is not None
    assert parsed["date"] == "2026-12-16"
    assert len(parsed["missions"]) == 2
    assert parsed["missions"][0]["mission_en"] == "Pathway Park"
    assert parsed["missions"][0]["loot_en"] == "Rigger"
    assert parsed["missions"][0]["loot_zh"] == "裝配工"
    assert parsed["missions"][1]["mission_en"] == "Camp White Oak"
    assert parsed["missions"][1]["loot_en"] == "Umbra Initiative"
    assert parsed["missions"][1]["loot_zh"] == "本影倡議"
