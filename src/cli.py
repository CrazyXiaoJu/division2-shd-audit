"""
《全境封鎖 2》戰績查詢與三軌異常分析系統 - CLI 本地命令列介面
支援 --mock, --platform, --debug-raw 查詢，並提供彩色格式化輸出與免責聲明
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from typing import Optional

from dotenv import load_dotenv

from src.analyzer.engine import AnalysisEngine
from src.models import AnalysisReport, OverallStatus, Platform, Severity
from src.providers.mock_provider import MockProvider
from src.providers.ubi_provider import (
    CircuitBreakerError,
    PlayerNotFoundError,
    UbisoftAPIError,
    UbisoftAuthError,
    UbiServicesProvider,
)
from src.storage.cache_db import CacheDB

load_dotenv()

# ANSI 終端顏色代碼
COLOR_RESET = "\033[0m"
COLOR_BOLD = "\033[1m"
COLOR_DIM = "\033[2m"
COLOR_GREEN = "\033[92m"
COLOR_YELLOW = "\033[93m"
COLOR_ORANGE = "\033[38;5;208m"
COLOR_RED = "\033[91m"
COLOR_CYAN = "\033[96m"
COLOR_BLUE = "\033[94m"
COLOR_GRAY = "\033[90m"


def get_status_badge(status: OverallStatus) -> str:
    """產出帶有 ANSI 顏色的總體狀態標籤"""
    if status == OverallStatus.NORMAL:
        return f"{COLOR_GREEN}{COLOR_BOLD}[ 🟢 NORMAL ｜ 三軌指標正常 ]{COLOR_RESET}"
    if status == OverallStatus.API_BUG:
        return f"{COLOR_YELLOW}{COLOR_BOLD}[ 🟡 API_BUG ｜ API 統計誤差（非外掛）]{COLOR_RESET}"
    if status == OverallStatus.SUSPICIOUS:
        return f"{COLOR_ORANGE}{COLOR_BOLD}[ 🟠 SUSPICIOUS ｜ 疑似異常數據（需複審）]{COLOR_RESET}"
    if status == OverallStatus.HIGH_RISK:
        return f"{COLOR_RED}{COLOR_BOLD}[ 🔴 HIGH_RISK ｜ 觸發極端高危指標 ]{COLOR_RESET}"
    return f"[{status.value}]"


def print_report(report: AnalysisReport) -> None:
    """美化輸出特工戰績與三軌異常分析報告"""
    p = report.player
    badge = get_status_badge(report.status)

    print()
    print(f"{COLOR_CYAN}================================================================================{COLOR_RESET}")
    print(f"       {COLOR_BOLD}《全境封鎖 2》特工數據三軌分析報告 (The Division 2 SHD Audit){COLOR_RESET}")
    print(f"{COLOR_CYAN}================================================================================{COLOR_RESET}")

    # 特工識別資訊
    print(f" {COLOR_BOLD}特工暱稱{COLOR_RESET}     : {COLOR_BOLD}{p.username}{COLOR_RESET} ({p.platform.value.upper()})")
    print(f" {COLOR_BOLD}Profile ID{COLOR_RESET}   : {COLOR_GRAY}{p.profile_id}{COLOR_RESET}")

    # 曾用名歷史追蹤
    if len(report.nickname_history) > 1:
        history_names = [name for name in report.nickname_history if name.lower() != p.username.lower()]
        if history_names:
            print(f" {COLOR_YELLOW}曾用更名紀錄{COLOR_RESET} : {', '.join(history_names)}")

    # 快取狀態
    if report.is_cached and report.cache_updated_at:
        print(f" {COLOR_DIM}資料來源{COLOR_RESET}     : 本地快取 (更新於: {report.cache_updated_at.strftime('%Y-%m-%d %H:%M:%S UTC')})")
    else:
        print(f" {COLOR_DIM}資料來源{COLOR_RESET}     : 即時查詢 / Mock 資料源")

    print(f" {COLOR_BOLD}診斷狀態{COLOR_RESET}     : {badge}")
    print(f"{COLOR_CYAN}--------------------------------------------------------------------------------{COLOR_RESET}")

    # 關鍵戰績概況
    print(f" {COLOR_BOLD}【 戰績概況 】{COLOR_RESET}")
    print(f"   - SHD 手錶等級 : {COLOR_CYAN}{p.shd_level:,}{COLOR_RESET} 級" f"  |  功勳分數 : {p.commendation_score:,} 分")
    print(f"   - 總遊玩時數   : {p.total_playtime_hours:,.1f} 小時" f" (PvE: {p.pve_playtime_hours:,.1f}h  |  暗區: {p.dz_playtime_hours:,.1f}h)")
    print(f"   - 衝突戰進度   : 等級 {p.conflict_rank} (經驗值: {p.conflict_xp:,})")
    print(f"   - 擊殺統計     : NPC {p.npc_kills:,} 殺  |  PvP {p.pvp_kills:,} 殺 (暗區 XP: {p.dz_xp:,} ｜ 叛變殺: {p.rogue_kills:,})")
    print(f"   - 爆頭擊殺     : {p.headshot_kills:,} 次")
    print(f"   - 射擊命中樣本 : 命中 {p.weapon_hits:,} 次  |  爆頭命中 {p.headshot_hits:,} 次")
    print(f"   - 武器爆頭率   : {COLOR_BOLD}{p.real_hs_hit_rate:.2f}%{COLOR_RESET}")

    # 四軌道風險評分與獨立防誤判過濾
    if report.scoring:
        sc = report.scoring
        print(f"{COLOR_CYAN}--------------------------------------------------------------------------------{COLOR_RESET}")
        print(f" {COLOR_BOLD}【 四軌道評分模型 (滿分 100) 】{COLOR_RESET}")
        print(f"   - 總風險評分   : {COLOR_BOLD}{sc.total_score:.1f} / 100{COLOR_RESET} ｜ 評級: {COLOR_BOLD}{sc.risk_level.value}{COLOR_RESET}")

        if sc.filter_tags:
            print(f"   - 防誤判標籤   :")
            for tag in sc.filter_tags:
                color_code = COLOR_BLUE if tag.color == "blue" else COLOR_YELLOW
                print(f"     {color_code}{COLOR_BOLD}● {tag.badge_text}{COLOR_RESET}")

        print(f"   - 各軌道得分   :")
        for t in sc.tracks:
            print(f"     • [{t.track_id}] {t.name:18s}: {COLOR_BOLD}{t.score:4.1f} / {t.max_score:.0f} 分{COLOR_RESET} | {t.indicator_value} ({t.formula})")

    # 三軌發現細節
    print(f"{COLOR_CYAN}--------------------------------------------------------------------------------{COLOR_RESET}")
    print(f" {COLOR_BOLD}【 三軌分流診斷明細 】{COLOR_RESET}")

    if not report.findings:
        print(f"   {COLOR_GREEN}✓ 各項戰鬥命中、暗區密度與手錶時數皆位於合理常規區間，未檢測出任何異常指標。{COLOR_RESET}")
    else:
        for idx, finding in enumerate(report.findings, 1):
            if finding.severity == Severity.CRITICAL:
                tag = f"{COLOR_RED}[CRITICAL]{COLOR_RESET}"
            elif finding.severity == Severity.HIGH:
                tag = f"{COLOR_ORANGE}[HIGH]{COLOR_RESET}"
            elif finding.severity == Severity.WARNING:
                tag = f"{COLOR_YELLOW}[WARNING]{COLOR_RESET}"
            else:
                tag = f"{COLOR_BLUE}[INFO]{COLOR_RESET}"

            track_name = {
                "TRACK_A": "軌道 A (API 統計誤差)",
                "TRACK_B": "軌道 B (暗區/進度異常)",
                "TRACK_C": "軌道 C (戰鬥命中異常)",
            }.get(finding.track.value, finding.track.value)

            print(f"\n   {COLOR_BOLD}{idx}. {tag} [{track_name}] {finding.title}{COLOR_RESET}")
            print(f"      {COLOR_DIM}說明{COLOR_RESET} : {finding.description}")
            print(f"      {COLOR_CYAN}算式{COLOR_RESET} : {finding.formula}")

    print(f"{COLOR_CYAN}================================================================================{COLOR_RESET}")
    print(f" {COLOR_GRAY}※ 免責聲明：{report.disclaimer}{COLOR_RESET}")
    print(f"{COLOR_CYAN}================================================================================{COLOR_RESET}\n")


async def async_main() -> int:
    """CLI 非同步主入口"""
    parser = argparse.ArgumentParser(
        description="《全境封鎖 2》特工戰績查詢與三軌異常分析系統 (shd-audit)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("username", type=str, help="欲查詢之特工 Ubisoft / PSN / Xbox 名稱")
    parser.add_argument(
        "--platform",
        "-p",
        type=str,
        choices=["uplay", "psn", "xbl"],
        default="uplay",
        help="查詢平台（預設: uplay）",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="使用內建 Mock 測試案例進行離線查詢（測試 case_clean, case_toxic_dz, case_xp_anomaly, case_cheater）",
    )
    parser.add_argument(
        "--debug-raw",
        action="store_true",
        help="輸出 API 回傳之完整原始 JSON 結構以供校準",
    )

    args = parser.parse_args()
    platform = Platform(args.platform)
    cache_db = CacheDB()

    try:
        # 1. 決定資料提供者
        if args.mock:
            provider = MockProvider()
        else:
            provider = UbiServicesProvider(
                cache_db=cache_db,
            )

        # 2. 查詢戰績
        try:
            player_stats = await provider.get_player_stats(
                username=args.username,
                platform=platform,
                debug_raw=args.debug_raw,
            )
        finally:
            await provider.close()

        # 3. 獲取快取與更名資訊
        is_cached = False
        cache_updated_at = None
        cached = await cache_db.get_cached_player(args.username, platform)
        if cached:
            is_cached = True
            _, cache_updated_at = cached

        nicknames = await cache_db.get_nickname_history(player_stats.profile_id)

        # 4. 執行三軌分流分析
        report = AnalysisEngine.analyze(
            player=player_stats,
            nickname_history=nicknames,
            is_cached=is_cached,
            cache_updated_at=cache_updated_at,
        )

        # 5. 輸出報告
        print_report(report)

        # 若要求 --debug-raw，印出原始 payload
        if args.debug_raw and player_stats.raw_data:
            print(f"{COLOR_YELLOW}【 DEBUG 原始回傳數據 】{COLOR_RESET}")
            print(json.dumps(player_stats.raw_data, indent=2, ensure_ascii=False))
            print()

        return 0

    except CircuitBreakerError as e:
        print(f"\n{COLOR_RED}{COLOR_BOLD}[熔斷警告]{COLOR_RESET} {e}", file=sys.stderr)
        return 2
    except PlayerNotFoundError as e:
        print(f"\n{COLOR_YELLOW}{COLOR_BOLD}[查詢提示]{COLOR_RESET} {e}", file=sys.stderr)
        return 3
    except UbisoftAuthError as e:
        print(f"\n{COLOR_RED}{COLOR_BOLD}[認證錯誤]{COLOR_RESET} {e}", file=sys.stderr)
        print(f"請檢查 .env 檔案中之 UBI_EMAIL 與 UBI_PASSWORD 是否填寫正確，或使用 --mock 離線模式。", file=sys.stderr)
        return 4
    except UbisoftAPIError as e:
        print(f"\n{COLOR_RED}{COLOR_BOLD}[API 異常]{COLOR_RESET} {e}", file=sys.stderr)
        return 5
    except Exception as e:
        print(f"\n{COLOR_RED}{COLOR_BOLD}[未知錯誤]{COLOR_RESET} 查詢過程中發生非預期錯誤: {e}", file=sys.stderr)
        return 1


def main() -> None:
    """CLI 同步入口"""
    exit_code = asyncio.run(async_main())
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
