"""
SHD-Audit v2.2 背景低優先序輪詢與白名單靜默隨機抽檢排程 (src/core/bg_poller.py)
特性：
- 單 Worker 檔案鎖（POSIX fcntl.flock LOCK_EX | LOCK_NB）防止重複排程
- 受 BG_POLLER_ENABLED 環境變數控制（預設 false）
- 嚴格遵守代理池健康閘門（前景優先、不觸碰 player_cache.updated_at）
- 錯誤指數退避 min(6h * 2^(err-1), 7d)，連續 3 次 404 或 5 次一般錯誤自動熔斷 PAUSED
- WHITELIST_SPOTCHECK 執行前跨表複驗 verified_clean；異常標記 NEEDS_REVIEW 絕不自動撤銷
"""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import random
from typing import Any, Dict, Optional

from src.core.alerts import get_owner_alert_notifier
from src.core.delta_monitor import (
    evaluate_delta,
    is_stale_poll,
    serialize_delta_evaluation,
)
from src.models import Platform
from src.providers.ubi_provider import PlayerNotFoundError
from src.storage.cache_db import utc_now_iso

logger = logging.getLogger("shd_audit.core.bg_poller")
_SYS_RNG = random.SystemRandom()

try:
    import fcntl  # type: ignore
except ImportError:
    fcntl = None  # Windows 開發環境無 fcntl


def is_bg_poller_enabled() -> bool:
    return os.getenv("BG_POLLER_ENABLED", "false").strip().lower() in ("true", "1", "yes")


def _get_spotcheck_min_delta_hours() -> float:
    try:
        return max(1.0, float(os.getenv("SPOTCHECK_MIN_DELTA_HOURS", "10.0")))
    except ValueError:
        return 10.0


def _get_watch_interval_hours() -> int:
    try:
        return max(1, int(os.getenv("DELTA_WATCH_INTERVAL_HOURS", "24")))
    except ValueError:
        return 24


def _get_stale_postpone_hours() -> int:
    try:
        return max(1, int(os.getenv("BG_POLL_STALE_POSTPONE_HOURS", "12")))
    except ValueError:
        return 12


def _get_stale_jitter_minutes() -> int:
    try:
        return max(0, int(os.getenv("BG_POLL_STALE_JITTER_MINUTES", "60")))
    except ValueError:
        return 60


def _get_item_jitter_seconds() -> int:
    try:
        return max(0, int(os.getenv("BG_POLL_ITEM_JITTER_SECONDS", "0")))
    except ValueError:
        return 0


def _get_startup_delay_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("BG_POLL_STARTUP_DELAY_SECONDS", "10")))
    except ValueError:
        return 10.0


def _get_batch_limit() -> int:
    try:
        return max(1, int(os.getenv("BG_POLL_BATCH_LIMIT", "10")))
    except ValueError:
        return 10


def _acquire_poller_file_lock(lock_path: Path):
    """取得單 Worker 排程檔案鎖（POSIX 使用 fcntl.flock LOCK_EX | LOCK_NB；失敗回傳 None）。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = open(lock_path, "a+", encoding="utf-8")
    if fcntl is not None:
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fd.close()
            return None
    return fd


def _release_poller_file_lock(fd) -> None:
    if fd is None:
        return
    try:
        if fcntl is not None:
            fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        fd.close()
    except Exception:
        pass


async def poll_single_target(
    client,
    target: Dict[str, Any],
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    """執行單一監測目標之靜默輪詢、快照落庫、Delta 評估與狀態推進。"""
    base_dt = now_dt or datetime.now(timezone.utc)
    if base_dt.tzinfo is None:
        base_dt = base_dt.replace(tzinfo=timezone.utc)
    now_iso = utc_now_iso(base_dt)

    target_id = int(target["target_id"])
    profile_id = str(target["profile_id"])
    platform_str = str(target["platform"])
    username = str(target["username"])
    mode = str(target["mode"])

    # 1. WHITELIST_SPOTCHECK 執行前跨表複驗 verified_records 是否仍為 verified_clean
    if mode == "WHITELIST_SPOTCHECK":
        still_clean = await client.cache_db.is_profile_verified_clean(profile_id)
        if not still_clean:
            await client.cache_db.close_active_spotchecks_for_profile(
                profile_id=profile_id,
                platform=platform_str,
                reason="白名單資格已失效或遭移除，背景抽檢自動終止。",
            )
            logger.info("監測目標 #%d (%s) 已非 verified_clean，自動關閉抽檢任務。", target_id, username)
            return {"action": "closed_unverified", "target_id": target_id}

    # 2. 靜默查詢 Ubisoft API（write_cache=False、繞過 Single-Flight、不寫 negative_cache）
    try:
        stats = await client.fetch_player_stats_silent(
            username=username,
            platform=Platform(platform_str),
            profile_id=profile_id,
        )
    except Exception as exc:
        is_404 = isinstance(exc, PlayerNotFoundError)
        err_res = await client.cache_db.record_monitored_target_poll_error(
            target_id=target_id,
            is_404=is_404,
            now_dt=base_dt,
        )
        logger.warning(
            "背景輪詢目標 #%d (%s) 失敗（404=%s, consecutive_errors=%d, status=%s）: %s",
            target_id,
            username,
            is_404,
            err_res["consecutive_errors"],
            err_res["status"],
            exc,
        )
        if err_res.get("newly_paused"):
            try:
                await get_owner_alert_notifier().notify_monitor_target_paused(
                    target=target,
                    consecutive_errors=err_res["consecutive_errors"],
                    reason=str(exc),
                )
            except Exception:
                pass
        return {
            "action": "error",
            "target_id": target_id,
            "is_404": is_404,
            **err_res,
        }

    # 3. 偵測 Ubisoft API 舊快取（ΔPlaytime == 0）：不寫入重複快照，依環境變數延後並加上隨機 jitter
    last_snap = await client.cache_db.get_snapshot_by_id(int(target["last_snapshot_id"]))
    if last_snap is not None and is_stale_poll(last_snap, stats):
        stale_hours = _get_stale_postpone_hours()
        stale_jitter = _get_stale_jitter_minutes()
        jitter_min = _SYS_RNG.randint(-stale_jitter, stale_jitter) if stale_jitter > 0 else 0
        postpone_iso = utc_now_iso(base_dt + timedelta(hours=stale_hours, minutes=jitter_min))
        await client.cache_db.postpone_monitored_target_stale_poll(
            target_id=target_id,
            next_poll_at=postpone_iso,
            last_polled_at=now_iso,
        )
        return {"action": "stale_postponed", "target_id": target_id, "next_poll_at": postpone_iso}

    # 4. 寫入新快照（spot_check 或 appeal_poll）
    snap_source = "spot_check" if mode == "WHITELIST_SPOTCHECK" else "appeal_poll"
    new_snap_id = await client.cache_db.insert_player_snapshot(
        stats,
        captured_at=base_dt,
        source_type=snap_source,
    )

    # 5. 讀取自 T0 起之完整快照序列並計算 DeltaEvaluation
    t0_id = int(target["t0_snapshot_id"])
    t0_snap = await client.cache_db.get_snapshot_by_id(t0_id)
    snaps = await client.cache_db.get_snapshots_for_monitoring(profile_id, t0_id)
    if t0_snap is None:
        t0_snap = snaps[0] if snaps else await client.cache_db.get_snapshot_by_id(new_snap_id)

    eval_res = evaluate_delta(
        t0_snapshot=t0_snap,
        snapshots=snaps,
        mode=mode,
        target_min_hours=float(target["target_min_hours"]),
        target_min_days=int(target["target_min_days"]),
        target_distinct_active_days=int(target["target_distinct_active_days"]),
        spotcheck_min_delta_hours=_get_spotcheck_min_delta_hours(),
    )
    delta_json = serialize_delta_evaluation(eval_res)
    light = str(eval_res["traffic_light"])

    # 6. 依模式決定下一個狀態、排程時間、是否推進 t0 與是否發通知
    review_notified_at: Optional[str] = None
    advance_t0_id: Optional[int] = None

    if mode == "WHITELIST_SPOTCHECK":
        next_poll_iso = client.cache_db.generate_next_spotcheck_iso(base_dt)
        if light == "RED":
            new_status = "NEEDS_REVIEW"
            if not target.get("review_notified_at"):
                review_notified_at = now_iso
                try:
                    await get_owner_alert_notifier().notify_spotcheck_review_needed(
                        target=target,
                        eval_result=eval_res,
                    )
                except Exception:
                    pass
        elif eval_res.get("should_advance_t0"):
            new_status = "ACTIVE"
            advance_t0_id = new_snap_id
        else:
            new_status = "ACTIVE"
    else:
        next_poll_iso = utc_now_iso(base_dt + timedelta(hours=_get_watch_interval_hours()))
        if eval_res.get("window_complete") or eval_res.get("early_red_alert"):
            new_status = "READY_FOR_REVIEW"
        else:
            new_status = "ACTIVE"

    updated = await client.cache_db.update_monitored_target_after_poll(
        target_id=target_id,
        new_snapshot_id=new_snap_id,
        active_days_count=int(eval_res.get("active_days_count") or 0),
        last_delta_json=delta_json,
        traffic_light=light,
        new_status=new_status,
        next_poll_at=next_poll_iso,
        last_polled_at=now_iso,
        review_notified_at=review_notified_at,
        advance_t0_to_snapshot_id=advance_t0_id,
        latest_username=stats.username,
    )
    return {
        "action": "polled",
        "target_id": target_id,
        "new_snapshot_id": new_snap_id,
        "traffic_light": light,
        "status": new_status,
        "advanced_t0": advance_t0_id is not None,
        "evaluation": eval_res,
        "target": updated,
    }


async def _interruptible_sleep(seconds: float, stop_event: asyncio.Event) -> bool:
    """可由 stop_event 立即中斷的睡眠；若收到停止訊號回傳 True。"""
    if seconds <= 0:
        return stop_event.is_set()
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
        return True
    except asyncio.TimeoutError:
        return stop_event.is_set()


async def run_bg_poller_loop(
    client,
    stop_event: asyncio.Event,
    lock_path: Optional[Path] = None,
) -> None:
    """FastAPI lifespan 背景低優先序輪詢主迴圈。"""
    if not is_bg_poller_enabled():
        logger.info("BG_POLLER_ENABLED=false，背景監測與抽檢排程保持停用。")
        return

    resolved_lock = lock_path or Path("data/.bg_poller.lock")
    lock_fd = _acquire_poller_file_lock(resolved_lock)
    if lock_fd is None:
        logger.info("無法取得 %s 檔案鎖（已有另一 Worker 執行排程），本 Worker 略過 bg_poller。", resolved_lock)
        return

    try:
        tick_sec = max(5, int(os.getenv("BG_POLL_LOOP_TICK_SECONDS", "60")))
    except ValueError:
        tick_sec = 60
    try:
        item_sleep_sec = max(1, int(os.getenv("BG_POLL_ITEM_SLEEP_SECONDS", "30")))
    except ValueError:
        item_sleep_sec = 30
    try:
        busy_backoff_sec = max(5, int(os.getenv("BG_POLL_BUSY_BACKOFF_SECONDS", "90")))
    except ValueError:
        busy_backoff_sec = 90

    item_jitter_sec = _get_item_jitter_seconds()
    startup_delay_sec = _get_startup_delay_seconds()
    batch_limit = _get_batch_limit()

    logger.info(
        "SHD-Audit 背景低優先序輪詢排程已啟動 (tick=%ds, item_sleep=%ds, item_jitter=%ds, busy_backoff=%ds, batch_limit=%d)。",
        tick_sec,
        item_sleep_sec,
        item_jitter_sec,
        busy_backoff_sec,
        batch_limit,
    )

    try:
        # 啟動初期稍等讓憑證通道初始化完成
        if await _interruptible_sleep(startup_delay_sec, stop_event):
            return

        while not stop_event.is_set():
            try:
                healthy, reason = client.get_pool_health_for_background()
                if not healthy:
                    logger.debug("bg_poller 暫緩執行（代理池健康閘門未放行：%s）。", reason)
                    if await _interruptible_sleep(busy_backoff_sec, stop_event):
                        break
                    continue

                due_targets = await client.cache_db.get_due_monitored_targets(limit=batch_limit)
                if not due_targets:
                    if await _interruptible_sleep(tick_sec, stop_event):
                        break
                    continue

                for tgt in due_targets:
                    if stop_event.is_set():
                        break
                    ok_now, busy_reason = client.get_pool_health_for_background()
                    if not ok_now:
                        logger.debug("bg_poller 中途讓路給前景查詢（%s）。", busy_reason)
                        await _interruptible_sleep(busy_backoff_sec, stop_event)
                        break
                    await poll_single_target(client, tgt)
                    jitter_delta = _SYS_RNG.randint(0, item_jitter_sec) if item_jitter_sec > 0 else 0
                    if await _interruptible_sleep(item_sleep_sec + jitter_delta, stop_event):
                        break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("bg_poller 迴圈發生例外: %s", exc)
                if await _interruptible_sleep(tick_sec, stop_event):
                    break
    except asyncio.CancelledError:
        pass
    finally:
        _release_poller_file_lock(lock_fd)
        logger.info("SHD-Audit 背景低優先序輪詢排程已優雅停止。")
