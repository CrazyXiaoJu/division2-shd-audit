"""
《全境封鎖 2》戰績查詢與三軌異常分析系統 - Discord Bot
實作 Slash Command `/div2check <username> [platform]`
提供分色 Embed、更名歷史追蹤、客觀算式輸出與固定免責聲明
"""

import logging
import os
import sys
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from src.analyzer.engine import AnalysisEngine
from src.config import CACHE_DB_PATH, DISCORD_BOT_TOKEN
from src.models import AnalysisReport, AnomalyTrack, OverallStatus, Platform, Severity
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
logger = logging.getLogger("shd_audit.discord_bot")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

# Discord Embed 分色對照表
STATUS_COLORS = {
    OverallStatus.NORMAL: 0x2ECC71,      # 綠色
    OverallStatus.API_BUG: 0xF1C40F,     # 黃色
    OverallStatus.SUSPICIOUS: 0xE67E22,  # 橘色
    OverallStatus.HIGH_RISK: 0xE74C3C,   # 紅色
}

STATUS_TITLES = {
    OverallStatus.NORMAL: "🟢 NORMAL ｜ 三軌指標正常",
    OverallStatus.API_BUG: "🟡 API_BUG ｜ API 統計誤差（非外掛）",
    OverallStatus.SUSPICIOUS: "🟠 SUSPICIOUS ｜ 疑似異常數據（需人工複審）",
    OverallStatus.HIGH_RISK: "🔴 HIGH_RISK ｜ 觸發極端高危指標",
}


def build_audit_embed(report: AnalysisReport) -> discord.Embed:
    """根據 AnalysisReport 建立 Discord 富文本 Embed 物件"""
    p = report.player
    color = STATUS_COLORS.get(report.status, 0x95A5A6)
    badge_title = STATUS_TITLES.get(report.status, report.status.value)

    embed = discord.Embed(
        title=f"《全境封鎖 2》特工三軌分析報告",
        description=f"特工名稱：**{p.username}**（平台：`{p.platform.value.upper()}`）\n"
                    f"Profile ID：`{p.profile_id}`",
        color=color,
        timestamp=report.query_time,
    )

    # 1. 總體診斷狀態
    cache_info = ""
    if report.is_cached and report.cache_updated_at:
        cache_info = f" *(快取時間: <t:{int(report.cache_updated_at.timestamp())}:R>)*"
    embed.add_field(
        name="📊 診斷評定",
        value=f"**{badge_title}**{cache_info}",
        inline=False,
    )

    # 2. 曾用名歷史（若有更名）
    if len(report.nickname_history) > 1:
        other_names = [n for n in report.nickname_history if n.lower() != p.username.lower()]
        if other_names:
            embed.add_field(
                name="🏷️ 歷史曾用名紀錄",
                value="、".join(f"`{name}`" for name in other_names),
                inline=False,
            )

    # 3. 核心戰績統計
    stats_text = (
        f"• **角色等級 (Level)**：`{p.shd_level:,}` 級（功勳分數：`{p.commendation_score:,}`）\n"
        f"• **遊玩時數**：總計 `{p.total_playtime_hours:,.1f}`h（PvE: `{p.pve_playtime_hours:,.1f}`h ｜ 暗區: `{p.dz_playtime_hours:,.1f}`h）\n"
        f"• **衝突戰進度**：等級 `{p.conflict_rank}`（經驗值: `{p.conflict_xp:,}`）\n"
        f"• **擊殺概況**：NPC `{p.npc_kills:,}` 殺 ｜ PvP `{p.pvp_kills:,}` 殺（暗區 XP: `{p.dz_xp:,}` ｜ 叛變殺: `{p.rogue_kills:,}`）\n"
        f"• **爆頭擊殺**：`{p.headshot_kills:,}` 次（佔比: `{p.hsk_to_total_ratio * 100:.1f}%`）\n"
        f"• **武器爆頭率**：`{p.real_hs_hit_rate:.2f}%`（命中: `{p.weapon_hits:,}` ｜ 爆頭命中: `{p.headshot_hits:,}`）\n"
        f"• **時均作戰速率**：爆頭 `{p.headshots_per_hour:,.1f}/h` ｜ 擊殺 `{p.kills_per_hour:,.1f}/h` ｜ 命中 `{p.hits_per_hour:,.1f}/h`（暴擊率: `{p.critical_hit_rate:.1f}%`）"
    )
    embed.add_field(name="🎯 核心戰績數據", value=stats_text, inline=False)

    # 4. 四軌道加權評分
    if report.scoring:
        sc = report.scoring
        scoring_lines = [
            f"**總風險分數**：`{sc.total_score:.1f} / 100`（評定分級：`{sc.risk_level.value}`）",
        ]
        if sc.filter_tags:
            for t in sc.filter_tags:
                scoring_lines.append(f"• `{t.badge_text}`")
        for trk in sc.tracks:
            scoring_lines.append(f"• **{trk.name}**：`{trk.score:.0f}/{trk.max_score:.0f} 分` ｜ {trk.formula}")

        embed.add_field(name="⚖️ 四項主要判斷標準", value="\n".join(scoring_lines), inline=False)

    # 5. 異常診斷明細
    if not report.findings:
        embed.add_field(
            name="🔍 三軌分流診斷明細",
            value="```diff\n+ [PASS] 各項戰鬥命中、暗區密度與手錶時數皆位於合理常規區間，未檢測出任何異常指標。\n```",
            inline=False,
        )
    else:
        for idx, finding in enumerate(report.findings, 1):
            severity_icon = {
                Severity.CRITICAL: "🚨 [CRITICAL]",
                Severity.HIGH: "⚠️ [HIGH]",
                Severity.WARNING: "⚡ [WARNING]",
                Severity.INFO: "ℹ️ [INFO]",
            }.get(finding.severity, "[NOTICE]")

            track_name = {
                AnomalyTrack.TRACK_A: "軌道 A (API 統計誤差)",
                AnomalyTrack.TRACK_B: "軌道 B (暗區/進度異常)",
                AnomalyTrack.TRACK_C: "軌道 C (戰鬥命中異常)",
            }.get(finding.track, finding.track.value)

            finding_val = (
                f"**說明**：{finding.description}\n"
                f"**算式**：`{finding.formula}`"
            )
            embed.add_field(
                name=f"{severity_icon} {idx}. [{track_name}] {finding.title}",
                value=finding_val,
                inline=False,
            )

    # 頁尾免責聲明
    embed.set_footer(text=report.disclaimer)
    return embed


class SHDAuditBot(commands.Bot):
    """SHD Audit Discord 機器人核心類別"""

    def __init__(self):
        intents = discord.Intents.default()
        super().__init__(command_prefix="!", intents=intents)
        self.cache_db = CacheDB(CACHE_DB_PATH)

    async def setup_hook(self) -> None:
        """機器人初始化掛鉤（註冊全域斜線指令）"""
        await self.cache_db.init_db()
        await self.tree.sync()
        logger.info("已同步 Slash Commands 至 Discord。")

    async def on_ready(self) -> None:
        """機器人登入就緒事件"""
        logger.info("Discord Bot 已登入為: %s (ID: %s)", self.user, self.user.id)


bot = SHDAuditBot()


@bot.tree.command(
    name="div2check",
    description="查詢《全境封鎖 2》特工戰績並執行三軌異常分析 (SHD Audit)",
)
@app_commands.describe(
    username="特工 Ubisoft / PSN / Xbox 玩家名稱",
    platform="遊戲平台（預設: uplay）",
)
@app_commands.choices(
    platform=[
        app_commands.Choice(name="PC (Ubisoft Connect / Uplay)", value="uplay"),
        app_commands.Choice(name="PlayStation (PSN)", value="psn"),
        app_commands.Choice(name="Xbox (XBL)", value="xbl"),
    ]
)
async def div2check(
    interaction: discord.Interaction,
    username: str,
    platform: app_commands.Choice[str] = None,
) -> None:
    """處理 /div2check 斜線指令"""
    # 延遲回應避免 Discord 3 秒超時
    await interaction.response.defer(thinking=True)

    platform_enum = Platform(platform.value) if platform else Platform.UPLAY
    use_mock = os.getenv("USE_MOCK", "false").lower() in ("true", "1", "yes")

    # 決定資料提供者
    from src.core.browser_auth import get_browser_auth_manager
    auth_mgr = get_browser_auth_manager()
    status = auth_mgr.get_status()

    if use_mock or not status["is_authenticated"]:
        provider = MockProvider()
    else:
        provider = UbiServicesProvider(
            cache_db=bot.cache_db,
        )

    try:
        try:
            player_stats = await provider.get_player_stats(
                username=username,
                platform=platform_enum,
            )
        finally:
            await provider.close()

        # 快取與更名資訊
        is_cached = False
        cache_updated_at = None
        cached = await bot.cache_db.get_cached_player(username, platform_enum)
        if cached:
            is_cached = True
            _, cache_updated_at = cached

        nicknames = await bot.cache_db.get_nickname_history(player_stats.profile_id)

        # 執行三軌分流分析
        report = AnalysisEngine.analyze(
            player=player_stats,
            nickname_history=nicknames,
            is_cached=is_cached,
            cache_updated_at=cache_updated_at,
        )

        embed = build_audit_embed(report)
        await interaction.followup.send(embed=embed)

    except CircuitBreakerError as e:
        err_embed = discord.Embed(
            title="⏳ API 熔斷保護中",
            description=str(e),
            color=0xE74C3C,
        )
        await interaction.followup.send(embed=err_embed)

    except PlayerNotFoundError as e:
        err_embed = discord.Embed(
            title="🔍 查無特工資料",
            description=str(e),
            color=0xF1C40F,
        )
        await interaction.followup.send(embed=err_embed)

    except UbisoftAuthError as e:
        err_embed = discord.Embed(
            title="🔐 Ubisoft 認證異常",
            description=f"{e}\n請確認 Bot 後台小號憑證是否需要更新或設定 `USE_MOCK=true`。",
            color=0xE74C3C,
        )
        await interaction.followup.send(embed=err_embed)

    except UbisoftAPIError as e:
        err_embed = discord.Embed(
            title="🌐 Ubisoft 服務端連線異常",
            description=str(e),
            color=0xE74C3C,
        )
        await interaction.followup.send(embed=err_embed)

    except Exception as e:
        logger.exception("處理 /div2check 指令時發生非預期錯誤: %s", e)
        err_embed = discord.Embed(
            title="❌ 查詢發生非預期錯誤",
            description=f"錯誤訊息：`{e}`",
            color=0xE74C3C,
        )
        await interaction.followup.send(embed=err_embed)


def run_bot() -> None:
    """啟動 Discord Bot 入口"""
    token = DISCORD_BOT_TOKEN
    if not token:
        print("[錯誤] 未設定 DISCORD_BOT_TOKEN！請在 .env 檔案中設定機器人 Token。", file=sys.stderr)
        sys.exit(1)
    bot.run(token)


if __name__ == "__main__":
    run_bot()
