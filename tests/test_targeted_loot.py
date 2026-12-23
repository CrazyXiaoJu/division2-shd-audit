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
    assert tl.translate_term("China Light Industries", ["brand_sets"]) == "中國光能工業公司"
    assert tl.translate_term("China Light Industries Corporation", ["brand_sets"]) == "中國光能工業公司"
    assert tl.translate_term("China Light", ["brand_sets"]) == "中國光能工業公司"
    assert tl.translate_term("Brazos de Arcabuz", ["brand_sets"]) == "鉤銃軍備"
    assert tl.translate_term("Electrique", ["brand_sets"]) == "電氣工坊"
    assert tl.translate_term("Habsburg Guard", ["brand_sets"]) == "哈布斯堡護具"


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
    assert res1["missions"][0]["loot_zh"] == "中國光能工業公司"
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


def test_parse_prototrack_html_priority_mark_not_extracted_as_loot_name():
    html = """
    <html><body>
      <div>Escalation Target Loot · 2026-12-17</div>
      <table class="tl-overview-table">
        <tbody>
          <tr class="priority-row">
            <td data-label="Mission"><div class="tl-mission"><img class="tl-faction-icon" src="/assets/division2/factions/cleaners.png" alt="Cleaners faction"><span>Pathway Park</span></div></td>
            <td data-label="Target Loot">
              <div class="tl-loot">
                <span class="priority-mark" aria-label="Priority loot">!</span>
                <button type="button" class="tl-set-trigger" data-set-pop="set-pop-tipping-scales">
                  <img src="/assets/division2/gearsets/tippingscales.png" data-loot="Tipping Scales" alt="">
                  <span>Tipping Scales<span class="tl-set-sr">, show gear set details</span></span>
                </button>
              </div>
            </td>
            <td data-label="Loot History"><div class="tl-history"><div><span>Appearances</span><strong>19 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">14 days ago</strong></div></div></td>
          </tr>
          <tr class="priority-row">
            <td data-label="Mission"><div class="tl-mission"><img class="tl-faction-icon" src="/assets/division2/factions/hyenas.png" alt="Hyenas faction"><span>Grand Washington Hotel</span></div></td>
            <td data-label="Target Loot">
              <div class="tl-loot">
                <span class="priority-mark" aria-label="Priority loot">!</span>
                <img src="/assets/division2/weapons/pistol.png" alt=""><span>Pistol</span>
              </div>
            </td>
            <td data-label="Loot History"><div class="tl-history"><div><span>Appearances</span><strong>10 times</strong></div><div><span>Last seen</span><strong class="tl-last-seen">2 days ago</strong></div></div></td>
          </tr>
        </tbody>
      </table>
    </body></html>
    """
    parsed = tl.parse_prototrack_html(html)
    assert parsed is not None
    assert len(parsed["missions"]) == 2
    assert parsed["missions"][0]["is_priority"] is True
    assert parsed["missions"][0]["loot_en"] == "Tipping Scales"
    assert parsed["missions"][0]["loot_zh"] == "打破平衡"
    assert parsed["missions"][1]["is_priority"] is True
    assert parsed["missions"][1]["loot_en"] == "Pistol"
    assert parsed["missions"][1]["loot_zh"] == "手槍"


def test_lookup_loot_detail_sets_slots_and_api_endpoint():
    from fastapi.testclient import TestClient
    from web.app import app

    tl._sets_cache = None
    rigger = tl.lookup_loot_detail("Rigger")
    assert rigger is not None
    assert rigger["type"] == "set"
    assert rigger["name_zh"] == "裝配工"
    assert rigger["kind"] == "Gear Set"
    assert len(rigger["bonuses"]) >= 2
    assert rigger["talents"] and "base" in rigger["talents"]

    sokolov = tl.lookup_loot_detail("Sokolov Concern")
    assert sokolov is not None
    assert sokolov["type"] == "set"
    assert sokolov["kind"] == "Brand Set"
    assert len(sokolov["named_items"]) >= 1

    backpacks = tl.lookup_loot_detail("Backpacks")
    assert backpacks is not None
    assert backpacks["type"] == "slot"
    assert backpacks["slot_zh"] == "背包"
    assert len(backpacks["items"]) >= 1

    for q, expected_en, expected_zh in [
        ("Pistol", "Pistol", "手槍"),
        ("Pistols", "Pistol", "手槍"),
        ("AR", "Assault Rifle", "突擊步槍"),
        ("Assault Rifles", "Assault Rifle", "突擊步槍"),
        ("SMG", "SMG", "衝鋒槍"),
        ("SMGs", "SMG", "衝鋒槍"),
        ("LMG", "LMG", "輕機槍"),
        ("LMGs", "LMG", "輕機槍"),
        ("Rifle", "Rifle", "步槍"),
        ("Rifles", "Rifle", "步槍"),
        ("MMR", "Marksman Rifle", "射手步槍"),
        ("Marksman Rifles", "Marksman Rifle", "射手步槍"),
        ("Shotgun", "Shotgun", "霰彈槍"),
        ("Shotguns", "Shotgun", "霰彈槍"),
    ]:
        w = tl.lookup_loot_detail(q)
        assert w is not None, f"Missing weapon detail for {q}"
        assert w["type"] == "weapon"
        assert w["weapon_en"] == expected_en
        assert w["weapon_zh"] == expected_zh
        assert len(w["items"]) >= 1
        for item in w["items"]:
            assert item.get("name_zh"), f"Missing name_zh for {item.get('name')}"
            assert item.get("name_en"), f"Missing name_en for {item.get('name')}"
            for t in item.get("talents") or []:
                assert t.get("name_zh") and t.get("text_zh"), f"Missing zh talent for {item.get('name')}"
            for s in item.get("special") or []:
                assert s.get("name_zh"), f"Missing zh special for {item.get('name')}"

    assert tl.lookup_loot_detail("Unknown Loot XYZ") is None

    client = TestClient(app)
    r_ok = client.get("/api/targeted-loot/detail?name=Rigger")
    assert r_ok.status_code == 200
    assert r_ok.json()["available"] is True
    assert r_ok.json()["name_zh"] == "裝配工"

    r_slot = client.get("/api/targeted-loot/detail?name=Backpacks")
    assert r_slot.status_code == 200
    assert r_slot.json()["available"] is True
    assert r_slot.json()["slot_zh"] == "背包"

    for wq in ("Pistol", "Pistols"):
        r_wep = client.get(f"/api/targeted-loot/detail?name={wq}")
        assert r_wep.status_code == 200
        assert r_wep.json()["available"] is True
        assert r_wep.json()["type"] == "weapon"
        assert r_wep.json()["weapon_zh"] == "手槍"
        assert len(r_wep.json()["items"]) >= 1

    r_miss = client.get("/api/targeted-loot/detail?name=Unknown%20Loot%20XYZ")
    assert r_miss.status_code == 404
    assert r_miss.json()["available"] is False


def test_targeted_loot_chest_pieces_and_en_completeness():
    """驗證 Chest Pieces 與 6 大防具部位別名皆可查得非空具名清單，且英文欄位無任何中文字元。"""
    import re
    from starlette.testclient import TestClient
    from web.app import app

    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    client = TestClient(app)

    slot_aliases = [
        ("Mask", "Mask"),
        ("Masks", "Mask"),
        ("Backpack", "Backpack"),
        ("Backpacks", "Backpack"),
        ("Chest", "Chest"),
        ("Chests", "Chest"),
        ("Chest Piece", "Chest"),
        ("Chest Pieces", "Chest"),
        ("Body Armor", "Chest"),
        ("胸甲", "Chest"),
        ("Glove", "Gloves"),
        ("Gloves", "Gloves"),
        ("Holster", "Holster"),
        ("Holsters", "Holster"),
        ("Kneepad", "Kneepads"),
        ("Kneepads", "Kneepads"),
        ("Knee Pads", "Kneepads"),
    ]
    for q, expected_slot in slot_aliases:
        r = client.get(f"/api/targeted-loot/detail?name={q}")
        assert r.status_code == 200, f"Slot query failed for {q}"
        payload = r.json()
        assert payload["available"] is True
        assert payload["type"] == "slot"
        assert payload["slot_en"] == expected_slot
        assert len(payload["items"]) >= 1

    chest_resp = client.get("/api/targeted-loot/detail?name=Chest%20Pieces").json()
    chest_names = {item["name"] for item in chest_resp["items"]}
    for expected_chest in (
        "The Sacrifice",
        "Chainkiller",
        "Zero F's",
        "Vedmedytsya Vest",
        "Door-Kicker's Knock",
        "Everyday Carrier",
        "Closer",
        "Henri",
        "Pointman",
        "Hunter-Killer",
        "Caesar's Guard",
        "Ferocious Calm",
        "Pristine Example",
    ):
        assert expected_chest in chest_names, f"Missing named chest: {expected_chest}"

    # 英文欄位不得包含任何中文字元
    for query in ("Chest Pieces", "Pistols", "Rigger", "Providence Defense"):
        d = client.get(f"/api/targeted-loot/detail?name={query}").json()
        assert d["available"] is True
        if d["type"] == "set":
            assert not cjk_re.search(d.get("name", ""))
            assert not cjk_re.search(d.get("core", ""))
            for b in d.get("bonuses") or []:
                for eff in b.get("effects") or []:
                    assert not cjk_re.search(eff), f"CJK in EN bonus: {eff}"
            for t in (d.get("talents") or {}).values():
                assert t.get("text"), f"Missing EN text for {t.get('name')}"
                assert not cjk_re.search(t.get("name", ""))
                assert not cjk_re.search(t.get("text", ""))
            for item in d.get("named_items") or []:
                assert not cjk_re.search(item.get("name", ""))
                assert not cjk_re.search(item.get("slot", ""))
                for t in item.get("talents") or []:
                    assert t.get("text") and not cjk_re.search(t["text"])
                for s in item.get("special") or []:
                    assert s.get("name") and not cjk_re.search(s["name"])

        else:
            key_en = "weapon_en" if d["type"] == "weapon" else "slot_en"
            assert not cjk_re.search(d.get(key_en, ""))
            for item in d.get("items") or []:
                assert not cjk_re.search(item.get("name_en") or item.get("name") or "")
                assert not cjk_re.search(item.get("brand") or item.get("model") or "")
                for t in item.get("talents") or []:
                    assert t.get("text"), f"Missing EN text for {t.get('name')}"
                    assert not cjk_re.search(t.get("name", ""))
                    assert not cjk_re.search(t.get("text", ""))
                for s in item.get("special") or []:
                    assert s.get("name") and not cjk_re.search(s["name"])


def test_parse_prototrack_global_html_zones_priority_and_translations():
    tl._dict_cache = None
    tl._sets_cache = None
    sample_global_html = """
    <section class="gl" data-global-loot data-date="2026-12-17">
      <section class="gl-map" data-gl-map-section="dc">
        <h3 class="gl-map-title">Washington, D.C.<span class="gl-count">2</span></h3>
        <details class="gl-group" open>
          <summary><span class="gl-group-name">Strongholds</span></summary>
          <ul>
            <li class="gl-row is-priority" data-gl-row data-id="capitol-building" data-priority="1" data-legendary="1">
              <div class="gl-loc"><span class="gl-badge" data-tip="True Sons"><span class="gl-ico" style="--gl-icon:url('/assets/f1.png')"></span></span><span class="gl-name">Capitol Building</span></div>
              <div class="gl-loot"><span class="gl-ico" style="--gl-icon:url('/assets/l1.png')"></span><span class="gl-loot-name">Striker’s Battlegear</span><span class="gl-star">⭐</span></div>
            </li>
            <li class="gl-row" data-gl-row data-id="federal-triangle" data-priority="0" data-legendary="1">
              <div class="gl-loc"><span class="gl-badge" data-tip="Open World district"><span class="gl-ico" style="--gl-icon:url('/assets/f2.png')"></span></span><span class="gl-name">Federal Triangle</span></div>
              <div class="gl-loot"><span class="gl-ico" style="--gl-icon:url('/assets/l2.png')"></span><span class="gl-loot-name">Golan Gear Ltd.</span></div>
            </li>
          </ul>
        </details>
      </section>
      <section class="gl-map" data-gl-map-section="ny">
        <h3 class="gl-map-title">New York<span class="gl-count">1</span></h3>
        <details class="gl-group" open>
          <summary><span class="gl-group-name">Main Missions</span></summary>
          <ul>
            <li class="gl-row" data-gl-row data-id="wall-street" data-priority="0" data-legendary="0">
              <div class="gl-loc"><span class="gl-badge" data-tip="Rikers"><span class="gl-ico" style="--gl-icon:url('/assets/f3.png')"></span></span><span class="gl-name">Wall Street</span></div>
              <div class="gl-loot"><span class="gl-ico" style="--gl-icon:url('/assets/l3.png')"></span><span class="gl-loot-name">Negotiator’s Dilemma</span></div>
            </li>
          </ul>
        </details>
      </section>
      <section class="gl-map" data-gl-map-section="bk">
        <h3 class="gl-map-title">Brooklyn<span class="gl-count">1</span></h3>
        <details class="gl-group" open>
          <summary><span class="gl-group-name">Off-site Main Missions</span></summary>
          <ul>
            <li class="gl-row is-priority" data-gl-row data-id="army-terminal" data-priority="1" data-legendary="0">
              <div class="gl-loc"><span class="gl-badge" data-tip="Cleaners"><span class="gl-ico" style="--gl-icon:url('/assets/f4.png')"></span></span><span class="gl-name">Army Terminal</span></div>
              <div class="gl-loot"><span class="gl-ico" style="--gl-icon:url('/assets/l4.png')"></span><span class="gl-loot-name">Core Strength</span><span class="gl-star">⭐</span></div>
            </li>
          </ul>
        </details>
      </section>
      <section class="gl-map" data-gl-map-section="cp">
        <h3 class="gl-map-title">Central Park<span class="gl-count">1</span></h3>
        <details class="gl-group" open>
          <summary><span class="gl-group-name">Districts</span></summary>
          <ul>
            <li class="gl-row" data-gl-row data-id="dakota-district" data-priority="0" data-legendary="0">
              <div class="gl-loc"><span class="gl-badge" data-tip="Open World district"><span class="gl-ico" style="--gl-icon:url('/assets/f2.png')"></span></span><span class="gl-name">Dakota District</span></div>
              <div class="gl-loot"><span class="gl-ico" style="--gl-icon:url('/assets/l5.png')"></span><span class="gl-loot-name">Urban Lookout</span></div>
            </li>
          </ul>
        </details>
      </section>
    </section>
    """
    parsed = tl.parse_prototrack_global_html(sample_global_html)
    assert parsed is not None
    assert parsed["date"] == "2026-12-17"
    assert list(parsed["zones"].keys()) == ["dc", "ny", "bk", "cp"]

    dc_items = parsed["zones"]["dc"]["items"]
    assert dc_items[0]["is_priority"] is True
    assert dc_items[0]["is_legendary"] is True
    assert dc_items[0]["loot_zh"] == "突襲者戰鬥裝備"
    assert dc_items[1]["location_zh"] == "聯邦三角"
    assert dc_items[1]["faction_zh"] == "開放世界區域"
    assert dc_items[1]["loot_zh"] == "戈蘭裝備有限公司"

    assert parsed["zones"]["ny"]["items"][0]["loot_zh"] == "談判者困境"
    assert parsed["zones"]["bk"]["items"][0]["location_zh"] == "陸軍碼頭"
    assert parsed["zones"]["bk"]["items"][0]["loot_zh"] == "核心力量"
    assert parsed["zones"]["bk"]["items"][0]["is_priority"] is True
    assert parsed["zones"]["cp"]["items"][0]["location_zh"] == "達科他區"
    assert parsed["zones"]["cp"]["items"][0]["loot_zh"] == "城鎮瞭望"


def test_lookup_loot_detail_core_strength_and_punctuated_sets():
    tl._sets_cache = None
    for q, expected_zh in [
        ("Core Strength", "核心力量"),
        ("Golan Gear Ltd.", "戈蘭裝備有限公司"),
        ("Negotiator’s Dilemma", "談判者困境"),
        ("Striker’s Battlegear", "突襲者戰鬥裝備"),
    ]:
        d = tl.lookup_loot_detail(q)
        assert d is not None, f"Missing detail for {q}"
        assert d["type"] == "set"
        assert d["name_zh"] == expected_zh


def test_i18n_loot_keys_zh_en_complete():
    import pathlib, re

    i18n_text = (pathlib.Path(__file__).resolve().parent.parent / "web" / "static" / "i18n.js").read_text(encoding="utf-8")
    # Split roughly at EN dictionary block
    en_marker = i18n_text.find("'loot.title': 'Daily Escalation Targeted Loot'")
    assert en_marker > 0
    zh_block = i18n_text[:en_marker]
    en_block = i18n_text[en_marker:]

    for key in (
        "loot.title",
        "loot.title_standard",
        "loot.mode_escalation",
        "loot.mode_standard",
        "loot.zone_dc",
        "loot.zone_ny",
        "loot.zone_bk",
        "loot.zone_cp",
        "loot.zone_legendary",
        "loot.priority_badge",
        "loot.priority_tip",
        "loot.filter_priority",
        "loot.legendary_mission",
        "loot.legendary_cp",
        "loot.empty_priority",
        "loot.source",
    ):
        assert re.search(rf"'{re.escape(key)}'\s*:", zh_block), f"Missing ZH key: {key}"
        assert re.search(rf"'{re.escape(key)}'\s*:", en_block), f"Missing EN key: {key}"


def test_dictionary_and_detail_zh_tw_100_percent_consistent():
    """斷言 division2_zh_tw.json 與 prototrack_sets_zh_tw.json 兩邊所有品牌、套裝、部位與武器譯名 100% 一致。"""
    import json, pathlib

    data_dir = pathlib.Path(__file__).resolve().parent.parent / "data"
    d = json.loads((data_dir / "division2_zh_tw.json").read_text(encoding="utf-8"))
    s = json.loads((data_dir / "prototrack_sets_zh_tw.json").read_text(encoding="utf-8"))

    tl._dict_cache = None
    tl._sets_cache = None

    for key, val in (s.get("sets") or {}).items():
        name = val.get("name") or key
        detail_zh = val.get("name_zh") or ""
        dict_zh = tl.translate_term(name, ["brand_sets", "gear_sets"])
        assert dict_zh == detail_zh, f"Set mismatch for {name}: dict={dict_zh} vs detail={detail_zh}"

    for cat in ("brand_sets", "gear_sets"):
        for alias_en, alias_zh in (d.get(cat) or {}).items():
            det = tl.lookup_loot_detail(alias_en)
            if det and det.get("type") == "set":
                assert alias_zh == det.get("name_zh"), (
                    f"Alias mismatch ({cat}) for {alias_en}: dict={alias_zh} vs detail={det.get('name_zh')}"
                )

    for slot_key, slot_val in (s.get("named_by_slot") or {}).items():
        detail_zh = slot_val.get("slot_zh") or ""
        dict_zh = tl.translate_term(slot_key, ["gear_slots"])
        assert dict_zh == detail_zh, f"Slot mismatch for {slot_key}: dict={dict_zh} vs detail={detail_zh}"

    for wpn_key, wpn_val in (s.get("named_by_weapon") or {}).items():
        detail_zh = wpn_val.get("weapon_zh") or ""
        dict_zh = tl.translate_term(wpn_key, ["weapons"])
        assert dict_zh == detail_zh, f"Weapon mismatch for {wpn_key}: dict={dict_zh} vs detail={detail_zh}"


def test_prototype_schematics_16_caches_consistent_and_api_ready():
    import json, pathlib
    from fastapi.testclient import TestClient
    from web.app import app

    data_dir = pathlib.Path(__file__).resolve().parent.parent / "data"
    d = json.loads((data_dir / "division2_zh_tw.json").read_text(encoding="utf-8"))
    sc = json.loads((data_dir / "prototype_schematics_zh_tw.json").read_text(encoding="utf-8"))

    tl._dict_cache = None
    tl._schematics_cache = None

    caches = sc.get("caches") or {}
    assert len(caches) == 16

    expected_attr_counts = {
        "Starter Pack Gear Schematics": 5,
        "Starter Pack Weapon Schematics": 4,
        "Advanced Gear Schematic": 19,  # 13 + 6 Y8S4.1 Core Attribute Schematics
        "Advanced Weapon Schematic": 13,
        "Experimental Group A Schematic": 11,
        "Experimental Group B Schematic": 11,
    }
    for k, cnt in expected_attr_counts.items():
        assert k in caches, f"Missing attribute cache: {k}"
        assert caches[k]["count"] == cnt
        assert len(caches[k]["items"]) == cnt

    client = TestClient(app)
    for cache_en, cache_obj in caches.items():
        dict_zh = tl.translate_term(cache_en, ["schematics"])
        assert dict_zh == cache_obj["cache_zh"], (
            f"Schematic cache title mismatch for {cache_en}: dict={dict_zh} vs detail={cache_obj['cache_zh']}"
        )
        assert cache_en in (d.get("schematics") or {}), f"Missing from division2_zh_tw.json schematics: {cache_en}"

        resp = client.get(f"/api/targeted-loot/detail", params={"name": cache_en})
        assert resp.status_code == 200, f"API 404/500 for {cache_en}"
        payload = resp.json()
        assert payload["available"] is True
        assert payload["type"] == "schematic_cache"
        assert payload["cache_zh"] == dict_zh
        assert len(payload["items"]) == cache_obj["count"] > 0

        for it in cache_obj["items"]:
            for eff in it.get("effects") or []:
                tz = eff.get("text_zh") or ""
                cleaned = tz.replace("PvP", "")
                assert not any("a" <= ch.lower() <= "z" for ch in cleaned), f"English leftover in text_zh: {tz}"
