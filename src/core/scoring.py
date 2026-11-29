"""
《全境封鎖 2》特工數據稽核評分引擎 (Scoring Engine)
客觀四軌道架構（滿分 100 分，完全移除功勳分數作弊判定）：
- 前置防誤判過濾器：毒性暗區 PvE 過濾器、爆頭擊殺倒掛標記
- 軌道 1（滿分 40 分＋硬紅線）：每小時爆頭數（500 分水嶺）與命中異常
- 軌道 2（滿分 30 分）：異常經驗值獲取速率（開放世界 XP/hr 與戰隊 XP/hr 取較高分）
- 軌道 3（滿分 20 分）：擊殺與產出效率（NPC 擊殺速率、拾取比、懸賞速率）
- 軌道 4（滿分 10 分）：真實 PvP 異常（排除毒性暗區誤記）
"""

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from src.models import (
    FilterFlag,
    FilterTag,
    PlayerStats,
    RiskLevel,
    ScoringResult,
    TrackScore,
)

# 預設權重設定檔路徑
DEFAULT_WEIGHTS_PATH = os.getenv("WEIGHTS_CONFIG_PATH", "config/weights.yaml")


class AuditScorer:
    """特工數據客觀四軌道評分與防誤判過濾引擎"""

    def __init__(self, config_path: str = DEFAULT_WEIGHTS_PATH):
        self.config_path = config_path
        self._weights: Dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        """重新自檔案載入 weights.yaml 實現熱重載"""
        p = Path(self.config_path)
        if not p.is_absolute():
            base_dir = Path(__file__).resolve().parent.parent.parent
            candidate = base_dir / self.config_path
            if candidate.exists():
                p = candidate

        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                self._weights = yaml.safe_load(f) or {}
        else:
            self._weights = self._get_fallback_weights()

    def get_weights(self) -> Dict[str, Any]:
        """獲取當前記憶體中的權重設定字典"""
        return self._weights

    def update_weights(self, new_weights: Dict[str, Any]) -> None:
        """更新並寫入 weights.yaml 儲存設定"""
        p = Path(self.config_path)
        if not p.is_absolute():
            base_dir = Path(__file__).resolve().parent.parent.parent
            p = base_dir / self.config_path

        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            yaml.safe_dump(new_weights, f, allow_unicode=True, sort_keys=False)
        self._weights = new_weights

    def _get_fallback_weights(self) -> Dict[str, Any]:
        """預設備用客觀四軌道權重結構"""
        return {
            "filters": {
                "toxic_dz_pve": {
                    "enabled": True,
                    "min_dz_xp_per_pvp_kill": 150.0,
                    "max_dz_xp_per_pvp_kill": 350.0,
                    "max_conflict_level": 0,
                    "max_pvp_xp": 0,
                    "max_rogue_kills": 5,
                },
                "data_integrity": {
                    "enabled": True,
                    "hsk_to_total_ratio_threshold": 1.0,
                },
            },
            "tracks": {
                "track1_headshot_and_hits": {
                    "name": "每小時爆頭數（500 分水嶺）與命中異常",
                    "max_score": 40.0,
                    "min_playtime_hours": 20.0,
                    "min_weapon_hits": 10000,
                    "headshots_per_hour": {
                        "normal_max": 500.0,
                        "borderline_min": 500.01,
                        "borderline_max": 699.99,
                        "borderline_score": 10.0,
                        "suspect_min": 700.0,
                        "suspect_max": 999.99,
                        "suspect_score": 30.0,
                        "cheater_min": 1000.0,
                        "cheater_floor_score": 85.0,
                    },
                    "real_hs_hit_rate_tiers": [
                        {"min_rate": 70.0, "score": 15.0},
                        {"min_rate": 45.0, "score": 8.0},
                        {"min_rate": 0.0, "score": 0.0},
                    ],
                    "hits_per_hour_fire_rate": {
                        "min_hits_per_hour": 50000.0,
                        "score": 20.0,
                        "min_hs_rate_for_cheat": 5.0,
                    },
                },
                "track2_xp_rate": {
                    "name": "異常經驗值獲取速率",
                    "max_score": 30.0,
                    "min_playtime_hours": 20.0,
                    "open_world_xp_per_hour_tiers": [
                        {"min_xp_per_hour": 1000000.0, "score": 30.0},
                        {"min_xp_per_hour": 500000.0, "score": 20.0},
                        {"min_xp_per_hour": 200000.0, "score": 10.0},
                        {"min_xp_per_hour": 0.0, "score": 0.0},
                    ],
                    "clan_xp_per_hour_tiers": [
                        {"min_xp_per_hour": 3000000.0, "score": 25.0},
                        {"min_xp_per_hour": 1500000.0, "score": 15.0},
                        {"min_xp_per_hour": 0.0, "score": 0.0},
                    ],
                },
                "track3_kill_and_loot_efficiency": {
                    "name": "擊殺與產出效率",
                    "max_score": 20.0,
                    "min_playtime_hours": 20.0,
                    "npc_kills_per_hour_tiers": [
                        {"min_kills_per_hour": 1000.0, "score": 15.0},
                        {"min_kills_per_hour": 500.0, "score": 8.0},
                        {"min_kills_per_hour": 0.0, "score": 0.0},
                    ],
                    "min_npc_kills_for_loot_check": 100000,
                    "loot_ratio_threshold": 0.05,
                    "loot_ratio_penalty": 5.0,
                    "bounties_per_hour_threshold": 10.0,
                    "bounties_per_hour_penalty": 5.0,
                },
                "track4_real_pvp": {
                    "name": "真實 PvP 異常",
                    "max_score": 10.0,
                    "min_rogue_playtime_hours": 0.2,
                    "tiers": [
                        {"min_rogue_kills_per_hour": 50.0, "score": 10.0},
                        {"min_rogue_kills_per_hour": 30.0, "score": 7.0},
                        {"min_rogue_kills_per_hour": 15.0, "score": 4.0},
                        {"min_rogue_kills_per_hour": 0.0, "score": 0.0},
                    ],
                },
            },
            "risk_levels": {
                "clean_max": 24.0,
                "watchlist_max": 49.0,
                "suspicious_max": 74.0,
                "high_risk_min": 75.0,
            },
            "rate_detectors": {
                "enabled": True,
                "min_playtime_hours": 20.0,
                "headshots_per_hour": {
                    "normal_max": 500.0,
                    "borderline_min": 500.01,
                    "suspect_min": 700.0,
                    "cheater_min": 1000.0,
                },
                "hits_per_hour": {"warn": 25000.0, "critical": 50000.0, "min_hs_rate_for_cheat": 5.0},
                "xp_per_hour": {"warn": 200000.0, "critical": 1000000.0},
                "daily_kills_warn": 5000,
            },
        }

    def evaluate_filters(self, player: PlayerStats) -> Tuple[List[FilterTag], bool]:
        """
        執行獨立防誤判過濾器
        :return: (標籤清單, 是否排除軌道4加權)
        """
        tags: List[FilterTag] = []
        is_toxic_dz_filtered = False

        filter_cfg = self._weights.get("filters", {})
        toxic_cfg = filter_cfg.get("toxic_dz_pve", {})
        integrity_cfg = filter_cfg.get("data_integrity", {})

        # 1. 毒性暗區 PvE 擊殺過濾器 (TOXIC_DZ_PVE_FILTERED)
        if toxic_cfg.get("enabled", True):
            conflict_lvl = getattr(player, "conflict_level", player.conflict_rank)
            pvp_xp = player.conflict_xp
            rogue_kills = player.rogue_kills
            pvp_kills = player.pvp_kills

            max_conflict = toxic_cfg.get("max_conflict_level", 0)
            max_xp = toxic_cfg.get("max_pvp_xp", 0)
            max_rogue = toxic_cfg.get("max_rogue_kills", 5)
            min_ratio = toxic_cfg.get("min_dz_xp_per_pvp_kill", 150.0)
            max_ratio = toxic_cfg.get("max_dz_xp_per_pvp_kill", 350.0)

            if conflict_lvl <= max_conflict and pvp_xp <= max_xp and rogue_kills <= max_rogue and pvp_kills > 0:
                ratio = player.dz_xp / pvp_kills if pvp_kills > 0 else 0.0
                if min_ratio <= ratio <= max_ratio:
                    is_toxic_dz_filtered = True
                    tags.append(
                        FilterTag(
                            flag=FilterFlag.TOXIC_DZ_PVE_FILTERED,
                            title="毒性暗區 PvE 擊殺特徵排除",
                            description=(
                                f"偵測到衝突戰進度為 0 且暗區經驗／PvP 殺比值 ({ratio:.1f}) 落在 "
                                f"{min_ratio:.0f}–{max_ratio:.0f} 區間，此擊殺數為 Ubisoft 後端將毒性暗區 "
                                "NPC 套用 PvP 規則誤記所致，已強制將軌道 4 歸零。"
                            ),
                            color="blue",
                            badge_text="[毒性暗區過濾] 偵測到毒性暗區 PvE 擊殺特徵，已排除 PvP 異常加權",
                        )
                    )

        # 2. 爆頭擊殺倒掛／資料源異常過濾 (DATA_INTEGRITY_ANOMALY)
        if integrity_cfg.get("enabled", True):
            thresh = integrity_cfg.get("hsk_to_total_ratio_threshold", 1.0)
            total_kills = player.total_kills
            if total_kills > 0 and (player.headshot_kills / total_kills) > thresh:
                ratio = (player.headshot_kills / total_kills) * 100.0
                tags.append(
                    FilterTag(
                        flag=FilterFlag.DATA_INTEGRITY_ANOMALY,
                        title="爆頭擊殺倒掛／資料源計數異常",
                        description=(
                            f"爆頭擊殺數 ({player.headshot_kills:,}) 大於總擊殺數 ({total_kills:,})，"
                            f"比率為 {ratio:.1f}%。此現象屬射擊場打靶累積或 Ubisoft API 欄位不同步，"
                            "不單獨算作弊分，改依每小時爆頭數與真實武器爆頭命中率評估。"
                        ),
                        color="yellow",
                        badge_text="[資料源異常] 爆頭擊殺數大於總擊殺數（疑似射擊場累計或 API 計數不同步）",
                    )
                )

        return tags, is_toxic_dz_filtered

    def evaluate_rate_detectors(self, player: PlayerStats) -> List[Dict[str, Any]]:
        """
        執行時均作戰速率偵測（每小時爆頭數 500 分水嶺、每小時總命中、每小時經驗值與單日擊殺暴衝）
        """
        cfg = self._weights.get("rate_detectors", {})
        if not cfg.get("enabled", True):
            return []

        alerts: List[Dict[str, Any]] = []
        min_hours = float(cfg.get("min_playtime_hours", 20.0))

        daily_warn = int(cfg.get("daily_kills_warn", 5000))
        if player.daily_kills >= daily_warn:
            alerts.append({
                "code": "DAILY_KILLS_SPIKE",
                "title": "單日 NPC 擊殺暴衝異常",
                "level": "WARNING",
                "value": f"{player.daily_kills:,} 殺/日",
                "threshold": f">= {daily_warn:,} 殺/日",
                "formula": f"今日累計擊殺 {player.daily_kills:,} >= 警戒門檻 {daily_warn:,}",
                "description": "特工單日內累積極高 NPC 擊殺數，疑似高強度自動化刷怪腳本。",
            })

        if player.total_playtime_hours < min_hours:
            return alerts

        # 1. 每小時爆頭次數偵測 (<=500 正常 / 501-699 輕度偏高 +10 / 700-999 嫌疑 +30 / >=1000 硬紅線 >=85)
        hs_cfg = cfg.get("headshots_per_hour", {})
        hs_normal_max = float(hs_cfg.get("normal_max", 500.0))
        hs_suspect = float(hs_cfg.get("suspect_min", 700.0))
        hs_cheater = float(hs_cfg.get("cheater_min", 1000.0))
        hs_ph = player.headshots_per_hour

        if hs_ph >= hs_cheater:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_CHEATER",
                "title": "[作弊紅線] 每小時爆頭次數觸發作弊者硬紅線",
                "level": "CRITICAL",
                "value": f"{hs_ph:,.1f} 次/小時",
                "threshold": f">= {hs_cheater:,.0f} 次/小時",
                "formula": f"爆頭次數 ({player.headshot_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f} 次/小時",
                "description": (
                    f"每小時爆頭次數達 {hs_ph:,.1f} 次/小時（>= {hs_cheater:,.0f}/hr），"
                    "直接觸發作弊者硬紅線標準，總風險分數保底拉至 85 分以上。"
                ),
            })
        elif hs_ph >= hs_suspect:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_SUSPECT",
                "title": "[嫌疑] 每小時爆頭次數偏高（700–999/hr）",
                "level": "WARNING",
                "value": f"{hs_ph:,.1f} 次/小時",
                "threshold": f"{hs_suspect:,.0f}–999 次/小時",
                "formula": f"爆頭次數 ({player.headshot_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f} 次/小時 (+30 分)",
                "description": (
                    "每小時爆頭數偏高（700–999/hr），可能受舊版 T10 戰鬥升級或 Y8S4 新 T4 戰鬥升級影響，建議人工複核。"
                ),
            })
        elif hs_ph > hs_normal_max:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_BORDERLINE",
                "title": "每小時爆頭次數輕度偏高（501–699/hr）",
                "level": "INFO",
                "value": f"{hs_ph:,.1f} 次/小時",
                "threshold": f"> {hs_normal_max:,.0f} 次/小時",
                "formula": f"爆頭次數 ({player.headshot_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f} 次/小時 (+10 分)",
                "description": "超出一般常態基準（<=500/hr），建議搭配經驗值獲取速率與其他軌道綜合觀察。",
            })

        # 2. 每小時武器命中次數偵測（含極低爆頭率溢位誤判排除）
        hits_cfg = cfg.get("hits_per_hour", {})
        hits_warn = float(hits_cfg.get("warn", 25000.0))
        hits_crit = float(hits_cfg.get("critical", 50000.0))
        min_hs_for_cheat = float(hits_cfg.get("min_hs_rate_for_cheat", 5.0))
        hits_ph = player.hits_per_hour

        if hits_ph >= hits_warn:
            if player.real_hs_hit_rate < min_hs_for_cheat:
                alerts.append({
                    "code": "HITS_PER_HOUR_API_OVERFLOW",
                    "title": "每小時命中數異常（疑似 API 計數溢位，非外掛）",
                    "level": "INFO",
                    "value": f"{hits_ph:,.1f} 發/小時",
                    "threshold": f">= {hits_warn:,.0f} 發/小時",
                    "formula": f"武器命中 ({player.weapon_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hits_ph:,.1f} 發/小時 (爆頭率 {player.real_hs_hit_rate:.2f}%)",
                    "description": (
                        f"平均每小時命中 {hits_ph:,.1f} 發但真實爆頭率僅 {player.real_hs_hit_rate:.2f}%（低於 {min_hs_for_cheat:.1f}%），"
                        "屬 Ubisoft 歷史計數異常或散彈彈片累計特性，排除射速修改嫌疑。"
                    ),
                })
            elif hits_ph >= hits_crit:
                alerts.append({
                    "code": "HITS_PER_HOUR_CRITICAL",
                    "title": "每小時武器命中頻率極端異常（疑似改射速）",
                    "level": "CRITICAL",
                    "value": f"{hits_ph:,.1f} 發/小時",
                    "threshold": f">= {hits_crit:,.0f} 發/小時",
                    "formula": f"武器命中 ({player.weapon_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hits_ph:,.1f} 發/小時 (+20 分)",
                    "description": f"平均每小時命中 {hits_ph:,.1f} 發武器子彈，疑似射速修改或無後座力無限連發腳本。",
                })
            else:
                alerts.append({
                    "code": "HITS_PER_HOUR_WARN",
                    "title": "每小時武器命中頻率偏高",
                    "level": "WARNING",
                    "value": f"{hits_ph:,.1f} 發/小時",
                    "threshold": f">= {hits_warn:,.0f} 發/小時",
                    "formula": f"武器命中 ({player.weapon_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hits_ph:,.1f} 發/小時",
                    "description": f"特工平均每小時武器命中達 {hits_ph:,.1f} 發，高於常見流派平均區間。",
                })

        # 3. 每小時開放世界經驗值異常偵測
        xp_cfg = cfg.get("xp_per_hour", {})
        xp_warn = float(xp_cfg.get("warn", 200000.0))
        xp_crit = float(xp_cfg.get("critical", 1000000.0))
        xp_ph = player.xp_per_hour
        if xp_ph >= xp_crit:
            alerts.append({
                "code": "XP_PER_HOUR_CRITICAL",
                "title": "每小時開放世界經驗速率極端異常",
                "level": "CRITICAL",
                "value": f"{xp_ph:,.0f} XP/小時",
                "threshold": f">= {xp_crit:,.0f} XP/小時",
                "formula": f"開放世界經驗 ({player.xp_ow:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {xp_ph:,.0f} XP/小時",
                "description": "每小時開放世界經驗獲取遠超常規刷圖上限，高度疑似異常刷等或漏洞利用。",
            })
        elif xp_ph >= xp_warn:
            alerts.append({
                "code": "XP_PER_HOUR_WARN",
                "title": "每小時開放世界經驗速率偏高",
                "level": "WARNING",
                "value": f"{xp_ph:,.0f} XP/小時",
                "threshold": f">= {xp_warn:,.0f} XP/小時",
                "formula": f"開放世界經驗 ({player.xp_ow:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {xp_ph:,.0f} XP/小時",
                "description": "每小時開放世界經驗效率高於常態，請配合每小時爆頭數綜合判讀。",
            })

        return alerts

    def score_player(self, player: PlayerStats) -> ScoringResult:
        """
        執行防誤判過濾、新版客觀四軌道加權評分（40/30/20/10）與作弊者硬紅線判定
        """
        filter_tags, is_toxic_dz_filtered = self.evaluate_filters(player)
        rate_alerts = self.evaluate_rate_detectors(player)
        tracks: List[TrackScore] = []

        tracks_cfg = self._weights.get("tracks", {})
        is_cheater_redline = False
        hs_redline_floor = 85.0
        hs_rule_note = ""

        # ==========================================
        # 軌道 1：每小時爆頭數（500 分水嶺）與命中異常（滿分 40 分＋硬紅線）
        # ==========================================
        t1_cfg = tracks_cfg.get("track1_headshot_and_hits", {})
        t1_max = float(t1_cfg.get("max_score", 40.0))
        t1_min_hours = float(t1_cfg.get("min_playtime_hours", 20.0))
        t1_min_hits = int(t1_cfg.get("min_weapon_hits", 10000))
        hs_cfg = t1_cfg.get("headshots_per_hour", {})
        hs_normal_max = float(hs_cfg.get("normal_max", 500.0))
        hs_borderline_score = float(hs_cfg.get("borderline_score", 10.0))
        hs_suspect_min = float(hs_cfg.get("suspect_min", 700.0))
        hs_suspect_score = float(hs_cfg.get("suspect_score", 30.0))
        hs_cheater_min = float(hs_cfg.get("cheater_min", 1000.0))
        hs_redline_floor = float(hs_cfg.get("cheater_floor_score", 85.0))

        t1_score = 0.0
        t1_parts: List[str] = []
        hs_ph = player.headshots_per_hour

        # 1a. 每小時爆頭數（需滿 20h）
        if player.total_playtime_hours >= t1_min_hours:
            if hs_ph >= hs_cheater_min:
                is_cheater_redline = True
                t1_score = t1_max
                hs_rule_note = f" ｜ 觸發作弊紅線 ({hs_ph:.1f}/hr >= {hs_cheater_min:.0f}/hr，總分保底 {hs_redline_floor:.0f} 分)"
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr >= {hs_cheater_min:,.0f}/hr（作弊紅線）")
                filter_tags.append(
                    FilterTag(
                        flag=FilterFlag.HEADSHOT_RATE_CHEATER,
                        title="作弊者硬紅線判定（每小時爆頭超標）",
                        description=(
                            f"特工每小時爆頭次數達 {hs_ph:,.1f} 次/小時（>= {hs_cheater_min:,.0f}/hr 硬紅線標準），"
                            f"總風險分數保底拉至 {hs_redline_floor:.0f} 分以上並判定為極高風險作弊者。"
                        ),
                        color="red",
                        badge_text="[作弊紅線] 每小時爆頭次數 >= 1,000/hr，觸發作弊者紅線標準",
                    )
                )
            elif hs_ph >= hs_suspect_min:
                t1_score += hs_suspect_score
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (700–999 嫌疑 +{hs_suspect_score:.0f}分)")
                filter_tags.append(
                    FilterTag(
                        flag=FilterFlag.HEADSHOT_RATE_SUSPECT,
                        title="每小時爆頭數嫌疑（700–999/hr）",
                        description=(
                            f"特工每小時爆頭次數為 {hs_ph:,.1f} 次/小時，加計 {hs_suspect_score:.0f} 分。"
                            "可能受舊版 T10 戰鬥升級或 Y8S4 新 T4 戰鬥升級影響，建議人工複核。"
                        ),
                        color="yellow",
                        badge_text="[嫌疑] 每小時爆頭數偏高（700–999/hr），可能受舊版 T10 戰鬥升級或 Y8S4 新 T4 戰鬥升級影響，建議人工複核",
                    )
                )
            elif hs_ph > hs_normal_max:
                t1_score += hs_borderline_score
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (501–699 輕度偏高 +{hs_borderline_score:.0f}分)")
            else:
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (<=500 正常)")
        else:
            t1_parts.append(f"時數 {player.total_playtime_hours:.1f}h 未滿 {t1_min_hours:.0f}h（時均爆頭不計分）")

        # 1b. 真實爆頭命中率（滿 10,000 命中起算）
        if player.weapon_hits >= t1_min_hits:
            rate = player.real_hs_hit_rate
            rate_tiers = t1_cfg.get(
                "real_hs_hit_rate_tiers",
                [{"min_rate": 70.0, "score": 15.0}, {"min_rate": 45.0, "score": 8.0}, {"min_rate": 0.0, "score": 0.0}],
            )
            rate_pts = 0.0
            for tier in rate_tiers:
                if rate >= float(tier.get("min_rate", 0.0)):
                    rate_pts = float(tier.get("score", 0.0))
                    break
            if rate_pts > 0:
                t1_score += rate_pts
                t1_parts.append(f"真實爆頭率 {rate:.1f}% (+{rate_pts:.0f}分)")
            else:
                t1_parts.append(f"真實爆頭率 {rate:.1f}% (正常)")
        else:
            t1_parts.append(f"命中數 {player.weapon_hits:,} 未滿 {t1_min_hits:,}")

        # 1c. 每小時總命中（改射速偵測：>= 50,000/hr +20 分，排除低爆頭率 API 溢位）
        fire_cfg = t1_cfg.get("hits_per_hour_fire_rate", {})
        fire_min = float(fire_cfg.get("min_hits_per_hour", 50000.0))
        fire_pts = float(fire_cfg.get("score", 20.0))
        fire_min_hs = float(fire_cfg.get("min_hs_rate_for_cheat", 5.0))
        if (
            player.total_playtime_hours >= t1_min_hours
            and player.hits_per_hour >= fire_min
            and player.real_hs_hit_rate >= fire_min_hs
        ):
            t1_score += fire_pts
            t1_parts.append(f"時均總命中 {player.hits_per_hour:,.0f}/hr >= {fire_min:,.0f} (+{fire_pts:.0f}分)")

        t1_score = min(t1_score, t1_max)
        t1_val_str = f"{hs_ph:,.1f} 爆頭/h ｜ {player.real_hs_hit_rate:.1f}%"
        t1_formula = "；".join(t1_parts) + f"（軌道 1 得分: {t1_score:.0f}/{t1_max:.0f}）"
        t1_desc = (
            "以 500/hr 為每小時爆頭正常分水嶺，結合真實爆頭命中率與改射速每小時總命中綜合評估。"
        )
        tracks.append(
            TrackScore(
                track_id=1,
                name=t1_cfg.get("name", "每小時爆頭數（500 分水嶺）與命中異常"),
                score=t1_score,
                max_score=t1_max,
                indicator_value=t1_val_str,
                formula=t1_formula,
                description=t1_desc,
            )
        )

        # ==========================================
        # 軌道 2：異常經驗值獲取速率（滿分 30 分，取代功勳檢查，需 >= 20h）
        # ==========================================
        t2_cfg = tracks_cfg.get("track2_xp_rate", {})
        t2_max = float(t2_cfg.get("max_score", 30.0))
        t2_min_hours = float(t2_cfg.get("min_playtime_hours", 20.0))
        t2_score = 0.0

        if player.total_playtime_hours < t2_min_hours:
            t2_val_str = f"{player.total_playtime_hours:.1f}h"
            t2_formula = f"總遊玩時間 ({player.total_playtime_hours:.1f}h) 未滿 {t2_min_hours:.0f}h 門檻，不予計分 (0/{t2_max:.0f})"
            t2_desc = "特工總時數不足，經驗值獲取速率不具備統計顯著性。"
        else:
            ow_xp_ph = player.xp_per_hour
            clan_xp_ph = player.clan_xp_per_hour

            ow_score = 0.0
            for tier in t2_cfg.get(
                "open_world_xp_per_hour_tiers",
                [
                    {"min_xp_per_hour": 1000000.0, "score": 30.0},
                    {"min_xp_per_hour": 500000.0, "score": 20.0},
                    {"min_xp_per_hour": 200000.0, "score": 10.0},
                    {"min_xp_per_hour": 0.0, "score": 0.0},
                ],
            ):
                if ow_xp_ph >= float(tier.get("min_xp_per_hour", 0.0)):
                    ow_score = float(tier.get("score", 0.0))
                    break

            clan_score = 0.0
            for tier in t2_cfg.get(
                "clan_xp_per_hour_tiers",
                [
                    {"min_xp_per_hour": 3000000.0, "score": 25.0},
                    {"min_xp_per_hour": 1500000.0, "score": 15.0},
                    {"min_xp_per_hour": 0.0, "score": 0.0},
                ],
            ):
                if clan_xp_ph >= float(tier.get("min_xp_per_hour", 0.0)):
                    clan_score = float(tier.get("score", 0.0))
                    break

            t2_score = min(max(ow_score, clan_score), t2_max)
            t2_val_str = f"開放世界 {ow_xp_ph:,.0f} XP/h"
            t2_formula = (
                f"開放世界經驗 {ow_xp_ph:,.0f} XP/h ({ow_score:.0f}分) ｜ "
                f"戰隊經驗 {clan_xp_ph:,.0f} XP/h ({clan_score:.0f}分)，取較高分: {t2_score:.0f}/{t2_max:.0f}"
            )
            t2_desc = (
                f"每小時開放世界經驗為 {ow_xp_ph:,.0f} XP/h、戰隊經驗為 {clan_xp_ph:,.0f} XP/h（本軌道已完全取代功勳分數檢查）。"
            )

        tracks.append(
            TrackScore(
                track_id=2,
                name=t2_cfg.get("name", "異常經驗值獲取速率"),
                score=t2_score,
                max_score=t2_max,
                indicator_value=t2_val_str,
                formula=t2_formula,
                description=t2_desc,
            )
        )

        # ==========================================
        # 軌道 3：擊殺與產出效率（滿分 20 分，不含功勳）
        # ==========================================
        t3_cfg = tracks_cfg.get("track3_kill_and_loot_efficiency", {})
        t3_max = float(t3_cfg.get("max_score", 20.0))
        t3_min_hours = float(t3_cfg.get("min_playtime_hours", 20.0))
        t3_score = 0.0
        t3_parts: List[str] = []

        # 3a. NPC 擊殺速率
        kph = player.kills_per_hour
        if player.total_playtime_hours >= t3_min_hours:
            kph_pts = 0.0
            for tier in t3_cfg.get(
                "npc_kills_per_hour_tiers",
                [
                    {"min_kills_per_hour": 1000.0, "score": 15.0},
                    {"min_kills_per_hour": 500.0, "score": 8.0},
                    {"min_kills_per_hour": 0.0, "score": 0.0},
                ],
            ):
                if kph > float(tier.get("min_kills_per_hour", 0.0)):
                    kph_pts = float(tier.get("score", 0.0))
                    break
            t3_score += kph_pts
            t3_parts.append(f"NPC 擊殺 {kph:,.1f}/h (+{kph_pts:.0f}分)" if kph_pts > 0 else f"NPC 擊殺 {kph:,.1f}/h (正常)")
        else:
            t3_parts.append(f"時數 {player.total_playtime_hours:.1f}h 未滿 {t3_min_hours:.0f}h")

        # 3b. 十萬擊殺以上且拾取比 < 5% (+5 分)
        min_npc_loot = int(t3_cfg.get("min_npc_kills_for_loot_check", 100000))
        loot_thresh = float(t3_cfg.get("loot_ratio_threshold", 0.05))
        loot_penalty = float(t3_cfg.get("loot_ratio_penalty", 5.0))
        if player.npc_kills >= min_npc_loot and player.items_looted >= 0:
            loot_ratio = player.items_looted / player.npc_kills if player.npc_kills > 0 else 1.0
            if loot_ratio < loot_thresh:
                t3_score += loot_penalty
                t3_parts.append(f"拾取比 {loot_ratio * 100:.2f}% < 5% (+{loot_penalty:.0f}分)")

        # 3c. 懸賞完成速率 > 10 次/hr (+5 分)
        bounty_thresh = float(t3_cfg.get("bounties_per_hour_threshold", 10.0))
        bounty_penalty = float(t3_cfg.get("bounties_per_hour_penalty", 5.0))
        bph = player.bounties_per_hour
        if player.total_playtime_hours >= t3_min_hours and bph > bounty_thresh:
            t3_score += bounty_penalty
            t3_parts.append(f"懸賞速率 {bph:.1f}/h > {bounty_thresh:.0f}/h (+{bounty_penalty:.0f}分)")

        t3_score = min(t3_score, t3_max)
        t3_val_str = f"{kph:,.1f} 殺/h"
        t3_formula = "；".join(t3_parts) + f"（得分: {t3_score:.0f}/{t3_max:.0f}）"
        t3_desc = "評估每小時 NPC 擊殺效率、高擊殺帳號拾取比與懸賞完成速率（不採計功勳分數）。"

        tracks.append(
            TrackScore(
                track_id=3,
                name=t3_cfg.get("name", "擊殺與產出效率"),
                score=t3_score,
                max_score=t3_max,
                indicator_value=t3_val_str,
                formula=t3_formula,
                description=t3_desc,
            )
        )

        # ==========================================
        # 軌道 4：真實 PvP 異常（滿分 10 分）
        # ==========================================
        t4_cfg = tracks_cfg.get("track4_real_pvp", {})
        t4_max = float(t4_cfg.get("max_score", 10.0))
        t4_score = 0.0

        if is_toxic_dz_filtered:
            t4_val_str = "已過濾 (0 分)"
            t4_formula = f"觸發毒性暗區 PvE 過濾器，強制歸零 (0/{t4_max:.0f})"
            t4_desc = "偵測為毒性暗區 NPC 擊殺機制誤記，豁免 PvP 異常判定。"
        elif player.conflict_xp > 0 or player.rogue_kills >= 20:
            rogue_hours = player.rogue_playtime_hours
            min_rogue_h = float(t4_cfg.get("min_rogue_playtime_hours", 0.2))
            if rogue_hours >= min_rogue_h and player.rogue_kills > 0:
                rkph = player.rogue_kills / rogue_hours
                t4_val_str = f"{rkph:.1f} 叛變殺/h"
                for tier in t4_cfg.get("tiers", []):
                    if rkph > float(tier.get("min_rogue_kills_per_hour", 0.0)):
                        t4_score = float(tier.get("score", 0.0))
                        break
                t4_score = min(t4_score, t4_max)
                t4_formula = (
                    f"叛變擊殺 ({player.rogue_kills}) / 叛變時數 ({rogue_hours:.2f}h) = "
                    f"{rkph:.1f} 殺/小時 (得分: {t4_score:.0f}/{t4_max:.0f})"
                )
                t4_desc = f"特工叛變期間平均斬殺速率為 {rkph:.1f} 人/小時。"
            else:
                t4_val_str = f"叛變時數 {rogue_hours:.2f}h"
                t4_formula = f"叛變時數不足門檻 ({min_rogue_h:.1f}h) 或叛變擊殺為 0，給予 0 分"
                t4_desc = "特工叛變樣本數過少，不具備足夠統計異常。"
        else:
            t4_val_str = "無 PvP 活躍"
            t4_formula = f"無 PvP 經驗且叛變擊殺未達 20 殺門檻，不計分 (0/{t4_max:.0f})"
            t4_desc = "特工未具備足夠 PvP 樣本，不納入真實 PvP 異常風險。"

        tracks.append(
            TrackScore(
                track_id=4,
                name=t4_cfg.get("name", "真實 PvP 異常"),
                score=t4_score,
                max_score=t4_max,
                indicator_value=t4_val_str,
                formula=t4_formula,
                description=t4_desc,
            )
        )

        # ==========================================
        # 綜合總分、作弊者硬紅線保底與風險分級
        # ==========================================
        total_score = sum(t.score for t in tracks)
        if is_cheater_redline:
            total_score = max(total_score, hs_redline_floor)
        total_score = round(min(max(total_score, 0.0), 100.0), 1)

        risk_cfg = self._weights.get("risk_levels", {})
        clean_max = float(risk_cfg.get("clean_max", 24.0))
        watchlist_max = float(risk_cfg.get("watchlist_max", 49.0))
        suspicious_max = float(risk_cfg.get("suspicious_max", 74.0))

        if is_cheater_redline:
            risk_level = RiskLevel.HIGH_RISK
        elif total_score <= clean_max:
            risk_level = RiskLevel.CLEAN
        elif total_score <= watchlist_max:
            risk_level = RiskLevel.WATCHLIST
        elif total_score <= suspicious_max:
            risk_level = RiskLevel.SUSPICIOUS
        else:
            risk_level = RiskLevel.HIGH_RISK

        calc_summary = (
            f"總風險分數: {total_score:.1f}/100 ｜ 評定分級: {risk_level.value} "
            f"(軌道1: {tracks[0].score:.0f}/40, 軌道2: {tracks[1].score:.0f}/30, "
            f"軌道3: {tracks[2].score:.0f}/20, 軌道4: {tracks[3].score:.0f}/10{hs_rule_note})"
        )

        return ScoringResult(
            total_score=total_score,
            risk_level=risk_level,
            filter_tags=filter_tags,
            tracks=tracks,
            rate_alerts=rate_alerts,
            calculation_summary=calc_summary,
        )


# 全域單例
_global_scorer: Optional[AuditScorer] = None


def get_scorer() -> AuditScorer:
    """取得或初始化全域 AuditScorer 實例"""
    global _global_scorer
    if _global_scorer is None:
        _global_scorer = AuditScorer()
    return _global_scorer


def score_player(player: PlayerStats) -> ScoringResult:
    """對特工進行四軌道評分"""
    return get_scorer().score_player(player)
