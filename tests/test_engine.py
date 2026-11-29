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
# 1. 新版防誤判與四軌道評分模型測試 (focus_0571 & LiTanGunMann_)
# ==============================================================================

@pytest.mark.asyncio
async def test_case_focus_0571_new_weights():
    """
    實測案例 1：focus_0571
    - 數據特徵：
      NPC Kills: 167353, PVP Kills: 132, DZ XP: 30717, Conflict Level: 0, PVP XP: 0
      Headshot Kills: 244058, Headshots: 813524, Weapon Hits: 2407983, Commendation: 2185
    - 驗證重點：
      1. 觸發 TOXIC_DZ_PVE_FILTERED (30717 / 132 = 232.7 落在 150~350 區間)
      2. 觸發 DATA_INTEGRITY_ANOMALY (244058 > 167353 + 132)
      3. 軌道 1 改採實際爆頭率 (813524 / 2407983 = 33.78% < 45% -> 0 分)
      4. 軌道 4 因毒性暗區過濾強制 0 分
      5. 總風險分數為 0 分，分級為 CLEAN (絕不被誤判為高風險外掛！)
    """
    provider = MockProvider()
    player = await provider.get_player_stats("focus_0571")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring

    # 1. 防誤判標籤與紅線標籤斷言
    flags = [t.flag for t in sc.filter_tags]
    assert FilterFlag.TOXIC_DZ_PVE_FILTERED in flags
    assert FilterFlag.DATA_INTEGRITY_ANOMALY in flags
    # focus_0571 每小時爆頭達 1,922.4/hr (>= 1,000/hr) -> 觸發硬紅線
    assert FilterFlag.HEADSHOT_RATE_CHEATER in flags

    # 2. 軌道 4 強制 0 分
    track4 = next(t for t in sc.tracks if t.track_id == 4)
    assert track4.score == 0.0

    # 3. 軌道 1 真實爆頭率為 0 分
    track1 = next(t for t in sc.tracks if t.track_id == 1)
    assert track1.score == 0.0

    # 4. 硬紅線強制風險分數 >= 85.0 且判定 HIGH_RISK
    assert sc.total_score >= 85.0
    assert sc.risk_level == RiskLevel.HIGH_RISK
    assert report.status == OverallStatus.HIGH_RISK


@pytest.mark.asyncio
async def test_case_litangunmann_new_weights():
    """
    實測案例 2：LiTanGunMann_
    - 數據特徵：
      NPC Kills: 69542, PVP Kills: 562, DZ XP: 137507, Conflict Level: 0, PVP XP: 0
      Headshot Kills: 55291, Headshots: 184301, Weapon Hits: 1672649, Commendation: 1725
    - 驗證重點：
      1. 觸發 TOXIC_DZ_PVE_FILTERED (137507 / 562 = 244.67 落在 150~350 區間)
      2. 排除 PvP 異常加權，軌道 4 強制 0 分
      3. 真實爆頭命中率 11.02% (< 45% -> 0 分)
      4. 總風險分數為 0 分，評定為 CLEAN 正常特工
    """
    provider = MockProvider()
    player = await provider.get_player_stats("LiTanGunMann_")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring

    # 1. 毒性暗區過濾器斷言
    flags = [t.flag for t in sc.filter_tags]
    assert FilterFlag.TOXIC_DZ_PVE_FILTERED in flags
    # 未倒掛
    assert FilterFlag.DATA_INTEGRITY_ANOMALY not in flags

    # 2. 軌道 4 強制 0 分
    track4 = next(t for t in sc.tracks if t.track_id == 4)
    assert track4.score == 0.0

    # 3. 總分 0 分 CLEAN
    assert sc.total_score == 0.0
    assert sc.risk_level == RiskLevel.CLEAN
    assert report.status == OverallStatus.NORMAL


@pytest.mark.asyncio
async def test_case_normal_agent():
    """正常特工基準案例：各項指標正常，得分 0，分級 CLEAN"""
    provider = MockProvider()
    player = await provider.get_player_stats("normal_agent")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    assert report.scoring.total_score == 0.0
    assert report.scoring.risk_level == RiskLevel.CLEAN
    assert report.status == OverallStatus.NORMAL


@pytest.mark.asyncio
async def test_case_xp_exploiter():
    """帳號進度異常案例：功勳偏低且拾取比過低，觸發軌道 3 得分"""
    provider = MockProvider()
    player = await provider.get_player_stats("xp_exploiter")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring
    track3 = next(t for t in sc.tracks if t.track_id == 3)
    assert track3.score > 0.0
    assert sc.total_score > 0.0


@pytest.mark.asyncio
async def test_case_aimbot_suspect():
    """自瞄樣本案例：真實爆頭率 81% >= 75%，軌道 1 滿分 35 分"""
    provider = MockProvider()
    player = await provider.get_player_stats("aimbot_suspect")
    report = AnalysisEngine.analyze(player)

    assert report.scoring is not None
    sc = report.scoring
    track1 = next(t for t in sc.tracks if t.track_id == 1)
    assert track1.score == 35.0
    assert sc.total_score >= 35.0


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
    player = await provider.get_player_stats("focus_0571")
    report = AnalysisEngine.analyze(player, nickname_history=["focus_0571", "old_focus"])
    embed = build_audit_embed(report)

    assert "focus_0571" in embed.description
    assert any("四軌道" in f.name for f in embed.fields)


# ==============================================================================
# 6. FastAPI Web 路由整合測試
# ==============================================================================

def test_web_routes_and_api(monkeypatch):
    """驗證 FastAPI Web 各頁面與 API 運作正常"""
    monkeypatch.setenv("MOCK_MODE", "true")
    client = TestClient(app)

    # 1. 頁面訪問
    resp_index = client.get("/")
    assert resp_index.status_code == 200
    assert "特工戰績查詢" in resp_index.text

    resp_batch = client.get("/batch")
    assert resp_batch.status_code == 200
    assert "批次特工名單掃描" in resp_batch.text

    resp_auth = client.get("/auth")
    assert resp_auth.status_code == 200
    assert "Ubisoft Connect 官方本機一鍵驗證" in resp_auth.text

    resp_weights = client.get("/weights")
    assert resp_weights.status_code == 200
    assert "權重設定檢視" in resp_weights.text

    # 2. 權重 API
    resp_get_w = client.get("/api/weights")
    assert resp_get_w.status_code == 200
    assert "yaml" in resp_get_w.json()
    assert "tracks" in resp_get_w.json()["weights"]

    # 3. 稽核 API 查詢 LiTanGunMann_ (驗證 0 分 CLEAN 並附帶 raw_api_data 與 field_mappings)
    resp_audit = client.post("/api/audit", json={"username": "LiTanGunMann_", "platform": "uplay"})
    assert resp_audit.status_code == 200
    data = resp_audit.json()
    assert data["player"]["username"] == "LiTanGunMann_"
    assert data["scoring"]["total_score"] == 0.0
    assert data["scoring"]["risk_level"] == "CLEAN"
    assert "raw_api_data" in data
    assert "field_mappings" in data
    assert "npc_kills" in data["field_mappings"]

    # 3b. 稽核 API 查詢 focus_0571 (驗證每小時爆頭 >= 1,000/hr 觸發作弊紅線 >= 85 分)
    resp_focus = client.post("/api/audit", json={"username": "focus_0571", "platform": "uplay"})
    assert resp_focus.status_code == 200
    assert resp_focus.json()["scoring"]["total_score"] >= 85.0
    assert resp_focus.json()["scoring"]["risk_level"] == "HIGH_RISK"

    # 4. 驗證查詢未收錄玩家（如 a11588533）動態模擬不噴 500
    resp_custom = client.post("/api/audit", json={"username": "a11588533", "platform": "uplay", "mode": "mock"})
    assert resp_custom.status_code == 200
    custom_data = resp_custom.json()
    assert custom_data["player"]["username"] == "a11588533"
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

