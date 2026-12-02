"""
單元測試：永久專屬稱號 (custom_titles) 與 Discord 每週系統健康簡報
"""

import pytest
from starlette.testclient import TestClient

from src.core.alerts import build_weekly_health_report_embed
from src.models import Platform, PlayerStats
from tests.test_community_reports import _setup_test_env
from web.app import app
import web.routes as web_routes


@pytest.mark.asyncio
async def test_custom_titles_rbac_audit_and_pinned_in_web_and_bot(monkeypatch, tmp_path):
    """驗證專屬稱號 CRUD、權限控管、稽核日誌，以及置頂於 /api/audit 與 /api/bot/player 的 playstyle_tags"""
    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-ct-secret")
    await cache_db.init_db()
    monkeypatch.setenv("BOT_API_KEYS", "testbot:bot-ct-key")
    monkeypatch.setenv("TEST_REVIEW_KEY", "rev-only-key")
    monkeypatch.setenv("TEST_REVIEW_KEY_ROLE", "reviewer")
    web_routes._bot_live_rate_limiter.reset()
    web_routes._bot_cache_rate_limiter.reset()

    pid = "11111111-2222-3333-4444-555555555555"
    sample = PlayerStats(
        profile_id=pid,
        username="PioneerAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=1600.0,  # 會觸發華盛頓活化石
        npc_kills=200000,
    )
    await cache_db.set_cached_player(sample)

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return sample

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)

    with TestClient(app) as tc:
        # 1. reviewer 不可管理專屬稱號 -> 403
        rev_hdr = {"X-Admin-Key": "rev-only-key"}
        assert tc.get("/api/admin/custom-titles", headers=rev_hdr).status_code == 403
        assert tc.post(
            "/api/admin/custom-titles",
            headers=rev_hdr,
            json={"target": "PioneerAgent", "title_text": "測試稱號"},
        ).status_code == 403

        # 2. owner 頒發專屬稱號（自動由玩家 ID 解析 profile_id）
        owner_hdr = {"X-Admin-Key": "owner-ct-secret"}
        r_add = tc.post(
            "/api/admin/custom-titles",
            headers=owner_hdr,
            json={
                "target": "PioneerAgent",
                "platform": "auto",
                "title_text": "🛠️ 先鋒測試員",
                "badge_style": "gold",
                "description": "協助初期測試與回報",
            },
        )
        assert r_add.status_code == 200
        created = r_add.json()["title"]
        assert created["profile_id"] == pid
        assert created["badge_style"] == "gold"

        # 3. /api/audit 與 /api/bot/player 皆置頂排在 playstyle_tags[0]
        r_web = tc.post("/api/audit", json={"username": "PioneerAgent", "platform": "uplay"})
        assert r_web.status_code == 200
        web_tags = r_web.json()["playstyle_tags"]
        assert len(web_tags) >= 2
        assert web_tags[0]["label"] == "🛠️ 先鋒測試員"
        assert web_tags[0]["color"] == "gold"
        assert web_tags[0]["is_custom"] is True

        r_bot = tc.get("/api/bot/player/PioneerAgent", headers={"X-Bot-Api-Key": "bot-ct-key"})
        assert r_bot.status_code == 200
        bot_tags = r_bot.json()["playstyle_tags"]
        assert bot_tags[0]["label"] == "🛠️ 先鋒測試員"
        assert bot_tags[0]["color"] == "gold"

        # 4. 刪除稱號並確認兩筆操作皆寫入 admin_audit_logs
        r_del = tc.delete(f"/api/admin/custom-titles/{created['id']}", headers=owner_hdr)
        assert r_del.status_code == 200

        logs = tc.get("/api/admin/audit-logs", headers=owner_hdr).json()["logs"]
        actions = [l["action"] for l in logs]
        assert "grant_custom_title" in actions
        assert "revoke_custom_title" in actions


def test_weekly_health_report_embed_and_owner_endpoint(monkeypatch, tmp_path):
    """驗證每週系統健康簡報 Embed 內容完整、零 IP／機密外洩，且測試端點僅限 owner"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-wk-secret")
    monkeypatch.setenv("OWNER_ALERT_WEBHOOK_URL", "https://discord.com/api/webhooks/000/fake-test")

    captured = {}

    async def fake_send_weekly(summary, is_test=False):
        captured["summary"] = summary
        captured["is_test"] = is_test
        captured["embed"] = build_weekly_health_report_embed(summary, is_test=is_test)
        return {"configured": True, "sent": True}

    monkeypatch.setattr(web_routes.get_owner_alert_notifier(), "send_weekly_health_report", fake_send_weekly)

    with TestClient(app) as tc:
        # 未登入 -> 403
        assert tc.post("/api/admin/weekly-report/test").status_code == 403

        # owner 觸發測試週報 -> 200
        r = tc.post("/api/admin/weekly-report/test", headers={"X-Admin-Key": "owner-wk-secret"})
        assert r.status_code == 200
        assert captured["is_test"] is True
        embed_text = str(captured["embed"])
        assert "每週系統健康簡報" in embed_text
        assert "玩家與資料庫統計" in embed_text
        assert "Bot API 與通道健康" in embed_text
        assert "主機資源快照" in embed_text
        for forbidden in ("acc_1_jp", "acc_2_tw", "acc_3_jp2", "129.225.137.38", "161.33.38.189", "socks5"):
            assert forbidden not in embed_text
