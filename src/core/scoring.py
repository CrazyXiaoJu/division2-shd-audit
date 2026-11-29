"""
《全境封鎖 2》特工數據稽核評分引擎 (Scoring Engine)
嚴格執行「先執行獨立防誤判過濾器，再計算四軌道風險分數（滿分 100）」
支援 config/weights.yaml 動態載入與熱重載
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
    """特工數據四軌道評分與防誤判過濾引擎"""

    def __init__(self, config_path: str = DEFAULT_WEIGHTS_PATH):
        self.config_path = config_path
        self._weights: Dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        """重新自檔案載入 weights.yaml 實現熱重載"""
        p = Path(self.config_path)
        if not p.is_absolute():
            # 尋找專案根目錄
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
        """預設備用權重結構"""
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
                "track1_headshot_rate": {
                    "name": "真實爆頭命中率異常",
                    "max_score": 35.0,
                    "min_weapon_hits": 10000,
                    "tiers": [
                        {"min_rate": 75.0, "score": 35.0},
                        {"min_rate": 60.0, "score": 22.0},
                        {"min_rate": 45.0, "score": 10.0},
                        {"min_rate": 0.0, "score": 0.0},
                    ],
                },
                "track2_kill_rate": {
                    "name": "擊殺速率與時數合理性",
                    "max_score": 25.0,
                    "min_playtime_hours": 20.0,
                    "tiers": [
                        {"min_kills_per_hour": 1200.0, "score": 25.0},
                        {"min_kills_per_hour": 800.0, "score": 18.0},
                        {"min_kills_per_hour": 500.0, "score": 10.0},
                        {"min_kills_per_hour": 0.0, "score": 0.0},
                    ],
                },
                "track3_account_progression": {
                    "name": "帳號進度與功勳一致性",
                    "max_score": 20.0,
                    "min_npc_kills_for_check": 100000,
                    "commendation_score_threshold": 500,
                    "commendation_score_penalty": 12.0,
                    "loot_ratio_threshold": 0.05,
                    "loot_ratio_penalty": 8.0,
                },
                "track4_real_pvp": {
                    "name": "真實 PvP 異常",
                    "max_score": 20.0,
                    "min_rogue_playtime_hours": 0.2,
                    "tiers": [
                        {"min_rogue_kills_per_hour": 50.0, "score": 20.0},
                        {"min_rogue_kills_per_hour": 30.0, "score": 14.0},
                        {"min_rogue_kills_per_hour": 15.0, "score": 8.0},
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
                    "normal_max": 699.9,
                    "suspect_min": 700.0,
                    "suspect_max": 999.9,
                    "suspect_score": 35.0,
                    "cheater_min": 1000.0,
                    "cheater_floor_score": 85.0,
                },
                "hits_per_hour": {"warn": 25000.0, "critical": 45000.0, "min_hs_rate_for_cheat": 5.0},
                "xp_per_hour": {"warn": 15000000.0, "critical": 40000000.0},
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
                                f"偵測到衝突戰進度為 0 且暗區經驗/PvP殺比值 ({ratio:.1f}) 落在 "
                                f"{min_ratio:.0f}~{max_ratio:.0f} 區間，此擊殺數為 Ubisoft 後端將毒性暗區 "
                                "NPC 套用 PvP 規則誤記所致，已強制排除 PvP 異常加權。"
                            ),
                            color="blue",
                            badge_text="[INFO] 偵測到毒性暗區 PvE 擊殺特徵，已排除 PvP 異常加權",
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
                            f"玩家爆頭擊殺數 ({player.headshot_kills:,}) 大於總擊殺數 ({total_kills:,})，"
                            f"比率為 {ratio:.1f}%。因 100% 鎖頭外掛物理上限亦為 100%，此現象為射擊場打靶累積或 "
                            "Ubisoft API 欄位計數不同步，直接排除外掛判定，改依真實武器爆頭命中率評估。"
                        ),
                        color="yellow",
                        badge_text="[DATA_ANOMALY] 爆頭擊殺數大於總擊殺數（疑似射擊場累計或 API 計數不同步）",
                    )
                )

        return tags, is_toxic_dz_filtered

    def evaluate_rate_detectors(self, player: PlayerStats) -> List[Dict[str, Any]]:
        """
        執行時均作戰速率偵測（每小時爆頭次數、每小時武器命中、每小時經驗值與單日擊殺暴衝）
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

        # 1. 每小時爆頭次數偵測 (<=699 正常, 700-999 嫌疑 +35分, >=1000 硬紅線 >=85分)
        hs_cfg = cfg.get("headshots_per_hour", {})
        hs_suspect = float(hs_cfg.get("suspect_min", 700.0))
        hs_cheater = float(hs_cfg.get("cheater_min", 1000.0))
        hs_ph = player.headshots_per_hour

        if hs_ph >= hs_cheater:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_CHEATER",
                "title": "[CHEATER_RULE] 每小時爆頭次數觸發作弊者紅線",
                "level": "CRITICAL",
                "value": f"{hs_ph:,.1f} 次/小時",
                "threshold": f">= {hs_cheater:,.0f} 次/小時",
                "formula": f"爆頭次數 ({player.headshot_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f} 次/小時",
                "description": (
                    f"每小時爆頭次數高達 {hs_ph:,.1f} 次/小時（>= {hs_cheater:,.0f}/hr），"
                    "直接觸發作弊者硬紅線標準，總風險分數下限強制拉至 85 分以上。"
                ),
            })
        elif hs_ph >= hs_suspect:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_SUSPECT",
                "title": "[SUSPECT] 每小時爆頭次數偏高嫌疑",
                "level": "WARNING",
                "value": f"{hs_ph:,.1f} 次/小時",
                "threshold": f"{hs_suspect:,.0f}–999 次/小時",
                "formula": f"爆頭次數 ({player.headshot_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f} 次/小時 (+35 分)",
                "description": (
                    "每小時爆頭數偏高（700–999/hr），可能受舊版 T10 戰鬥升級或 Y8S4 新 T4 戰鬥升級影響，建議人工複核。"
                ),
            })

        # 2. 每小時武器命中次數偵測（含極低爆頭率溢位誤判排除）
        hits_cfg = cfg.get("hits_per_hour", {})
        hits_warn = float(hits_cfg.get("warn", 25000.0))
        hits_crit = float(hits_cfg.get("critical", 45000.0))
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
                        "為 Ubisoft 老帳號命中欄位歷史累加異常或機槍／散彈槍彈片計數特性，排除外掛嫌疑。"
                    ),
                })
            elif hits_ph >= hits_crit:
                alerts.append({
                    "code": "HITS_PER_HOUR_CRITICAL",
                    "title": "每小時武器命中頻率極端異常",
                    "level": "CRITICAL",
                    "value": f"{hits_ph:,.1f} 發/小時",
                    "threshold": f">= {hits_crit:,.0f} 發/小時",
                    "formula": f"武器命中 ({player.weapon_hits:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {hits_ph:,.1f} 發/小時",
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
                    "description": f"特工平均每小時武器命中達 {hits_ph:,.1f} 發，高於常見衝鋒／步槍流派平均區間。",
                })

        # 3. 每小時開放世界經驗值異常偵測
        xp_cfg = cfg.get("xp_per_hour", {})
        xp_warn = float(xp_cfg.get("warn", 15000000.0))
        xp_crit = float(xp_cfg.get("critical", 40000000.0))
        xp_ph = player.xp_per_hour
        if xp_ph >= xp_crit:
            alerts.append({
                "code": "XP_PER_HOUR_CRITICAL",
                "title": "每小時經驗獲得速率極端異常",
                "level": "CRITICAL",
                "value": f"{xp_ph:,.0f} XP/小時",
                "threshold": f">= {xp_crit:,.0f} XP/小時",
                "formula": f"開放世界經驗 ({player.xp_ow:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {xp_ph:,.0f} XP/小時",
                "description": "每小時獲得經驗值遠超正常任務與控制點上限，高度疑似經驗漏洞刷等。",
            })
        elif xp_ph >= xp_warn:
            alerts.append({
                "code": "XP_PER_HOUR_WARN",
                "title": "每小時經驗獲得速率偏高",
                "level": "WARNING",
                "value": f"{xp_ph:,.0f} XP/小時",
                "threshold": f">= {xp_warn:,.0f} XP/小時",
                "formula": f"開放世界經驗 ({player.xp_ow:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = {xp_ph:,.0f} XP/小時",
                "description": "每小時開放世界經驗獲取效率偏高，疑似高強度多指令連刷或經驗加成堆疊。",
            })

        return alerts

    def score_player(self, player: PlayerStats) -> ScoringResult:
        """
        對特工執行完整防誤判過濾、四軌道加權評分與時均速率偵測
        """
        filter_tags, is_toxic_dz_filtered = self.evaluate_filters(player)
        rate_alerts = self.evaluate_rate_detectors(player)
        tracks: List[TrackScore] = []

        tracks_cfg = self._weights.get("tracks", {})

        # ==========================================
        # 軌道 1：真實爆頭命中率異常（滿分 35）
        # ==========================================
        t1_cfg = tracks_cfg.get("track1_headshot_rate", {})
        t1_max = float(t1_cfg.get("max_score", 35.0))
        t1_min_hits = int(t1_cfg.get("min_weapon_hits", 10000))
        t1_score = 0.0
        t1_val_str = f"{player.real_hs_hit_rate:.2f}%"

        if player.weapon_hits < t1_min_hits:
            t1_formula = f"武器命中數 ({player.weapon_hits:,}) 未達門檻 ({t1_min_hits:,})，不予計分"
            t1_desc = "有效射擊命中樣本數不足，無法精準研判爆頭命中特徵。"
        else:
            rate = player.real_hs_hit_rate
            tiers = t1_cfg.get("tiers", [])
            for tier in tiers:
                if rate >= tier.get("min_rate", 0.0):
                    t1_score = float(tier.get("score", 0.0))
                    break
            t1_formula = (
                f"真實爆頭命中 ({player.headshot_hits:,}) / 武器總命中 ({player.weapon_hits:,}) = "
                f"{rate:.2f}% (得分: {t1_score:.0f}/{t1_max:.0f})"
            )
            t1_desc = f"特工實際武器射擊爆頭命中率為 {rate:.2f}%。"

        tracks.append(
            TrackScore(
                track_id=1,
                name=t1_cfg.get("name", "真實爆頭命中率異常"),
                score=t1_score,
                max_score=t1_max,
                indicator_value=t1_val_str,
                formula=t1_formula,
                description=t1_desc,
            )
        )

        # ==========================================
        # 軌道 2：擊殺速率與時數合理性（滿分 25）
        # ==========================================
        t2_cfg = tracks_cfg.get("track2_kill_rate", {})
        t2_max = float(t2_cfg.get("max_score", 25.0))
        t2_min_hours = float(t2_cfg.get("min_playtime_hours", 20.0))
        t2_score = 0.0

        if player.total_playtime_hours < t2_min_hours:
            t2_val_str = f"{player.total_playtime_hours:.1f}h"
            t2_formula = f"總遊玩時數 ({player.total_playtime_hours:.1f}h) 未達門檻 ({t2_min_hours:.0f}h)，不予計分"
            t2_desc = "特工總時數過低，擊殺速率不具備統計顯著性。"
        else:
            kph = player.npc_kills / player.total_playtime_hours if player.total_playtime_hours > 0 else 0.0
            t2_val_str = f"{kph:.1f} 殺/小時"
            tiers = t2_cfg.get("tiers", [])
            for tier in tiers:
                if kph > tier.get("min_kills_per_hour", 0.0):
                    t2_score = float(tier.get("score", 0.0))
                    break
            t2_formula = (
                f"NPC 擊殺 ({player.npc_kills:,}) / 總時數 ({player.total_playtime_hours:,.1f}h) = "
                f"{kph:.1f} 殺/小時 (得分: {t2_score:.0f}/{t2_max:.0f})"
            )
            t2_desc = f"特工平均每小時清怪數量為 {kph:.1f} 隻。"

        tracks.append(
            TrackScore(
                track_id=2,
                name=t2_cfg.get("name", "擊殺速率與時數合理性"),
                score=t2_score,
                max_score=t2_max,
                indicator_value=t2_val_str,
                formula=t2_formula,
                description=t2_desc,
            )
        )

        # ==========================================
        # 軌道 3：帳號進度與功勳一致性（滿分 20）
        # ==========================================
        t3_cfg = tracks_cfg.get("track3_account_progression", {})
        t3_max = float(t3_cfg.get("max_score", 20.0))
        min_kills_check = int(t3_cfg.get("min_npc_kills_for_check", 100000))
        t3_score = 0.0
        t3_details = []

        if player.npc_kills < min_kills_check:
            t3_val_str = "正常"
            t3_formula = f"NPC 擊殺數 ({player.npc_kills:,}) 未達十萬檢查門檻，帳號進度判定正常 (0/{t3_max:.0f})"
            t3_desc = "特工擊殺基數正常，功勳與掉落比例處於合理區間。"
        else:
            # 檢查功勳
            com_thresh = int(t3_cfg.get("commendation_score_threshold", 500))
            com_penalty = float(t3_cfg.get("commendation_score_penalty", 12.0))
            if player.commendation_score < com_thresh:
                t3_score += com_penalty
                t3_details.append(f"功勳偏低 ({player.commendation_score} < {com_thresh}, +{com_penalty:.0f}分)")

            # 檢查拾取比
            loot_thresh = float(t3_cfg.get("loot_ratio_threshold", 0.05))
            loot_penalty = float(t3_cfg.get("loot_ratio_penalty", 8.0))
            if player.items_looted > 0 and (player.items_looted / player.npc_kills) < loot_thresh:
                ratio = player.items_looted / player.npc_kills
                t3_score += loot_penalty
                t3_details.append(f"拾取比異常 ({ratio:.3f} < {loot_thresh}, +{loot_penalty:.0f}分)")

            t3_score = min(t3_score, t3_max)
            t3_val_str = f"{t3_score:.0f} 分"
            if t3_details:
                t3_formula = f"高擊殺帳號觸發異常特徵: {', '.join(t3_details)}"
                t3_desc = "特工累積極高擊殺，但功勳或物品拾取嚴重偏離正常探索行為，疑似腳本或空殼帳號。"
            else:
                t3_formula = f"功勳 ({player.commendation_score:,}) 與進度指標符合十萬擊殺正常分佈 (0/{t3_max:.0f})"
                t3_desc = "高擊殺特工之各項遊戲內容探索進度均衡。"

        tracks.append(
            TrackScore(
                track_id=3,
                name=t3_cfg.get("name", "帳號進度與功勳一致性"),
                score=t3_score,
                max_score=t3_max,
                indicator_value=t3_val_str,
                formula=t3_formula,
                description=t3_desc,
            )
        )

        # ==========================================
        # 軌道 4：真實 PvP 異常（滿分 20）
        # ==========================================
        t4_cfg = tracks_cfg.get("track4_real_pvp", {})
        t4_max = float(t4_cfg.get("max_score", 20.0))
        t4_score = 0.0

        if is_toxic_dz_filtered:
            # 毒性暗區過濾器啟用 -> 強制 0 分
            t4_val_str = "已過濾 (0 分)"
            t4_formula = "觸發 [TOXIC_DZ_PVE_FILTERED] 毒性暗區過濾器，強制歸零 (0/20)"
            t4_desc = "偵測為毒性暗區 NPC 擊殺機制誤判，豁免 PvP 異常判定。"
        elif player.conflict_xp > 0 or player.rogue_kills >= 20:
            rogue_hours = player.rogue_playtime_hours
            min_rogue_h = float(t4_cfg.get("min_rogue_playtime_hours", 0.2))
            if rogue_hours >= min_rogue_h and player.rogue_kills > 0:
                rkph = player.rogue_kills / rogue_hours
                t4_val_str = f"{rkph:.1f} 叛變殺/小時"
                tiers = t4_cfg.get("tiers", [])
                for tier in tiers:
                    if rkph > tier.get("min_rogue_kills_per_hour", 0.0):
                        t4_score = float(tier.get("score", 0.0))
                        break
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
            t4_formula = "無衝突戰經驗且叛變擊殺未達 20 殺門檻，不計分 (0/20)"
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
        # 綜合總分、每小時爆頭紅線規則與風險分級判定
        # ==========================================
        total_score = sum(t.score for t in tracks)

        rate_cfg = self._weights.get("rate_detectors", {})
        hs_rule_note = ""
        is_cheater_redline = False
        if rate_cfg.get("enabled", True) and player.total_playtime_hours >= float(rate_cfg.get("min_playtime_hours", 20.0)):
            hs_cfg = rate_cfg.get("headshots_per_hour", {})
            hs_suspect_min = float(hs_cfg.get("suspect_min", 700.0))
            hs_suspect_score = float(hs_cfg.get("suspect_score", 35.0))
            hs_cheater_min = float(hs_cfg.get("cheater_min", 1000.0))
            hs_cheater_floor = float(hs_cfg.get("cheater_floor_score", 85.0))
            hs_ph = player.headshots_per_hour

            if hs_ph >= hs_cheater_min:
                is_cheater_redline = True
                total_score = max(total_score, hs_cheater_floor)
                hs_rule_note = f" ｜ 觸發作弊紅線 ({hs_ph:.1f}/hr >= {hs_cheater_min:.0f}/hr, 下限 {hs_cheater_floor:.0f}分)"
                filter_tags.append(
                    FilterTag(
                        flag=FilterFlag.HEADSHOT_RATE_CHEATER,
                        title="作弊者硬紅線判定（每小時爆頭超標）",
                        description=(
                            f"特工每小時爆頭次數達 {hs_ph:,.1f} 次/小時（超過 {hs_cheater_min:,.0f}/hr 紅線標準），"
                            f"系統直接將風險分數下限拉至 {hs_cheater_floor:.0f} 分以上並判定為高風險作弊者 (HIGH_RISK)。"
                        ),
                        color="red",
                        badge_text="[CHEATER_RULE] 每小時爆頭次數 >= 1,000/hr，觸發作弊者紅線標準",
                    )
                )
            elif hs_ph >= hs_suspect_min:
                total_score += hs_suspect_score
                hs_rule_note = f" ｜ 時均爆頭嫌疑 ({hs_ph:.1f}/hr, +{hs_suspect_score:.0f}分)"
                filter_tags.append(
                    FilterTag(
                        flag=FilterFlag.HEADSHOT_RATE_SUSPECT,
                        title="每小時爆頭數偏高嫌疑（700–999/hr）",
                        description=(
                            f"特工每小時爆頭次數為 {hs_ph:,.1f} 次/小時（介於 {hs_suspect_min:.0f}–999/hr），"
                            f"加計 {hs_suspect_score:.0f} 分並標記為建議人工複核。"
                        ),
                        color="yellow",
                        badge_text="[SUSPECT] 每小時爆頭數偏高（700–999/hr），可能受舊版 T10 戰鬥升級或 Y8S4 新 T4 戰鬥升級影響，建議人工複核",
                    )
                )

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
            f"(軌道1: {tracks[0].score:.0f}/35, 軌道2: {tracks[1].score:.0f}/25, "
            f"軌道3: {tracks[2].score:.0f}/20, 軌道4: {tracks[3].score:.0f}/20{hs_rule_note})"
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
