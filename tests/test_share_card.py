"""單元測試：1200x630 Pillow 戰報分享預覽圖 (/api/card/{platform}/{player}.png)、OG 標籤與 /api/bot/ 相容性"""

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from PIL import Image
from fastapi.testclient import TestClient

from src.core.card_renderer import CARD_TEMPLATE_VERSION
from src.models import Platform, PlayerStats
from web.app import app


def _seed_player(username: str, platform: Platform, hs_ph: float, playtime: float = 120.0) -> None:
    import asyncio
    from src.core.ubi_client import get_ubi_client

    async def _run():
        db = get_ubi_client().cache_db
        await db.init_db()
        stats = PlayerStats(
            username=username,
            profile_id=f"pid-{username.replace(' ', '_')}",
            platform=platform,
            shd_level=1500,
            commendation_score=4200,
            total_playtime_hours=playtime,
            dz_playtime_hours=10.0,
            npc_kills=int(140 * playtime),
            pvp_kills=12,
            rogue_kills=3,
            weapon_hits=50000,
            headshot_hits=8000,
            real_hs_hit_rate=16.0,
            headshots_per_hour=hs_ph,
            kills_per_hour=140.0,
            xp_per_hour=350000.0,
            clan_xp_per_hour=120000.0,
            raw_data={"_test": True},
        )
        await db.set_cached_player(stats)

    asyncio.run(_run())


def test_share_card_endpoints_and_og_tags(monkeypatch, tmp_path):
    db_path = tmp_path / "test_card.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("DEPLOY_MODE", "cloud")
    monkeypatch.setenv("BOT_API_KEYS", "anna:test-bot-key")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://shd-audit1.com")

    # Reset singleton client so it picks up tmp DB
    import src.core.ubi_client as uc
    uc._ubi_client = None

    _seed_player("CleanAgent", Platform.UPLAY, hs_ph=180.0)
    _seed_player("HsCheater", Platform.UPLAY, hs_ph=1284.0)
    _seed_player("Xbox Agent Two", Platform.XBL, hs_ph=210.0)

    with TestClient(app) as tc:
        # 1. 正常玩家
        r1 = tc.get("/api/card/uplay/CleanAgent.png")
        assert r1.status_code == 200
        assert r1.headers["content-type"].startswith("image/png")
        assert Image.open(BytesIO(r1.content)).size == (1200, 630)

        # 2. 每小時爆頭數異常玩家
        r2 = tc.get("/api/card/uplay/HsCheater.png")
        assert r2.status_code == 200
        assert Image.open(BytesIO(r2.content)).size == (1200, 630)

        # 3. 含空白字元的 Xbox ID
        r3 = tc.get("/api/card/xbl/Xbox%20Agent%20Two.png")
        assert r3.status_code == 200
        assert Image.open(BytesIO(r3.content)).size == (1200, 630)

        # 4. 查無快取玩家（不可 500）
        r4 = tc.get("/api/card/uplay/NoSuchAgent999.png")
        assert r4.status_code == 200
        assert Image.open(BytesIO(r4.content)).size == (1200, 630)

        # 5. OG 動態注入
        r_og = tc.get("/?u=Xbox%20Agent%20Two&p=xbl")
        assert r_og.status_code == 200
        assert "https://shd-audit1.com/api/card/xbl/Xbox%20Agent%20Two.png" in r_og.text
        assert f"tv={CARD_TEMPLATE_VERSION}" in r_og.text
        assert 'name="twitter:card" content="summary_large_image"' in r_og.text

        # 6. /api/bot/ 純新增 card_image_url 與 report_url
        r_bot = tc.get(
            "/api/bot/player/Xbox%20Agent%20Two?platform=xbl",
            headers={"X-Bot-Api-Key": "test-bot-key"},
        )
        assert r_bot.status_code == 200
        j = r_bot.json()
        assert j["player"]["username"] == "Xbox Agent Two"
        assert "report_url" in j
        assert j["card_image_url"].startswith("https://shd-audit1.com/api/card/xbl/Xbox%20Agent%20Two.png")
        assert f"tv={CARD_TEMPLATE_VERSION}" in j["card_image_url"]
