"""
單元測試：站長私人 Discord 告警、動態 Open Graph 預覽卡與標準安全 HTTP 標頭
"""

import asyncio
import pytest
from starlette.testclient import TestClient

from src.core.alerts import (
    COLOR_CREDENTIAL_ALERT,
    COLOR_NEW_REPORT,
    OwnerAlertNotifier,
    build_credential_alert_embed,
    build_new_report_embed,
)
from src.models import Platform, PlayerStats
from src.storage.cache_db import CacheDB
from web.app import app


def test_alert_embed_formatters():
    """驗證兩類 Discord 告警 Embed 格式、色碼與關鍵欄位"""
    cred_embed = build_credential_alert_embed("rm_v1 續票遭拒 (HTTP 401)")
    assert cred_embed["color"] == COLOR_CREDENTIAL_ALERT
    assert "雲端憑證維護告警" in cred_embed["title"]
    assert any("rm_v1 續票遭拒" in f["value"] for f in cred_embed["fields"])

    rep_embed = build_new_report_embed(
        {
            "id": 42,
            "target_username": "Suspect_007",
            "platform": "uplay",
            "category": "實戰外掛（自瞄／改射速／透視）",
            "description": "暗區隔牆瞬殺",
            "reporter_note": "影檔第 15 秒",
        },
        admin_url="https://shd-audit1.com/admin/reports",
    )
    assert rep_embed["color"] == COLOR_NEW_REPORT
    assert "#42" in rep_embed["title"]
    assert "https://shd-audit1.com/admin/reports" in rep_embed["description"]
    assert any("Suspect_007" in f["value"] for f in rep_embed["fields"])
    assert any("影檔第 15 秒" in f["value"] for f in rep_embed["fields"])


@pytest.mark.asyncio
async def test_webhook_unset_silently_skips(monkeypatch):
    """未設定 OWNER_ALERT_WEBHOOK_URL 時靜默跳過且不拋出例外"""
    monkeypatch.delenv("OWNER_ALERT_WEBHOOK_URL", raising=False)
    notifier = OwnerAlertNotifier()
    assert notifier.is_configured is False
    assert await notifier.notify_credential_outage("test outage") is False
    assert await notifier.notify_new_report({"id": 1, "target_username": "A"}) is False
    res = await notifier.send_test_alerts("both")
    assert res["configured"] is False


@pytest.mark.asyncio
async def test_credential_outage_dedup_and_reset(monkeypatch):
    """同一次憑證異常僅發送一次告警，恢復重置後可再次發送"""
    monkeypatch.setenv("OWNER_ALERT_WEBHOOK_URL", "https://discord.com/api/webhooks/mock/token")
    notifier = OwnerAlertNotifier()
    sent_payloads = []

    async def fake_post_embed(embed):
        sent_payloads.append(embed)
        return True

    monkeypatch.setattr(notifier, "_post_embed", fake_post_embed)

    assert await notifier.notify_credential_outage("first failure") is True
    assert await notifier.notify_credential_outage("second failure same outage") is False
    assert len(sent_payloads) == 1

    notifier.reset_credential_outage_state()
    assert await notifier.notify_credential_outage("next outage") is True
    assert len(sent_payloads) == 2


def test_dynamic_og_meta_and_security_headers(monkeypatch, tmp_path):
    """驗證預設／快取動態 Open Graph 標籤與安全 HTTP 標頭"""
    import src.core.ubi_client as ubi_client_mod
    import web.routes as web_routes

    db_path = str(tmp_path / "og_test.db")
    db = CacheDB(db_path=db_path)
    client = ubi_client_mod.UbisoftClient(cache_db=db, use_mock=True)
    monkeypatch.setattr(ubi_client_mod, "_global_client", client)
    monkeypatch.setattr(web_routes, "get_ubi_client", lambda: client)

    cached_player = PlayerStats(
        username="Zao_R_Demo",
        profile_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        platform=Platform.UPLAY,
        total_playtime_hours=100.0,
        headshot_hits=82000,   # 820.0/h
        weapon_hits=500000,
        npc_kills=25000,       # 250.0/h
    )
    asyncio.run(db.set_cached_player(cached_player))

    with TestClient(app) as tc:
        # 1. 預設首頁 OG 與安全標頭
        r_default = tc.get("/")
        assert r_default.status_code == 200
        assert r_default.headers["X-Content-Type-Options"] == "nosniff"
        assert r_default.headers["X-Frame-Options"] == "DENY"
        assert r_default.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert 'property="og:site_name" content="SHD-Audit"' in r_default.text
        assert 'property="og:title" content="SHD-Audit｜全境封鎖 2 戰績稽核系統"' in r_default.text
        assert 'https://shd-audit1.com/static/shd-phoenix.png' in r_default.text
        assert 'name="theme-color" content="#FF6B00"' in r_default.text

        # 2. 命中 SQLite 快取之動態 OG 預覽卡
        r_cached = tc.get("/?username=Zao_R_Demo&platform=uplay")
        assert r_cached.status_code == 200
        assert "Zao_R_Demo｜SHD-Audit 戰績稽核" in r_cached.text
        assert "時均爆頭：820.0/h" in r_cached.text
        assert "NPC 擊殺：250.0/h" in r_cached.text
        assert "https://ubisoft-avatars.akamaized.net/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/default_256_256.png" in r_cached.text

        # 3. 未命中快取之參數查詢：安全降級回預設 OG，不打外部 API
        r_miss = tc.get("/?username=NotInCacheAgent&platform=uplay")
        assert r_miss.status_code == 200
        assert 'property="og:title" content="SHD-Audit｜全境封鎖 2 戰績稽核系統"' in r_miss.text

        # 4. /health 亦具備標準安全標頭
        r_health = tc.get("/health")
        assert r_health.status_code == 200
        assert r_health.headers["X-Content-Type-Options"] == "nosniff"
        assert r_health.headers["X-Frame-Options"] == "DENY"


def test_admin_alert_test_endpoint_owner_only(monkeypatch, tmp_path):
    """驗證 /api/admin/alerts/test 僅限 owner 存取，並能正確觸發兩類測試告警"""
    import src.core.alerts as alerts_mod
    import web.routes as web_routes

    monkeypatch.setenv("ADMIN_SYNC_KEY", "owner-alert-secret")
    monkeypatch.setenv("TEST_REVIEW_KEY", "reviewer-alert-secret")
    monkeypatch.delenv("OWNER_ALERT_WEBHOOK_URL", raising=False)

    notifier = OwnerAlertNotifier()
    monkeypatch.setattr(alerts_mod, "_global_notifier", notifier)
    monkeypatch.setattr(web_routes, "get_owner_alert_notifier", lambda: notifier)

    with TestClient(app) as tc:
        # 未登入與 reviewer 皆 403
        assert tc.post("/api/admin/alerts/test", json={"kind": "both"}).status_code == 403
        assert tc.post(
            "/api/admin/alerts/test",
            json={"kind": "both"},
            headers={"X-Admin-Key": "reviewer-alert-secret"},
        ).status_code == 403

        # owner 未設定 Webhook -> 400
        r_no_hook = tc.post(
            "/api/admin/alerts/test",
            json={"kind": "both"},
            headers={"X-Admin-Key": "owner-alert-secret"},
        )
        assert r_no_hook.status_code == 400

        # owner 設定 Webhook 後 -> 200 且送出兩類測試通知
        monkeypatch.setenv("OWNER_ALERT_WEBHOOK_URL", "https://discord.com/api/webhooks/mock/test")
        sent = []

        async def fake_post(embed):
            sent.append(embed)
            return True

        monkeypatch.setattr(notifier, "_post_embed", fake_post)
        r_ok = tc.post(
            "/api/admin/alerts/test",
            json={"kind": "both"},
            headers={"X-Admin-Key": "owner-alert-secret"},
        )
        assert r_ok.status_code == 200
        assert len(sent) == 2
        assert sent[0]["color"] == COLOR_CREDENTIAL_ALERT
        assert sent[1]["color"] == COLOR_NEW_REPORT
