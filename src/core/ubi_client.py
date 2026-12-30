"""
Ubisoft API 認證與查詢客戶端 (src/core/ubi_client.py)
整合 public-ubiservices.ubi.com 空殼小號直連、token_cache.json 快取、速率限制與 SQLite 戰績快取
支援 auto / mock / live 模式切換與優雅降級
"""

import asyncio
from collections import OrderedDict
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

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
CHANNEL_DEGRADED_ALERT_THRESHOLD = 2
MAX_UPSTREAM_CONCURRENCY = 12
NEGATIVE_CACHE_TTL_SECONDS = 300
NEGATIVE_CACHE_MAX_SIZE = 2000

EXTRA_CHANNEL_SPECS = [
    ("acc_2_tw", "UBI_ACC2", 4.0, 10.0),
    ("acc_3_jp2", "UBI_ACC3", 3.0, 8.0),
    ("acc_4_jp3", "UBI_ACC4", 3.0, 8.0),
    ("acc_5_jp4", "UBI_ACC5", 3.0, 8.0),
    ("acc_6_jp5", "UBI_ACC6", 3.0, 8.0),
    ("acc_7_jp6", "UBI_ACC7", 3.0, 8.0),
    ("acc_8_jp7", "UBI_ACC8", 3.0, 8.0),
    ("acc_9_jp8", "UBI_ACC9", 3.0, 8.0),
    ("acc_10_sg", "UBI_ACC10", 3.0, 8.0),
    ("acc_11_us", "UBI_ACC11", 3.0, 8.0),
    ("acc_12_tw2", "UBI_ACC12", 4.0, 10.0),
]


class UbisoftClient:
    """Ubisoft Connect API 客戶端（支援多 IP 多帳號憑證池：acc_1_jp + acc_2_tw ~ acc_11_us 動態輪詢分流與自動無縫 Failover）"""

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
        # 通道 1 (acc_1_jp)：讀取 UBI_PROXY_URL（若未設定則維持直連）
        primary_proxy_url = os.getenv("UBI_PROXY_URL", "").strip() or None
        self._ubi_provider = UbiServicesProvider(
            cache_db=self.cache_db,
            channel_name="acc_1_jp",
            proxy_url=primary_proxy_url,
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
        self._auth_consecutive_failures: Dict[str, int] = {p.channel_name: 0 for p in self._providers}
        self._paused_channels: Set[str] = set()
        self._query_cooldown_until: Dict[str, float] = {}
        self._query_backoff_level: Dict[str, int] = {}
        try:
            env_conc = int(os.getenv("MAX_UPSTREAM_CONCURRENCY", str(MAX_UPSTREAM_CONCURRENCY)).strip())
        except ValueError:
            env_conc = MAX_UPSTREAM_CONCURRENCY
        self._max_upstream_concurrency: int = max(1, env_conc)
        self._upstream_semaphore: Optional[asyncio.Semaphore] = None
        self._upstream_semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
        self._bg_poll_semaphore: Optional[asyncio.Semaphore] = None
        self._bg_poll_semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
        self._active_interactive_queries: int = 0
        self._inflight_queries: Dict[Tuple[str, str], asyncio.Task] = {}
        self._negative_cache: OrderedDict[Tuple[str, str], Tuple[float, str]] = OrderedDict()
        self._negative_cache_ttl_seconds: float = float(NEGATIVE_CACHE_TTL_SECONDS)
        self._negative_cache_max_size: int = int(NEGATIVE_CACHE_MAX_SIZE)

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

    def get_verify_channel_provider(self, channel_id: Optional[str] = None) -> Optional[UbiServicesProvider]:
        """
        取得 Claim Profile 認領驗證專用通道實例：
        - 若明確傳入 channel_id（例如來自挑戰紀錄鎖定），嚴格回傳該通道
        - 否則依 UBI_VERIFY_CHANNEL_INDEX 解析（未設定時回傳 None，由輪詢機制自動挑選）
        """
        if not self._providers:
            return None
        if channel_id:
            clean_cid = channel_id.strip().lower()
            for prov in self._providers:
                if prov.channel_name.lower() == clean_cid:
                    return prov
            return None

        from src.config import get_ubi_verify_config
        target = str(get_ubi_verify_config().get("channel_index", "")).strip()
        if not target:
            return None
        for prov in self._providers:
            if prov.channel_name.lower() == target.lower():
                return prov
        try:
            idx = int(target)
        except ValueError:
            return self._providers[-1]
        if idx < 0:
            return self._providers[max(-len(self._providers), idx)]
        if idx == 0:
            return self._providers[0]
        if 1 <= idx <= len(self._providers):
            return self._providers[idx - 1]
        return self._providers[-1]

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
        """同步儲存主通道 token 至 data/token_cache.json（原子寫入）"""
        try:
            from src.core.browser_auth import atomic_write_json
            payload = {
                "ticket": ticket,
                "session_id": session_id,
                "expiration": expiration,
            }
            atomic_write_json(self.token_cache_path, payload)
        except Exception as e:
            logger.warning("寫入 token_cache.json 失敗: %s", e)

    def is_channel_paused(self, channel_name: str) -> bool:
        """檢查通道是否因連續登入／續期失敗達 2 次而進入 PAUSED 熔斷狀態"""
        return channel_name in self._paused_channels

    def is_channel_in_cooldown(self, channel_name: str) -> bool:
        """檢查通道是否處於 429／超時指數退避冷卻期內（期滿自動復原）"""
        until = self._query_cooldown_until.get(channel_name, 0.0)
        if until <= 0.0:
            return False
        if time.monotonic() >= until:
            self._query_cooldown_until.pop(channel_name, None)
            logger.info("通道 [%s] 429/超時冷卻期滿，自動重新納入輪詢探測復原。", channel_name)
            return False
        return True

    def record_channel_auth_success(self, channel_name: str) -> None:
        """認證／續期成功時重置失敗計數並解除 PAUSED 狀態"""
        self._auth_consecutive_failures[channel_name] = 0
        self._paused_channels.discard(channel_name)

    async def record_channel_auth_failure(self, channel_name: str, reason: str) -> bool:
        """
        記錄認證／續期失敗次數；連續失敗達 2 次立即標記為 PAUSED 停止重試，
        並發送 Discord Webhook 即時警報通知站長人工處理。
        """
        cnt = self._auth_consecutive_failures.get(channel_name, 0) + 1
        self._auth_consecutive_failures[channel_name] = cnt
        if cnt >= 2:
            newly_paused = channel_name not in self._paused_channels
            self._paused_channels.add(channel_name)
            logger.error(
                "通道 [%s] 連續登入/續期失敗 %d 次，已觸發防鎖帳熔斷標記為 PAUSED 並停止重試！(%s)",
                channel_name,
                cnt,
                reason,
            )
            if newly_paused:
                try:
                    from src.core.alerts import get_owner_alert_notifier
                    await get_owner_alert_notifier().notify_channel_paused(
                        channel_name=channel_name,
                        consecutive_failures=cnt,
                        reason=reason,
                    )
                except Exception:
                    pass
            return True
        return False

    async def renew_channel_two_layer(self, prov: UbiServicesProvider, force: bool = False) -> bool:
        """
        兩層全自動續期流程：
        1. 第 1 層：rm_v1 rememberMeTicket 滾動續票（適用全部已啟用通道）
        2. 第 2 層：若第 1 層失敗且 .env 備有帳密 (+TOTP_SECRET)，以純 HTTP Basic + pyotp 2FA 補登
        連續失敗 2 次立即標記為 PAUSED 並發送 Discord 警報。
        """
        ch_name = prov.channel_name
        if self.is_channel_paused(ch_name):
            return False

        res = await prov.renew_via_remember_me(force=force)
        if res:
            self.record_channel_auth_success(ch_name)
            return True

        res2 = await prov.relogin_with_credentials_and_2fa()
        if res2:
            self.record_channel_auth_success(ch_name)
            return True

        await self.record_channel_auth_failure(
            ch_name,
            "第 1 層 rm_v1 續期失敗，且第 2 層 2FA 補登失敗或未設定帳密",
        )
        return False

    async def get_all_channels_overview(self) -> List[Dict[str, Any]]:
        """彙整全部 9 通道（Active / Standby / Paused）狀態與最後續期時間，供 Discord 健康週報使用"""
        all_specs: List[tuple[int, str, str]] = [(1, "acc_1_jp", "通道 1")]
        for idx, (ch_name, _, _, _) in enumerate(EXTRA_CHANNEL_SPECS, start=2):
            all_specs.append((idx, ch_name, f"通道 {idx}"))

        prov_map = {p.channel_name: p for p in self._providers}
        overview: List[Dict[str, Any]] = []
        for idx, ch_name, label in all_specs:
            prov = prov_map.get(ch_name)
            last_renew = ""
            try:
                if hasattr(self.cache_db, "get_kv"):
                    last_renew = (await self.cache_db.get_kv(f"channel_last_renew:{ch_name}")) or ""
            except Exception:
                last_renew = ""

            if prov is None:
                state = "Standby"
            else:
                st = prov.get_channel_status()
                if not last_renew:
                    try:
                        sdata = prov._get_auth_manager().get_session_data() or {}
                        last_renew = str(sdata.get("updated_at") or "")
                    except Exception:
                        last_renew = ""
                if self.is_channel_paused(ch_name) or not bool(st.get("ready")):
                    state = "Paused"
                elif self.is_channel_in_cooldown(ch_name):
                    state = "Standby"
                else:
                    state = "Active"

            overview.append(
                {
                    "id": idx,
                    "channel_name": ch_name,
                    "label": label,
                    "state": state,
                    "online": state == "Active",
                    "last_renewed_at": last_renew,
                }
            )
        return overview

    @staticmethod
    def _normalize_single_flight_key(platform: Platform, username: str) -> Tuple[str, str]:
        """標準化 Single-Flight 快取鍵：(platform, player_name)，去頭尾空白並壓縮連續空白為單一空白（保留 Xbox/XBL 字間單一空格）。"""
        plat_str = platform.value.lower() if isinstance(platform, Platform) else str(platform).strip().lower()
        normalized_name = re.sub(r"\s+", " ", (username or "").strip()).lower()
        return (plat_str, normalized_name)

    def _get_upstream_semaphore(self) -> asyncio.Semaphore:
        """取得綁定於當前事件迴圈的上游併發限制器 asyncio.Semaphore(11)。"""
        loop = asyncio.get_running_loop()
        if self._upstream_semaphore is None or self._upstream_semaphore_loop is not loop:
            self._upstream_semaphore = asyncio.Semaphore(self._max_upstream_concurrency)
            self._upstream_semaphore_loop = loop
        return self._upstream_semaphore

    def _get_bg_poll_semaphore(self) -> asyncio.Semaphore:
        """專用背景輪詢鎖：同時最多僅允許 1 筆背景靜默查詢。"""
        loop = asyncio.get_running_loop()
        if self._bg_poll_semaphore is None or self._bg_poll_semaphore_loop is not loop:
            self._bg_poll_semaphore = asyncio.Semaphore(1)
            self._bg_poll_semaphore_loop = loop
        return self._bg_poll_semaphore

    def get_pool_health_for_background(self) -> Tuple[bool, str]:
        """
        背景低優先輪詢健康閘門：
        必須同時滿足：
        1. 非 Mock 模式且非維護模式（有就緒通道）
        2. 前景並發查詢數 <= BG_POLL_MAX_INTERACTIVE_INFLIGHT（預設 2）
        3. 健康通道數 >= BG_POLL_MIN_HEALTHY_CHANNELS（預設 4）
        """
        is_env_mock = os.getenv("MOCK_MODE", "false").lower() in ("true", "1", "yes")
        if self.use_mock or is_env_mock:
            return False, "mock_mode"

        try:
            max_inflight = max(0, int(os.getenv("BG_POLL_MAX_INTERACTIVE_INFLIGHT", "2")))
        except ValueError:
            max_inflight = 2
        if self._active_interactive_queries > max_inflight:
            return False, f"interactive_busy:{self._active_interactive_queries}>{max_inflight}"

        try:
            min_healthy = max(1, int(os.getenv("BG_POLL_MIN_HEALTHY_CHANNELS", "4")))
        except ValueError:
            min_healthy = 4

        healthy_count = 0
        for prov in self._providers:
            ch = prov.channel_name
            if self.is_channel_paused(ch) or self.is_channel_in_cooldown(ch):
                continue
            st = prov.get_channel_status()
            if bool(st.get("ready")):
                healthy_count += 1

        if healthy_count == 0:
            return False, "maintenance_no_ready_channel"
        if healthy_count < min_healthy:
            return False, f"insufficient_healthy_channels:{healthy_count}<{min_healthy}"
        return True, f"ok:{healthy_count}"

    async def fetch_player_stats_silent(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        profile_id: Optional[str] = None,
    ) -> PlayerStats:
        """
        背景靜默單次查詢：
        - 強制 write_cache=False（絕不更新 player_cache.updated_at）
        - 繞過 Single-Flight 去重字典
        - 絕不寫入 _negative_cache
        - 遇 429 或錯誤立即更新該通道退避並中斷（不做多通道連環 Failover）
        """
        async with self._get_bg_poll_semaphore():
            all_providers = self.get_channel_providers()
            from src.config import get_ubi_verify_config
            if get_ubi_verify_config().get("dedicate_channel") and len(all_providers) > 1:
                verify_prov = self.get_verify_channel_provider()
                if verify_prov is not None:
                    all_providers = [p for p in all_providers if p.channel_name != verify_prov.channel_name]
            providers = [
                p for p in all_providers
                if not self.is_channel_paused(p.channel_name) and not self.is_channel_in_cooldown(p.channel_name)
            ]
            if not providers:
                raise CircuitBreakerError(
                    "bg_silent_pool",
                    900,
                    "背景靜默輪詢無可用健康通道。",
                )
            pick_idx = self._rr_index % len(providers)
            self._rr_index = (self._rr_index + 1) % len(providers)
            provider = providers[pick_idx]
            ch_name = provider.channel_name

            try:
                stats = await provider.get_player_stats(
                    username=username,
                    platform=platform,
                    debug_raw=False,
                    force_refresh=True,
                    write_cache=False,
                    known_profile_id=(profile_id or "").strip() or None,
                )
                self._consecutive_failures[ch_name] = 0
                self._query_backoff_level[ch_name] = 0
                self._query_cooldown_until.pop(ch_name, None)
                return stats
            except PlayerNotFoundError:
                # 404 不計入通道異常、不寫入 _negative_cache、直接向上拋出給呼叫端處理
                self._consecutive_failures[ch_name] = 0
                raise
            except (
                CircuitBreakerError,
                UbisoftAuthError,
                CloudCredentialMaintenanceError,
                UbisoftAPIError,
                httpx.RequestError,
            ) as err:
                fail_cnt = self._consecutive_failures.get(ch_name, 0) + 1
                self._consecutive_failures[ch_name] = fail_cnt
                err_str = str(err)
                is_429_or_timeout = (
                    "429" in err_str
                    or isinstance(err, (httpx.RequestError, CircuitBreakerError))
                )
                if is_429_or_timeout:
                    lvl = self._query_backoff_level.get(ch_name, 0) + 1
                    self._query_backoff_level[ch_name] = lvl
                    cooldown_minutes = min(60, 15 * (2 ** (lvl - 1)))
                    self._query_cooldown_until[ch_name] = time.monotonic() + (cooldown_minutes * 60)
                    logger.warning(
                        "[BG Silent] 通道 [%s] 遭遇 429 或超時，立即進入 %d 分鐘冷卻並中止本輪（不做 Failover）。",
                        ch_name,
                        cooldown_minutes,
                    )
                raise

    def get_negative_cached_error(self, platform: Platform, username: str) -> Optional[str]:
        """查詢記憶體 Negative Cache（僅存放上游明確確認查無此人之短時效紀錄）。"""
        key = self._normalize_single_flight_key(platform, username)
        entry = self._negative_cache.get(key)
        if entry is None:
            return None
        expires_at, message = entry
        if time.monotonic() >= expires_at:
            self._negative_cache.pop(key, None)
            return None
        self._negative_cache.move_to_end(key)
        return message

    def set_negative_cache(self, platform: Platform, username: str, message: str) -> None:
        """寫入有界容量（LRU）的短時效 Negative Cache；容量達上限時自動淘汰最舊項目。"""
        if self._negative_cache_max_size <= 0 or self._negative_cache_ttl_seconds <= 0:
            return
        key = self._normalize_single_flight_key(platform, username)
        now_mono = time.monotonic()
        # 先清理已過期的前端項目，減少不必要的有效條目淘汰
        while self._negative_cache:
            oldest_key, (oldest_exp, _) = next(iter(self._negative_cache.items()))
            if now_mono >= oldest_exp:
                self._negative_cache.pop(oldest_key, None)
            else:
                break
        if key in self._negative_cache:
            self._negative_cache.move_to_end(key)
        self._negative_cache[key] = (now_mono + self._negative_cache_ttl_seconds, message)
        while len(self._negative_cache) > self._negative_cache_max_size:
            self._negative_cache.popitem(last=False)

    def clear_negative_cache(
        self, platform: Optional[Platform] = None, username: Optional[str] = None
    ) -> None:
        """清除指定或全部 Negative Cache 項目。"""
        if platform is not None and username is not None:
            key = self._normalize_single_flight_key(platform, username)
            self._negative_cache.pop(key, None)
        else:
            self._negative_cache.clear()

    async def get_player_stats(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        debug_raw: bool = True,
        mode: str = "auto",
        force_refresh: bool = False,
    ) -> PlayerStats:
        """
        查詢玩家戰績（支援雙通道輪詢分流、無縫 Failover、Single-Flight 合併與上游併發上限保護）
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

        # 2. 優先檢查 Single-Flight 進行中查詢（O(1) 記憶體查找，避免高併發下重複開 SQLite 查 miss）
        sf_key = self._normalize_single_flight_key(platform, username)
        loop = asyncio.get_running_loop()
        if not force_refresh:
            existing_task = self._inflight_queries.get(sf_key)
            if existing_task is not None and not existing_task.done() and existing_task.get_loop() is loop:
                logger.debug("Single-Flight 命中進行中查詢: %s", sf_key)
                return await asyncio.shield(existing_task)

            # 3. 檢查共享 SQLite 快取（命中快取不消耗任何通道配額，亦不受上游併發限制）
            cached_result = await self.cache_db.get_cached_player(username, platform)
            if cached_result:
                player_stats, updated_at = cached_result
                logger.info("命中特工 [%s (%s)] 本地快取 (更新於: %s)", username, platform.value, updated_at.isoformat())
                return player_stats

            neg_msg = self.get_negative_cached_error(platform, username)
            if neg_msg is not None:
                logger.debug("命中 Negative Cache [%s (%s)]，略過上游查詢", username, platform.value)
                raise PlayerNotFoundError(neg_msg)

        # 4. Single-Flight（進行中請求合併）：再檢一次避免 await 期間其他協程已建立 Task
        existing_task = self._inflight_queries.get(sf_key)
        if existing_task is not None and not existing_task.done() and existing_task.get_loop() is loop:
            logger.debug("Single-Flight 命中進行中查詢: %s", sf_key)
            return await asyncio.shield(existing_task)

        async def _run_upstream() -> PlayerStats:
            self._active_interactive_queries += 1
            try:
                async with self._get_upstream_semaphore():
                    return await self._query_upstream_player_stats(
                        username=username,
                        platform=platform,
                        debug_raw=debug_raw,
                    )
            finally:
                self._active_interactive_queries = max(0, self._active_interactive_queries - 1)
                if self._inflight_queries.get(sf_key) is asyncio.current_task():
                    self._inflight_queries.pop(sf_key, None)

        task = asyncio.create_task(_run_upstream())
        self._inflight_queries[sf_key] = task
        return await asyncio.shield(task)

    async def _query_upstream_player_stats(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        debug_raw: bool = True,
    ) -> PlayerStats:
        """實際打代理池／Ubisoft API 的上游查詢流程（受 Single-Flight 與 Semaphore(11) 保護）"""
        # 3. 多通道輪詢分流 + 429/超時自動隔離退避 + 異常立即無縫 Failover
        all_providers = self.get_channel_providers()
        from src.config import get_ubi_verify_config
        if get_ubi_verify_config().get("dedicate_channel") and len(all_providers) > 1:
            verify_prov = self.get_verify_channel_provider()
            if verify_prov is not None:
                all_providers = [p for p in all_providers if p.channel_name != verify_prov.channel_name]
        providers = [
            p for p in all_providers
            if not self.is_channel_paused(p.channel_name) and not self.is_channel_in_cooldown(p.channel_name)
        ]
        if not providers:
            last_error = CircuitBreakerError(
                "query_pool",
                900,
                "所有已啟用通道目前皆處於冷卻或 PAUSED 狀態。",
            )
            ordered_providers = []
        else:
            start_idx = self._rr_index % len(providers)
            self._rr_index = (self._rr_index + 1) % len(providers)
            ordered_providers = providers[start_idx:] + providers[:start_idx]
            last_error = None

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
                self._query_backoff_level[ch_name] = 0
                self._query_cooldown_until.pop(ch_name, None)
                try:
                    await self.cache_db.record_telemetry_event("channel_query", ch_name)
                except Exception:
                    pass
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

                self.clear_negative_cache(platform, username)
                return stats

            except PlayerNotFoundError as not_found_err:
                # 404 屬官方正常回應，不計入通道異常亦不切換備援，僅此明確查無此人時寫入短時效 Negative Cache
                self._consecutive_failures[ch_name] = 0
                self.set_negative_cache(platform, username, str(not_found_err))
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
                err_str = str(err)
                is_429_or_timeout = (
                    "429" in err_str
                    or isinstance(err, (httpx.RequestError, CircuitBreakerError))
                )
                if is_429_or_timeout:
                    lvl = self._query_backoff_level.get(ch_name, 0) + 1
                    self._query_backoff_level[ch_name] = lvl
                    cooldown_minutes = min(60, 15 * (2 ** (lvl - 1)))
                    self._query_cooldown_until[ch_name] = time.monotonic() + (cooldown_minutes * 60)
                    logger.warning(
                        "通道 [%s] 遭遇 429 或連線超時，已暫時移出輪詢並進入 %d 分鐘指數退避冷卻（第 %d 階）。",
                        ch_name,
                        cooldown_minutes,
                        lvl,
                    )
                try:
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
        """手動解除所有通道熔斷冷卻與 PAUSED 鎖定"""
        self._paused_channels.clear()
        self._auth_consecutive_failures.clear()
        self._query_cooldown_until.clear()
        self._query_backoff_level.clear()
        for prov in self._providers:
            await self.cache_db.clear_circuit_breaker(prov._cb_auth_key)
            await self.cache_db.clear_circuit_breaker(prov._cb_query_key)
            self._consecutive_failures[prov.channel_name] = 0
        logger.info("已手動重設所有通道 auth、query 熔斷器與 PAUSED 狀態。")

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
