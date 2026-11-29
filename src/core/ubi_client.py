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
    ) -> PlayerStats:
        """
        查詢玩家戰績
        :param mode: 'auto' (測試案例優先使用內建資料), 'mock' (強制離線), 'live' (強制官方直連)
        """
        username_key = username.strip().lower()
        is_known_mock = username_key in self._mock_provider.MOCK_DATABASE
        pure_virtual_cases = {"normal_agent", "xp_exploiter", "aimbot_suspect"}

        # 1. 強制 Mock 模式
        is_env_mock = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
        if mode == "mock" or self.use_mock or is_env_mock:
            return await self._mock_provider.get_player_stats(
                username=username,
                platform=platform,
                debug_raw=debug_raw,
            )

        # 2. 自動模式 (auto): 純虛擬基準測試案例直接走離線 Mock；真實玩家 ID (如 LiTanGunMann_, focus_0571) 優先直連官方即時數據
        if mode == "auto" and username_key in pure_virtual_cases:
            logger.info("特工 [%s] 為離線虛擬測試樣本，直接由 Mock 資料庫提供解析。", username)
            return await self._mock_provider.get_player_stats(
                username=username,
                platform=platform,
                debug_raw=debug_raw,
            )

        # 3. 官方直連模式 (live 或非純虛擬樣本的 auto；若無授權則已知樣本自動降級)
        try:
            stats = await self._ubi_provider.get_player_stats(
                username=username,
                platform=platform,
                debug_raw=debug_raw,
            )

            # 同步儲存至 token_cache.json
            session_row = await self.cache_db.get_valid_ubi_session(buffer_minutes=0)
            if session_row:
                ticket, session_id, exp_dt = session_row
                self._sync_token_file(ticket, session_id, exp_dt.isoformat())

            return stats

        except (CircuitBreakerError, UbisoftAuthError, CloudCredentialMaintenanceError) as err:
            # 雲端模式憑證過期／未同步時，優先嘗試提供資料庫既有歷史快取 (allow_stale=True) 避免報錯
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

            # 若官方連線遭拒且正好在 Mock 資料庫中，自動降級提供 Mock 數據
            if is_known_mock:
                logger.warning("官方直連遭遇例外 (%s)，特工 [%s] 自動降級採用內建實測數據。", err, username)
                return await self._mock_provider.get_player_stats(
                    username=username,
                    platform=platform,
                    debug_raw=debug_raw,
                )

            if is_cloud_mode() and not isinstance(err, CircuitBreakerError):
                raise CloudCredentialMaintenanceError(
                    "系統憑證維護中（目前僅提供歷史快取查詢，資料庫尚無此特工歷史紀錄）。"
                ) from err
            raise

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
