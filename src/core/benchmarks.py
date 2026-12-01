"""
玩家戰鬥風格中性標籤與正常玩家母體 PR 百分位數計算模組 (src/core/benchmarks.py)
- 戰鬥風格標籤純作中性流派標註（如電工／氧化劑），絕不加減風險分
- 正常母體定義：總遊玩時間 >= 20h、風險等級為 CLEAN 且非已確認作弊者／同夥，每名玩家僅取最新一筆
- 使用 6 小時記憶體 TTL 快取，避免每次查詢重掃資料庫
"""

from bisect import bisect_left
from datetime import datetime, timezone
import logging
import math
import time
from typing import Any, Dict, List, Optional, Tuple

from src.core.scoring import get_scorer
from src.models import PlayerStats, RiskLevel
from src.storage.cache_db import CacheDB

logger = logging.getLogger("shd_audit.core.benchmarks")

BENCHMARK_CACHE_TTL_SECONDS = 6 * 3600  # 每 6 小時自動刷新一次母體統計
SMALL_SAMPLE_THRESHOLD = 100

CORE_PR_METRICS: List[Tuple[str, str, str]] = [
    ("headshots_per_hour", "每小時爆頭數", "/h"),
    ("kills_per_hour", "每小時擊殺數", "/h"),
    ("real_hs_hit_rate", "真實爆頭率", "%"),
    ("xp_per_hour", "每小時開放世界經驗", "XP/h"),
]


def detect_playstyle_tags(player: PlayerStats) -> List[Dict[str, str]]:
    """
    偵測玩家戰鬥風格中性標籤（純特徵標註，絕不影響風險評分）。
    條件：
    - Weapon Hits/hr >= 30,000 且 Headshot Hit % < 5%
    - 或 Skill Kills / NPC Kills >= 25%
    """
    tags: List[Dict[str, str]] = []
    high_hit_low_hs = (
        float(player.hits_per_hour) >= 30000.0
        and float(player.real_hs_hit_rate) < 5.0
    )
    high_skill_ratio = (
        int(player.npc_kills) > 0
        and (float(player.skill_kills) / float(player.npc_kills)) >= 0.25
    )

    if high_hit_low_hs or high_skill_ratio:
        tags.append({
            "code": "SKILL_BUILD_OXIDIZER",
            "label": "電工（海馬悖論氧化劑／塔防流）",
            "description": "高頻命中／技能跳字屬正常流派特徵，不列入作弊扣分",
            "color": "cyan",
        })
    return tags


def _percentile(sorted_vals: List[float], pct: float) -> float:
    """線性內插計算百分位數（sorted_vals 須已由小到大排序）"""
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    rank = (pct / 100.0) * (n - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = rank - lo
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def _compute_pr_rank(sorted_vals: List[float], value: float) -> int:
    """計算目標值在母體中的 PR 百分位（0–99%）"""
    if not sorted_vals:
        return 0
    idx = bisect_left(sorted_vals, value)
    pr = int((idx / len(sorted_vals)) * 100.0)
    return max(0, min(99, pr))


class PopulationBenchmarkCache:
    """依 db_path 維護 6 小時記憶體快取之正常玩家母體 PR 統計引擎"""

    def __init__(self, ttl_seconds: int = BENCHMARK_CACHE_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._cache: Dict[str, Dict[str, Any]] = {}

    def invalidate(self, db_path: Optional[str] = None) -> None:
        if db_path is None:
            self._cache.clear()
        else:
            self._cache.pop(str(db_path), None)

    async def get_population_stats(self, cache_db: CacheDB, force: bool = False) -> Dict[str, Any]:
        """取得或重算有效正常玩家母體分佈（P50/P75/P90/P95/P99 與排序數列）"""
        key = str(cache_db.db_path)
        now_mono = time.monotonic()
        cached = self._cache.get(key)
        if not force and cached and (now_mono - cached["built_mono"]) < self.ttl_seconds:
            return cached

        players, blacklisted_ids = await cache_db.get_latest_cached_players_for_benchmark()
        scorer = get_scorer()

        distributions: Dict[str, List[float]] = {m[0]: [] for m in CORE_PR_METRICS}
        sample_size = 0

        for stats in players:
            if stats.profile_id in blacklisted_ids:
                continue
            if float(stats.total_playtime_hours) < 20.0:
                continue
            scoring = scorer.score_player(stats)
            if scoring.risk_level != RiskLevel.CLEAN:
                continue

            sample_size += 1
            distributions["headshots_per_hour"].append(float(stats.headshots_per_hour))
            distributions["kills_per_hour"].append(float(stats.kills_per_hour))
            distributions["real_hs_hit_rate"].append(float(stats.real_hs_hit_rate))
            distributions["xp_per_hour"].append(float(stats.xp_per_hour))

        percentiles: Dict[str, Dict[str, float]] = {}
        for metric_key, _, _ in CORE_PR_METRICS:
            vals = sorted(distributions[metric_key])
            distributions[metric_key] = vals
            percentiles[metric_key] = {
                "p50": round(_percentile(vals, 50), 2),
                "p75": round(_percentile(vals, 75), 2),
                "p90": round(_percentile(vals, 90), 2),
                "p95": round(_percentile(vals, 95), 2),
                "p99": round(_percentile(vals, 99), 2),
            }

        entry = {
            "built_mono": now_mono,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "sample_size": sample_size,
            "distributions": distributions,
            "percentiles": percentiles,
        }
        self._cache[key] = entry
        return entry

    async def evaluate_player_pr(
        self,
        cache_db: CacheDB,
        player: PlayerStats,
        force_refresh_benchmark: bool = False,
    ) -> Dict[str, Any]:
        """計算指定玩家於正常母體 4 項核心指標的 PR 百分位（0–99%）與相對中位數倍數"""
        pop = await self.get_population_stats(cache_db, force=force_refresh_benchmark)
        sample_size = int(pop["sample_size"])
        is_small = sample_size < SMALL_SAMPLE_THRESHOLD
        notice = (
            f"母體樣本累積中 (N = {sample_size})，PR 數值僅供初期參考"
            if is_small
            else f"基於 {sample_size} 名正常玩家樣本"
        )

        metrics_out: List[Dict[str, Any]] = []
        player_vals = {
            "headshots_per_hour": round(float(player.headshots_per_hour), 1),
            "kills_per_hour": round(float(player.kills_per_hour), 1),
            "real_hs_hit_rate": round(float(player.real_hs_hit_rate), 2),
            "xp_per_hour": round(float(player.xp_per_hour), 1),
        }

        for metric_key, label, unit in CORE_PR_METRICS:
            val = player_vals[metric_key]
            sorted_vals = pop["distributions"][metric_key]
            pcts = pop["percentiles"][metric_key]
            p50 = pcts["p50"]
            pr = _compute_pr_rank(sorted_vals, val) if sample_size > 0 else 0
            ratio = round(val / p50, 2) if (sample_size > 0 and p50 > 0) else None
            metrics_out.append({
                "key": metric_key,
                "label": label,
                "unit": unit,
                "value": val,
                "pr": pr,
                "ratio_to_median": ratio,
                "p50": pcts["p50"],
                "p75": pcts["p75"],
                "p90": pcts["p90"],
                "p95": pcts["p95"],
                "p99": pcts["p99"],
            })

        return {
            "sample_size": sample_size,
            "is_small_sample": is_small,
            "sample_notice": notice,
            "updated_at": pop["updated_at"],
            "metrics": metrics_out,
        }


_global_benchmark_cache: Optional[PopulationBenchmarkCache] = None


def get_population_benchmark_cache() -> PopulationBenchmarkCache:
    global _global_benchmark_cache
    if _global_benchmark_cache is None:
        _global_benchmark_cache = PopulationBenchmarkCache()
    return _global_benchmark_cache
