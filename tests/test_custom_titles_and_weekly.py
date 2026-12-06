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


@pytest.mark.asyncio
async def test_custom_title_name_effects_migration_validation_edit_and_card(monkeypatch, tmp_path):
    """驗證玩家 ID 顏色特效：SQLite 舊表遷移、HEX 驗證、PATCH 編輯、多稱號順位、Bot 相容性與 Pillow 分享卡"""
    import aiosqlite
    from io import BytesIO
    from PIL import Image
    from src.storage.cache_db import CacheDB

    # 1. 模擬舊版 custom_titles 資料表（不含 name_style 等新欄位）進行啟動遷移
    legacy_db_path = str(tmp_path / "legacy_ct.db")
    async with aiosqlite.connect(legacy_db_path) as raw_db:
        await raw_db.execute("""
            CREATE TABLE custom_titles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT 'uplay',
                title_text TEXT NOT NULL,
                badge_style TEXT NOT NULL DEFAULT 'gold',
                description TEXT NOT NULL DEFAULT '',
                granted_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        await raw_db.execute(
            """
            INSERT INTO custom_titles (profile_id, display_name, platform, title_text, badge_style, description, granted_by, created_at)
            VALUES ('pid-legacy-1', 'LegacyUser', 'uplay', '元老特工', 'gold', '舊資料', '站長', '2026-01-01T00:00:00Z')
            """
        )
        await raw_db.commit()

    migrated_db = CacheDB(db_path=legacy_db_path)
    await migrated_db.init_db()
    legacy_rows = await migrated_db.get_custom_titles_for_profile("pid-legacy-1")
    assert len(legacy_rows) == 1
    assert legacy_rows[0]["name_style"] == "none"
    assert legacy_rows[0]["name_color_primary"] == ""

    # 2. 透過 API 測試建立、HEX 注入防護、編輯與多稱號套用
    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-effect-secret")
    await cache_db.init_db()
    monkeypatch.setenv("BOT_API_KEYS", "testbot:bot-effect-key")
    web_routes._bot_live_rate_limiter.reset()
    web_routes._bot_cache_rate_limiter.reset()

    pid = "99999999-8888-7777-6666-555555555555"
    sample = PlayerStats(
        profile_id=pid,
        username="HoloAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=500.0,
        npc_kills=50000,
    )
    await cache_db.set_cached_player(sample)

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return sample

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)
    owner_hdr = {"X-Admin-Key": "owner-effect-secret"}

    with TestClient(app) as tc:
        # 2a. 非法 HEX 色碼（防 CSS 注入）應回傳 400
        bad_resp = tc.post(
            "/api/admin/custom-titles",
            headers=owner_hdr,
            json={
                "target": "HoloAgent",
                "title_text": "測試",
                "name_style": "solid",
                "name_color_primary": "red; background: url(x)",
            },
        )
        assert bad_resp.status_code == 400

        # 2b. 第一個稱號設為預設 none
        r1 = tc.post(
            "/api/admin/custom-titles",
            headers=owner_hdr,
            json={"target": "HoloAgent", "title_text": "稱號一", "badge_style": "gold", "name_style": "none"},
        )
        assert r1.status_code == 200
        t1 = r1.json()["title"]
        assert t1["name_style"] == "none"

        # 2c. 第二個稱號設為 holographic（故意留空 tertiary，應自動回退 #F472B6）
        r2 = tc.post(
            "/api/admin/custom-titles",
            headers=owner_hdr,
            json={
                "target": "HoloAgent",
                "title_text": "🌈 虹彩先鋒",
                "badge_style": "purple",
                "name_style": "holographic",
                "name_color_primary": "#7dd3fc",
                "name_color_secondary": "#c084fc",
                "name_color_tertiary": "",
            },
        )
        assert r2.status_code == 200
        t2 = r2.json()["title"]
        assert t2["name_style"] == "holographic"
        assert t2["name_color_primary"] == "#7DD3FC"
        assert t2["name_color_tertiary"] == "#F472B6"

        # 2d. /api/audit 應選出有設定特效的稱號
        audit_res = tc.post("/api/audit", json={"username": "HoloAgent", "platform": "uplay"}).json()
        assert audit_res["name_effect"]["style"] == "holographic"
        assert audit_res["name_effect"]["tertiary"] == "#F472B6"

        # 2e. PATCH 直接編輯既有稱號為雙色漸層
        r_patch = tc.patch(
            f"/api/admin/custom-titles/{t2['id']}",
            headers=owner_hdr,
            json={
                "name_style": "gradient",
                "name_color_primary": "#FF6B00",
                "name_color_secondary": "#FACC15",
            },
        )
        assert r_patch.status_code == 200
        assert r_patch.json()["title"]["name_style"] == "gradient"

        # 2f. /api/bot/ 維持相容且帶有純新增欄位
        bot_res = tc.get("/api/bot/player/HoloAgent", headers={"X-Bot-Api-Key": "bot-effect-key"}).json()
        assert bot_res["playstyle_tags"][0]["name_style"] == "none"
        assert bot_res["playstyle_tags"][1]["name_style"] == "gradient"
        assert bot_res["playstyle_tags"][1]["name_color_primary"] == "#FF6B00"

        # 2g. Pillow 分享預覽卡應正常渲染為 1200x630 PNG
        card_resp = tc.get("/api/card/uplay/HoloAgent.png")
        assert card_resp.status_code == 200
        assert Image.open(BytesIO(card_resp.content)).size == (1200, 630)

        # 2h. 自訂 RGB 徽章配色 (badge_style="custom") 驗證、編輯與 Bot 相容性
        bad_badge = tc.post(
            "/api/admin/custom-titles",
            headers=owner_hdr,
            json={
                "target": "HoloAgent",
                "title_text": "測試徽章",
                "badge_style": "custom",
                "badge_custom_color": "not-a-hex",
            },
        )
        assert bad_badge.status_code == 400

        r_custom_badge = tc.patch(
            f"/api/admin/custom-titles/{t1['id']}",
            headers=owner_hdr,
            json={
                "badge_style": "custom",
                "badge_custom_color": "#22d3ee",
            },
        )
        assert r_custom_badge.status_code == 200
        assert r_custom_badge.json()["title"]["badge_style"] == "custom"
        assert r_custom_badge.json()["title"]["badge_custom_color"] == "#22D3EE"

        audit_res2 = tc.post("/api/audit", json={"username": "HoloAgent", "platform": "uplay"}).json()
        assert audit_res2["playstyle_tags"][0]["color"] == "custom"
        assert audit_res2["playstyle_tags"][0]["badge_custom_color"] == "#22D3EE"

        bot_res2 = tc.get("/api/bot/player/HoloAgent", headers={"X-Bot-Api-Key": "bot-effect-key"}).json()
        assert bot_res2["playstyle_tags"][0]["color"] == "custom"
        assert bot_res2["playstyle_tags"][0]["badge_custom_color"] == "#22D3EE"

        # 2i. 徽章本體支援雙色漸層、三色全息與玩家 ID 不分大小寫反查
        r_holo_badge = tc.post(
            "/api/admin/custom-titles",
            headers=owner_hdr,
            json={
                "target": "holoagent",  # 故意全小寫測試不分大小寫
                "title_text": "✨ 雙色漸層徽章",
                "badge_style": "gradient",
                "badge_color_primary": "#38bdf8",
                "badge_color_secondary": "#c084fc",
            },
        )
        assert r_holo_badge.status_code == 200
        tb = r_holo_badge.json()["title"]
        assert tb["profile_id"] == pid
        assert tb["badge_style"] == "gradient"
        assert tb["badge_color_primary"] == "#38BDF8"
        assert tb["badge_color_secondary"] == "#C084FC"

        r_patch_holo = tc.patch(
            f"/api/admin/custom-titles/{tb['id']}",
            headers=owner_hdr,
            json={
                "badge_style": "holographic",
                "badge_color_primary": "#7DD3FC",
                "badge_color_secondary": "#C084FC",
                "badge_color_tertiary": "",
            },
        )
        assert r_patch_holo.status_code == 200
        assert r_patch_holo.json()["title"]["badge_style"] == "holographic"
        assert r_patch_holo.json()["title"]["badge_color_tertiary"] == "#F472B6"
