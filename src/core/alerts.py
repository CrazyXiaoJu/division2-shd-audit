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
import time
from typing import Any, Dict, Optional

import httpx

from src.config import get_owner_alert_webhook_url, get_public_base_url

logger = logging.getLogger("shd_audit.core.alerts")

TW_TZ = timezone(timedelta(hours=8))
COLOR_CREDENTIAL_ALERT = 0xEA580C  # 橘紅色
COLOR_NEW_REPORT = 0xF59E0B        # 琥珀色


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

    return {
        "title": f"📋 {prefix}SHD-Audit 收到新的待審舉報 (#{report_id})",
        "description": f"請前往管理員後台核實外部佐證連結：[開啟審核後台]({target_admin_url})",
        "color": COLOR_NEW_REPORT,
        "fields": [
            {"name": "目標特工 ID", "value": f"`{username}` ({platform})", "inline": True},
            {"name": "違規分類", "value": category, "inline": True},
            {"name": "舉報人備註", "value": reporter_note[:200], "inline": True},
            {"name": "舉報情況說明", "value": description, "inline": False},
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
            logger.warning(
                "發送 Discord 告警失敗 (HTTP %s): %s",
                resp.status_code,
                (resp.text or "")[:160],
            )
            return False
        except Exception as exc:
            logger.warning("發送 Discord 告警發生例外（已忽略不影響主服務）: %s", exc)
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
