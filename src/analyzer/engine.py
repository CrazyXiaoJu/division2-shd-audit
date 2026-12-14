"""
修正版三軌與四軌異常分析引擎核心
整合四軌道風險評分模型、獨立防誤判標籤與向後相容輸出
"""

from datetime import datetime, timezone
from typing import Any, List, Optional

from src.analyzer.rules import evaluate_rules_and_filters
from src.core.scoring import get_scorer
from src.models import (
    AnalysisReport,
    AnomalyFinding,
    FilterFlag,
    OverallStatus,
    PlayerStats,
    RiskLevel,
)


class AnalysisEngine:
    """
    《全境封鎖 2》特工數據分析引擎
    整合「獨立防誤判過濾器」與「四軌道加權風險評分（滿分 100）」
    """

    @classmethod
    def analyze(
        cls,
        player: PlayerStats,
        nickname_history: Optional[List[str]] = None,
        is_cached: bool = False,
        cache_updated_at: Optional[datetime] = None,
        is_whitelisted: bool = False,
    ) -> AnalysisReport:
        """
        對特工戰績執行完整分析與四軌道評分
        """
        # 1. 執行四軌道評分與過濾
        scorer = get_scorer()
        scoring_result = scorer.score_player(player, is_whitelisted=is_whitelisted)

        # 2. 產出 Findings 明細
        findings = evaluate_rules_and_filters(player)

        # 3. 判定總體風險狀態
        status = cls._determine_overall_status(scoring_result)

        return AnalysisReport(
            player=player,
            status=status,
            scoring=scoring_result,
            findings=findings,
            nickname_history=nickname_history or [],
            is_cached=is_cached,
            cache_updated_at=cache_updated_at,
            query_time=datetime.now(timezone.utc),
        )

    @classmethod
    def _determine_overall_status(cls, scoring: Any) -> OverallStatus:
        """
        根據 ScoringResult 判定總體狀態
        """
        # 檢查是否有資料源異常
        has_data_anomaly = any(
            t.flag == FilterFlag.DATA_INTEGRITY_ANOMALY for t in scoring.filter_tags
        )

        if scoring.risk_level == RiskLevel.CLEAN:
            if has_data_anomaly:
                return OverallStatus.API_BUG  # 黃標（API 誤差，非外掛）
            return OverallStatus.NORMAL       # 綠標（完全正常）

        if scoring.risk_level == RiskLevel.WATCHLIST:
            return OverallStatus.SUSPICIOUS   # 橘標

        if scoring.risk_level == RiskLevel.SUSPICIOUS:
            return OverallStatus.SUSPICIOUS   # 橘標

        return OverallStatus.HIGH_RISK        # 紅標
