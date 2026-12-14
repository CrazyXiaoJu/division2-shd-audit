"""
站長私人 Discord Webhook 自動告警模組 (src/core/alerts.py)
支援：
1. 憑證異常告警（橘紅色，具單次異常防洗版去重，恢復後自動重置）
2. 訪客新舉報通知（琥珀色，附後台審核直達連結）
3. 未設定 OWNER_ALERT_WEBHOOK_URL 時靜默跳過，發送失敗僅記錄日誌絕不中斷主服務
"""

import argparse
import asyncio
from datetime import datetime, timezone, timedelta
import logging
import os
from pathlib import Path
import shutil
import time
from typing import Any, Dict, List, Optional

import httpx

from src.config import get_owner_alert_webhook_url, get_public_base_url

logger = logging.getLogger("shd_audit.core.alerts")

TW_TZ = timezone(timedelta(hours=8))
COLOR_CREDENTIAL_ALERT = 0xEA580C  # 橘紅色
COLOR_NEW_REPORT = 0xF59E0B        # 琥珀色
COLOR_WEEKLY_REPORT = 0xFF6B00     # SHD 戰術橘


def _format_tw_time(dt: Optional[datetime] = None) -> str:
    target = dt or datetime.now(timezone.utc)
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    return target.astimezone(TW_TZ).strftime("%Y/%m/%d %H:%M:%S (UTC+8)")


def build_credential_alert_embed(
    reason: str,
    occurred_at: Optional[datetime] = None,
    is_test: bool = False,
) -> Dict[str, Any]:
    """組裝憑證異常／維護模式告警之 Discord Embed"""
    clean_reason = (reason or "雲端官方憑證失效或續期失敗").strip()[:900]
    admin_url = f"{get_public_base_url()}/admin/reports"
    prefix = "[測試] " if is_test else ""
    return {
        "title": f"🚨 {prefix}SHD-Audit 雲端憑證維護告警",
        "description": (
            "系統偵測到 `rm_v1` 續票失敗或官方憑證失效，網站已切換為 **維護中（僅提供歷史快取查詢）**。"
            if not is_test
            else "這是一則 **模擬憑證維護告警測試訊息**，用於確認 Discord Webhook 通知管線正常運作。"
        ),
        "color": COLOR_CREDENTIAL_ALERT,
        "fields": [
            {"name": "錯誤原因", "value": f"```{clean_reason}```", "inline": False},
            {"name": "發生時間", "value": _format_tw_time(occurred_at), "inline": True},
            {"name": "管理後台", "value": f"[前往檢查狀態]({admin_url})", "inline": True},
        ],
        "footer": {"text": "SHD-Audit Owner Alert · 同次異常僅發送一次"},
        "timestamp": (occurred_at or datetime.now(timezone.utc)).isoformat(),
    }


def build_new_report_embed(
    report: Dict[str, Any],
    admin_url: Optional[str] = None,
    is_test: bool = False,
) -> Dict[str, Any]:
    """組裝訪客新舉報通知之 Discord Embed"""
    target_admin_url = admin_url or f"{get_public_base_url()}/admin/reports"
    username = str(report.get("target_username") or "未知特工").strip()
    platform = str(report.get("platform") or "uplay").strip().upper()
    category = str(report.get("category") or "未分類").strip()
    description = str(report.get("description") or "（無說明）").strip()
    if len(description) > 350:
        description = description[:347] + "..."
    reporter_note = str(report.get("reporter_note") or "").strip() or "（無）"
    report_id = report.get("id", "N/A")
    prefix = "[測試] " if is_test else ""

    is_appeal = category == "核查結果申覆／白名單申請"
    title_str = (
        f"🛡️ {prefix}SHD-Audit 收到新的白名單申覆 (#{report_id})"
        if is_appeal
        else f"📋 {prefix}SHD-Audit 收到新的待審舉報 (#{report_id})"
    )
    embed_color = 0x10B981 if is_appeal else COLOR_NEW_REPORT

    return {
        "title": title_str,
        "description": f"請前往管理員後台核實外部佐證連結：[開啟審核後台]({target_admin_url})",
        "color": embed_color,
        "fields": [
            {"name": "目標特工 ID", "value": f"`{username}` ({platform})", "inline": True},
            {"name": "提交類型" if is_appeal else "違規分類", "value": category, "inline": True},
            {"name": "申請人備註" if is_appeal else "舉報人備註", "value": reporter_note[:200], "inline": True},
            {"name": "申覆說明" if is_appeal else "舉報情況說明", "value": description, "inline": False},
        ],
        "footer": {"text": f"SHD-Audit Community Reports · {_format_tw_time()}"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def build_channel_degraded_embed(
    channel_name: str,
    consecutive_failures: int,
    reason: str,
    occurred_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """組裝單一憑證通道連續異常告警之 Discord Embed（絕不包含代理位址、IP 或憑證密鑰）"""
    clean_reason = (reason or "通道連線逾時或驗證失敗").strip()[:600]
    admin_url = f"{get_public_base_url()}/admin/reports"
    return {
        "title": f"⚠️ SHD-Audit 憑證通道異常告警 ({channel_name})",
        "description": (
            f"通道 `{channel_name}` 已連續失敗 **{consecutive_failures}** 次，系統已自動切換至健康通道維持服務運作。"
        ),
        "color": COLOR_NEW_REPORT,
        "fields": [
            {"name": "異常通道", "value": f"`{channel_name}`", "inline": True},
            {"name": "連續失敗次數", "value": str(consecutive_failures), "inline": True},
            {"name": "發生時間", "value": _format_tw_time(occurred_at), "inline": True},
            {"name": "錯誤摘要", "value": f"```{clean_reason}```", "inline": False},
            {"name": "管理後台", "value": f"[前往檢查狀態]({admin_url})", "inline": False},
        ],
        "footer": {"text": "SHD-Audit Channel Pool Monitor · 同通道具 15 分鐘冷卻防洗版"},
        "timestamp": (occurred_at or datetime.now(timezone.utc)).isoformat(),
    }


def build_channel_paused_embed(
    channel_name: str,
    consecutive_failures: int,
    reason: str,
    occurred_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """組裝通道防鎖帳熔斷 (PAUSED) 之 Discord 即時警報 Embed（絕不含 IP 或機密）"""
    clean_reason = (reason or "連續登入或續期失敗").strip()[:600]
    admin_url = f"{get_public_base_url()}/admin/reports"
    return {
        "title": f"🛑 SHD-Audit 通道熔斷暫停警報 ({channel_name} · PAUSED)",
        "description": (
            f"通道 `{channel_name}` 已連續登入／續期失敗 **{consecutive_failures}** 次，"
            "系統已立即標記為 **PAUSED** 並停止重試，防止觸發 Ubisoft 鎖帳風控。請人工檢查憑證！"
        ),
        "color": COLOR_CREDENTIAL_ALERT,
        "fields": [
            {"name": "暫停通道", "value": f"`{channel_name}`", "inline": True},
            {"name": "狀態", "value": "PAUSED（已停止重試）", "inline": True},
            {"name": "發生時間", "value": _format_tw_time(occurred_at), "inline": True},
            {"name": "原因摘要", "value": f"```{clean_reason}```", "inline": False},
            {"name": "管理後台", "value": f"[前往檢查狀態]({admin_url})", "inline": False},
        ],
        "footer": {"text": "SHD-Audit Anti-Lockout Circuit Breaker"},
        "timestamp": (occurred_at or datetime.now(timezone.utc)).isoformat(),
    }


class OwnerAlertNotifier:
    """站長私人 Discord Webhook 非同步通知器"""

    def __init__(self) -> None:
        self._credential_outage_notified: bool = False
        self._channel_alert_last_sent: Dict[str, float] = {}

    def reset_credential_outage_state(self) -> None:
        """當憑證恢復正常（成功續票或手動同步）時重置告警去重狀態"""
        self._credential_outage_notified = False

    def reset_channel_degraded_state(self, channel_name: str) -> None:
        """當指定通道恢復健康時清除其冷卻狀態"""
        self._channel_alert_last_sent.pop(channel_name, None)

    async def notify_channel_degraded(
        self,
        channel_name: str,
        consecutive_failures: int,
        reason: str,
        cooldown_seconds: int = 900,
    ) -> bool:
        """單一通道連續失敗時發送 Discord 警告（含冷卻時間避免洗版）"""
        if not self.is_configured:
            return False
        now_mono = time.monotonic()
        last_sent = self._channel_alert_last_sent.get(channel_name, 0.0)
        if last_sent > 0.0 and (now_mono - last_sent) < cooldown_seconds:
            return False

        embed = build_channel_degraded_embed(
            channel_name=channel_name,
            consecutive_failures=consecutive_failures,
            reason=reason,
        )
        sent = await self._post_embed(embed)
        if sent:
            self._channel_alert_last_sent[channel_name] = now_mono
            logger.info("已發送通道 [%s] 連續異常 Discord 告警通知。", channel_name)
        return sent

    async def notify_channel_paused(
        self,
        channel_name: str,
        consecutive_failures: int,
        reason: str,
    ) -> bool:
        """通道觸發防鎖帳熔斷進入 PAUSED 時，立即發送 Discord Webhook 通知人工處理"""
        if not self.is_configured:
            return False
        embed = build_channel_paused_embed(
            channel_name=channel_name,
            consecutive_failures=consecutive_failures,
            reason=reason,
        )
        sent = await self._post_embed(embed)
        if sent:
            logger.warning("已發送通道 [%s] PAUSED 熔斷即時 Discord 警報。", channel_name)
        return sent

    @property
    def is_configured(self) -> bool:
        return bool(get_owner_alert_webhook_url())

    async def _post_embed(self, embed: Dict[str, Any]) -> bool:
        webhook_url = get_owner_alert_webhook_url()
        if not webhook_url:
            return False

        payload = {
            "username": "SHD-Audit 戰術監控",
            "embeds": [embed],
        }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(webhook_url, json=payload)
            if 200 <= resp.status_code < 300:
                return True
            logger.warning("發送 Discord 告警失敗 (HTTP %s)", resp.status_code)
            return False
        except Exception as exc:
            logger.warning("發送 Discord 告警發生例外 (%s)", type(exc).__name__)
            return False

    async def notify_credential_outage(self, reason: str, force: bool = False) -> bool:
        """發送憑證異常／維護模式告警（預設同一次異常期間僅發送 1 次）"""
        if not force and self._credential_outage_notified:
            return False
        if not self.is_configured:
            return False

        embed = build_credential_alert_embed(reason=reason, is_test=False)
        sent = await self._post_embed(embed)
        if sent:
            self._credential_outage_notified = True
            logger.info("已發送 Discord 憑證維護告警通知至站長頻道。")
        return sent

    async def notify_new_report(self, report: Dict[str, Any]) -> bool:
        """發送訪客新舉報通知"""
        if not self.is_configured:
            return False

        embed = build_new_report_embed(report=report, is_test=False)
        sent = await self._post_embed(embed)
        if sent:
            logger.info("已發送 Discord 新舉報通知 (#%s) 至站長頻道。", report.get("id", "N/A"))
        return sent

    async def send_test_alerts(self, kind: str = "both") -> Dict[str, Any]:
        """發送測試告警（kind: 'both' | 'credential' | 'report'）"""
        if not self.is_configured:
            return {"configured": False, "credential_sent": False, "report_sent": False}

        results: Dict[str, Any] = {"configured": True, "credential_sent": None, "report_sent": None}
        if kind in ("both", "credential"):
            embed = build_credential_alert_embed(
                reason="模擬測試：rm_v1 續票測試告警（實際服務仍正常運作中）",
                is_test=True,
            )
            results["credential_sent"] = await self._post_embed(embed)

        if kind in ("both", "report"):
            sample_report = {
                "id": "TEST",
                "target_username": "TestAgent_Demo",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "description": "這是一則由管理員觸發的模擬新舉報測試通知，用於確認審核連結與格式正常。",
                "reporter_note": "系統測試觸發",
            }
            embed = build_new_report_embed(report=sample_report, is_test=True)
            results["report_sent"] = await self._post_embed(embed)

        return results

    async def send_weekly_health_report(
        self,
        summary: Dict[str, Any],
        is_test: bool = False,
    ) -> Dict[str, Any]:
        """發送每週系統健康簡報 Embed 至管理員 Discord Webhook（絕不含任何 IP 或密鑰）"""
        if not self.is_configured:
            return {"configured": False, "sent": False}
        embed = build_weekly_health_report_embed(summary=summary, is_test=is_test)
        sent = await self._post_embed(embed)
        if sent:
            logger.info("已發送 SHD-Audit %s每週系統健康簡報至 Discord Webhook。", "[測試] " if is_test else "")
        return {"configured": True, "sent": sent}

    async def notify_spotcheck_review_needed(
        self,
        target: Dict[str, Any],
        eval_result: Dict[str, Any],
    ) -> bool:
        """白名單靜默抽檢命中紅燈時發送私密管理員通知（絕不自動撤銷白名單，由人工覆核拍板）。"""
        if not self.is_configured:
            return False
        admin_url = f"{get_public_base_url()}/admin/reports"
        username = str(target.get("username") or "未知特工")
        platform = str(target.get("platform") or "uplay").upper()
        d_pt = eval_result.get("delta_playtime_hours")
        d_hs_ph = eval_result.get("delta_hs_per_hour")
        d_hs_rate = eval_result.get("delta_hs_rate_pct")
        rules = ", ".join(eval_result.get("triggered_rules") or []) or "RED_RULE"
        embed = {
            "title": f"🚨 SHD-Audit 白名單抽檢異常需人工覆核 (#{target.get('target_id', 'N/A')})",
            "description": (
                f"白名單特工 `{username}` ({platform}) 在靜默隨機抽檢區間觸發紅燈指標，"
                f"已標記為 **NEEDS_REVIEW**（**系統未自動撤銷白名單**，請管理員核對全域事件日曆後人工拍板）。"
            ),
            "color": 0xEF4444,
            "fields": [
                {"name": "特工 ID", "value": f"`{username}` ({platform})", "inline": True},
                {"name": "抽檢區間時數", "value": f"{d_pt}h", "inline": True},
                {"name": "ΔHS/h · ΔHS%", "value": f"{d_hs_ph} / {d_hs_rate}%", "inline": True},
                {"name": "命中規則", "value": f"`{rules}`", "inline": False},
                {"name": "管理後台", "value": f"[開啟監測分頁覆核]({admin_url})", "inline": False},
            ],
            "footer": {"text": f"SHD-Audit Spot-Check Monitor · {_format_tw_time()}"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        return await self._post_embed(embed)

    async def notify_monitor_target_paused(
        self,
        target: Dict[str, Any],
        consecutive_errors: int,
        reason: str,
    ) -> bool:
        """監測目標因連續 404 (3 次) 或連續錯誤 (5 次) 自動熔斷 PAUSED 時通知管理員。"""
        if not self.is_configured:
            return False
        admin_url = f"{get_public_base_url()}/admin/reports"
        username = str(target.get("username") or "未知特工")
        platform = str(target.get("platform") or "uplay").upper()
        embed = {
            "title": f"⏸️ SHD-Audit 監測目標自動暫停 (#{target.get('target_id', 'N/A')} · PAUSED)",
            "description": (
                f"監測目標 `{username}` ({platform}) 已連續失敗 **{consecutive_errors}** 次，"
                "系統已自動切換為 **PAUSED** 停止背景輪詢以保護通道配額。"
            ),
            "color": COLOR_CREDENTIAL_ALERT,
            "fields": [
                {"name": "目標模式", "value": f"`{target.get('mode', '')}`", "inline": True},
                {"name": "連續錯誤", "value": str(consecutive_errors), "inline": True},
                {"name": "原因摘要", "value": f"```{str(reason or '')[:400]}```", "inline": False},
                {"name": "管理後台", "value": f"[前往後台檢查]({admin_url})", "inline": False},
            ],
            "footer": {"text": f"SHD-Audit Monitor Circuit Breaker · {_format_tw_time()}"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        return await self._post_embed(embed)


def get_host_resource_snapshot(db_path: str) -> Dict[str, Any]:
    """收集主機 RAM 使用率、硬碟剩餘空間與 SQLite 檔案大小（純標準庫，不含任何 IP 或機密）"""
    ram_used_pct: Optional[float] = None
    ram_used_mb: Optional[float] = None
    ram_total_mb: Optional[float] = None
    try:
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            vals: Dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    vals[parts[0][:-1]] = int(parts[1])
            total_kb = vals.get("MemTotal", 0)
            avail_kb = vals.get("MemAvailable", vals.get("MemFree", 0))
            if total_kb > 0:
                used_kb = max(0, total_kb - avail_kb)
                ram_total_mb = round(total_kb / 1024.0, 1)
                ram_used_mb = round(used_kb / 1024.0, 1)
                ram_used_pct = round((used_kb / total_kb) * 100.0, 1)
    except Exception:
        pass

    disk_free_gb: Optional[float] = None
    disk_total_gb: Optional[float] = None
    try:
        target_dir = Path(db_path).resolve().parent if db_path else Path.cwd()
        du = shutil.disk_usage(str(target_dir))
        disk_free_gb = round(du.free / (1024 ** 3), 2)
        disk_total_gb = round(du.total / (1024 ** 3), 2)
    except Exception:
        pass

    db_size_mb = 0.0
    try:
        p = Path(db_path)
        total_bytes = 0
        for suffix in ("", "-wal", "-shm"):
            cand = Path(f"{p}{suffix}")
            if cand.exists():
                total_bytes += cand.stat().st_size
        db_size_mb = round(total_bytes / (1024 * 1024), 2)
    except Exception:
        pass

    return {
        "ram_used_pct": ram_used_pct,
        "ram_used_mb": ram_used_mb,
        "ram_total_mb": ram_total_mb,
        "disk_free_gb": disk_free_gb,
        "disk_total_gb": disk_total_gb,
        "db_size_mb": db_size_mb,
    }


def build_weekly_health_report_embed(
    summary: Dict[str, Any],
    is_test: bool = False,
) -> Dict[str, Any]:
    """組裝 SHD-Audit 每週系統健康簡報之 Discord Embed（嚴禁輸出真實 IP 或任何金鑰）"""
    prefix = "[測試] " if is_test else ""
    now_utc = datetime.now(timezone.utc)
    admin_url = f"{get_public_base_url()}/admin/reports"

    db_stats = summary.get("db_stats") or {}
    channels: List[Dict[str, Any]] = summary.get("channels") or []
    res = summary.get("host_resources") or {}
    pop_n = int(summary.get("population_normal_count") or 0)

    player_field = (
        f"• 本週新增收錄：**{int(db_stats.get('new_players_7d', 0)):,}** 位\n"
        f"• 累計收錄總數：**{int(db_stats.get('total_players', 0)):,}** 位\n"
        f"• 正常玩家母體 (N)：**{pop_n:,}** 位\n"
        f"• 待審舉報：**{int(db_stats.get('pending_reports', 0)):,}** 筆 ｜ 白名單：**{int(db_stats.get('whitelist_count', 0)):,}** 位\n"
        f"• 已頒發專屬稱號：**{int(db_stats.get('custom_titles_count', 0)):,}** 筆"
    )

    ch_lines = []
    online_cnt = 0
    tw_tz = timezone(timedelta(hours=8))
    for idx, ch in enumerate(channels, start=1):
        state = str(ch.get("state") or ("Active" if ch.get("online") else "Paused"))
        if state == "Active":
            online_cnt += 1
            icon = "🟢"
        elif state == "Standby":
            icon = "🟡"
        else:
            icon = "🔴"
        label = str(ch.get("label") or f"通道 {idx}")
        renew_raw = str(ch.get("last_renewed_at") or "").strip()
        renew_str = "—"
        if renew_raw:
            try:
                dt_r = datetime.fromisoformat(renew_raw.replace("Z", "+00:00"))
                if dt_r.tzinfo is None:
                    dt_r = dt_r.replace(tzinfo=timezone.utc)
                renew_str = dt_r.astimezone(tw_tz).strftime("%m-%d %H:%M")
            except Exception:
                renew_str = renew_raw[:16]
        q7d = int(ch.get("queries_7d", 0))
        r429 = int(ch.get("rate_limit_429_7d", 0))
        ch_lines.append(f"{icon} **{label}** `{state}` ｜續期 `{renew_str}` ｜7d 查詢 {q7d} / 429 {r429}")
    ch_text = "\n".join(ch_lines) if ch_lines else "（無通道資訊）"

    bot_field = (
        f"• 憑證通道線上數：**{online_cnt}/{len(channels)}**\n"
        f"• 近 7 天 `/api/bot/` 呼叫：**{int(db_stats.get('bot_calls_7d', 0)):,}** 次\n"
        f"• 近 7 天通道異常：**{int(db_stats.get('channel_errors_7d', 0)):,}** 次 ｜ 429 限流：**{int(db_stats.get('rate_limit_429_7d', 0)):,}** 次"
    )

    if res.get("ram_used_pct") is not None:
        ram_str = f"**{res['ram_used_pct']}%**（{res.get('ram_used_mb', 0):.0f} / {res.get('ram_total_mb', 0):.0f} MB）"
    else:
        ram_str = "N/A（非 Linux 主機）"
    if res.get("disk_free_gb") is not None:
        disk_str = f"剩餘 **{res['disk_free_gb']} GB** / 共 {res.get('disk_total_gb', 0)} GB"
    else:
        disk_str = "N/A"
    db_str = f"**{res.get('db_size_mb', 0.0):.2f} MB**"

    host_field = (
        f"• 主機 RAM 使用率：{ram_str}\n"
        f"• 硬碟空間：{disk_str}\n"
        f"• SQLite 資料庫大小：{db_str}"
    )

    usage_field = (
        f"• 真人網頁查詢：**{int(db_stats.get('human_web_queries_7d', 0)):,}** 次（累計日訪客 UV：**{int(db_stats.get('human_uv_7d', 0)):,}**）\n"
        f"• PNG 戰報下載：**{int(db_stats.get('png_exports_7d', 0)):,}** 次\n"
        f"• 非瀏覽器／腳本請求：**{int(db_stats.get('script_requests_7d', 0)):,}** 次"
    )

    return {
        "title": f"📊 {prefix}SHD-Audit 每週系統健康簡報",
        "description": f"過去 7 天系統運行與資料庫摘要 · [開啟管理後台]({admin_url})",
        "color": COLOR_WEEKLY_REPORT,
        "fields": [
            {"name": "👥 玩家與資料庫統計", "value": player_field[:1020], "inline": False},
            {"name": "📈 近 7 天真人使用摘要", "value": usage_field[:1020], "inline": False},
            {"name": "🤖 Bot API 與通道健康", "value": bot_field[:1020], "inline": False},
            {"name": f"📡 {len(channels)} 通道詳細總覽 (UTC+8)", "value": ch_text[:1020], "inline": False},
            {"name": "🖥️ 主機資源快照", "value": host_field[:1020], "inline": False},
        ],
        "footer": {"text": f"SHD-Audit Weekly Health Brief · {_format_tw_time(now_utc)}"},
        "timestamp": now_utc.isoformat(),
    }


_global_notifier: Optional[OwnerAlertNotifier] = None


def get_owner_alert_notifier() -> OwnerAlertNotifier:
    global _global_notifier
    if _global_notifier is None:
        _global_notifier = OwnerAlertNotifier()
    return _global_notifier


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description="SHD-Audit 站長 Discord Webhook 告警測試工具")
    parser.add_argument(
        "--test",
        choices=["both", "credential", "report"],
        default="both",
        help="要發送的測試通知類型（預設 both）",
    )
    args = parser.parse_args()
    res = asyncio.run(get_owner_alert_notifier().send_test_alerts(kind=args.test))
    print(res)
    if not res.get("configured"):
        return 2
    ok_cred = res["credential_sent"] in (True, None)
    ok_rep = res["report_sent"] in (True, None)
    return 0 if (ok_cred and ok_rep) else 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())
