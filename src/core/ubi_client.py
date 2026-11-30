"""
Ubisoft API 認證與查詢客戶端 (core/ubi_client.py)
整合 public-ubiservices.ubi.com 空殼小號直連、token_cache.json 快取、速率限制與 SQLite 戰績快取
支援 auto / mock / live 模式切換與優雅降級
"""

import json
import logging
import os
from pathlib import Path
from typing import Optional

from src.config import is_cloud_mode
from src.models import Platform, PlayerStats
from src.providers.mock_provider import MockProvider
from src.providers.ubi_provider import (
    CircuitBreakerError,
    CloudCredentialMaintenanceError,
    PlayerNotFoundError,
    UbisoftAPIError,
    UbisoftAuthError,
    UbiServicesProvider,
)
from src.storage.cache_db import CacheDB

logger = logging.getLogger("shd_audit.core.ubi_client")
TOKEN_CACHE_FILE = Path("data/token_cache.json")


class UbisoftClient:
    """Ubisoft Connect API 客戶端"""

    def __init__(
        self,
        cache_db: Optional[CacheDB] = None,
        token_cache_path: Path = TOKEN_CACHE_FILE,
        use_mock: Optional[bool] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
    ):
        self.cache_db = cache_db or CacheDB()
        self.token_cache_path = token_cache_path

        if use_mock is None:
            self.use_mock = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
        else:
            self.use_mock = use_mock

        self._mock_provider = MockProvider()
        self._ubi_provider = UbiServicesProvider(
            cache_db=self.cache_db,
        )

    def _sync_token_file(self, ticket: str, session_id: str, expiration: str) -> None:
        """同步儲存 token 至 data/token_cache.json 與 local_session.json"""
        try:
            self.token_cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "ticket": ticket,
                "session_id": session_id,
                "expiration": expiration,
            }
            with open(self.token_cache_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
        except Exception as e:
            logger.warning("寫入 token_cache.json 失敗: %s", e)

    async def get_player_stats(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        debug_raw: bool = True,
        mode: str = "auto",
        force_refresh: bool = False,
    ) -> PlayerStats:
        """
        查詢玩家戰績
        :param mode: 'auto' (測試案例優先使用內建資料), 'mock' (強制離線), 'live' (強制官方直連)
        :param force_refresh: True 時繞過快取直連 Ubisoft 拉取最新數據並覆寫快取
        """
        # 1. 僅於明確啟用 MOCK_MODE 環境變數或單元測試指定 use_mock/mode="mock" 時走離線模擬
        is_env_mock = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
        if mode == "mock" or self.use_mock or is_env_mock:
            return await self._mock_provider.get_player_stats(
                username=username,
                platform=platform,
                debug_raw=debug_raw,
            )

        # 2. 官方直連與 SQLite 快取查詢
        try:
            stats = await self._ubi_provider.get_player_stats(
                username=username,
                platform=platform,
                debug_raw=debug_raw,
                force_refresh=force_refresh,
            )

            # 同步儲存至 token_cache.json
            session_row = await self.cache_db.get_valid_ubi_session(buffer_minutes=0)
            if session_row:
                ticket, session_id, exp_dt = session_row
                self._sync_token_file(ticket, session_id, exp_dt.isoformat())

            return stats

        except (CircuitBreakerError, UbisoftAuthError, CloudCredentialMaintenanceError) as err:
            # 雲端模式憑證過期／未同步時，發送單次站長告警並優先嘗試提供歷史快取備援
            if is_cloud_mode() and not isinstance(err, CircuitBreakerError):
                try:
                    from src.core.alerts import get_owner_alert_notifier
                    await get_owner_alert_notifier().notify_credential_outage(str(err))
                except Exception:
                    pass
            if is_cloud_mode():
                stale = await self.cache_db.get_cached_player(username, platform, allow_stale=True)
                if stale:
                    stale_stats, stale_time = stale
                    logger.info("雲端憑證維護中，為特工 [%s] 提供歷史快取備援 (更新於 %s)", username, stale_time.isoformat())
                    if stale_stats.raw_data is None:
                        stale_stats.raw_data = {}
                    if isinstance(stale_stats.raw_data, dict):
                        stale_stats.raw_data["_stale_fallback"] = True
                        stale_stats.raw_data["_cached_at"] = stale_time.isoformat()
                    return stale_stats

            if is_cloud_mode() and not isinstance(err, CircuitBreakerError):
                raise CloudCredentialMaintenanceError(
                    "系統憑證維護中（目前僅提供歷史快取查詢，資料庫尚無此特工歷史紀錄）。"
                ) from err
            raise

    async def renew_via_remember_me(self):
        """使用 rememberMeTicket 執行單次 rm_v1 滾動續票"""
        return await self._ubi_provider.renew_via_remember_me()

    async def reset_circuit_breaker(self) -> None:
        """手動解除熔斷冷卻鎖定"""
        await self.cache_db.clear_circuit_breaker("auth")
        await self.cache_db.clear_circuit_breaker("query")
        logger.info("已手動重設 auth 與 query 熔斷器。")

    async def close(self) -> None:
        """釋放連線資源"""
        await self._ubi_provider.close()


# 全域單例
_global_client: Optional[UbisoftClient] = None


def get_ubi_client() -> UbisoftClient:
    """取得或初始化全域 UbisoftClient 實例"""
    global _global_client
    if _global_client is None:
        _global_client = UbisoftClient()
    return _global_client
