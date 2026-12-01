"""
單元測試專用的匿名 Mock 資料提供者（絕不暴露於正式公開網頁）
所有測試樣本一律使用匿名代號：case_clean、case_borderline、case_suspect、case_cheater 等。
"""

import hashlib
import uuid
from typing import Dict
from src.models import PlayerStats, Platform
from src.providers.base import StatsProvider


class MockProvider(StatsProvider):
    """提供單元測試匿名案例的 Mock 資料提供者"""

    MOCK_DATABASE: Dict[str, PlayerStats] = {
        # 匿名案例 1：正常特工 (<= 500/hr 爆頭、正常經驗速率、0 分 CLEAN)
        "case_clean": PlayerStats(
            username="case_clean",
            profile_id="00000000-0000-0000-0000-000000000001",
            platform=Platform.UPLAY,
            total_playtime_hours=1200.0,
            pve_playtime_hours=1100.0,
            dz_playtime_sec=150000.0,
            rogue_playtime_sec=18000.0,
            shd_level=3200,
            commendation_score=0,  # 驗證即使功勳為 0 也不扣分
            conflict_xp=50000,
            conflict_rank=25,
            dz_xp=450000,
            items_looted=45000,
            npc_kills=380000,
            pvp_kills=25,
            rogue_kills=18,
            headshot_kills=120000,
            weapon_hits=4000000,
            headshot_hits=480000,  # 400.0 /hr (<= 500 正常)
            headshot_pct=12.0,
            xp_ow=120000000,       # 100,000 XP/hr (< 200,000 正常)
            clan_xp=60000000,      # 50,000 XP/hr (正常)
            bounties_completed=600,
            raw_data={"mock_case": "case_clean"},
        ),
        # 匿名案例 2：輕度偏高邊界樣本 (501–699/hr -> 軌道 1 +10 分)
        "case_borderline": PlayerStats(
            username="case_borderline",
            profile_id="00000000-0000-0000-0000-000000000002",
            platform=Platform.UPLAY,
            total_playtime_hours=500.0,
            pve_playtime_hours=490.0,
            dz_playtime_sec=36000.0,
            shd_level=1500,
            commendation_score=1800,
            items_looted=30000,
            npc_kills=120000,
            weapon_hits=2500000,
            headshot_hits=300000,  # 600.0 /hr (501–699 -> +10 分)
            headshot_pct=12.0,
            xp_ow=60000000,        # 120,000 XP/hr
            raw_data={"mock_case": "case_borderline"},
        ),
        # 匿名案例 3：嫌疑樣本 (700–999/hr -> 軌道 1 +30 分，黃色嫌疑標籤)
        "case_suspect": PlayerStats(
            username="case_suspect",
            profile_id="00000000-0000-0000-0000-000000000003",
            platform=Platform.UPLAY,
            total_playtime_hours=200.0,
            pve_playtime_hours=200.0,
            shd_level=900,
            commendation_score=1200,
            items_looted=15000,
            npc_kills=60000,
            weapon_hits=1500000,
            headshot_hits=170000,  # 850.0 /hr (700–999 -> +30 分)
            headshot_pct=11.33,
            xp_ow=20000000,
            raw_data={"mock_case": "case_suspect"},
        ),
        # 匿名案例 4：作弊者硬紅線樣本 (>= 1,000/hr -> 保底 >= 85 分 HIGH_RISK)
        "case_cheater": PlayerStats(
            username="case_cheater",
            profile_id="00000000-0000-0000-0000-000000000004",
            platform=Platform.UPLAY,
            total_playtime_hours=200.0,
            pve_playtime_hours=200.0,
            shd_level=4500,
            commendation_score=200,
            items_looted=4000,
            npc_kills=150000,
            weapon_hits=300000,
            headshot_hits=240000,  # 1,200.0 /hr (>= 1,000 硬紅線) & 80% 爆頭率
            headshot_pct=80.0,
            xp_ow=250000000,       # 1,250,000 XP/hr (>= 100萬 +30 分)
            raw_data={"mock_case": "case_cheater"},
        ),
        # 匿名案例 5：毒性暗區 PvE 過濾驗證 (DZ XP / PvP = 244.67 -> 軌道 4 歸零，總分 0)
        "case_toxic_dz": PlayerStats(
            username="case_toxic_dz",
            profile_id="00000000-0000-0000-0000-000000000005",
            platform=Platform.UPLAY,
            total_playtime_hours=400.0,
            pve_playtime_hours=386.0,
            dz_playtime_sec=50000.0,
            rogue_playtime_sec=0.0,
            shd_level=850,
            commendation_score=1725,
            conflict_xp=0,
            conflict_rank=0,
            dz_xp=137507,
            items_looted=8900,
            npc_kills=69542,
            pvp_kills=562,
            rogue_kills=0,
            headshot_kills=55291,
            weapon_hits=1672649,
            headshot_hits=184301,  # 460.8 /hr (<= 500 正常)
            headshot_pct=11.02,
            xp_ow=10000000,
            raw_data={"mock_case": "case_toxic_dz"},
        ),
        # 匿名案例 6：毒性暗區 + 爆頭擊殺倒掛 + 高爆頭紅線
        "case_toxic_dz_hsk_overflow": PlayerStats(
            username="case_toxic_dz_hsk_overflow",
            profile_id="00000000-0000-0000-0000-000000000006",
            platform=Platform.UPLAY,
            total_playtime_hours=423.18,
            pve_playtime_hours=420.0,
            dz_playtime_sec=4669.0,
            rogue_playtime_sec=440.0,
            shd_level=1000,
            commendation_score=2185,
            conflict_xp=0,
            conflict_rank=0,
            dz_xp=30717,
            items_looted=12500,
            npc_kills=167353,
            pvp_kills=132,
            rogue_kills=0,
            headshot_kills=244058,
            weapon_hits=2407983,
            headshot_hits=813524,  # 1,922.4 /hr (>= 1,000 硬紅線)
            headshot_pct=33.78,
            raw_data={"mock_case": "case_toxic_dz_hsk_overflow"},
        ),
        # 匿名案例 7：異常經驗值速率樣本 (軌道 2 +20 分)
        "case_xp_anomaly": PlayerStats(
            username="case_xp_anomaly",
            profile_id="00000000-0000-0000-0000-000000000007",
            platform=Platform.UPLAY,
            total_playtime_hours=100.0,
            pve_playtime_hours=100.0,
            shd_level=8000,
            commendation_score=5000,
            items_looted=12000,
            npc_kills=40000,
            weapon_hits=400000,
            headshot_hits=40000,   # 400.0 /hr (正常)
            headshot_pct=10.0,
            xp_ow=550000000,       # 5,500,000 XP/hr (>= 500萬 -> 軌道 2 滿分 20 分)
            clan_xp=50000000,
            raw_data={"mock_case": "case_xp_anomaly"},
        ),
    }

    def generate_simulated_stats(self, username: str, platform: Platform) -> PlayerStats:
        """為單元測試動態產生匿名模擬特工數據"""
        seed_hex = hashlib.md5(f"{username.lower()}:{platform.value}".encode("utf-8")).hexdigest()
        seed_int = int(seed_hex[:8], 16)
        fake_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"shd-audit-test-{username.lower()}"))

        total_hours = round(100.0 + (seed_int % 800), 1)
        npc_kills = int(total_hours * (150 + (seed_int % 150)))
        weapon_hits = npc_kills * 12
        headshot_hits = int(weapon_hits * 0.14)
        return PlayerStats(
            username=username,
            profile_id=fake_uuid,
            platform=platform,
            total_playtime_hours=total_hours,
            pve_playtime_hours=total_hours,
            shd_level=500 + (seed_int % 1500),
            commendation_score=1000,
            items_looted=int(npc_kills * 0.15),
            npc_kills=npc_kills,
            weapon_hits=weapon_hits,
            headshot_hits=headshot_hits,
            headshot_pct=14.0,
            xp_ow=int(total_hours * 80000),
            raw_data={"is_simulated": True},
        )

    async def get_player_stats(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        debug_raw: bool = True,
    ) -> PlayerStats:
        key = username.strip().lower()
        if key in self.MOCK_DATABASE:
            stats = self.MOCK_DATABASE[key].model_copy(deep=True)
            stats.platform = platform
            return stats
        return self.generate_simulated_stats(username.strip(), platform)
