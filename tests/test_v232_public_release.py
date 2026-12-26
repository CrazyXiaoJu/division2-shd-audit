"""
SHD-Audit v2.3.2 公開版功能與防回流驗證測試：
1. 手機版 Discord OAuth2 導向網址修正（授權頁 vs Token API）
2. 公開分享圖卡不含 Data: ProtoTrack.gg 誤植
3. /?lang=en、/weights?lang=en、/methodology?lang=en 雙語 OG Meta 與禁詞防回流
4. 多筆記初審時間軸（report_review_notes）新增／編輯／刪除與舊版 triage_note 無損相容
5. 脫敏版防外洩浮水印（ADMIN_WATERMARK_ENABLED 預設開啟、可關閉、動態密鑰）
"""

from __future__ import annotations

from pathlib import Path
import asyncio

from fastapi.testclient import TestClient

from src.core import discord_auth
from src.storage.cache_db import CacheDB
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


def test_discord_oauth2_mobile_authorize_url_fixed():
    assert discord_auth.DISCORD_OAUTH_AUTHORIZE_URL == "https://discord.com/oauth2/authorize"
    assert discord_auth.DISCORD_OAUTH_TOKEN_URL == "https://discord.com/api/v10/oauth2/token"


def test_card_renderer_has_no_prototrack_attribution():
    src = (ROOT / "src" / "core" / "card_renderer.py").read_text(encoding="utf-8")
    assert "ProtoTrack.gg" not in src
    assert "overlay.close()" in src
    assert "canvas.close()" in src


def test_bilingual_og_meta_and_copy_guard():
    client = TestClient(app)
    for path, expected_en in (
        ("/?lang=en", "The Division 2 Stats Audit System"),
        ("/weights?lang=en", "Scoring Weights &amp; Rules"),
        ("/methodology?lang=en", "SHD-Audit Methodology"),
    ):
        resp = client.get(path)
        assert resp.status_code == 200
        assert expected_en in resp.text

    # 禁詞檢查（禁止「口徑」、「無罪推定」與常見簡體字）
    forbidden = ("口徑", "口径", "無罪推定", "无罪推定", "数据", "账号", "击杀", "爆头")
    targets = [
        ROOT / "web" / "static" / "i18n.js",
        ROOT / "web" / "static" / "admin_guard.js",
        ROOT / "CHANGELOG.md",
    ] + list((ROOT / "web" / "templates").glob("*.html"))
    for p in targets:
        text = p.read_text(encoding="utf-8")
        for word in forbidden:
            assert word not in text, f"Forbidden wording '{word}' found in {p.name}"


def test_report_review_notes_timeline_and_legacy_compat(tmp_path):
    db = CacheDB(str(tmp_path / "notes_test.db"))

    async def _run():
        await db.init_db()
        rep = await db.create_community_report(
            target_username="SampleAgent_01",
            platform="uplay",
            profile_id="11111111-2222-3333-4444-555555555555",
            category="實戰外掛（自瞄／改射速／透視）",
            evidence_urls=["https://example.com/clip1"],
            description="Sample report description",
            reporter_note="",
            reporter_ip_hash="hash_test",
        )
        rid = int(rep["id"])

        # 模擬舊版僅寫入 community_reports.triage_note（尚未寫入 report_review_notes）
        async with db._connect() as conn:
            await conn.execute(
                "UPDATE community_reports SET triage_note = ?, triage_by = ? WHERE id = ?",
                ("舊版初審備註", "初審員A", rid),
            )
            await conn.commit()

        legacy_rep = await db.get_community_report(rid)
        assert legacy_rep is not None
        assert legacy_rep["note_count"] == 1
        assert legacy_rep["notes"][0]["content"] == "舊版初審備註"
        assert legacy_rep["notes"][0]["is_legacy"] is True

        # 新增筆記時應自動無損遷移舊備註並追加新筆記
        n2 = await db.add_report_review_note(rid, "審核員B", "第二條時間軸備註")
        assert n2["id"] > 0
        notes = await db.list_report_review_notes(rid)
        assert len(notes) == 2
        assert [n["content"] for n in notes] == ["舊版初審備註", "第二條時間軸備註"]

        # 編輯與刪除
        upd = await db.update_report_review_note(rid, n2["id"], "第二條備註（已修訂）")
        assert upd is not None and upd["is_edited"] is True
        notes_after_edit = await db.list_report_review_notes(rid)
        assert notes_after_edit[-1]["content"] == "第二條備註（已修訂）"

        ok_del = await db.delete_report_review_note(rid, n2["id"])
        assert ok_del is True
        notes_after_del = await db.list_report_review_notes(rid)
        assert len(notes_after_del) == 1
        assert notes_after_del[0]["content"] == "舊版初審備註"

    asyncio.run(_run())


def test_admin_watermark_config_env_toggle(monkeypatch):
    monkeypatch.setenv("ADMIN_SYNC_KEY", "test-owner-key-v232")
    monkeypatch.setenv("ADMIN_WATERMARK_ENABLED", "true")
    monkeypatch.setenv("ADMIN_WATERMARK_SECRET", "test-wm-secret-key")

    client = TestClient(app)
    r_on = client.get("/api/admin/watermark-config", headers={"X-Admin-Key": "test-owner-key-v232"})
    assert r_on.status_code == 200
    body_on = r_on.json()
    assert body_on["enabled"] is True
    assert body_on["watermark_code"].startswith("SHD-WM-")

    monkeypatch.setenv("ADMIN_WATERMARK_ENABLED", "false")
    r_off = client.get("/api/admin/watermark-config", headers={"X-Admin-Key": "test-owner-key-v232"})
    assert r_off.status_code == 200
    body_off = r_off.json()
    assert body_off["enabled"] is False
    assert body_off["watermark_code"] == ""
