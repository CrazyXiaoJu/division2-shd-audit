"""
《全境封鎖 2》特工數據稽核系統 (SHD-Audit) 單元測試套件
涵蓋：
1. focus_0571 與 LiTanGunMann_ 實測數據在新權重下的防誤判驗證 (CLEAN)
2. normal_agent, xp_exploiter, aimbot_suspect 基準案例測試
3. SQLite 快取命中與 TTL 過期驗證
4. 玩家更名歷史（不變 UUID profileId）追蹤驗證
5. 403/429 強制雙向熔斷機制驗證
6. Discord Embed 渲染驗證
7. FastAPI Web 路由與 API 整合測試
"""

import os
import tempfile
from datetime import datetime, timezone, timedelta
import pytest
from starlette.testclient import TestClient

from src.models import (
    FilterFlag,
    OverallStatus,
    Platform,
    PlayerStats,
    RiskLevel,
)
from src.analyzer.engine import AnalysisEngine
from src.core.scoring import get_scorer
from src.providers.mock_provider import MockProvider
from src.providers.ubi_provider import (
    CircuitBreakerError,
    UbiServicesProvider,
)
from src.storage.cache_db import CacheDB
from src.bot.discord_bot import build_audit_embed, STATUS_COLORS
from web.app import app


# ==============================================================================
# 1. 新版客觀四軌道評分與防誤判過濾測試（匿名測試案例）
# ==============================================================================

@pytest.mark.asyncio
async def test_case_toxic_dz_and_hsk_overflow():
    """匿名案例：毒性暗區 + 爆頭擊殺倒掛 + 每小時爆頭超標紅線"""
    provider = MockProvider()
    player = await provider.get_player_stats("case_toxic_dz_hsk_overflow")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring
    flags = [t.flag for t in sc.filter_tags]
    assert FilterFlag.TOXIC_DZ_PVE_FILTERED in flags
    assert FilterFlag.DATA_INTEGRITY_ANOMALY in flags
    assert FilterFlag.HEADSHOT_RATE_CHEATER in flags

    track4 = next(t for t in sc.tracks if t.track_id == 4)
    assert track4.score == 0.0
    assert sc.total_score >= 85.0
    assert sc.risk_level == RiskLevel.HIGH_RISK
    assert report.status == OverallStatus.HIGH_RISK


@pytest.mark.asyncio
async def test_case_toxic_dz_clean():
    """匿名案例：毒性暗區 PvE 過濾，軌道 4 歸零且總分 0 分 CLEAN"""
    provider = MockProvider()
    player = await provider.get_player_stats("case_toxic_dz")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring
    flags = [t.flag for t in sc.filter_tags]
    assert FilterFlag.TOXIC_DZ_PVE_FILTERED in flags
    assert FilterFlag.DATA_INTEGRITY_ANOMALY not in flags

    track4 = next(t for t in sc.tracks if t.track_id == 4)
    assert track4.score == 0.0
    assert sc.total_score == 0.0
    assert sc.risk_level == RiskLevel.CLEAN
    assert report.status == OverallStatus.NORMAL


@pytest.mark.asyncio
async def test_case_clean_ignores_zero_commendation():
    """正常特工基準案例：即使功勳分數為 0 也完全不扣分，得分 0、分級 CLEAN"""
    provider = MockProvider()
    player = await provider.get_player_stats("case_clean")
    assert player.commendation_score == 0
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    assert report.scoring.total_score == 0.0
    assert report.scoring.risk_level == RiskLevel.CLEAN
    assert report.status == OverallStatus.NORMAL


@pytest.mark.asyncio
async def test_case_xp_anomaly():
    """異常經驗值速率案例：開放世界 XP/hr >= 5,000,000 -> 軌道 2 滿分 20 分"""
    provider = MockProvider()
    player = await provider.get_player_stats("case_xp_anomaly")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring
    track2 = next(t for t in sc.tracks if t.track_id == 2)
    assert track2.max_score == 20.0
    assert track2.score == 20.0
    assert sc.total_score == 20.0
    assert sc.risk_level == RiskLevel.CLEAN


@pytest.mark.asyncio
async def test_case_cheater_redline():
    """作弊者樣本案例：每小時爆頭 >= 1,000/hr 觸發硬紅線，軌道 1 滿分 40、總分 >= 85 HIGH_RISK"""
    provider = MockProvider()
    player = await provider.get_player_stats("case_cheater")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring
    track1 = next(t for t in sc.tracks if t.track_id == 1)
    assert track1.score == 40.0
    assert sc.total_score >= 85.0
    assert sc.risk_level == RiskLevel.HIGH_RISK


def test_headshot_rate_suspect_warning_wording():
    """驗證 700–999/hr 觀察區警告標題與內文精簡且不重複"""
    player = PlayerStats(
        username="SuspectHsAgent",
        profile_id="22222222-3333-4444-5555-666666666666",
        platform=Platform.UPLAY,
        total_playtime_hours=100.0,
        headshot_hits=85000,   # 850.0 /hr -> 700–999/hr 觀察區
        weapon_hits=500000,    # 17.0% 正常爆頭率
        npc_kills=20000,
    )
    report = AnalysisEngine.analyze(player)
    assert report.scoring is not None
    tag = next(t for t in report.scoring.filter_tags if t.flag == FilterFlag.HEADSHOT_RATE_SUSPECT)
    assert tag.badge_text == "[爆頭速率偏高] 每小時爆頭達 850.0 次/小時（700–999/hr 觀察區，+30 分）"
    assert tag.description == "此區間可能受舊版 T10 或 Y8S4 新 T4 高難度戰鬥升級影響，建議搭配其他指標與實戰表現人工複核。"


# ==============================================================================
# 2. SQLite 快取機制與 TTL 測試
# ==============================================================================

@pytest.mark.asyncio
async def test_cache_hit_and_ttl_expiration():
    """驗證玩家戰績寫入快取後的命中，以及過期 TTL 行為"""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db_path = tf.name

    try:
        db = CacheDB(db_path=temp_db_path)
        await db.init_db()

        test_player = PlayerStats(
            username="TestAgent_01",
            profile_id="11111111-2222-3333-4444-555555555555",
            platform=Platform.UPLAY,
            total_playtime_hours=100.0,
            shd_level=500,
            npc_kills=5000,
        )

        await db.set_cached_player(test_player)

        cached = await db.get_cached_player("TestAgent_01", Platform.UPLAY, ttl_minutes=30)
        assert cached is not None
        cached_stats, _ = cached
        assert cached_stats.username == "TestAgent_01"

        expired = await db.get_cached_player("TestAgent_01", Platform.UPLAY, ttl_minutes=-1)
        assert expired is None

    finally:
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)


# ==============================================================================
# 3. 曾用名歷史追蹤測試
# ==============================================================================

@pytest.mark.asyncio
async def test_nickname_history_tracking():
    """驗證同一 profile_id 更名後，曾用名紀錄能完整保留與查詢"""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db_path = tf.name

    try:
        db = CacheDB(db_path=temp_db_path)
        profile_id = "test-uuid-player-9999"

        p1 = PlayerStats(username="OldNameAgent", profile_id=profile_id, platform=Platform.UPLAY)
        await db.set_cached_player(p1)

        p2 = PlayerStats(username="NewNameAgent", profile_id=profile_id, platform=Platform.UPLAY)
        await db.set_cached_player(p2)

        history = await db.get_nickname_history(profile_id)
        assert "NewNameAgent" in history
        assert "OldNameAgent" in history

    finally:
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)


# ==============================================================================
# 4. 熔斷冷卻測試
# ==============================================================================

@pytest.mark.asyncio
async def test_circuit_breaker_trip_and_block():
    """驗證 429 觸發熔斷後，系統嚴格攔截並拋出 CircuitBreakerError"""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db_path = tf.name

    try:
        db = CacheDB(db_path=temp_db_path)
        await db.trip_circuit_breaker("query", timeout_minutes=15, reason="HTTP 429 (Too Many Requests)")

        provider = UbiServicesProvider(cache_db=db)
        with pytest.raises(CircuitBreakerError):
            await provider.get_player_stats("any_agent")

        await db.clear_circuit_breaker("query")
        assert await db.check_circuit_breaker("query") is None

    finally:
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)


# ==============================================================================
# 5. Discord Embed 產出測試
# ==============================================================================

@pytest.mark.asyncio
async def test_discord_embed_generation():
    """驗證 Discord Embed 包含四軌道評分與防誤判資訊"""
    provider = MockProvider()
    player = await provider.get_player_stats("case_toxic_dz_hsk_overflow")
    report = AnalysisEngine.analyze(player, nickname_history=["case_toxic_dz_hsk_overflow", "old_alias"])
    embed = build_audit_embed(report)

    assert "case_toxic_dz_hsk_overflow" in embed.description
    assert any("四項主要判斷標準" in f.name for f in embed.fields)


# ==============================================================================
# 6. FastAPI Web 路由整合測試
# ==============================================================================

def test_web_routes_and_api(monkeypatch, tmp_path):
    """驗證 FastAPI Web 各頁面與 API 運作正常（使用隔離暫存憑證避免覆蓋本機 local_session.json）"""
    import src.core.browser_auth as browser_auth_mod
    import web.routes as web_routes

    monkeypatch.setenv("MOCK_MODE", "true")
    isolated_mgr = browser_auth_mod.BrowserAuthManager(
        session_file=tmp_path / "local_session.json",
        profile_dir=tmp_path / "ubi_profile",
    )
    monkeypatch.setattr(browser_auth_mod, "_browser_auth_manager", isolated_mgr)
    monkeypatch.setattr(web_routes, "get_browser_auth_manager", lambda: isolated_mgr)
    client = TestClient(app)

    # 1. 頁面訪問與乾淨介面確認（含 ?username=...&platform=... 自動查詢參數）
    resp_index = client.get("/?username=TestAgent_01&platform=psn")
    assert resp_index.status_code == 200
    assert "輸入 Ubisoft 特工 ID" in resp_index.text
    assert '"TestAgent_01"' in resp_index.text
    assert '"psn"' in resp_index.text
    assert "https://shd-audit1.com/?username=" in resp_index.text
    assert 'id="mode"' not in resp_index.text
    assert "focus_0571" not in resp_index.text
    assert "LiTanGunMann_" not in resp_index.text

    resp_batch = client.get("/batch")
    assert resp_batch.status_code == 200
    assert "批次特工名單掃描" in resp_batch.text
    assert "focus_0571" not in resp_batch.text

    resp_auth = client.get("/auth")
    assert resp_auth.status_code == 200
    assert "Ubisoft Connect 官方本機一鍵驗證" in resp_auth.text

    resp_weights = client.get("/weights")
    assert resp_weights.status_code == 200
    assert "四項主要判斷標準" in resp_weights.text
    assert "500/hr" in resp_weights.text
    assert "track1_headshot_and_hits:" in resp_weights.text
    assert "real_hs_hit_rate_tiers:" in resp_weights.text

    # 2. 權重 API
    resp_get_w = client.get("/api/weights")
    assert resp_get_w.status_code == 200
    assert "yaml" in resp_get_w.json()
    assert "tracks" in resp_get_w.json()["weights"]

    # 3. 稽核 API 查詢匿名案例 case_clean (驗證 0 分 CLEAN)
    resp_audit = client.post("/api/audit", json={"username": "case_clean", "platform": "uplay"})
    assert resp_audit.status_code == 200
    data = resp_audit.json()
    assert data["player"]["username"] == "case_clean"
    assert data["scoring"]["total_score"] == 0.0
    assert data["scoring"]["risk_level"] == "CLEAN"
    assert "raw_api_data" in data
    assert "field_mappings" in data
    assert "npc_kills" in data["field_mappings"]

    # 3b. 稽核 API 查詢匿名案例 case_cheater (驗證 >= 1,000/hr 觸發作弊紅線 >= 85 分)
    resp_cheater = client.post("/api/audit", json={"username": "case_cheater", "platform": "uplay"})
    assert resp_cheater.status_code == 200
    assert resp_cheater.json()["scoring"]["total_score"] >= 85.0
    assert resp_cheater.json()["scoring"]["risk_level"] == "HIGH_RISK"

    # 4. 驗證查詢任意匿名特工動態模擬不噴 500
    resp_custom = client.post("/api/audit", json={"username": "case_dynamic_01", "platform": "uplay"})
    assert resp_custom.status_code == 200
    custom_data = resp_custom.json()
    assert custom_data["player"]["username"] == "case_dynamic_01"
    assert custom_data["player"]["raw_data"]["is_simulated"] is True
    assert custom_data["scoring"]["risk_level"] in ("CLEAN", "WATCHLIST")

    # 5. 驗證本機驗證 API (/api/auth/status, manual-token, clear-session)
    resp_status = client.get("/api/auth/status")
    assert resp_status.status_code == 200
    assert "is_authenticated" in resp_status.json()

    resp_manual = client.post("/api/auth/manual-token", json={"ticket": "mock-test-ticket-xyz", "session_id": "test-session"})
    assert resp_manual.status_code == 200
    assert "成功保存" in resp_manual.json()["message"]

    resp_clear = client.post("/api/auth/clear-session")
    assert resp_clear.status_code == 200
    assert "成功清除" in resp_clear.json()["message"]

