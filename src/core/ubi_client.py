"""
Ubisoft API 認證與查詢客戶端 (core/ubi_client.py)
整合 public-ubiservices.ubi.com 空殼小號直連、token_cache.json 快取、速率限制與 SQLite 戰績快取
支援 auto / mock / live 模式切換與優雅降級
"""

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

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
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
DEFAULT_ACC2_SESSION_FILE = DATA_DIR / "local_session_acc2.json"
DEFAULT_ACC3_SESSION_FILE = DATA_DIR / "local_session_acc3.json"
CHANNEL_DEGRADED_ALERT_THRESHOLD = 2

EXTRA_CHANNEL_SPECS = [
    ("acc_2_tw", "UBI_ACC2", 2.5, 6.0),
    ("acc_3_jp2", "UBI_ACC3", 3.0, 8.0),
    ("acc_4_jp3", "UBI_ACC4", 3.0, 8.0),
    ("acc_5_jp4", "UBI_ACC5", 3.0, 8.0),
    ("acc_6_jp5", "UBI_ACC6", 3.0, 8.0),
    ("acc_7_jp6", "UBI_ACC7", 3.0, 8.0),
    ("acc_8_jp7", "UBI_ACC8", 3.0, 8.0),
    ("acc_9_jp8", "UBI_ACC9", 3.0, 8.0),
]


class UbisoftClient:
    """Ubisoft Connect API 客戶端（支援多 IP 多帳號憑證池：acc_1_jp + acc_2_tw + acc_3_jp2 輪詢分流與自動無縫 Failover）"""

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
        # 通道 1 (acc_1_jp)：既有 Oracle 主機 1 本機直連通道，完全維持原本行為與狀態檔
        self._ubi_provider = UbiServicesProvider(
            cache_db=self.cache_db,
            channel_name="acc_1_jp",
            proxy_url=None,
            session_file=None,
            use_sqlite_session=True,
        )
        self._providers: List[UbiServicesProvider] = [self._ubi_provider]
        self._ubi_provider_acc2: Optional[UbiServicesProvider] = None
        self._ubi_provider_acc3: Optional[UbiServicesProvider] = None
        for ch_name, env_prefix, def_conn_to, def_read_to in EXTRA_CHANNEL_SPECS:
            idx_num = env_prefix.replace("UBI_ACC", "")
            prov = self._init_extra_provider(
                channel_name=ch_name,
                env_prefix=env_prefix,
                default_session_file=DATA_DIR / f"local_session_acc{idx_num}.json",
                default_connect_timeout=def_conn_to,
                default_read_timeout=def_read_to,
            )
            if ch_name == "acc_2_tw":
                self._ubi_provider_acc2 = prov
            elif ch_name == "acc_3_jp2":
                self._ubi_provider_acc3 = prov
            if prov is not None:
                self._providers.append(prov)
        self._rr_index: int = 0
        self._consecutive_failures: Dict[str, int] = {p.channel_name: 0 for p in self._providers}

    def _init_extra_provider(
        self,
        channel_name: str,
        env_prefix: str,
        default_session_file: Path,
        default_connect_timeout: float = 2.5,
        default_read_timeout: float = 6.0,
    ) -> Optional[UbiServicesProvider]:
        """初始化獨立擴充通道（強制走各自 SOCKS5 代理、獨立狀態檔與短逾時，絕不與主通道共用）"""
        enabled_flag = os.getenv(f"{env_prefix}_ENABLED", "").strip().lower()
        if enabled_flag in ("false", "0", "no"):
            return None

        proxy_url = os.getenv(f"{env_prefix}_PROXY_URL", "").strip()
        rm_var = f"{env_prefix}_REMEMBER_ME_TICKET"
        rm_env = os.getenv(rm_var, "").strip()
        session_path_env = os.getenv(f"{env_prefix}_SESSION_PATH", "").strip()
        session_path = Path(session_path_env) if session_path_env else default_session_file

        if enabled_flag not in ("true", "1", "yes") and not (rm_env or session_path.exists()):
            return None

        try:
            connect_timeout = float(os.getenv(f"{env_prefix}_CONNECT_TIMEOUT", str(default_connect_timeout)))
        except ValueError:
            connect_timeout = default_connect_timeout
        try:
            read_timeout = float(os.getenv(f"{env_prefix}_READ_TIMEOUT", str(default_read_timeout)))
        except ValueError:
            read_timeout = default_read_timeout

        logger.info(
            "已啟用多通道憑證池：通道 [%s] 獨立狀態檔就緒（proxy=%s, connect_timeout=%.1fs）",
            channel_name,
            "socks5_enabled" if proxy_url else "direct",
            connect_timeout,
        )
        return UbiServicesProvider(
            cache_db=self.cache_db,
            channel_name=channel_name,
            proxy_url=proxy_url or None,
            session_file=session_path,
            use_sqlite_session=False,
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            env_remember_me_var=rm_var,
        )

    def get_channel_providers(self) -> List[UbiServicesProvider]:
        """回傳所有已啟用之 Ubisoft 通道實例清單"""
        return list(self._providers)

    def get_channels_health(self) -> Dict[str, Dict[str, Any]]:
        """回傳各通道之安全健康狀態（絕不暴露真實 IP、代理位址或機密字串）"""
        result: Dict[str, Dict[str, Any]] = {}
        for prov in self._providers:
            st = prov.get_channel_status()
            result[prov.channel_name] = {
                "ready": bool(st["ready"]),
                "remaining_seconds": int(st["remaining_seconds"]),
                "has_remember_me": bool(st["has_remember_me"]),
                "consecutive_failures": int(self._consecutive_failures.get(prov.channel_name, 0)),
            }
        return result

    def is_any_channel_ready(self) -> bool:
        """只要任一憑證通道仍有效就緒，網站即維持綠燈運作"""
        health = self.get_channels_health()
        return any(bool(v.get("ready")) for v in health.values())

    def _sync_token_file(self, ticket: str, session_id: str, expiration: str) -> None:
        """同步儲存主通道 token 至 data/token_cache.json"""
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
        查詢玩家戰績（支援雙通道輪詢分流與無縫 Failover）
        :param mode: 'auto' (預設), 'mock' (強制離線), 'live' (強制官方直連)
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

        # 2. 優先檢查共享 SQLite 快取（命中快取不消耗任何通道配額）
        if not force_refresh:
            cached_result = await self.cache_db.get_cached_player(username, platform)
            if cached_result:
                player_stats, updated_at = cached_result
                logger.info("命中特工 [%s (%s)] 本地快取 (更新於: %s)", username, platform.value, updated_at.isoformat())
                return player_stats

        # 3. 雙通道輪詢分流 + 異常立即無縫 Failover
        providers = self.get_channel_providers()
        start_idx = self._rr_index % len(providers)
        self._rr_index = (self._rr_index + 1) % len(providers)
        ordered_providers = providers[start_idx:] + providers[:start_idx]

        last_error: Optional[Exception] = None
        for idx, provider in enumerate(ordered_providers):
            ch_name = provider.channel_name
            try:
                stats = await provider.get_player_stats(
                    username=username,
                    platform=platform,
                    debug_raw=debug_raw,
                    force_refresh=True,
                )
                self._consecutive_failures[ch_name] = 0
                try:
                    from src.core.alerts import get_owner_alert_notifier
                    get_owner_alert_notifier().reset_channel_degraded_state(ch_name)
                except Exception:
                    pass

                # 僅主通道同步儲存至 token_cache.json
                if ch_name == "acc_1_jp":
                    session_row = await self.cache_db.get_valid_ubi_session(buffer_minutes=0)
                    if session_row:
                        ticket, session_id, exp_dt = session_row
                        self._sync_token_file(ticket, session_id, exp_dt.isoformat())

                return stats

            except PlayerNotFoundError:
                # 404 屬官方正常回應，不計入通道異常亦不切換備援
                self._consecutive_failures[ch_name] = 0
                raise

            except (
                CircuitBreakerError,
                UbisoftAuthError,
                CloudCredentialMaintenanceError,
                UbisoftAPIError,
                httpx.RequestError,
            ) as err:
                last_error = err
                fail_cnt = self._consecutive_failures.get(ch_name, 0) + 1
                self._consecutive_failures[ch_name] = fail_cnt
                try:
                    err_str = str(err)
                    ev_type = "rate_limit_429" if "429" in err_str else "channel_error"
                    await self.cache_db.record_telemetry_event(ev_type, ch_name)
                except Exception:
                    pass
                has_next = (idx + 1) < len(ordered_providers)
                if has_next:
                    next_ch = ordered_providers[idx + 1].channel_name
                    logger.warning(
                        "通道 [%s] 查詢失敗（連續 %d 次: %s），立即無縫切換至 [%s] 重試...",
                        ch_name,
                        fail_cnt,
                        err,
                        next_ch,
                    )
                if fail_cnt >= CHANNEL_DEGRADED_ALERT_THRESHOLD and len(ordered_providers) > 1:
                    try:
                        from src.core.alerts import get_owner_alert_notifier
                        await get_owner_alert_notifier().notify_channel_degraded(
                            channel_name=ch_name,
                            consecutive_failures=fail_cnt,
                            reason=str(err),
                        )
                    except Exception:
                        pass
                if has_next:
                    continue

        # 4. 所有通道皆失敗時：雲端模式發送站長告警並嘗試歷史快取備援
        if isinstance(last_error, (CircuitBreakerError, UbisoftAuthError, CloudCredentialMaintenanceError)):
            if is_cloud_mode() and not isinstance(last_error, CircuitBreakerError):
                try:
                    from src.core.alerts import get_owner_alert_notifier
                    await get_owner_alert_notifier().notify_credential_outage(str(last_error))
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

            if is_cloud_mode() and not isinstance(last_error, CircuitBreakerError):
                raise CloudCredentialMaintenanceError(
                    "系統憑證維護中（目前僅提供歷史快取查詢，資料庫尚無此特工歷史紀錄）。"
                ) from last_error

        assert last_error is not None
        raise last_error

    async def renew_via_remember_me(self, channel_name: Optional[str] = None):
        """使用 rememberMeTicket 執行單次 rm_v1 滾動續票（預設主通道，亦可指定通道名稱）"""
        if channel_name:
            for prov in self._providers:
                if prov.channel_name == channel_name:
                    return await prov.renew_via_remember_me()
            return None
        return await self._ubi_provider.renew_via_remember_me()

    async def reset_circuit_breaker(self) -> None:
        """手動解除所有通道熔斷冷卻鎖定"""
        for prov in self._providers:
            await self.cache_db.clear_circuit_breaker(prov._cb_auth_key)
            await self.cache_db.clear_circuit_breaker(prov._cb_query_key)
            self._consecutive_failures[prov.channel_name] = 0
        logger.info("已手動重設所有通道 auth 與 query 熔斷器。")

    async def close(self) -> None:
        """釋放所有通道連線資源"""
        for prov in self._providers:
            await prov.close()


# 全域單例
_global_client: Optional[UbisoftClient] = None


def get_ubi_client() -> UbisoftClient:
    """取得或初始化全域 UbisoftClient 實例"""
    global _global_client
    if _global_client is None:
        _global_client = UbisoftClient()
    return _global_client
