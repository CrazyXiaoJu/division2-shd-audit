"""
Ubisoft Connect API 端點、AppID、spaceId 與統計欄位映射設定
"""

import os
from typing import Dict, List
from dotenv import load_dotenv

load_dotenv()

# Ubisoft 官方後端端點
UBI_BASE_URL = os.getenv("UBI_BASE_URL", "https://public-ubiservices.ubi.com")
UBI_AUTH_URL = f"{UBI_BASE_URL}/v3/profiles/sessions"
UBI_PROFILES_URL = f"{UBI_BASE_URL}/v3/profiles"

# 全境封鎖 2 預設 Ubi-AppId 與 spaceId
# 預設查詢 AppId 支援官方 Web portal 與 Uplay PC: f35adcb5-1911-440c-b1c9-48fdc1701c68
UBI_APP_ID = os.getenv("UBI_APP_ID", "f35adcb5-1911-440c-b1c9-48fdc1701c68")
# 服務小號直連登入 AppId（Ubisoft Connect 官方客戶端，可直通 /v3/profiles/sessions 免受 Web JS challenge 攔截）
UBI_AUTH_APP_ID = os.getenv("UBI_AUTH_APP_ID", "f68a4bb5-608a-4ff2-8123-be8ef797e0a6")

# The Division 2 各平台官方正式 RETAIL spaceId（parentSpaceId: dad14ccc-3c78-4524-afcc-bfc750881256）
SPACE_ID = os.getenv("UBI_SPACE_ID", "60859c37-949d-49e2-8fc8-6d8dc40f1a9e")
SPACE_ID_PSN = os.getenv("UBI_SPACE_ID_PSN", "8aecdffb-6372-48b6-a684-8085a288069f")
SPACE_ID_XBL = os.getenv("UBI_SPACE_ID_XBL", "902e9524-f2bb-4039-8dc5-a36f7d261987")

PLATFORM_SPACE_IDS: Dict[str, str] = {
    "uplay": SPACE_ID,
    "psn": SPACE_ID_PSN,
    "xbl": SPACE_ID_XBL,
}


def get_space_id_for_platform(platform: str) -> str:
    """依查詢平台（uplay / psn / xbl）回傳對應之《全境封鎖 2》官方 RETAIL spaceId"""
    key = (platform or "uplay").strip().lower()
    return PLATFORM_SPACE_IDS.get(key, SPACE_ID)

# 自訂 User-Agent 防風控
DEFAULT_USER_AGENT = os.getenv(
    "UBI_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)
SDK_USER_AGENT = os.getenv("UBI_SDK_USER_AGENT", "UbiServices_SDK_2020.Release.58_PC64_ansi_static")


def get_service_account_config() -> Dict[str, str]:
    """即時讀取服務專用空殼小號設定（支援動態修改 .env 或環境變數後立即生效）"""
    load_dotenv(override=False)
    return {
        "email": os.getenv("UBI_SERVICE_EMAIL", "").strip(),
        "password": os.getenv("UBI_SERVICE_PASSWORD", "").strip(),
        "remember_me_ticket": os.getenv("UBI_REMEMBER_ME_TICKET", "").strip(),
    }

# 熔斷冷卻時間（分鐘）
AUTH_CIRCUIT_TIMEOUT_MINUTES = int(os.getenv("AUTH_CIRCUIT_TIMEOUT_MINUTES", "60"))
QUERY_CIRCUIT_TIMEOUT_MINUTES = int(os.getenv("QUERY_CIRCUIT_TIMEOUT_MINUTES", "15"))

# 外部請求最小間隔節流（秒，預設全域 3.0 秒保護帳號安全）
from src.config import get_cache_ttl_minutes, get_outbound_min_interval_seconds
REQUEST_THROTTLE_SECONDS = get_outbound_min_interval_seconds()

# 快取 TTL（分鐘，預設 12 小時 = 720 分鐘）
CACHE_TTL_MINUTES = get_cache_ttl_minutes()

# SQLite 資料庫路徑
CACHE_DB_PATH = os.getenv("CACHE_DB_PATH", "shd_cache.db")

# 統計端點範本
UBI_STATSCARD_URL = f"{UBI_BASE_URL}/v1/profiles/{{profile_id}}/statscard?spaceId={SPACE_ID}"
UBI_STATS_URL = f"{UBI_BASE_URL}/v1/profiles/{{profile_id}}/stats?spaceId={SPACE_ID}"
UBI_SPACES_STATS_URL = f"{UBI_BASE_URL}/v1/spaces/{SPACE_ID}/sandboxes/live/playerstats/{{profile_id}}/statistics"

# 統計欄位容錯名稱映射表
# 格式：標準欄位名 -> 可能出現的 API 鍵名清單（依優先順序匹配）
STAT_FIELD_MAPPING: Dict[str, List[str]] = {
    # 遊玩時間（包含秒數與小時數鍵名）
    "total_playtime_hours": [
        "TotalAbsolutePlaytime",
        "total_playtime_hours",
        "timeplayed",
        "timePlayed",
        "total_time_played",
        "time_played_hours",
    ],
    "pve_playtime_hours": [
        "TotalPlaytimePve",
        "pve_playtime_hours",
        "timeplayed_pve",
        "pve_time_played",
    ],
    "dz_playtime_sec": [
        "TotalPlaytimeDarkzone",
        "dz_playtime_sec",
        "timeplayed_darkzone",
        "time_played_dz",
        "timeplayed_dz",
        "dz_time_played_seconds",
    ],
    "pvp_playtime_sec": [
        "TotalPlaytimePvp",
        "pvp_playtime_sec",
        "timeplayed_pvp",
    ],
    "rogue_playtime_sec": [
        "TotalPlaytimeRogue",
        "rogue_playtime_sec",
        "timeplayed_rogue",
        "time_played_rogue",
        "rogue_time_played_seconds",
    ],
    # 等級與進度
    "shd_level": [
        "LatestLevel.rankType.NormalXP",
        "shd_level",
        "shdlevel",
        "watch_level",
        "shdLevel",
        "level",
    ],
    "commendation_score": [
        "LatestCommendationScore",
        "commendation_score",
        "commendationscore",
        "commendationScore",
        "score",
    ],
    "conflict_xp": [
        "TotalXpPvp",
        "conflict_xp",
        "conflictxp",
        "pvp_xp",
        "conflictXp",
    ],
    "conflict_rank": [
        "LatestLevel.rankType.OrganizedPvpXP",
        "conflict_rank",
        "conflictrank",
        "pvp_rank",
        "conflictRank",
    ],
    "dz_xp": [
        "TotalXpDz",
        "dz_xp",
        "darkzone_xp",
        "dzxp",
        "dz_experience",
        "darkZoneXp",
    ],
    "items_looted": [
        "SumItemsLooted",
        "items_looted",
        "itemslooted",
        "looted_items",
        "itemsLooted",
    ],
    # 擊殺與戰鬥
    "npc_kills": [
        "SumNpcKills",
        "SumPveKills",
        "npc_kills",
        "kills_npc",
        "pve_kills",
        "kills",
        "enemies_killed",
    ],
    "pvp_kills": [
        "SumPvpKills",
        "pvp_kills",
        "kills_pvp",
        "players_killed",
        "pvpkills",
    ],
    "rogue_kills": [
        "SumPvpKills",
        "rogue_kills",
        "rogues_killed",
        "kills_rogue",
        "rogueKills",
    ],
    "headshot_kills": [
        "headshotKills",
        "headshot_kills",
        "kills_headshot",
    ],
    "weapon_hits": [
        "SumHits",
        "weapon_hits",
        "hits",
        "shots_hit",
        "total_hits",
        "weaponHits",
    ],
    "headshot_hits": [
        "SumHeadShots",
        "headshot_hits",
        "headshots_hit",
        "headshotHits",
    ],
    "headshot_pct": [
        "headshot_pct",
        "headshot_percentage",
        "headshotPct",
        "headshot_ratio",
    ],
    "critical_hits": [
        "SumCriticalHits",
        "critical_hits",
        "criticalHits",
    ],
    "skill_kills": [
        "SumSkillKills",
        "skill_kills",
        "skillKills",
    ],
    "xp_ow": [
        "TotalXpOw",
        "xp_ow",
        "open_world_xp",
    ],
    "daily_kills": [
        "npckillsperiodic",
        "daily_kills",
        "Daily Kills",
    ],
    # ISAC v2 完整帳號資訊與細分戰鬥統計
    "longest_rogue_sec": [
        "MaxRogueTime",
        "longest_rogue_sec",
        "longest_time_rogue",
    ],
    "dz_level": [
        "LatestLevel.rankType.DarkZoneXP",
        "dz_level",
        "darkzone_level",
    ],
    "clan_xp": [
        "TotalXpClan",
        "clan_xp",
    ],
    "latest_gearscore": [
        "LatestGearScore",
        "latest_gearscore",
        "gearscore",
    ],
    "e_credits": [
        "LatestWalletBalanceSplit.currencyName.E-Credits",
        "e_credits",
        "ecredits",
    ],
    "crafted_exotics": [
        "CraftedItemsExotic.itemQuality.9",
        "crafted_exotics",
    ],
    "bounties_completed": [
        "SumBountyMissionsCompleted.missionState.Completed",
        "bounties_completed",
    ],
    "ensnare_kills": [
        "ensnareKills",
        "ensnare_kills",
    ],
    "burn_kills": [
        "burningKills",
        "burn_kills",
    ],
    "bleed_kills": [
        "bleedingKills",
        "bleed_kills",
    ],
    "shock_kills": [
        "shockedKills",
        "shock_kills",
    ],
    "grenade_kills": [
        "weaponNameKills.weaponName.player_grenade_landing",
        "grenade_kills",
    ],
    "demolitionist_kills": [
        "specializationKills.playerSpecialization.playerspecialization_demolitionist",
        "specializationKills.playerSpecialization.PlayerSpecialization_Demolitionist",
        "demolitionist_kills",
    ],
    # Ubisoft API 未提供 Year 1 三專精 (Gunner / Firewall / Technician) 之擊殺數；
    # 不可誤讀 specializationEquipCount（裝備切換次數），故僅保留標準鍵名
    "gunner_kills": [
        "gunner_kills",
    ],
    "survivalist_kills": [
        "specializationKills.playerSpecialization.playerspecialization_survivalist",
        "survivalist_kills",
    ],
    "sharpshooter_kills": [
        "specializationKills.playerSpecialization.playerspecialization_sharpshooter",
        "sharpshooter_kills",
    ],
    "firewall_kills": [
        "firewall_kills",
    ],
    "technician_kills": [
        "technician_kills",
    ],
    "black_tusk_kills": [
        "factionKills.npcFaction.Endgame",
        "black_tusk_kills",
    ],
    "true_sons_kills": [
        "factionKills.npcFaction.Militia",
        "true_sons_kills",
    ],
    "outcasts_kills": [
        "factionKills.npcFaction.Cultists",
        "outcasts_kills",
    ],
    "hyenas_kills": [
        "factionKills.npcFaction.Blackbloc",
        "hyenas_kills",
    ],
    # 穩定回傳之武器擊殺統計（霰彈槍／衝鋒槍由 weaponFactionKills 四陣營聚合計算）
    "pistol_kills": [
        "weaponFamilyKills.weaponFamily.Pistol",
        "pistol_kills",
    ],
    "mounted_weapon_kills": [
        "weaponFamilyKills.weaponFamily.MountedWeapon",
        "mounted_weapon_kills",
    ],
}
