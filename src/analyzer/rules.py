"""
修正版異常分析規則與過濾器實作
徹底移除舊版「暗區 PvP 密度 / 每秒擊殺數」誤判規則
完全對齊四軌道評分模型與獨立防誤判過濾器 (TOXIC_DZ_PVE_FILTERED / DATA_INTEGRITY_ANOMALY)
"""

from typing import List
from src.models import (
    AnomalyFinding,
    AnomalyTrack,
    FilterFlag,
    PlayerStats,
    Severity,
)
from src.core.scoring import get_scorer


def evaluate_rules_and_filters(player: PlayerStats) -> List[AnomalyFinding]:
    """
    執行獨立防誤判過濾器與四軌道異常發現彙整
    """
    findings: List[AnomalyFinding] = []
    scorer = get_scorer()
    scoring_result = scorer.score_player(player)

    # 1. 獨立防誤判過濾器標籤
    for tag in scoring_result.filter_tags:
        if tag.flag == FilterFlag.TOXIC_DZ_PVE_FILTERED:
            findings.append(
                AnomalyFinding(
                    track=AnomalyTrack.TRACK_B,
                    code="TOXIC_DZ_PVE_FILTERED",
                    rule_name="toxic_dz_pve_filter",
                    title="[INFO] 偵測到毒性暗區 PvE 擊殺特徵，已排除 PvP 異常加權",
                    description=tag.description,
                    formula=f"DZ XP ({player.dz_xp:,}) / PvP Kills ({player.pvp_kills}) = {player.dz_xp_per_pvp_kill:.1f} (落在 150~350 區間)",
                    is_cheat_suspect=False,
                    severity=Severity.INFO,
                )
            )
        elif tag.flag == FilterFlag.DATA_INTEGRITY_ANOMALY:
            findings.append(
                AnomalyFinding(
                    track=AnomalyTrack.TRACK_A,
                    code="DATA_INTEGRITY_ANOMALY",
                    rule_name="data_integrity_anomaly",
                    title="[DATA_ANOMALY] 爆頭擊殺數大於總擊殺數（疑似射擊場累計或 API 計數不同步）",
                    description=tag.description,
                    formula=f"爆頭擊殺 ({player.headshot_kills:,}) > 總擊殺 ({player.total_kills:,})，真實爆頭命中率: {player.real_hs_hit_rate:.1f}%",
                    is_cheat_suspect=False,
                    severity=Severity.WARNING,
                )
            )

    # 2. 四軌道得分若大於 0，輸出具體診斷
    for track in scoring_result.tracks:
        if track.score > 0:
            track_enum = {
                1: AnomalyTrack.TRACK_C,
                2: AnomalyTrack.TRACK_C,
                3: AnomalyTrack.TRACK_B,
                4: AnomalyTrack.TRACK_B,
            }.get(track.track_id, AnomalyTrack.TRACK_C)

            severity = Severity.HIGH if track.score >= (track.max_score * 0.7) else Severity.WARNING

            findings.append(
                AnomalyFinding(
                    track=track_enum,
                    code=f"TRACK_{track.track_id}_RISK",
                    rule_name=f"track_{track.track_id}",
                    title=f"{track.name} (得分: {track.score:.0f}/{track.max_score:.0f})",
                    description=track.description,
                    formula=track.formula,
                    is_cheat_suspect=True,
                    severity=severity,
                )
            )

    # 3. 時均戰鬥速率異常明細（每小時爆頭、命中與經驗速率等）
    for alert in scoring_result.rate_alerts:
        lvl = alert.get("level", "INFO")
        sev = {
            "CRITICAL": Severity.CRITICAL,
            "WARNING": Severity.WARNING,
            "INFO": Severity.INFO,
        }.get(lvl, Severity.INFO)
        findings.append(
            AnomalyFinding(
                track=AnomalyTrack.TRACK_A if lvl == "INFO" else AnomalyTrack.TRACK_C,
                code=alert.get("code", "RATE_ALERT"),
                rule_name="rate_detector",
                title=f"[{lvl}] {alert.get('title', '時均速率異常')} ({alert.get('value', '')})",
                description=alert.get("description", ""),
                formula=alert.get("formula", ""),
                is_cheat_suspect=(lvl != "INFO"),
                severity=sev,
            )
        )

    return findings


# 向後相容別名函式
def evaluate_track_a(player: PlayerStats) -> List[AnomalyFinding]:
    return [f for f in evaluate_rules_and_filters(player) if f.track == AnomalyTrack.TRACK_A]


def evaluate_track_b(player: PlayerStats) -> List[AnomalyFinding]:
    return [f for f in evaluate_rules_and_filters(player) if f.track == AnomalyTrack.TRACK_B]


def evaluate_track_c(player: PlayerStats) -> List[AnomalyFinding]:
    return [f for f in evaluate_rules_and_filters(player) if f.track == AnomalyTrack.TRACK_C]

