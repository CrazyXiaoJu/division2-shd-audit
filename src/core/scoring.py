"""
《全境封鎖 2》特工數據稽核評分引擎 (Scoring Engine)
客觀四軌道架構（總分上限 100 分，各軌道權重與門檻以 config/weights.yaml 為準，現行 v2.1）：
- 前置防誤判過濾器：毒性暗區 PvE、資料完整性（爆頭擊殺倒掛）、技能命中膨脹、掛機刷怪
- 軌道 1（上限 45 分＋硬紅線）：每小時爆頭數（600 分水嶺）與爆頭表現
- 軌道 2（上限 20 分）：異常經驗值獲取速率（開放世界 XP/hr 與戰隊 XP/hr 取較高分）
- 軌道 3（上限 30 分）：擊殺與產出效率（NPC 擊殺速率、拾取比、懸賞速率）
- 軌道 4（上限 10 分）：真實 PvP 異常（排除毒性暗區誤記）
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


def _format_zh_xp(xp: float) -> str:
    """將經驗值格式化為繁中易讀單位（億 / 萬 / 精確數值）"""
    if xp >= 100_000_000:
        return f"{xp / 100_000_000:.2f}億 XP"
    if xp >= 10_000:
        return f"{xp / 10_000:.1f}萬 XP"
    return f"{xp:,.0f} XP"


SHD_XP_PER_LEVEL = 700_000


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

    def get_raw_yaml(self) -> str:
        """讀取 config/weights.yaml 原文（保留註解），檔案不存在時以記憶體設定序列化回傳"""
        p = Path(self.config_path)
        if not p.is_absolute():
            base_dir = Path(__file__).resolve().parent.parent.parent
            candidate = base_dir / self.config_path
            if candidate.exists():
                p = candidate
        if p.exists():
            try:
                content = p.read_text(encoding="utf-8")
                if content.strip():
                    return content
            except Exception:
                pass
        return yaml.safe_dump(self._weights, allow_unicode=True, sort_keys=False)

    def validate_weights(self, new_weights: Dict[str, Any]) -> None:
        """驗證權重結構、巢狀型別與數值範圍，並以合成樣本在記憶體中試算一次。"""
        import copy
        import math

        if not isinstance(new_weights, dict):
            raise ValueError("YAML 結構必須為頂層字典物件！")

        required_sections = ("tracks", "filters", "risk_levels", "rate_detectors", "low_playtime_protection")
        for section in required_sections:
            if section in new_weights and not isinstance(new_weights[section], dict):
                raise ValueError(f"{section} 必須為字典物件")

        def _check_node(node: Any, path: str) -> None:
            if node is None:
                raise ValueError(f"設定欄位不可為 null: {path}")
            if isinstance(node, bool):
                return
            if isinstance(node, (int, float)):
                if not math.isfinite(float(node)):
                    raise ValueError(f"設定數值必須為有限數: {path}")
                return
            if isinstance(node, str):
                return
            if isinstance(node, dict):
                for k, v in node.items():
                    _check_node(v, f"{path}.{k}")
                return
            if isinstance(node, list):
                for idx, item in enumerate(node):
                    _check_node(item, f"{path}[{idx}]")
                return
            raise ValueError(f"不支援的設定型別: {path}")

        for section in required_sections:
            if section in new_weights:
                _check_node(new_weights[section], section)

        tracks = new_weights.get("tracks")
        if isinstance(tracks, dict):
            t1 = tracks.get("track1_headshot_and_hits")
            if t1 is not None and not isinstance(t1, dict):
                raise ValueError("tracks.track1_headshot_and_hits 必須為字典物件")
            if isinstance(t1, dict):
                for sub_key in ("headshots_per_hour", "hard_overrides"):
                    if sub_key in t1 and not isinstance(t1[sub_key], dict):
                        raise ValueError(f"tracks.track1_headshot_and_hits.{sub_key} 必須為字典物件")

        # 試算樣本未必會進入每個評分分支，逐項檢查所有級距。
        def _number(value: Any, path: str) -> float:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{path} 必須為數值")
            return float(value)

        for track, field, minimum in (
            ("track2_xp_rate", "open_world_xp_per_hour_tiers", "min_xp_per_hour"),
            ("track2_xp_rate", "clan_xp_per_hour_tiers", "min_xp_per_hour"),
            ("track3_kill_and_loot_efficiency", "npc_kills_per_hour_tiers", "min_kills_per_hour"),
            ("track4_real_pvp", "tiers", "min_rogue_kills_per_hour"),
        ):
            section = new_weights.get("tracks", {}).get(track, {})
            if not isinstance(section, dict):
                raise ValueError(f"tracks.{track} 必須為字典物件")
            tiers = section.get(field, [])
            if not isinstance(tiers, list):
                raise ValueError(f"tracks.{track}.{field} 必須為清單")
            previous = math.inf
            for index, tier in enumerate(tiers):
                path = f"tracks.{track}.{field}[{index}]"
                if not isinstance(tier, dict):
                    raise ValueError(f"{path} 必須為字典物件")
                threshold = _number(tier.get(minimum), f"{path}.{minimum}")
                score = _number(tier.get("score"), f"{path}.score")
                if threshold < 0 or score < 0:
                    raise ValueError(f"{path} 門檻與分數不可為負數")
                if threshold >= previous:
                    raise ValueError(f"{path} 門檻須由大到小排列且不可重複")
                previous = threshold

        risk = new_weights.get("risk_levels", {})
        clean = _number(risk.get("clean_lt", 25.0), "risk_levels.clean_lt")
        watch = _number(risk.get("watchlist_lt", 45.0), "risk_levels.watchlist_lt")
        suspect = _number(risk.get("suspicious_lt", 65.0), "risk_levels.suspicious_lt")
        if not 0 <= clean < watch < suspect <= 100:
            raise ValueError("風險門檻須在 0 至 100 之間，並按正常、觀察、可疑的次序遞增")

        from src.models import Platform

        trial = copy.copy(self)
        trial._weights = copy.deepcopy(new_weights)
        sample_clean = PlayerStats(
            username="DryRunClean",
            profile_id="00000000-0000-0000-0000-000000000001",
            platform=Platform.UPLAY,
            total_playtime_hours=100.0,
            pve_playtime_hours=100.0,
            npc_kills=5000,
            headshot_hits=10000,
            weapon_hits=100000,
            xp_ow=10_000_000,
        )
        sample_high = PlayerStats(
            username="DryRunHigh",
            profile_id="00000000-0000-0000-0000-000000000002",
            platform=Platform.UPLAY,
            total_playtime_hours=100.0,
            pve_playtime_hours=100.0,
            npc_kills=50000,
            headshot_hits=170000,
            weapon_hits=400000,
            xp_ow=800_000_000,
        )
        try:
            trial.score_player(sample_clean)
            trial.score_player(sample_high)
        except Exception as exc:
            raise ValueError(f"權重設定試算失敗: {exc}") from exc

    def update_weights(self, new_weights: Dict[str, Any]) -> None:
        """驗證、試算並以原子寫入更新 weights.yaml 儲存設定"""
        import os

        self.validate_weights(new_weights)
        p = Path(self.config_path)
        if not p.is_absolute():
            base_dir = Path(__file__).resolve().parent.parent.parent
            p = base_dir / self.config_path

        p.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = p.with_name(f".{p.name}.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(new_weights, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp_path, p)
        self._weights = new_weights

    def _get_fallback_weights(self) -> Dict[str, Any]:
        """預設備用 SHD-Audit v2.1 客觀四軌道權重結構"""
        return {
            "version": "2.1",
            "low_playtime_protection": {
                "enabled": True,
                "tier1_exempt_hours": 10.0,
                "tier2_watchlist_hours": 30.0,
            },
            "filters": {
                "toxic_dz_pve": {
                    "enabled": True,
                    "max_conflict_level": 0,
                    "max_pvp_xp": 0,
                    "max_rogue_kills": 5,
                },
                "data_integrity": {
                    "enabled": True,
                    "hsk_to_total_ratio_threshold": 1.0,
                },
                "skill_hit_inflation": {
                    "enabled": True,
                    "max_true_hs_rate": 1.5,
                    "min_bs_to_hs_ratio": 100.0,
                },
                "afk_kill_farm": {
                    "enabled": True,
                    "min_kills_per_hour": 1000.0,
                    "max_loot_to_kill_ratio": 0.05,
                    "max_true_hs_rate": 2.0,
                    "floor_score": 50.0,
                },
            },
            "tracks": {
                "track1_headshot_and_hits": {
                    "name": "每小時爆頭數與爆頭表現",
                    "max_score": 45.0,
                    "min_playtime_hours": 10.0,
                    "min_weapon_hits": 10000,
                    "headshots_per_hour": {
                        "normal_max": 599.99,
                        "tier_600_min": 600.0,
                        "tier_600_score": 10.0,
                        "tier_700_min": 700.0,
                        "tier_700_score": 20.0,
                        "tier_1000_min": 1000.0,
                        "tier_1000_score": 35.0,
                        "tier_1300_min": 1300.0,
                        "tier_1300_score": 45.0,
                    },
                    "hard_overrides": {
                        "floor_score": 85.0,
                        "rule1_hs_per_hour_min": 1600.0,
                        "rule2_hs_per_hour_min": 1000.0,
                        "rule2_true_hs_rate_min": 30.0,
                        "rule2_bs_to_hs_ratio_max": 2.0,
                        "rule3_hs_per_hour_min": 1300.0,
                        "rule3_other_tracks_min": 8.0,
                    },
                },
                "track2_xp_rate": {
                    "name": "異常經驗值獲取速率",
                    "max_score": 20.0,
                    "min_playtime_hours": 10.0,
                    "open_world_xp_per_hour_tiers": [
                        {"min_xp_per_hour": 7000000.0, "score": 20.0},
                        {"min_xp_per_hour": 4000000.0, "score": 15.0},
                        {"min_xp_per_hour": 2000000.0, "score": 8.0},
                        {"min_xp_per_hour": 0.0, "score": 0.0},
                    ],
                    "clan_xp_per_hour_tiers": [
                        {"min_xp_per_hour": 25000000.0, "score": 20.0},
                        {"min_xp_per_hour": 10000000.0, "score": 10.0},
                        {"min_xp_per_hour": 0.0, "score": 0.0},
                    ],
                },
                "track3_kill_and_loot_efficiency": {
                    "name": "擊殺與產出效率",
                    "max_score": 30.0,
                    "min_playtime_hours": 10.0,
                    "npc_kills_per_hour_tiers": [
                        {"min_kills_per_hour": 1000.0, "score": 20.0},
                        {"min_kills_per_hour": 500.0, "score": 10.0},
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
                    "min_dz_playtime_hours": 0.2,
                    "tiers": [
                        {"min_rogue_kills_per_hour": 50.0, "score": 10.0},
                        {"min_rogue_kills_per_hour": 30.0, "score": 7.0},
                        {"min_rogue_kills_per_hour": 15.0, "score": 4.0},
                        {"min_rogue_kills_per_hour": 0.0, "score": 0.0},
                    ],
                },
            },
            "risk_levels": {
                "clean_lt": 25.0,
                "watchlist_lt": 45.0,
                "suspicious_lt": 65.0,
                "high_risk_min": 65.0,
            },
            "rate_detectors": {
                "enabled": True,
                "min_playtime_hours": 10.0,
                "headshots_per_hour": {
                    "normal_max": 599.99,
                    "borderline_min": 600.0,
                    "suspect_min": 700.0,
                    "high_min": 1000.0,
                    "extreme_min": 1300.0,
                    "redline_min": 1600.0,
                },
                "xp_per_hour": {"warn": 2000000.0, "critical": 7000000.0},
                "daily_kills_warn": 5000,
            },
        }

    def _resolve_low_playtime_tier(self, playtime_hours: float) -> Tuple[bool, bool, float, float]:
        """
        解析兩階低時數保護狀態：
        - 第一階 (< 10h): 完全豁免風險評分
        - 第二階 (10 <= hours < 30h): 指標照常計算顯示，但停用紅線並將風險上限壓在 WATCHLIST
        :return: (is_tier1_exempt, is_tier2_watchlist, tier1_hours, tier2_hours)
        """
        cfg = self._weights.get("low_playtime_protection", {})
        enabled = bool(cfg.get("enabled", True))
        tier1_h = float(cfg.get("tier1_exempt_hours", 10.0))
        tier2_h = float(cfg.get("tier2_watchlist_hours", 30.0))
        if not enabled:
            return False, False, tier1_h, tier2_h
        h = float(playtime_hours or 0.0)
        if h < tier1_h:
            return True, False, tier1_h, tier2_h
        if h < tier2_h:
            return False, True, tier1_h, tier2_h
        return False, False, tier1_h, tier2_h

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
        # 放寬條件：只要 Conflict Level == 0、PVP XP == 0 且 Rogue Kills <= 5，即判定為 PvE 毒性暗區並強制將判斷依據 4 歸零
        if toxic_cfg.get("enabled", True):
            conflict_lvl = getattr(player, "conflict_level", player.conflict_rank)
            pvp_xp = player.conflict_xp
            rogue_kills = player.rogue_kills
            pvp_kills = player.pvp_kills

            max_conflict = toxic_cfg.get("max_conflict_level", 0)
            max_xp = toxic_cfg.get("max_pvp_xp", 0)
            max_rogue = toxic_cfg.get("max_rogue_kills", 5)

            if conflict_lvl <= max_conflict and pvp_xp <= max_xp and rogue_kills <= max_rogue and pvp_kills > 0:
                is_toxic_dz_filtered = True
                tags.append(
                    FilterTag(
                        flag=FilterFlag.TOXIC_DZ_PVE_FILTERED,
                        title="毒性暗區 PvE 擊殺特徵排除",
                        description=(
                            f"偵測到衝突戰等級為 {conflict_lvl}、PvP 經驗為 {pvp_xp:,} 且叛變擊殺僅 {rogue_kills}，"
                            "判定屬 PvE 毒性暗區 NPC 擊殺誤記，已強制將判斷依據 4 歸零。"
                        ),
                        color="blue",
                        badge_text="[毒性暗區過濾] 偵測到 PvE 毒性暗區特徵，已排除判斷依據 4 加權",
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
        執行時均作戰速率偵測（每小時爆頭數與每小時開放世界經驗值；DAILY_KILLS_SPIKE 已下線）
        """
        cfg = self._weights.get("rate_detectors", {})
        if not cfg.get("enabled", True):
            return []

        alerts: List[Dict[str, Any]] = []
        min_hours = float(cfg.get("min_playtime_hours", 10.0))
        is_tier1_exempt, is_tier2_watchlist, _, _ = self._resolve_low_playtime_tier(player.total_playtime_hours)

        if is_tier1_exempt:
            return alerts

        if player.total_playtime_hours < min_hours:
            return alerts

        # 1. 每小時爆頭次數偵測 (<600 正常 / 600-699 +10 / 700-999 +20 / 1000-1299 +35 / >=1300 +45 / >=1600 紅線)
        hs_cfg = cfg.get("headshots_per_hour", {})
        hs_borderline = float(hs_cfg.get("borderline_min", 600.0))
        hs_suspect = float(hs_cfg.get("suspect_min", 700.0))
        hs_high = float(hs_cfg.get("high_min", 1000.0))
        hs_extreme = float(hs_cfg.get("extreme_min", 1300.0))
        hs_redline = float(hs_cfg.get("redline_min", 1600.0))
        hs_ph = player.headshots_per_hour

        if hs_ph >= hs_redline:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_CHEATER",
                "title": "[紅線警告] 每小時爆頭次數達1,600+硬紅線",
                "level": "CRITICAL",
                "value": f"{hs_ph:,.1f}次/小時",
                "threshold": f">= {hs_redline:,.0f}次/小時",
                "formula": f"爆頭次數({player.headshot_hits:,}) / 總時數({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f}次/小時",
                "description": (
                    f"每小時爆頭次數達{hs_ph:,.1f}次/小時（>={hs_redline:,.0f}/hr），"
                    "直接判為高風險（至少85分），電工或氧化劑流派也不放行"
                ),
            })
        elif hs_ph >= hs_extreme:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_CHEATER",
                "title": f"[高度異常] 每小時爆頭達{hs_ph:,.1f}次/小時（>=1,300/hr，+45分）",
                "level": "WARNING",
                "value": f"{hs_ph:,.1f}次/小時",
                "threshold": f">= {hs_extreme:,.0f}次/小時",
                "formula": f"爆頭次數({player.headshot_hits:,}) / 總時數({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f}次/小時 (+45分)",
                "description": "每小時爆頭速率極高，若其餘三項指標合計達8分以上且未觸發電工保護，將直接判為高風險",
            })
        elif hs_ph >= hs_high:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_SUSPECT",
                "title": f"[數據偏高] 每小時爆頭達{hs_ph:,.1f}次/小時（1,000–1,299/hr，+35分）",
                "level": "WARNING",
                "value": f"{hs_ph:,.1f}次/小時",
                "threshold": f"{hs_high:,.0f}–1,299次/小時",
                "formula": f"爆頭次數({player.headshot_hits:,}) / 總時數({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f}次/小時 (+35分)",
                "description": "每小時爆頭速率達1,000–1,299/hr；若同時具備極端爆頭率(>=30%)或身體/爆頭比過低(<2.0)將直接判為高風險",
            })
        elif hs_ph >= hs_suspect:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_SUSPECT",
                "title": f"[速率偏高] 每小時爆頭達{hs_ph:,.1f}次/小時（700–999/hr，+20分）",
                "level": "INFO",
                "value": f"{hs_ph:,.1f}次/小時",
                "threshold": f"{hs_suspect:,.0f}–999次/小時",
                "formula": f"爆頭次數({player.headshot_hits:,}) / 總時數({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f}次/小時 (+20分)",
                "description": "單項數據偏高（700–999/hr），高手或高難度戰鬥玩家常見",
            })
        elif hs_ph >= hs_borderline:
            alerts.append({
                "code": "HEADSHOTS_PER_HOUR_BORDERLINE",
                "title": "每小時爆頭次數輕度偏高（600–699/hr）",
                "level": "INFO",
                "value": f"{hs_ph:,.1f}次/小時",
                "threshold": f">= {hs_borderline:,.0f}次/小時",
                "formula": f"爆頭次數({player.headshot_hits:,}) / 總時數({player.total_playtime_hours:,.1f}h) = {hs_ph:,.1f}次/小時 (+10分)",
                "description": "略高於一般基準（<600/hr），單項不足以構成異常",
            })

        # 2. 每小時開放世界經驗值異常偵測（註：每小時總命中僅供純展示參考，不觸發警報或加分）
        xp_cfg = cfg.get("xp_per_hour", {})
        xp_warn = float(xp_cfg.get("warn", 2000000.0))
        xp_crit = float(xp_cfg.get("critical", 7000000.0))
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

    def _detect_ratio_data_anomalies(self, player: PlayerStats) -> List[str]:
        """
        偵測 Ubisoft API 上游漏欄位或數值倒掛等壞資料原因。
        只要命中任一條件，評分引擎將自動跳過比率型規則（如爆頭率／身爆比），避免誤判成純自瞄。
        """
        reasons: List[str] = []
        if float(player.total_playtime_hours or 0.0) <= 0.0:
            reasons.append("time_played_non_positive")
        weapon_hits = int(player.weapon_hits or 0)
        headshot_hits = int(player.headshot_hits or 0)
        if weapon_hits <= 0:
            reasons.append("weapon_hits_non_positive")
        if headshot_hits > weapon_hits:
            reasons.append("headshots_gt_weapon_hits")
        return reasons

    def _check_skill_hit_inflation(self, player: PlayerStats, ratio_rules_skipped: bool = False) -> bool:
        """
        判斷是否觸發 SKILL_HIT_INFLATION（電工／氧化劑命中膨脹特徵）：
        true_hs_rate < 1.5 且 bs_to_hs_ratio > 100.0
        """
        if ratio_rules_skipped:
            return False
        cfg = self._weights.get("filters", {}).get("skill_hit_inflation", {})
        if not cfg.get("enabled", True):
            return False
        max_hs_rate = float(cfg.get("max_true_hs_rate", 1.5))
        min_bs_hs = float(cfg.get("min_bs_to_hs_ratio", 100.0))
        return player.real_hs_hit_rate < max_hs_rate and player.bs_to_hs_ratio > min_bs_hs

    def _check_afk_kill_farm(
        self,
        player: PlayerStats,
        ratio_rules_skipped: bool = False,
    ) -> Tuple[bool, Optional[float]]:
        """
        判斷是否觸發 AFK_KILL_FARM：
        kills_per_hour >= 1000.0 且 loot_to_kill_ratio < 0.05 (5.0%) 且 true_hs_rate < 2.0
        """
        if ratio_rules_skipped:
            return False, None
        cfg = self._weights.get("filters", {}).get("afk_kill_farm", {})
        if not cfg.get("enabled", True):
            return False, None
        if player.npc_kills <= 0 or player.items_looted is None or player.items_looted < 0:
            return False, None
        loot_ratio = float(player.items_looted) / float(player.npc_kills)
        min_kph = float(cfg.get("min_kills_per_hour", 1000.0))
        max_loot = float(cfg.get("max_loot_to_kill_ratio", 0.05))
        max_hs = float(cfg.get("max_true_hs_rate", 2.0))
        triggered = (
            player.kills_per_hour >= min_kph
            and loot_ratio < max_loot
            and player.real_hs_hit_rate < max_hs
        )
        return triggered, loot_ratio

    def _score_track1_headshots(
        self,
        player: PlayerStats,
        t1_cfg: Dict[str, Any],
        ratio_rules_skipped: bool,
        data_anomaly_reasons: List[str],
    ) -> TrackScore:
        """軌道 1：每小時爆頭數階梯（v2.1：最高 45 分，不疊加 true_hs_rate 加分）"""
        t1_max = float(t1_cfg.get("max_score", 45.0))
        t1_min_hours = float(t1_cfg.get("min_playtime_hours", 10.0))
        hs_cfg = t1_cfg.get("headshots_per_hour", {})
        t_600_min = float(hs_cfg.get("tier_600_min", 600.0))
        t_600_pts = float(hs_cfg.get("tier_600_score", 10.0))
        t_700_min = float(hs_cfg.get("tier_700_min", 700.0))
        t_700_pts = float(hs_cfg.get("tier_700_score", 20.0))
        t_1000_min = float(hs_cfg.get("tier_1000_min", 1000.0))
        t_1000_pts = float(hs_cfg.get("tier_1000_score", 35.0))
        t_1300_min = float(hs_cfg.get("tier_1300_min", 1300.0))
        t_1300_pts = float(hs_cfg.get("tier_1300_score", 45.0))

        t1_score = 0.0
        t1_parts: List[str] = []
        hs_ph = player.headshots_per_hour

        if player.total_playtime_hours >= t1_min_hours:
            if hs_ph >= t_1300_min:
                t1_score = t_1300_pts
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (>= 1,300 +{t_1300_pts:.0f}分)")
            elif hs_ph >= t_1000_min:
                t1_score = t_1000_pts
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (1,000–1,299 +{t_1000_pts:.0f}分)")
            elif hs_ph >= t_700_min:
                t1_score = t_700_pts
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (700–999 +{t_700_pts:.0f}分)")
            elif hs_ph >= t_600_min:
                t1_score = t_600_pts
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (600–699 +{t_600_pts:.0f}分)")
            else:
                t1_parts.append(f"時均爆頭 {hs_ph:,.1f}/hr (< 600 正常)")
        else:
            t1_parts.append(f"時數 {player.total_playtime_hours:.1f}h 未滿 {t1_min_hours:.0f}h（時均爆頭不計分）")

        if ratio_rules_skipped:
            t1_parts.append(
                f"上游資料異常（{', '.join(data_anomaly_reasons)}），已自動跳過爆頭率／身爆比等比率型規則"
            )
            t1_val_str = f"{hs_ph:,.1f} 爆頭/h ｜ N/A（資料異常）"
        else:
            t1_parts.append(f"真實爆頭率 {player.real_hs_hit_rate:.2f}%（僅參與硬覆寫與膨脹過濾，不重複疊分）")
            t1_val_str = f"{hs_ph:,.1f} 爆頭/h ｜ {player.real_hs_hit_rate:.1f}%"
        t1_score = min(t1_score, t1_max)
        t1_formula = "；".join(t1_parts) + f"（判斷依據 1 得分: {t1_score:.0f}/{t1_max:.0f}）"
        t1_desc = (
            "以 600/700/1,000/1,300 HS/h 四階計算分數（0/10/20/35/45）；真實爆頭率用於硬覆寫與電工命中膨脹判定。"
        )
        return TrackScore(
            track_id=1,
            name=t1_cfg.get("name", "每小時爆頭數與爆頭表現"),
            score=t1_score,
            max_score=t1_max,
            indicator_value=t1_val_str,
            formula=t1_formula,
            description=t1_desc,
        )

    def _score_track2_xp(
        self,
        player: PlayerStats,
        t2_cfg: Dict[str, Any],
        is_tier1_exempt: bool,
        filter_tags: List[FilterTag],
    ) -> Tuple[TrackScore, bool]:
        """軌道 2：異常經驗值獲取速率（滿分 20 分，需 >= 10h；含長期極端異常高風險覆寫）"""
        t2_max = float(t2_cfg.get("max_score", 20.0))
        t2_min_hours = float(t2_cfg.get("min_playtime_hours", 10.0))
        t2_score = 0.0

        pve_hours = round(
            player.pve_playtime_hours
            if player.pve_playtime_hours > 0
            else max(0.0, float(player.total_playtime_hours) - float(player.dz_playtime_hours)),
            1,
        )
        ow_xp = int(player.xp_ow or 0)
        clan_xp = int(player.clan_xp or 0)
        ow_shd_equiv = round(ow_xp / SHD_XP_PER_LEVEL) if ow_xp > 0 else 0
        clan_shd_equiv = round(clan_xp / SHD_XP_PER_LEVEL) if clan_xp > 0 else 0
        ow_xp_ph = player.xp_per_hour
        clan_xp_ph = player.clan_xp_per_hour
        higher_xp_ph = max(ow_xp_ph, clan_xp_ph)
        is_clan_higher = clan_xp_ph > ow_xp_ph
        higher_xp = clan_xp if is_clan_higher else ow_xp
        higher_shd_equiv = clan_shd_equiv if is_clan_higher else ow_shd_equiv
        xp_per_kill = (higher_xp / player.npc_kills) if player.npc_kills > 0 else None

        is_extreme_xp_override = False

        if player.total_playtime_hours < t2_min_hours:
            t2_val_str = f"{player.total_playtime_hours:.1f}h"
            t2_formula = f"總遊玩時間 ({player.total_playtime_hours:.1f}h) 未滿 {t2_min_hours:.0f}h 門檻，不予計分 (0/{t2_max:.0f})"
            t2_desc = "全帳號時數均速，已考量多倍經驗活動波動；功勳僅顯示不計分。"
        else:
            ow_score = 0.0
            for tier in t2_cfg.get(
                "open_world_xp_per_hour_tiers",
                [
                    {"min_xp_per_hour": 7000000.0, "score": 20.0},
                    {"min_xp_per_hour": 4000000.0, "score": 15.0},
                    {"min_xp_per_hour": 2000000.0, "score": 8.0},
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
                    {"min_xp_per_hour": 25000000.0, "score": 20.0},
                    {"min_xp_per_hour": 10000000.0, "score": 10.0},
                    {"min_xp_per_hour": 0.0, "score": 0.0},
                ],
            ):
                if clan_xp_ph >= float(tier.get("min_xp_per_hour", 0.0)):
                    clan_score = float(tier.get("score", 0.0))
                    break

            t2_score = min(max(ow_score, clan_score), t2_max)
            t2_val_str = (
                f"戰隊 {clan_xp_ph:,.0f} XP/h" if is_clan_higher and clan_score > ow_score
                else f"開放世界 {ow_xp_ph:,.0f} XP/h"
            )
            t2_formula = (
                f"正常基準：開放世界 < 2,000,000 XP/h ｜ 戰隊 < 10,000,000 XP/h；"
                f"實測：開放世界 {ow_xp_ph:,.0f} XP/h ({ow_score:.0f}分) ｜ "
                f"戰隊 {clan_xp_ph:,.0f} XP/h ({clan_score:.0f}分)，取較高分: {t2_score:.0f}/{t2_max:.0f}"
            )
            if t2_score > 0:
                loot_ctx = (
                    f"、撿取 {player.items_looted:,} 件（{player.items_looted_per_hour:,.1f}/h）"
                    if player.items_looted is not None
                    else ""
                )
                t2_formula += (
                    f"；行為脈絡：總 PvE {pve_hours:.1f}h、時均 NPC 擊殺 {player.kills_per_hour:,.1f}/h、"
                    f"時均命中 {player.hits_per_hour:,.0f}/h{loot_ctx}"
                )

            t2_desc = "全帳號時數均速，已考量多倍經驗活動波動（1 SHD 等級 = 70萬 XP）；功勳僅顯示不計分。"
            if clan_xp == 0:
                t2_desc += "\n無戰隊經驗紀錄，高峰大廈與部分獨立副本經驗無法由外部 API 觀測。"

            # 長期極端經驗異常高風險覆寫規則（Rule 4：僅受 <10h 豁免，不受 10–30h 上限覆蓋）
            if (
                not is_tier1_exempt
                and pve_hours >= 50.0
                and higher_xp_ph >= 12_000_000.0
                and (player.kills_per_hour < 30.0 or (xp_per_kill is not None and xp_per_kill >= 250_000.0))
            ):
                is_extreme_xp_override = True
                xp_src_label = "戰隊累計" if is_clan_higher else "累計"
                xp_fmt = _format_zh_xp(higher_xp)
                xp_kill_str = (
                    f"平均約{_format_zh_xp(xp_per_kill).replace(' XP', '')} XP/擊殺"
                    if xp_per_kill is not None
                    else "無 NPC 擊殺紀錄"
                )
                loot_badge_str = (
                    f"、撿取 {player.items_looted:,}件（{player.items_looted_per_hour:.1f}/h）"
                    if player.items_looted is not None
                    else ""
                )
                extreme_badge = (
                    f"[極端經驗異常] PvE {pve_hours:.1f}h {xp_src_label}{xp_fmt}"
                    f"（約{higher_shd_equiv:,}等 SHD，均 {higher_xp_ph / 1_000_000:.2f}M XP/h，{xp_kill_str}），"
                    f"但時均擊殺僅 {player.kills_per_hour:.1f}/h、時均命中 {player.hits_per_hour:,.0f}/h{loot_badge_str}"
                    " — 已遠超官方 SHD 加倍活動1,000等（7億 XP）上限所能解釋的長期極限，疑似 XP 漏洞／異常帶刷車隊／腳本掛機"
                )
                filter_tags.append(
                    FilterTag(
                        flag=FilterFlag.EXTREME_XP_ANOMALY,
                        title="極端經驗異常（高風險覆寫）",
                        description=(
                            f"同時符合長期遊玩（PvE {pve_hours:.1f}h ≥ 50h）、極高經驗速率"
                            f"（{higher_xp_ph:,.0f} XP/h ≥ 12,000,000 XP/h）與戰鬥參與嚴重失衡"
                            f"（時均擊殺 {player.kills_per_hour:.1f}/h 或單殺經驗過高），"
                            "依規則無視依據 2 原本 20 分權重上限，直接列為高風險。"
                        ),
                        color="red",
                        badge_text=extreme_badge,
                    )
                )

        t2_meta = {
            "pve_hours": pve_hours,
            "ow_xp": ow_xp,
            "ow_shd_equiv": ow_shd_equiv,
            "ow_xp_ph": round(ow_xp_ph, 1),
            "clan_xp": clan_xp,
            "clan_shd_equiv": clan_shd_equiv,
            "clan_xp_ph": round(clan_xp_ph, 1),
            "is_clan_higher": is_clan_higher,
            "higher_xp": higher_xp,
            "higher_shd_equiv": higher_shd_equiv,
            "higher_xp_ph": round(higher_xp_ph, 1),
            "npc_kills": player.npc_kills,
            "xp_per_kill": round(xp_per_kill, 1) if xp_per_kill is not None else None,
            "kills_per_hour": round(player.kills_per_hour, 1),
            "hits_per_hour": round(player.hits_per_hour, 1),
            "items_looted": player.items_looted,
            "items_looted_per_hour": round(player.items_looted_per_hour, 1),
            "no_clan_xp": clan_xp == 0,
            "is_extreme_xp_override": is_extreme_xp_override,
        }

        track = TrackScore(
            track_id=2,
            name=t2_cfg.get("name", "異常經驗值獲取速率"),
            score=t2_score,
            max_score=t2_max,
            indicator_value=t2_val_str,
            formula=t2_formula,
            description=t2_desc,
            meta=t2_meta,
        )
        return track, is_extreme_xp_override

    def _score_track3_kills_loot(self, player: PlayerStats, t3_cfg: Dict[str, Any]) -> TrackScore:
        """軌道 3：擊殺與產出效率（滿分 30 分，不含功勳）"""
        t3_max = float(t3_cfg.get("max_score", 30.0))
        t3_min_hours = float(t3_cfg.get("min_playtime_hours", 10.0))
        t3_score = 0.0
        t3_parts: List[str] = []

        # 3a. NPC 擊殺速率
        kph = player.kills_per_hour
        if player.total_playtime_hours >= t3_min_hours:
            kph_pts = 0.0
            for tier in t3_cfg.get(
                "npc_kills_per_hour_tiers",
                [
                    {"min_kills_per_hour": 1000.0, "score": 20.0},
                    {"min_kills_per_hour": 500.0, "score": 10.0},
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
        if player.npc_kills >= min_npc_loot and player.items_looted is not None and player.items_looted >= 0:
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

        return TrackScore(
            track_id=3,
            name=t3_cfg.get("name", "擊殺與產出效率"),
            score=t3_score,
            max_score=t3_max,
            indicator_value=t3_val_str,
            formula=t3_formula,
            description=t3_desc,
        )

    def _score_track4_pvp(
        self,
        player: PlayerStats,
        t4_cfg: Dict[str, Any],
        is_toxic_dz_filtered: bool,
    ) -> TrackScore:
        """判斷依據 4：真實 PvP 異常（滿分 10 分，分母為 Time played DZ）"""
        t4_max = float(t4_cfg.get("max_score", 10.0))
        t4_score = 0.0

        if is_toxic_dz_filtered:
            t4_val_str = "已過濾 (0 分)"
            t4_formula = f"觸發毒性暗區 PvE 過濾器，強制歸零 (0/{t4_max:.0f})"
            t4_desc = "偵測為 PvE 毒性暗區 NPC 擊殺誤記，豁免真實 PvP 異常判定。"
        elif player.conflict_xp > 0 or player.rogue_kills >= 20:
            dz_hours = player.dz_playtime_hours
            min_dz_h = float(t4_cfg.get("min_dz_playtime_hours", t4_cfg.get("min_rogue_playtime_hours", 0.2)))
            if dz_hours >= min_dz_h and player.rogue_kills > 0:
                rkph = player.rogue_kills / dz_hours
                t4_val_str = f"{rkph:.1f} 叛變殺/暗區h"
                for tier in t4_cfg.get("tiers", []):
                    if rkph > float(tier.get("min_rogue_kills_per_hour", 0.0)):
                        t4_score = float(tier.get("score", 0.0))
                        break
                t4_score = min(t4_score, t4_max)
                t4_formula = (
                    f"叛變擊殺 ({player.rogue_kills}) / 暗區時數 ({dz_hours:.2f}h) = "
                    f"{rkph:.1f} 殺/小時 (得分: {t4_score:.0f}/{t4_max:.0f})"
                )
                t4_desc = f"特工暗區期間平均叛變擊殺速率為 {rkph:.1f} 人/小時（分母：Time played DZ）。"
            else:
                t4_val_str = f"暗區時數 {dz_hours:.2f}h"
                t4_formula = f"暗區時數不足門檻 ({min_dz_h:.1f}h) 或叛變擊殺為 0，給予 0 分"
                t4_desc = "特工暗區樣本數過少，不具備足夠統計異常。"
        else:
            t4_val_str = "無 PvP 活躍"
            t4_formula = f"無 PvP 經驗且叛變擊殺未達 20 殺門檻，不計分 (0/{t4_max:.0f})"
            t4_desc = "特工未具備足夠 PvP 樣本，不納入真實 PvP 異常風險。"

        return TrackScore(
            track_id=4,
            name=t4_cfg.get("name", "真實 PvP 異常"),
            score=t4_score,
            max_score=t4_max,
            indicator_value=t4_val_str,
            formula=t4_formula,
            description=t4_desc,
        )

    def _apply_override_pipeline(
        self,
        player: PlayerStats,
        tracks: List[TrackScore],
        filter_tags: List[FilterTag],
        *,
        is_tier1_exempt: bool,
        is_tier2_watchlist: bool,
        tier1_h: float,
        tier2_h: float,
        is_skill_hit_inflation: bool,
        is_extreme_xp_override: bool,
        ratio_rules_skipped: bool,
        t1_cfg: Dict[str, Any],
    ) -> Tuple[float, str]:
        """執行低時數豁免、四項高風險硬覆寫、掛機刷怪起跳與 10–30h 新手期封頂管線"""
        risk_cfg = self._weights.get("risk_levels", {})
        watchlist_lt = float(risk_cfg.get("watchlist_lt", 45.0))

        ho_cfg = t1_cfg.get("hard_overrides", {})
        ho_floor = float(ho_cfg.get("floor_score", 85.0))
        r1_hs_min = float(ho_cfg.get("rule1_hs_per_hour_min", 1600.0))
        r2_hs_min = float(ho_cfg.get("rule2_hs_per_hour_min", 1000.0))
        r2_rate_min = float(ho_cfg.get("rule2_true_hs_rate_min", 30.0))
        r2_bs_hs_max = float(ho_cfg.get("rule2_bs_to_hs_ratio_max", 2.0))
        r3_hs_min = float(ho_cfg.get("rule3_hs_per_hour_min", 1300.0))
        r3_other_min = float(ho_cfg.get("rule3_other_tracks_min", 8.0))

        # Step 2: < 10h 低時數豁免
        if is_tier1_exempt:
            for trk in tracks:
                trk.score = 0.0
                trk.formula = (
                    f"總遊玩時數 {player.total_playtime_hours:.1f}h 未滿 {tier1_h:.0f}h（第一階完全豁免，樣本不足不計分）"
                )
            filter_tags.append(
                FilterTag(
                    flag=FilterFlag.LOW_PLAYTIME_EXEMPT,
                    title=f"低時數樣本不足（<{tier1_h:.0f}h 完全豁免）",
                    description=(
                        f"特工全帳號總遊玩時數僅 {player.total_playtime_hours:.1f} 小時（未滿 {tier1_h:.0f} 小時），"
                        "因時數過短與樣本極小，已完全豁免風險評分，不列入偏高或異常。"
                    ),
                    color="blue",
                    badge_text=f"[低時數豁免] 總時數 {player.total_playtime_hours:.1f}h < {tier1_h:.0f}h，樣本不足已完全豁免風險評分",
                )
            )
            return 0.0, f" ｜ 第一階低時數保護（<{tier1_h:.0f}h 完全豁免）"

        hs_ph = player.headshots_per_hour
        base_sum = sum(t.score for t in tracks)
        other_tracks_sum = tracks[1].score + tracks[2].score + tracks[3].score

        # Step 3: 四條 HIGH_RISK (85.0) 硬覆寫（嚴禁 weapon_hits_per_hour >= 50,000）
        rule1_hit = hs_ph >= r1_hs_min  # 不受 SKILL_HIT_INFLATION 豁免
        rule2_hit = (
            not ratio_rules_skipped
            and hs_ph >= r2_hs_min
            and (player.real_hs_hit_rate >= r2_rate_min or (player.headshot_hits > 0 and player.bs_to_hs_ratio < r2_bs_hs_max))
        )
        rule3_hit = (
            hs_ph >= r3_hs_min
            and other_tracks_sum >= r3_other_min
            and not is_skill_hit_inflation
        )
        rule4_hit = is_extreme_xp_override

        triggered_rules: List[str] = []
        if rule1_hit:
            triggered_rules.append(f"每小時爆頭{hs_ph:,.1f} >= {r1_hs_min:,.0f}硬紅線")
        if rule2_hit:
            triggered_rules.append(
                f"每小時爆頭{hs_ph:,.1f} >= {r2_hs_min:,.0f}且爆頭率或身爆比超標"
            )
        if rule3_hit:
            triggered_rules.append(
                f"每小時爆頭{hs_ph:,.1f} >= {r3_hs_min:,.0f}且其餘三項合計{other_tracks_sum:.1f} >= {r3_other_min:.0f}分"
            )
        if rule4_hit:
            triggered_rules.append("長期極端經驗異常")

        if rule1_hit or rule2_hit or rule3_hit:
            filter_tags.append(
                FilterTag(
                    flag=FilterFlag.HEADSHOT_RATE_CHEATER,
                    title="高風險條件觸發",
                    description="；".join(triggered_rules) + f"，風險分數至少{ho_floor:.0f}分",
                    color="red",
                    badge_text=f"[高風險紅線] {'；'.join(triggered_rules)}（至少{ho_floor:.0f}分）",
                )
            )

        # Step 5: 掛機刷怪起跳判定
        is_afk_farm, loot_ratio_val = self._check_afk_kill_farm(
            player, ratio_rules_skipped=ratio_rules_skipped
        )
        if is_afk_farm:
            afk_cfg = self._weights.get("filters", {}).get("afk_kill_farm", {})
            afk_floor = float(afk_cfg.get("floor_score", 50.0))
            loot_pct_str = f"{(loot_ratio_val or 0.0) * 100:.2f}%"
            filter_tags.append(
                FilterTag(
                    flag=FilterFlag.AFK_KILL_FARM,
                    title="掛機刷怪特徵",
                    description=(
                        f"NPC擊殺{player.kills_per_hour:,.1f}/h (>=1,000)、掉寶拾取率{loot_pct_str} (<5.0%)"
                        f"且爆頭率{player.real_hs_hit_rate:.2f}% (<2.0%)，分數至少從{afk_floor:.0f}分「數據異常」起跳"
                    ),
                    color="yellow",
                    badge_text=f"[掛機刷怪特徵] 擊殺{player.kills_per_hour:,.1f}/h、拾取率{loot_pct_str}、爆頭率{player.real_hs_hit_rate:.2f}%",
                )
            )

        has_hard_override = bool(triggered_rules)
        if has_hard_override:
            raw_score = max(base_sum, ho_floor)
            hs_rule_note = f" ｜ 觸發高風險條件({' / '.join(triggered_rules)}，至少{ho_floor:.0f}分)"
            if is_afk_farm:
                hs_rule_note += " ｜ 同時符合掛機刷怪特徵（維持高風險不降級）"
        elif is_afk_farm:
            afk_floor = float(self._weights.get("filters", {}).get("afk_kill_farm", {}).get("floor_score", 50.0))
            raw_score = max(base_sum, afk_floor)
            hs_rule_note = f" ｜ 觸發掛機刷怪起跳判定（至少{afk_floor:.0f}分數據異常）"
        elif is_tier2_watchlist:
            # Step 6: 10–30h 新手期封頂
            watchlist_cap = round(watchlist_lt - 0.1, 1)
            raw_score = min(base_sum, watchlist_cap)
            hs_rule_note = f" ｜ 新手期(10–30h)封頂（一般加總上限{watchlist_cap:.1f}分數據偏高）"
            filter_tags.append(
                FilterTag(
                    flag=FilterFlag.LOW_PLAYTIME_WATCHLIST,
                    title=f"新手期保護（{tier1_h:.0f}–{tier2_h:.0f}h）",
                    description=(
                        f"特工總遊玩時數為{player.total_playtime_hours:.1f}小時（{tier1_h:.0f}–{tier2_h:.0f}小時新手期），"
                        f"一般加總分數上限壓在{watchlist_cap:.1f}分（數據偏高），但直接判高風險或掛機起跳條件仍不受此上限影響"
                    ),
                    color="blue",
                    badge_text=(
                        f"[10–30h新手期保護] 時數{player.total_playtime_hours:.1f}h，"
                        f"一般加總上限壓在{watchlist_cap:.1f}分（數據偏高）"
                    ),
                )
            )
        else:
            raw_score = base_sum
            hs_rule_note = ""

        return round(min(max(raw_score, 0.0), 100.0), 1), hs_rule_note

    def _classify_risk_level(self, score: float) -> RiskLevel:
        """依風險分數對應至 RiskLevel 分級"""
        risk_cfg = self._weights.get("risk_levels", {})
        clean_lt = float(risk_cfg.get("clean_lt", 25.0))
        watchlist_lt = float(risk_cfg.get("watchlist_lt", 45.0))
        suspicious_lt = float(risk_cfg.get("suspicious_lt", 65.0))
        if score < clean_lt:
            return RiskLevel.CLEAN
        if score < watchlist_lt:
            return RiskLevel.WATCHLIST
        if score < suspicious_lt:
            return RiskLevel.SUSPICIOUS
        return RiskLevel.HIGH_RISK

    def score_player(self, player: PlayerStats, is_whitelisted: bool = False) -> ScoringResult:
        """
        執行 SHD-Audit v2.1 四軌道評分與 6 步鎖定管線優先順序：
        1. 前置過濾器、速率偵測、低時數與壞資料檢查
        2. 技能命中膨脹預檢（必須在 Rule 3 前求值）
        3. 四軌道獨立計分（軌道 1–4）
        4. 豁免 / 高風險硬覆寫 / 掛機刷怪 / 新手期封頂管線
        5. 風險分級與認證白名單覆寫（Step 1 最終顯示歸零）
        6. 組裝摘要與 ScoringResult
        """
        # 1. 前置過濾器、速率偵測與基礎環境判定
        filter_tags, is_toxic_dz_filtered = self.evaluate_filters(player)
        rate_alerts = self.evaluate_rate_detectors(player)
        is_tier1_exempt, is_tier2_watchlist, tier1_h, tier2_h = self._resolve_low_playtime_tier(
            player.total_playtime_hours
        )
        data_anomaly_reasons = self._detect_ratio_data_anomalies(player)
        ratio_rules_skipped = bool(data_anomaly_reasons)

        # 2. 預先計算 SKILL_HIT_INFLATION（必須在 Rule 3 前求值）
        is_skill_hit_inflation = self._check_skill_hit_inflation(
            player, ratio_rules_skipped=ratio_rules_skipped
        )
        if is_skill_hit_inflation:
            filter_tags.append(
                FilterTag(
                    flag=FilterFlag.SKILL_HIT_INFLATION,
                    title="電工／氧化劑防誤判保護",
                    description=(
                        f"武器爆頭率僅{player.real_hs_hit_rate:.2f}% (<1.5%)且身體命中為爆頭命中的"
                        f"{player.bs_to_hs_ratio:.1f}倍 (>100倍)，屬技能或氧化劑跳字特徵，"
                        "已跳過1,300爆頭連帶高風險判定（若過1,600硬紅線仍照判）"
                    ),
                    color="blue",
                    badge_text=(
                        f"[電工防誤判] 爆頭率{player.real_hs_hit_rate:.2f}% < 1.5%且身爆比"
                        f"{player.bs_to_hs_ratio:.1f} > 100，已跳過複合高風險判定"
                    ),
                )
            )

        # 3. 四軌道獨立計分
        tracks_cfg = self._weights.get("tracks", {})
        t1_cfg = tracks_cfg.get("track1_headshot_and_hits", {})
        track1 = self._score_track1_headshots(player, t1_cfg, ratio_rules_skipped, data_anomaly_reasons)
        track2, is_extreme_xp_override = self._score_track2_xp(
            player, tracks_cfg.get("track2_xp_rate", {}), is_tier1_exempt, filter_tags
        )
        track3 = self._score_track3_kills_loot(player, tracks_cfg.get("track3_kill_and_loot_efficiency", {}))
        track4 = self._score_track4_pvp(player, tracks_cfg.get("track4_real_pvp", {}), is_toxic_dz_filtered)
        tracks = [track1, track2, track3, track4]

        # 4. 鎖定管線優先順序（<10h 豁免 / 四項硬覆寫 / 掛機刷怪 / 10–30h 封頂）
        raw_score, hs_rule_note = self._apply_override_pipeline(
            player,
            tracks,
            filter_tags,
            is_tier1_exempt=is_tier1_exempt,
            is_tier2_watchlist=is_tier2_watchlist,
            tier1_h=tier1_h,
            tier2_h=tier2_h,
            is_skill_hit_inflation=is_skill_hit_inflation,
            is_extreme_xp_override=is_extreme_xp_override,
            ratio_rules_skipped=ratio_rules_skipped,
            t1_cfg=t1_cfg,
        )

        # 5. 風險分級與認證白名單優先覆寫
        risk_level = self._classify_risk_level(raw_score)
        total_score = raw_score
        if is_whitelisted:
            total_score = 0.0
            risk_level = RiskLevel.CLEAN
            rate_alerts = []
            hs_rule_note += f" ｜ 認證白名單歸零顯示（原分數{raw_score:.1f}分 -> 0.0正常）"
            filter_tags.append(
                FilterTag(
                    flag=FilterFlag.WHITELIST_OVERRIDE,
                    title="認證白名單",
                    description=f"經人工／實戰覆核排除，後台保留原計算分數{raw_score:.1f}分，對外顯示歸零為正常(0.0)",
                    color="blue",
                    badge_text=f"[認證白名單] 經人工／實戰覆核排除（原分數{raw_score:.1f}分）",
                )
            )

        # 6. 組裝摘要與 ScoringResult
        if ratio_rules_skipped:
            hs_rule_note += f" ｜ 上游資料異常跳過比率規則({', '.join(data_anomaly_reasons)})"

        calc_summary = (
            f"總風險分數: {total_score:.1f}/100 ｜ 評定分級: {risk_level.value} "
            f"(判斷依據 1: {tracks[0].score:.0f}/{tracks[0].max_score:.0f}, "
            f"判斷依據 2: {tracks[1].score:.0f}/{tracks[1].max_score:.0f}, "
            f"判斷依據 3: {tracks[2].score:.0f}/{tracks[2].max_score:.0f}, "
            f"判斷依據 4: {tracks[3].score:.0f}/{tracks[3].max_score:.0f}{hs_rule_note})"
        )

        return ScoringResult(
            total_score=total_score,
            raw_score=raw_score,
            is_whitelisted=is_whitelisted,
            risk_level=risk_level,
            filter_tags=filter_tags,
            tracks=tracks,
            rate_alerts=rate_alerts,
            calculation_summary=calc_summary,
            ratio_rules_skipped=ratio_rules_skipped,
            data_anomaly_reasons=data_anomaly_reasons,
        )


def apply_whitelist_override(scoring: ScoringResult) -> ScoringResult:
    """
    對既有 ScoringResult 套用 WHITELIST_OVERRIDE：
    保留 raw_score，覆寫 total_score = 0.0、risk_level = CLEAN、is_whitelisted = True。
    """
    raw = round(float(scoring.raw_score if scoring.raw_score > 0 or scoring.is_whitelisted else scoring.total_score), 1)
    tags = list(scoring.filter_tags or [])
    if not any(t.flag == FilterFlag.WHITELIST_OVERRIDE for t in tags):
        tags.append(
            FilterTag(
                flag=FilterFlag.WHITELIST_OVERRIDE,
                title="認證白名單",
                description=f"經人工／實戰覆核排除，後台保留原計算分數{raw:.1f}分，對外顯示歸零為正常(0.0)",
                color="blue",
                badge_text=f"[認證白名單] 經人工／實戰覆核排除（原分數{raw:.1f}分）",
            )
        )
    return scoring.model_copy(
        update={
            "total_score": 0.0,
            "raw_score": raw,
            "is_whitelisted": True,
            "risk_level": RiskLevel.CLEAN,
            "filter_tags": tags,
            "rate_alerts": [],
        }
    )


# 全域單例
_global_scorer: Optional[AuditScorer] = None


def get_scorer() -> AuditScorer:
    """取得或初始化全域 AuditScorer 實例"""
    global _global_scorer
    if _global_scorer is None:
        _global_scorer = AuditScorer()
    return _global_scorer


def score_player(player: PlayerStats, is_whitelisted: bool = False) -> ScoringResult:
    """對特工進行四軌道評分"""
    return get_scorer().score_player(player, is_whitelisted=is_whitelisted)
