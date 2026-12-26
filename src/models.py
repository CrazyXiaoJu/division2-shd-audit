"""
《全境封鎖 2》特工戰績查詢與異常數據分析系統 - 資料模型定義
支援四軌道風險評分模型、獨立防誤判過濾標籤與曾用名歷史紀錄
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, computed_field


class Platform(str, Enum):
    UPLAY = "uplay"
    PSN = "psn"
    XBL = "xbl"


class RiskLevel(str, Enum):
    """四級風險評定 (SHD-Audit v2.1)"""
    CLEAN = "CLEAN"            # < 25.0: 正常（Clean，綠標）
    WATCHLIST = "WATCHLIST"    # 25.0–44.9: 數據偏高（Watchlist，黃標）
    SUSPICIOUS = "SUSPICIOUS"  # 45.0–64.9: 數據異常（Suspicious，橘標）
    HIGH_RISK = "HIGH_RISK"    # >= 65.0: 高風險（High Risk，紅標）


class FilterFlag(str, Enum):
    """獨立防誤判過濾標籤"""
    TOXIC_DZ_PVE_FILTERED = "TOXIC_DZ_PVE_FILTERED"
    DATA_INTEGRITY_ANOMALY = "DATA_INTEGRITY_ANOMALY"
    HEADSHOT_RATE_SUSPECT = "HEADSHOT_RATE_SUSPECT"
    HEADSHOT_RATE_CHEATER = "HEADSHOT_RATE_CHEATER"
    LOW_PLAYTIME_EXEMPT = "LOW_PLAYTIME_EXEMPT"
    LOW_PLAYTIME_WATCHLIST = "LOW_PLAYTIME_WATCHLIST"
    EXTREME_XP_ANOMALY = "EXTREME_XP_ANOMALY"
    SKILL_HIT_INFLATION = "SKILL_HIT_INFLATION"
    AFK_KILL_FARM = "AFK_KILL_FARM"
    WHITELIST_OVERRIDE = "WHITELIST_OVERRIDE"


class FilterTag(BaseModel):
    """獨立防誤判標籤模型"""
    flag: FilterFlag
    title: str
    description: str
    color: str  # blue / yellow / red
    badge_text: str


class TrackScore(BaseModel):
    """各軌道得分明細"""
    track_id: int
    name: str
    score: float
    max_score: float
    indicator_value: str
    formula: str
    description: str
    meta: Optional[Dict[str, Any]] = None


class ScoringResult(BaseModel):
    """四軌道風險評分綜合結果"""
    total_score: float = 0.0
    raw_score: float = 0.0
    is_whitelisted: bool = False
    risk_level: RiskLevel = RiskLevel.CLEAN
    filter_tags: List[FilterTag] = Field(default_factory=list)
    tracks: List[TrackScore] = Field(default_factory=list)
    rate_alerts: List[Dict[str, Any]] = Field(default_factory=list)
    calculation_summary: str = ""
    ratio_rules_skipped: bool = False
    data_anomaly_reasons: List[str] = Field(default_factory=list)


# 保留向後相容的舊標籤 Enum
class AnomalyTrack(str, Enum):
    TRACK_A = "TRACK_A"  # 軌道 A｜API 統計誤差排除
    TRACK_B = "TRACK_B"  # 軌道 B｜暗區與漏洞異常
    TRACK_C = "TRACK_C"  # 軌道 C｜極端戰鬥命中異常


class Severity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class OverallStatus(str, Enum):
    NORMAL = "NORMAL"          # 綠標：正常
    API_BUG = "API_BUG"        # 黃標：僅觸發 API 統計誤差（非外掛）
    SUSPICIOUS = "SUSPICIOUS"  # 橘標：疑似異常
    HIGH_RISK = "HIGH_RISK"    # 紅標：高危指標


class PlayerStats(BaseModel):
    """特工原始與標準化戰績統計模型"""
    username: str
    profile_id: str
    platform: Platform = Platform.UPLAY

    # 遊玩時數
    total_playtime_hours: float = 0.0
    pve_playtime_hours: float = 0.0
    dz_playtime_sec: float = 0.0
    pvp_playtime_sec: float = 0.0
    rogue_playtime_sec: float = 0.0

    # 等級與進度
    shd_level: int = 0
    commendation_score: int = 0
    conflict_xp: int = 0
    conflict_rank: int = 0
    dz_xp: int = 0            # 暗區經驗值
    items_looted: Optional[int] = 0     # 撿拾物品數（None 表示 API 缺失此欄位）

    # 擊殺與命中統計
    npc_kills: int = 0
    pvp_kills: int = 0
    rogue_kills: int = 0
    headshot_kills: int = 0
    weapon_hits: int = 0
    headshot_hits: int = 0
    headshot_pct: float = 0.0  # 爆頭率 (%)
    critical_hits: int = 0     # 武器暴擊命中數 (SumCriticalHits)
    skill_kills: int = 0       # 技能擊殺數 (SumSkillKills)
    xp_ow: int = 0             # 開放世界經驗值 (TotalXpOw)
    daily_kills: int = 0       # 單日 NPC 擊殺數 (npckillsperiodic)

    # 完整帳號資訊與細分戰鬥統計（向下相容預設為 0）
    total_playtime_sec: float = 0.0
    longest_rogue_sec: float = 0.0
    dz_level: int = 0
    clan_xp: int = 0
    latest_gearscore: int = 0
    e_credits: int = 0
    crafted_exotics: int = 0
    bounties_completed: int = 0

    ensnare_kills: int = 0
    burn_kills: int = 0
    bleed_kills: int = 0
    shock_kills: int = 0
    grenade_kills: int = 0

    demolitionist_kills: int = 0
    gunner_kills: int = 0
    survivalist_kills: int = 0
    sharpshooter_kills: int = 0
    firewall_kills: int = 0
    technician_kills: int = 0

    black_tusk_kills: int = 0
    true_sons_kills: int = 0
    outcasts_kills: int = 0
    hyenas_kills: int = 0

    shotgun_kills: int = 0
    smg_kills: int = 0
    pistol_kills: int = 0
    mounted_weapon_kills: int = 0

    # 原始 API 回傳資料備份
    raw_data: Optional[Dict[str, Any]] = None

    @computed_field
    @property
    def avatar_url(self) -> str:
        """Ubisoft 官方 256x256 特工頭貼 URL"""
        pid = (self.profile_id or "").strip()
        if not pid:
            return ""
        return f"https://ubisoft-avatars.akamaized.net/{pid}/default_256_256.png"

    @computed_field
    @property
    def conflict_level(self) -> int:
        """衝突戰等級別名（等同 conflict_rank）"""
        return self.conflict_rank

    @computed_field
    @property
    def headshots(self) -> int:
        """爆頭命中數別名（等同 headshot_hits）"""
        return self.headshot_hits

    @computed_field
    @property
    def dz_playtime_hours(self) -> float:
        """暗區遊玩時數（換算自秒數）"""
        return round(self.dz_playtime_sec / 3600.0, 2)

    @computed_field
    @property
    def pvp_playtime_hours(self) -> float:
        """衝突戰 PvP 遊玩時數（換算自秒數）"""
        return round(self.pvp_playtime_sec / 3600.0, 2)

    @computed_field
    @property
    def rogue_playtime_hours(self) -> float:
        """叛變暗區遊玩時數（換算自秒數）"""
        return round(self.rogue_playtime_sec / 3600.0, 2)

    @computed_field
    @property
    def total_kills(self) -> int:
        """總擊殺數 (NPC + PvP)"""
        return self.npc_kills + self.pvp_kills

    @computed_field
    @property
    def hsk_to_total_ratio(self) -> float:
        """爆頭擊殺佔總擊殺比例 (Headshot Kills / Total Kills)"""
        if self.total_kills <= 0:
            return 0.0
        return round(self.headshot_kills / self.total_kills, 4)

    @computed_field
    @property
    def dz_xp_per_pvp_kill(self) -> float:
        """暗區經驗值對 PvP 擊殺比 (DZ XP / PVP Kills)"""
        if self.pvp_kills <= 0:
            return 0.0
        return round(self.dz_xp / self.pvp_kills, 2)

    @computed_field
    @property
    def real_hs_hit_rate(self) -> float:
        """實際武器爆頭命中率 (Headshots / Weapon Hits * 100%)"""
        if self.weapon_hits <= 0:
            return 0.0
        return round((self.headshot_hits / self.weapon_hits) * 100.0, 2)

    @computed_field
    @property
    def headshots_per_hour(self) -> float:
        """每小時爆頭次數 (Headshots / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.headshot_hits / self.total_playtime_hours, 1)

    @computed_field
    @property
    def headshot_kills_per_hour(self) -> float:
        """每小時爆頭擊殺數 (Headshot Kills / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.headshot_kills / self.total_playtime_hours, 1)

    @computed_field
    @property
    def kills_per_hour(self) -> float:
        """每小時 NPC 擊殺數 (NPC Kills / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.npc_kills / self.total_playtime_hours, 1)

    @computed_field
    @property
    def hits_per_hour(self) -> float:
        """每小時武器命中數 (Weapon Hits / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.weapon_hits / self.total_playtime_hours, 1)

    @computed_field
    @property
    def critical_hit_rate(self) -> float:
        """武器暴擊命中率 (Critical Hits / Weapon Hits * 100%)"""
        if self.weapon_hits <= 0 or self.critical_hits <= 0:
            return 0.0
        return round((self.critical_hits / self.weapon_hits) * 100.0, 2)

    @computed_field
    @property
    def skill_kills_per_hour(self) -> float:
        """每小時技能擊殺數 (Skill Kills / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.skill_kills / self.total_playtime_hours, 1)

    @computed_field
    @property
    def items_looted_per_hour(self) -> float:
        """每小時拾取物品數 (Items Looted / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0 or self.items_looted is None:
            return 0.0
        return round(self.items_looted / self.total_playtime_hours, 1)

    @computed_field
    @property
    def xp_per_hour(self) -> float:
        """每小時開放世界經驗值 (Open-World XP / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.xp_ow / self.total_playtime_hours, 1)

    @computed_field
    @property
    def clan_xp_per_hour(self) -> float:
        """每小時戰隊經驗值 (Clan XP / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.clan_xp / self.total_playtime_hours, 1)

    @computed_field
    @property
    def bounties_per_hour(self) -> float:
        """每小時懸賞完成次數 (Bounties Completed / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.bounties_completed / self.total_playtime_hours, 2)

    @computed_field
    @property
    def bodyshots(self) -> int:
        """武器身體命中數 (Weapon Hits - Headshot Hits)"""
        return max(0, self.weapon_hits - self.headshot_hits)

    @computed_field
    @property
    def bodyshots_per_hour(self) -> float:
        """每小時武器身體命中數 (Bodyshots / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.bodyshots / self.total_playtime_hours, 1)

    @computed_field
    @property
    def critical_hits_per_hour(self) -> float:
        """每小時暴擊命中數 (Critical Hits / Total Playtime Hours)"""
        if self.total_playtime_hours <= 0:
            return 0.0
        return round(self.critical_hits / self.total_playtime_hours, 1)

    @computed_field
    @property
    def bodyshot_pct(self) -> float:
        """身體命中百分比 (Bodyshots / Weapon Hits * 100%)"""
        if self.weapon_hits <= 0:
            return 0.0
        return round((self.bodyshots / self.weapon_hits) * 100.0, 2)

    @computed_field
    @property
    def bs_to_hs_ratio(self) -> float:
        """身體命中對爆頭命中比 (Bodyshots / Headshots)"""
        if self.headshot_hits <= 0:
            return 0.0
        return round(self.bodyshots / self.headshot_hits, 2)

    @computed_field
    @property
    def hs_to_bs_ratio(self) -> float:
        """爆頭命中對身體命中比 (Headshots / Bodyshots)"""
        if self.bodyshots <= 0:
            return 0.0
        return round(self.headshot_hits / self.bodyshots, 2)


class AnomalyFinding(BaseModel):
    """異常項發現報告"""
    track: AnomalyTrack
    code: str
    rule_name: str
    title: str
    description: str
    formula: str
    is_cheat_suspect: bool
    severity: Severity


class AnalysisReport(BaseModel):
    """特工異常分析完整診斷報告"""
    player: PlayerStats
    status: OverallStatus = OverallStatus.NORMAL
    scoring: Optional[ScoringResult] = None  # 四軌道評分與防誤判過濾結果
    findings: List[AnomalyFinding] = Field(default_factory=list)
    nickname_history: List[str] = Field(default_factory=list)
    is_cached: bool = False
    cache_updated_at: Optional[datetime] = None
    query_time: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    disclaimer: str = "Data: ProtoTrack.gg ｜ 第三方公開統計數據分析"
