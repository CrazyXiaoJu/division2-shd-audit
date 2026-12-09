"""單元測試：不留個資／明文 IP 的真人使用統計、UA 過濾、UV 去重、過期雜湊清理、後台 API 與週報 Embed"""

import asyncio
from fastapi.testclient import TestClient
import pytest

from src.core.alerts import build_weekly_health_report_embed
from src.storage.cache_db import CacheDB
from web.app import app
import web.routes as routes_mod


def test_ua_filtering_excludes_crawlers_and_scripts():
    """爬蟲、curl、空 UA 與無 web-ui 標記之腳本應正確識別為非真人前端"""
    assert routes_mod.is_automated_user_agent("") is True
    assert routes_mod.is_automated_user_agent(None) is True
    assert routes_mod.is_automated_user_agent("curl/8.4.0") is True
    assert routes_mod.is_automated_user_agent("python-requests/2.31.0") is True
    assert routes_mod.is_automated_user_agent("python-httpx/0.27.0") is True
    assert routes_mod.is_automated_user_agent("Go-http-client/1.1") is True
    assert routes_mod.is_automated_user_agent("Mozilla/5.0 (compatible; Discordbot/2.0)") is True
    assert routes_mod.is_automated_user_agent("HeadlessChrome/120.0.0.0") is True
    assert routes_mod.is_automated_user_agent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
    ) is False


@pytest.mark.asyncio
async def test_daily_uv_dedup_and_no_plaintext_ip_stored(tmp_path):
    """同日同訪客 UV 雜湊去重，且資料庫內絕無明文 IP"""
    db_path = tmp_path / "uv_dedup.db"
    db = CacheDB(db_path=str(db_path))
    await db.init_db()

    today = "2026-12-10"
    secret_ip = "203.0.113.77"
    ua_chrome = "Mozilla/5.0 Chrome/131.0"
    ua_firefox = "Mozilla/5.0 Firefox/132.0"

    h1 = db.compute_daily_uv_hash(secret_ip, ua_chrome, stat_date=today)
    h2 = db.compute_daily_uv_hash(secret_ip, ua_firefox, stat_date=today)
    assert h1 != h2
    assert secret_ip not in h1

    await db.record_daily_usage(stat_date=today, human_web_queries=1, uv_hash=h1)
    await db.record_daily_usage(stat_date=today, human_web_queries=1, uv_hash=h1)
    await db.record_daily_usage(stat_date=today, human_web_queries=1, png_exports=1, uv_hash=h2)
    await db.record_daily_usage(stat_date=today, script_requests=2)

    async with db._connect() as conn:
        async with conn.execute(
            "SELECT human_web_queries, human_uv_count, png_exports, script_requests FROM daily_usage_stats WHERE stat_date = ?",
            (today,),
        ) as c:
            row = await c.fetchone()
        assert row == (3, 2, 1, 2)

        async with conn.execute("SELECT uv_hash FROM daily_uv_hashes") as c:
            hashes = [r[0] for r in await c.fetchall()]
        assert len(hashes) == 2
        assert all(secret_ip not in h and len(h) == 64 for h in hashes)


@pytest.mark.asyncio
async def test_expired_uv_hashes_cleanup(tmp_path):
    """超過 2 天的暫存 UV 雜湊須自動清理"""
    db = CacheDB(db_path=str(tmp_path / "uv_cleanup.db"))
    await db.init_db()

    await db.record_daily_usage(stat_date="2026-12-06", human_web_queries=1, uv_hash="a" * 64)
    await db.record_daily_usage(stat_date="2026-12-07", human_web_queries=1, uv_hash="b" * 64)
    await db.record_daily_usage(stat_date="2026-12-09", human_web_queries=1, uv_hash="c" * 64)

    # 寫入 2026-12-10 新雜湊時，應自動清理 < 2026-12-08 的舊雜湊 (12-06, 12-07)
    await db.record_daily_usage(stat_date="2026-12-10", human_web_queries=1, uv_hash="d" * 64, uv_keep_days=2)

    async with db._connect() as conn:
        async with conn.execute("SELECT stat_date FROM daily_uv_hashes ORDER BY stat_date") as c:
            dates = [r[0] for r in await c.fetchall()]
    assert dates == ["2026-12-09", "2026-12-10"]

    # 彙總數字仍完整保留
    async with db._connect() as conn:
        async with conn.execute("SELECT COUNT(*) FROM daily_usage_stats") as c:
            assert (await c.fetchone())[0] == 4


def test_admin_usage_stats_api_and_human_vs_script_tracking(monkeypatch, tmp_path):
    """驗證 /api/audit 真人標記 vs 腳本區分，以及 /api/admin/usage-stats 權限與回傳格式"""
    db_path = tmp_path / "usage_api.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("DEPLOY_MODE", "cloud")
    monkeypatch.setenv("MOCK_MODE", "true")
    monkeypatch.setenv("ADMIN_SYNC_KEY", "test-owner-key")

    import src.core.ubi_client as uc
    uc._ubi_client = None
    db = uc.get_ubi_client().cache_db
    asyncio.run(db.init_db())

    with TestClient(app) as tc:
        # 未登入存取管理員統計應回傳 401/403
        r_unauth = tc.get("/api/admin/usage-stats")
        assert r_unauth.status_code in (401, 403)

        # 1) 真人瀏覽器帶 X-SHD-Client: web-ui 呼叫 /api/audit
        r_human = tc.post(
            "/api/audit",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0",
                "X-SHD-Client": "web-ui",
            },
            json={"username": "CleanAgent", "platform": "uplay", "mode": "mock"},
        )
        assert r_human.status_code == 200

        # 2) curl / 無標記腳本呼叫 /api/audit
        r_script = tc.post(
            "/api/audit",
            headers={"User-Agent": "curl/8.4.0"},
            json={"username": "CleanAgent", "platform": "uplay", "mode": "mock"},
        )
        assert r_script.status_code == 200

        # 3) 真人匯出 PNG
        r_png = tc.post(
            "/api/telemetry/png-export",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0",
                "X-SHD-Client": "web-ui",
            },
        )
        assert r_png.status_code == 200

        # 登入為站長後查詢 /api/admin/usage-stats
        r_login = tc.post("/api/admin/login", json={"admin_key": "test-owner-key"})
        assert r_login.status_code == 200

        r_stats = tc.get("/api/admin/usage-stats")
        assert r_stats.status_code == 200
        data = r_stats.json()
        assert data["today"]["human_web_queries"] >= 1
        assert data["today"]["human_uv_count"] >= 1
        assert data["today"]["png_exports"] >= 1
        assert data["today"]["script_requests"] >= 1
        assert data["last_7d"]["human_web_queries"] >= 1


def test_weekly_health_report_embed_includes_usage_and_respects_1024_limit():
    """每週系統健康簡報 Embed 應含近 7 天真人使用摘要且所有欄位長度皆 <= 1024"""
    summary = {
        "db_stats": {
            "new_players_7d": 120,
            "total_players": 4500,
            "pending_reports": 3,
            "whitelist_count": 15,
            "custom_titles_count": 8,
            "bot_calls_7d": 320,
            "channel_errors_7d": 1,
            "rate_limit_429_7d": 0,
            "human_web_queries_7d": 842,
            "human_uv_7d": 215,
            "png_exports_7d": 97,
            "script_requests_7d": 19,
        },
        "channels": [
            {"id": i, "label": f"節點 {i:02d}", "state": "Active", "online": True, "queries_7d": 50, "rate_limit_429_7d": 0}
            for i in range(1, 12)
        ],
        "host_resources": {"ram_used_pct": 42.5, "ram_used_mb": 425, "ram_total_mb": 1000, "disk_free_gb": 18.5, "disk_total_gb": 25.0, "db_size_mb": 12.34},
        "population_normal_count": 380,
    }
    embed = build_weekly_health_report_embed(summary=summary, is_test=False)
    field_names = [f["name"] for f in embed["fields"]]
    assert "👥 玩家與資料庫統計" in field_names
    assert "📈 近 7 天真人使用摘要" in field_names
    assert "🤖 Bot API 與通道健康" in field_names
    assert "📡 11 通道詳細總覽 (UTC+8)" in field_names
    assert "🖥️ 主機資源快照" in field_names

    usage_val = next(f["value"] for f in embed["fields"] if f["name"] == "📈 近 7 天真人使用摘要")
    assert "842" in usage_val
    assert "215" in usage_val
    assert "97" in usage_val
    assert "19" in usage_val

    for f in embed["fields"]:
        assert len(f["value"]) <= 1024
