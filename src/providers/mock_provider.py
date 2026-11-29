"""
離線開發與單元測試用的 Mock 資料提供者
內建 focus_0571 與 LiTanGunMann_ 實測數據，以及基準案例
"""

import hashlib
import uuid
from typing import Dict, Optional
from src.models import PlayerStats, Platform
from src.providers.base import StatsProvider
from src.providers.ubi_provider import PlayerNotFoundError


class MockProvider(StatsProvider):
    """
    提供標準驗證測試案例與自訂測試資料的 Mock 提供者
    """

    MOCK_DATABASE: Dict[str, PlayerStats] = {
        # 案例 1：focus_0571 - 實測真實數據
        # 觸發 TOXIC_DZ_PVE_FILTERED (DZ XP 30717 / PVP 132 = 232.7) -> 排除軌道4
        # 觸發 DATA_INTEGRITY_ANOMALY (HSK 244058 > NPC 167353 + PVP 132) -> 軌道1改採實際爆頭率 (813524 / 2407983 = 33.78% < 45% -> 0分)
        # 軌道 2 (167353 / 423.18h = 395.4 <= 500 -> 0分), 軌道 3 (功勳 2185 >= 500 -> 0分)
        # 總分 0 分 -> Clean (正常特工，徹底排除外掛誤判)
        "focus_0571": PlayerStats(
            username="focus_0571",
            profile_id="00000000-0000-0000-0000-000000000571",
            platform=Platform.UPLAY,
            total_playtime_hours=423.18,
            pve_playtime_hours=420.0,
            dz_playtime_sec=4669.0,        # 1小時17分49秒
            rogue_playtime_sec=440.0,      # 7分鐘20秒
            shd_level=1000,
            commendation_score=2185,
            conflict_xp=0,
            conflict_rank=0,
            dz_xp=30717,                   # 實測暗區經驗值
            items_looted=12500,
            npc_kills=167353,
            pvp_kills=132,
            rogue_kills=0,
            headshot_kills=244058,
            weapon_hits=2407983,
            headshot_hits=813524,
            headshot_pct=33.78,
            raw_data={"mock_case": "focus_0571", "notes": "Toxic DZ PvE filter + Data Integrity filter"}
        ),

        # 案例 2：LiTanGunMann_ - 實測真實數據
        # 觸發 TOXIC_DZ_PVE_FILTERED (DZ XP 137507 / PVP 562 = 244.67) -> 排除軌道4
        # HSK 55291 < 69542 (不倒掛)
        # 軌道 1 (184301 / 1672649 = 11.02% < 45% -> 0分)
        # 軌道 2 (69542 / 300h = 231.8 <= 500 -> 0分), 軌道 3 (功勳 1725 >= 500 -> 0分)
        # 總分 0 分 -> Clean (正常特工，排除誤判)
        "litangunmann_": PlayerStats(
            username="LiTanGunMann_",
            profile_id="00000000-0000-0000-0000-000000000888",
            platform=Platform.UPLAY,
            total_playtime_hours=300.0,
            pve_playtime_hours=280.0,
            dz_playtime_sec=50000.0,
            rogue_playtime_sec=0.0,
            shd_level=850,
            commendation_score=1725,
            conflict_xp=0,
            conflict_rank=0,
            dz_xp=137507,                  # 實測暗區經驗值
            items_looted=8900,
            npc_kills=69542,
            pvp_kills=562,
            rogue_kills=0,
            headshot_kills=55291,
            weapon_hits=1672649,
            headshot_hits=184301,
            headshot_pct=11.02,
            raw_data={"mock_case": "LiTanGunMann_", "notes": "Toxic DZ PvE filter verification"}
        ),

        # 案例 3：normal_agent - 正常資深特工，三軌皆不觸發 (Clean)
        "normal_agent": PlayerStats(
            username="normal_agent",
            profile_id="00000000-0000-0000-0000-000000000001",
            platform=Platform.UPLAY,
            total_playtime_hours=1200.0,
            pve_playtime_hours=1100.0,
            dz_playtime_sec=150000.0,      # ~41.6h
            rogue_playtime_sec=18000.0,     # ~5h
            shd_level=3200,
            commendation_score=4100,
            conflict_xp=50000,
            conflict_rank=25,
            dz_xp=450000,
            items_looted=45000,
            npc_kills=380000,
            pvp_kills=25,
            rogue_kills=18,
            headshot_kills=120000,
            weapon_hits=4000000,
            headshot_hits=480000,         # 480,000 / 1200h = 400.0 /hr (<= 699 正常區間)
            headshot_pct=12.0,
            raw_data={"mock_case": "normal_agent"}
        ),

        # 案例 4：xp_exploiter - 帳號進度異常 / 腳本刷等 (Watchlist / Suspicious)
        "xp_exploiter": PlayerStats(
            username="xp_exploiter",
            profile_id="00000000-0000-0000-0000-000000000002",
            platform=Platform.UPLAY,
            total_playtime_hours=1900.0,
            pve_playtime_hours=1800.0,
            dz_playtime_sec=36000.0,
            rogue_playtime_sec=1200.0,
            shd_level=110000,
            commendation_score=350,        # < 500 (+12分)
            conflict_xp=1000,
            conflict_rank=2,
            dz_xp=20000,
            items_looted=1200,             # 1200 / 500000 = 0.0024 < 0.05 (+8分)
            npc_kills=500000,
            pvp_kills=10,
            rogue_kills=5,
            headshot_kills=175000,
            weapon_hits=3000000,
            headshot_hits=1050000,
            headshot_pct=35.0,
            raw_data={"mock_case": "xp_exploiter"}
        ),

        # 案例 5：aimbot_suspect - 極端爆頭率自瞄 (High Risk)
        "aimbot_suspect": PlayerStats(
            username="aimbot_suspect",
            profile_id="00000000-0000-0000-0000-000000000003",
            platform=Platform.UPLAY,
            total_playtime_hours=150.0,
            pve_playtime_hours=100.0,
            dz_playtime_sec=72000.0,       # 20h
            rogue_playtime_sec=7200.0,     # 2h
            shd_level=650,
            commendation_score=1200,
            conflict_xp=20000,
            conflict_rank=15,
            dz_xp=90000,
            items_looted=8000,
            npc_kills=40000,
            pvp_kills=400,
            rogue_kills=120,               # 120 / 2h = 60 殺/h > 50 -> 軌道 4: 20 分
            headshot_kills=32400,
            weapon_hits=220000,            # >= 10,000
            headshot_hits=178200,
            headshot_pct=81.0,             # 81% >= 75% -> 軌道 1: 35 分
            raw_data={"mock_case": "aimbot_suspect"}
        ),
    }

    @classmethod
    def generate_simulated_stats(cls, username: str, platform: Platform = Platform.UPLAY) -> PlayerStats:
        """
        為任意未收錄之特工動態生成一組客觀、合理且確定性的標準特工戰績
        避免離線模式下查詢非內建 ID 發生中斷
        """
        clean_name = username.strip()
        profile_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, clean_name.lower()))
        seed = int(hashlib.md5(clean_name.lower().encode("utf-8")).hexdigest()[:8], 16)

        total_hours = round(250.0 + (seed % 450), 1)
        pve_hours = round(total_hours * 0.88, 1)
        dz_seconds = round(total_hours * 0.12 * 3600.0, 1)

        shd_lvl = 450 + (seed % 1200)
        commendation = 1200 + (seed % 2300)

        # 正常合理戰鬥表現
        kills_per_hour = 120 + (seed % 90)
        npc_kills = int(total_hours * kills_per_hour)
        pvp_kills = 30 + (seed % 150)
        rogue_kills = int(pvp_kills * 0.12)
        dz_xp = int(pvp_kills * (160 + (seed % 110)))

        weapon_hits = int(npc_kills * 10)
        headshot_hit_rate = 0.12 + (seed % 12) / 100.0  # 12% ~ 23% 正常真實命中
        headshot_hits = int(weapon_hits * headshot_hit_rate)
        headshot_kills = int(npc_kills * 0.28)

        return PlayerStats(
            username=clean_name,
            profile_id=profile_uuid,
            platform=platform,
            total_playtime_hours=total_hours,
            pve_playtime_hours=pve_hours,
            dz_playtime_sec=dz_seconds,
            rogue_playtime_sec=420.0,
            shd_level=shd_lvl,
            commendation_score=commendation,
            conflict_xp=0,
            conflict_rank=0,
            dz_xp=dz_xp,
            items_looted=int(npc_kills * 0.08),
            npc_kills=npc_kills,
            pvp_kills=pvp_kills,
            rogue_kills=rogue_kills,
            headshot_kills=headshot_kills,
            weapon_hits=weapon_hits,
            headshot_hits=headshot_hits,
            headshot_pct=round(headshot_hit_rate * 100.0, 2),
            raw_data={
                "is_simulated": True,
                "note": f"特工 [{clean_name}] 為離線標準模擬特工資料（未在 Ubisoft 直連中登入）"
            }
        )

    async def get_player_stats(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        debug_raw: bool = False,
        allow_simulate: bool = True,
    ) -> PlayerStats:
        key = username.lower()
        if key in self.MOCK_DATABASE:
            stats = self.MOCK_DATABASE[key].model_copy(deep=True)
            stats.platform = platform
            return stats

        # 若允許動態模擬（預設為 True），則為該特工動態生成標準資料
        if allow_simulate:
            return self.generate_simulated_stats(username, platform)

        # 未在清單且不允許模擬時，拋出正規 PlayerNotFoundError
        raise PlayerNotFoundError(
            f"Mock 模式找不到特工「{username}」。可用 Mock 玩家清單: "
            f"{', '.join(self.MOCK_DATABASE.keys())}"
        )
