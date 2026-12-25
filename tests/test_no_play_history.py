import re
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from src.models import Platform, PlayerStats
from src.providers.ubi_provider import UbiServicesProvider
from tests.test_bot_api import _reset_bot_limiters, _setup_test_env
from web.app import app


@pytest.mark.asyncio
async def test_auto_detect_skips_empty_div2_account_and_web_hides_pii(monkeypatch, tmp_path):
    """
    1. Auto Detect (PC -> PSN -> Xbox) 遇到有 Ubisoft 帳號但無《全境封鎖 2》遊玩紀錄時，應繼續往下一個平台檢查。
    2. 單平台或三平台皆無《全境封鎖 2》遊玩紀錄時，/api/audit 應回傳 no_play_history=True 且隱藏 profile_id / avatar_url 等個資。
    3. /api/bot/player/{username} 必須維持原本 JSON 欄位與頭貼／profile_id 完全不變。
    """
    from src.core.ubi_client import PlayerNotFoundError

    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="no-hist-owner")
    await cache_db.init_db()
    _reset_bot_limiters()
    monkeypatch.setenv("BOT_API_KEYS", "testbot:bot-no-hist-key")
    monkeypatch.setattr("web.routes.is_cloud_mode", lambda: True)

    calls = []

    async def fake_get_player_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        calls.append((username, platform.value))
        # 案例 A：PC 為空帳號（有 Ubisoft profile 但無全境 2 紀錄），PSN 才有真實戰績
        if username == "CrossEmptyPc" and platform == Platform.UPLAY:
            return PlayerStats(
                profile_id="secret-empty-pc-pid",
                username="CrossEmptyPc",
                platform=Platform.UPLAY,
                total_playtime_hours=0.0,
                npc_kills=0,
                weapon_hits=0,
            )
        if username == "CrossEmptyPc" and platform == Platform.PSN:
            ps = PlayerStats(
                profile_id="active-psn-pid-1234",
                username="CrossEmptyPc",
                platform=Platform.PSN,
                total_playtime_hours=150.0,
                npc_kills=12000,
                weapon_hits=80000,
                headshot_hits=9000,
            )
            await cache_db.set_cached_player(ps)
            return ps

        # 案例 B：單平台或三平台皆有 Ubisoft 帳號但全無全境 2 遊玩紀錄
        if username == "EmptyAllAgent":
            return PlayerStats(
                profile_id=f"secret-pid-{platform.value}",
                username="EmptyAllAgent",
                platform=platform,
                total_playtime_hours=0.0,
                npc_kills=0,
                pvp_kills=0,
                weapon_hits=0,
                headshot_hits=0,
                shd_level=0,
                commendation_score=0,
                xp_ow=0,
                dz_xp=0,
                raw_data={"secret": "should-not-leak"},
            )

        raise PlayerNotFoundError(f"not found on {platform.value}")

    monkeypatch.setattr(client, "get_player_stats", fake_get_player_stats)

    with TestClient(app) as tc:
        # 1. Auto Detect 跳過 PC 空帳號並命中 PSN
        calls.clear()
        r_cross = tc.post("/api/audit", json={"username": "CrossEmptyPc", "platform": "auto"})
        assert r_cross.status_code == 200
        body_cross = r_cross.json()
        assert body_cross["no_play_history"] is False
        assert body_cross["player"]["platform"] == "psn"
        assert body_cross["player"]["profile_id"] == "active-psn-pid-1234"
        assert "active-psn-pid-1234" in body_cross["player"]["avatar_url"]
        assert calls == [("CrossEmptyPc", "uplay"), ("CrossEmptyPc", "psn")]

        # 2. Auto Detect 三平台皆無全境 2 紀錄 -> 依序檢查 uplay -> psn -> xbl，最終隱藏個資回傳無紀錄提示
        calls.clear()
        r_empty_auto = tc.post("/api/audit", json={"username": "EmptyAllAgent", "platform": "auto"})
        assert r_empty_auto.status_code == 200
        body_empty = r_empty_auto.json()
        assert calls == [("EmptyAllAgent", "uplay"), ("EmptyAllAgent", "psn"), ("EmptyAllAgent", "xbl")]
        assert body_empty["no_play_history"] is True
        assert body_empty["platform_hint"]["no_stats"] is True
        assert "尚無任何《全境封鎖 2》遊玩紀錄" in body_empty["platform_hint"]["message"]
        assert body_empty["platform_hint"]["linked_platforms"] == []
        assert body_empty["player"]["profile_id"] == ""
        assert body_empty["player"]["avatar_url"] == ""
        assert body_empty["raw_api_data"] == {}
        assert body_empty["verified_record"] is None
        assert body_empty["is_cached"] is False

        # 3. 單平台查詢無全境 2 紀錄 -> 同樣隱藏個資
        calls.clear()
        r_empty_single = tc.post("/api/audit", json={"username": "EmptyAllAgent", "platform": "uplay"})
        assert r_empty_single.status_code == 200
        body_single = r_empty_single.json()
        assert body_single["no_play_history"] is True
        assert body_single["player"]["profile_id"] == ""
        assert body_single["player"]["avatar_url"] == ""

        # 4. /api/bot/player/{username} 完全不受影響，維持原本 profile_id 與 avatar_url
        r_bot = tc.get("/api/bot/player/EmptyAllAgent?platform=uplay", headers={"X-Bot-Api-Key": "bot-no-hist-key"})
        assert r_bot.status_code == 200
        bot_body = r_bot.json()
        assert bot_body["player"]["profile_id"] == "secret-pid-uplay"
        assert "secret-pid-uplay" in bot_body["player"]["avatar_url"]


@pytest.mark.asyncio
async def test_ubi_provider_does_not_cache_empty_div2_account(monkeypatch, tmp_path):
    """UbiProvider 取得無《全境封鎖 2》遊玩紀錄的帳號時，不得寫入 player_cache。"""
    from src.storage.cache_db import CacheDB

    db = CacheDB(db_path=str(tmp_path / "empty_nocache.db"))
    await db.init_db()
    provider = UbiServicesProvider(cache_db=db, channel_name="acc_1_jp")

    async def fake_get_valid_session():
        return ("tkt", "sess", "app")

    async def fake_fetch_profile(username, platform, ticket, session_id, app_id=None):
        return ("empty-pid-999", "EmptyAgent", "ubi-uid-999")

    async def fake_fetch_stats_data(profile_id, ticket, session_id, platform=Platform.UPLAY, app_id=None):
        return ({}, {"stats": {}})

    async def fake_fetch_linked(user_id, current_platform, ticket, session_id, app_id=None):
        return []

    monkeypatch.setattr(provider, "get_valid_session", fake_get_valid_session)
    monkeypatch.setattr(provider, "_fetch_profile", fake_fetch_profile)
    monkeypatch.setattr(provider, "_fetch_stats_data", fake_fetch_stats_data)
    monkeypatch.setattr(provider, "_fetch_linked_other_platforms", fake_fetch_linked)

    res = await provider.get_player_stats("EmptyAgent", Platform.UPLAY, force_refresh=True)
    assert res.profile_id == "empty-pid-999"
    assert res.total_playtime_hours == 0.0
    assert await db.get_cached_player("EmptyAgent", Platform.UPLAY, allow_stale=True) is None


def test_frontend_i18n_and_banner_assets():
    """確認 i18n.js 雙語文案與 base.html ?v= 快取參數已更新。"""
    root = Path(__file__).resolve().parents[1]
    i18n_text = (root / "web/static/i18n.js").read_text(encoding="utf-8")
    assert "已找到此Ubisoft帳號，但該ID尚無任何《全境封鎖2》遊玩紀錄，請重新確認暱稱或平台是否輸入錯誤" in i18n_text
    assert "Ubisoft account found, but this ID has no The Division 2 play history. Please double-check the username or platform." in i18n_text

    base_text = (root / "web/templates/base.html").read_text(encoding="utf-8")
    assert "static_url('i18n.js')" in base_text or re.search(r"/static/i18n\.js\?v=[0-9a-f]{10}", base_text)

    index_text = (root / "web/templates/index.html").read_text(encoding="utf-8")
    assert 'id="report-details-wrapper"' in index_text
    assert "isNoPlayHistory" in index_text
