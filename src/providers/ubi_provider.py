"""
Ubisoft Connect (public-ubiservices.ubi.com) 官方 API 資料提供者
實作嚴格防風控規格：Session SQLite 持久化復用、User-Agent、1.5 秒節流、雙向熔斷機制
"""

import asyncio
import base64
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import weakref

import aiosqlite
import httpx

from src.config import get_outbound_min_interval_seconds, is_cloud_mode

from src.models import Platform, PlayerStats
from src.providers.base import StatsProvider
from src.providers.ubi_config import (
    AUTH_CIRCUIT_TIMEOUT_MINUTES,
    DEFAULT_USER_AGENT,
    QUERY_CIRCUIT_TIMEOUT_MINUTES,
    REQUEST_THROTTLE_SECONDS,
    SDK_USER_AGENT,
    SPACE_ID,
    STAT_FIELD_MAPPING,
    UBI_APP_ID,
    UBI_AUTH_APP_ID,
    UBI_AUTH_URL,
    UBI_BASE_URL,
    UBI_PROFILES_URL,
    UBI_SPACES_STATS_URL,
    UBI_STATSCARD_URL,
    get_service_account_config,
    get_space_id_for_platform,
)
from src.storage.cache_db import CacheDB

logger = logging.getLogger("shd_audit.ubi_provider")


class CircuitBreakerError(Exception):
    """API 觸發熔斷冷卻異常（禁止發送外部請求）"""

    def __init__(self, target: str, remaining_seconds: int, reason: str):
        self.target = target
        self.remaining_seconds = remaining_seconds
        self.reason = reason
        minutes = remaining_seconds // 60
        secs = remaining_seconds % 60
        super().__init__(
            f"端點 [{target}] 已觸發強制熔斷保護！原因: {reason}。"
            f"冷卻剩餘時間: {minutes} 分 {secs} 秒。請勿頻繁發送請求以防帳號被封鎖。"
        )


class UbisoftAuthError(Exception):
    """Ubisoft 認證異常（帳密錯誤、2FA 阻擋或帳號受限）"""
    pass


class PlayerNotFoundError(Exception):
    """查無此特工名稱"""
    pass


class UbisoftAPIError(Exception):
    """Ubisoft 服務端請求或資料異常"""
    pass


class TicketExpiredError(Exception):
    """內部控制訊號：Ubisoft Ticket 已過期，可嘗試單次自動刷新"""
    pass


class CloudCredentialMaintenanceError(UbisoftAuthError):
    """雲端模式專屬：憑證尚未同步或已過期（顯示維護中提示，禁止自動登入）"""
    pass


class _GlobalOutboundThrottle:
    """單槽位獨立非同步出站排隊控制器（每個通道各自計算安全請求間隔，跨 EventLoop 安全）"""

    def __init__(self) -> None:
        self._loop_states: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[str, Dict[str, Any]]]" = (
            weakref.WeakKeyDictionary()
        )

    async def wait_turn(self, min_interval: float, channel_name: str = "default") -> None:
        if min_interval <= 0:
            return
        loop = asyncio.get_running_loop()
        loop_channels = self._loop_states.get(loop)
        if loop_channels is None:
            loop_channels = {}
            self._loop_states[loop] = loop_channels
        key = str(channel_name or "default")
        state = loop_channels.get(key)
        if state is None:
            state = {"lock": asyncio.Lock(), "last_time": 0.0}
            loop_channels[key] = state

        async with state["lock"]:
            now = loop.time()
            last_time = state["last_time"]
            if last_time > 0.0:
                elapsed = now - last_time
                if elapsed < min_interval:
                    await asyncio.sleep(min_interval - elapsed)
            state["last_time"] = loop.time()

    def reset(self) -> None:
        self._loop_states.clear()


_GLOBAL_OUTBOUND_THROTTLE = _GlobalOutboundThrottle()


class UbiServicesProvider(StatsProvider):
    """
    Ubisoft Connect 官方 API 統計提供者
    支援：1) 方案 C 服務專用空殼小號全自動授權與 rememberMeTicket 續期
          2) 本機桌面版 Ubisoft Connect / 瀏覽器驗證憑證無感讀取
          3) 嚴格防風控節流與雙向熔斷保護（失敗絕不背景死循環重試）
    """

    def __init__(
        self,
        app_id: str = UBI_APP_ID,
        space_id: str = SPACE_ID,
        cache_db: Optional[CacheDB] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
        channel_name: str = "acc_1_jp",
        proxy_url: Optional[str] = None,
        session_file: Optional[Path] = None,
        use_sqlite_session: bool = True,
        connect_timeout: float = 10.0,
        read_timeout: float = 15.0,
        env_remember_me_var: str = "UBI_REMEMBER_ME_TICKET",
        env_prefix: str = "",
    ):
        self.app_id = app_id
        self.space_id = space_id
        self.cache_db = cache_db or CacheDB()
        self._explicit_email = (email or "").strip()
        self._explicit_password = password or ""
        self.channel_name = (channel_name or "acc_1_jp").strip()
        self.proxy_url = (proxy_url or "").strip() or None
        self._session_file: Optional[Path] = Path(session_file) if session_file else None
        self.use_sqlite_session = bool(use_sqlite_session)
        self.connect_timeout = float(connect_timeout)
        self.read_timeout = float(read_timeout)
        self.env_remember_me_var = (env_remember_me_var or "UBI_REMEMBER_ME_TICKET").strip()
        if env_prefix:
            self.env_prefix = env_prefix.strip()
        elif self.env_remember_me_var.endswith("_REMEMBER_ME_TICKET") and self.env_remember_me_var != "UBI_REMEMBER_ME_TICKET":
            self.env_prefix = self.env_remember_me_var[: -len("_REMEMBER_ME_TICKET")]
        else:
            self.env_prefix = "UBI_SERVICE"
        self._cb_auth_key = "auth" if self.channel_name == "acc_1_jp" else f"auth:{self.channel_name}"
        self._cb_query_key = "query" if self.channel_name == "acc_1_jp" else f"query:{self.channel_name}"
        self._dedicated_auth_mgr = None
        self._http_client: Optional[httpx.AsyncClient] = None
        self._last_request_time: float = 0.0
        self._auth_lock: Optional[asyncio.Lock] = None

    def _get_auth_manager(self):
        """取得此通道專屬之 BrowserAuthManager（acc_1_jp 沿用全域單例；acc_2_tw 使用獨立狀態檔完全隔離）"""
        from src.core.browser_auth import BrowserAuthManager, get_browser_auth_manager
        if self._session_file is None:
            return get_browser_auth_manager()
        if self._dedicated_auth_mgr is None:
            self._dedicated_auth_mgr = BrowserAuthManager(
                session_file=self._session_file,
                sync_global_mirrors=self.use_sqlite_session,
            )
        return self._dedicated_auth_mgr

    def get_channel_status(self) -> Dict[str, Any]:
        """回傳此通道之安全健康狀態（絕不包含代理位址、IP 或憑證密鑰）"""
        auth_mgr = self._get_auth_manager()
        st = auth_mgr.get_status()
        has_env_rm = bool(os.getenv(self.env_remember_me_var, "").strip())
        return {
            "channel": self.channel_name,
            "ready": bool(st.get("is_authenticated")),
            "remaining_seconds": int(st.get("remaining_seconds", 0)),
            "has_remember_me": bool(st.get("has_remember_me")) or has_env_rm,
            "uses_proxy": bool(self.proxy_url),
        }

    def _get_auth_lock(self) -> asyncio.Lock:
        if self._auth_lock is None:
            self._auth_lock = asyncio.Lock()
        return self._auth_lock

    @property
    def client(self) -> httpx.AsyncClient:
        """取得或建立 httpx.AsyncClient 實例（依通道設定 SOCKS5 代理與短逾時）"""
        if self._http_client is None or self._http_client.is_closed:
            headers = {
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "application/json",
            }
            timeout = httpx.Timeout(
                connect=self.connect_timeout,
                read=self.read_timeout,
                write=self.connect_timeout,
                pool=self.connect_timeout,
            )
            client_kwargs: Dict[str, Any] = {"headers": headers, "timeout": timeout}
            if self.proxy_url:
                client_kwargs["proxy"] = self.proxy_url
            self._http_client = httpx.AsyncClient(**client_kwargs)
        return self._http_client

    async def _throttle(self) -> None:
        """單槽位獨立出站排隊限流：每個通道對 Ubisoft API 出站每 N 秒（預設 3 秒）最多 1 筆"""
        await _GLOBAL_OUTBOUND_THROTTLE.wait_turn(
            get_outbound_min_interval_seconds(),
            channel_name=self.channel_name,
        )

    def _get_effective_service_credentials(self) -> Tuple[str, str, str]:
        """取得服務小號憑證設定：(email, password, remember_me_ticket)"""
        if self.channel_name != "acc_1_jp":
            email = self._explicit_email or os.getenv(f"{self.env_prefix}_EMAIL", "").strip()
            password = self._explicit_password or os.getenv(f"{self.env_prefix}_PASSWORD", "")
            rm_ticket = ""
            try:
                rm_ticket = self._get_auth_manager().get_remember_me_ticket()
            except Exception:
                pass
            if not rm_ticket:
                rm_ticket = os.getenv(self.env_remember_me_var, "").strip()
            return email, password, rm_ticket
        cfg = get_service_account_config()
        email = self._explicit_email or cfg.get("email", "")
        password = self._explicit_password or cfg.get("password", "")
        rm_ticket = cfg.get("remember_me_ticket", "")
        if not rm_ticket:
            try:
                rm_ticket = self._get_auth_manager().get_remember_me_ticket()
            except Exception:
                pass
        return email, password, rm_ticket

    def _get_channel_totp_secret(self) -> str:
        """取得此通道於 .env 設定之 TOTP 密鑰（未設定時回傳空字串）"""
        if self.channel_name == "acc_1_jp":
            return os.getenv("UBI_SERVICE_TOTP_SECRET", "").strip()
        return os.getenv(f"{self.env_prefix}_TOTP_SECRET", "").strip()

    async def _persist_authenticated_session(
        self,
        ticket: str,
        session_id: str,
        expiration: Optional[str],
        profile_id: str = "",
        remember_me_ticket: str = "",
        app_id: str = UBI_AUTH_APP_ID,
    ) -> Tuple[str, str, str]:
        """將新取得的官方 Session 持久化至此通道獨立狀態檔（acc_1_jp 同步寫入 SQLite）"""
        final_exp = expiration or (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        if self.use_sqlite_session:
            await self.cache_db.save_ubi_session(ticket, session_id or "service-session", final_exp)
        try:
            from src.core.browser_auth import parse_ticket_claims
            claims = parse_ticket_claims(ticket)
            final_app_id = claims.get("aid") or app_id or self.app_id
            final_sid = session_id or claims.get("sid") or ""
            self._get_auth_manager().save_session(
                ticket=ticket,
                session_id=final_sid,
                expiration=final_exp,
                profile_id=profile_id,
                ubi_app_id=final_app_id,
                remember_me_ticket=remember_me_ticket or None,
            )
            self.app_id = final_app_id
            try:
                if hasattr(self.cache_db, "set_kv"):
                    await self.cache_db.set_kv(
                        f"channel_last_renew:{self.channel_name}",
                        datetime.now(timezone.utc).isoformat(),
                    )
            except Exception:
                pass
            try:
                from src.core.alerts import get_owner_alert_notifier
                notifier = get_owner_alert_notifier()
                notifier.reset_channel_degraded_state(self.channel_name)
                if self.channel_name == "acc_1_jp":
                    notifier.reset_credential_outage_state()
            except Exception:
                pass
            return ticket, final_sid, final_app_id
        except Exception as e:
            logger.debug("[%s] 同步憑證至 BrowserAuthManager 失敗: %s", self.channel_name, e)
            self.app_id = app_id
            return ticket, session_id, app_id

    async def _request_session_endpoint(
        self,
        auth_header: str,
        is_remember_me: bool = False,
        ubi_app_id: Optional[str] = None,
        totp_secret: str = "",
    ) -> Optional[Tuple[str, str, str]]:
        """
        向 POST /v3/profiles/sessions 請求新 Session（共用核心：內建每通道獨立 auth 熔斷保護與 2FA/風控偵測）
        """
        cb_auth = await self.cache_db.check_circuit_breaker(self._cb_auth_key)
        if cb_auth:
            rem_sec, reason = cb_auth
            raise CircuitBreakerError(self._cb_auth_key, rem_sec, reason)

        await self._throttle()
        effective_app_id = (ubi_app_id or "").strip() or UBI_AUTH_APP_ID
        headers = {
            "Content-Type": "application/json",
            "Ubi-AppId": effective_app_id,
            "Authorization": auth_header,
            "User-Agent": SDK_USER_AGENT,
        }

        try:
            resp = await self.client.post(UBI_AUTH_URL, headers=headers, json={"rememberMe": True})
        except httpx.RequestError as exc:
            raise UbisoftAuthError(f"[{self.channel_name}] 連線至 Ubisoft 認證伺服器失敗: {exc}") from exc

        if resp.status_code == 200:
            data = resp.json()
            if data.get("twoFactorAuthenticationTicket") and not data.get("ticket"):
                clean_secret = (totp_secret or self._get_channel_totp_secret()).replace(" ", "").strip()
                if not clean_secret:
                    reason = "空殼小號已開啟兩步驟驗證 (2FA)"
                    await self.cache_db.trip_circuit_breaker(self._cb_auth_key, AUTH_CIRCUIT_TIMEOUT_MINUTES, reason)
                    raise UbisoftAuthError(
                        "空殼小號已開啟兩步驟驗證 (2FA)，無法無人值守登入！請先關閉該小號的 2FA，或改用【本機驗證 (/auth)】貼入長期 Token。"
                    )

                import pyotp
                two_fa_ticket = str(data.get("twoFactorAuthenticationTicket")).strip()
                totp_code = pyotp.TOTP(clean_secret).now()
                await self._throttle()
                two_fa_headers = {
                    "Content-Type": "application/json",
                    "Ubi-AppId": effective_app_id,
                    "Authorization": f"ubi_2fa_v1 t={two_fa_ticket}",
                    "Ubi-2faCode": totp_code,
                    "User-Agent": SDK_USER_AGENT,
                }
                try:
                    resp2 = await self.client.post(UBI_AUTH_URL, headers=two_fa_headers, json={"rememberMe": True})
                except httpx.RequestError as exc:
                    raise UbisoftAuthError(f"[{self.channel_name}] 2FA 驗證連線失敗: {exc}") from exc

                if resp2.status_code == 429:
                    reason = f"[{self.channel_name}] HTTP 429 - 2FA 認證端點請求頻率過高"
                    await self.cache_db.trip_circuit_breaker(self._cb_auth_key, AUTH_CIRCUIT_TIMEOUT_MINUTES, reason)
                    raise CircuitBreakerError(self._cb_auth_key, AUTH_CIRCUIT_TIMEOUT_MINUTES * 60, reason)
                if resp2.status_code != 200:
                    reason = f"[{self.channel_name}] 2FA TOTP 驗證遭拒 (HTTP {resp2.status_code})"
                    await self.cache_db.trip_circuit_breaker(self._cb_auth_key, AUTH_CIRCUIT_TIMEOUT_MINUTES, reason)
                    raise UbisoftAuthError(f"[{self.channel_name}] 2FA TOTP 驗證失敗 (HTTP {resp2.status_code})")
                data = resp2.json()

            ticket = (data.get("ticket") or "").strip()
            if not ticket:
                raise UbisoftAuthError("Ubisoft 認證回應未包含有效 Ticket！")

            session_id = (data.get("sessionId") or "").strip()
            expiration = data.get("expiration")
            profile_id = data.get("profileId", "")
            new_rm = (data.get("rememberMeTicket") or "").strip()
            logger.info(
                "[%s] 已成功透過 %s 取得最新 Ubisoft Session (Ubi-AppId=%s)！",
                self.channel_name,
                "RememberMe 續期" if is_remember_me else "服務空殼小號登入",
                effective_app_id,
            )
            return await self._persist_authenticated_session(
                ticket=ticket,
                session_id=session_id,
                expiration=expiration,
                profile_id=profile_id,
                remember_me_ticket=new_rm,
                app_id=effective_app_id,
            )

        if resp.status_code == 429:
            reason = f"[{self.channel_name}] HTTP 429 - 認證端點請求頻率過高"
            await self.cache_db.trip_circuit_breaker(self._cb_auth_key, AUTH_CIRCUIT_TIMEOUT_MINUTES, reason)
            raise CircuitBreakerError(self._cb_auth_key, AUTH_CIRCUIT_TIMEOUT_MINUTES * 60, reason)

        # RememberMe 過期失效時僅清掉此通道的舊票，絕不影響另一通道
        if is_remember_me and resp.status_code in (401, 403):
            err_excerpt = (resp.text or "")[:160].replace("\n", " ")
            logger.warning(
                "[%s] RememberMeTicket 已失效或被拒 (狀態碼 %s, Ubi-AppId=%s, 回應=%s)，已停止重試並清除舊票。",
                self.channel_name,
                resp.status_code,
                effective_app_id,
                err_excerpt,
            )
            try:
                self._get_auth_manager().clear_remember_me_ticket()
            except Exception:
                pass
            return None

        # Basic auth 遭遇 401/403 時，立即觸發 auth 熔斷鎖定，嚴禁重複試錯導致帳號被鎖
        reason = f"[{self.channel_name}] 服務小號登入遭拒 (HTTP {resp.status_code})"
        await self.cache_db.trip_circuit_breaker(self._cb_auth_key, AUTH_CIRCUIT_TIMEOUT_MINUTES, reason)
        if resp.status_code == 401:
            raise UbisoftAuthError(
                "空殼小號帳號或密碼錯誤 (HTTP 401)，已啟動 60 分鐘 auth 安全熔斷保護，請檢查 .env 或 /auth 設定。"
            )
        raise UbisoftAuthError(
            f"空殼小號登入遭官方風控或驗證攔截 (HTTP {resp.status_code})，已啟動安全熔斷，請改用 /auth 匯入 Token。"
        )

    async def _acquire_session_automatically(self, allow_launcher_sync: bool = True) -> Optional[Tuple[str, str, str]]:
        """
        依序自動獲取可用 Session：
        1. rememberMeTicket 純 API 續期
        2. .env 空殼服務小號 (UBI_SERVICE_EMAIL / UBI_SERVICE_PASSWORD) 自動登入
        3. 本機 Ubisoft Connect 桌面端快取同步
        """
        async with self._get_auth_lock():
            email, password, rm_ticket = self._get_effective_service_credentials()

            if rm_ticket:
                renewed = await self._request_session_endpoint(f"rm_v1 t={rm_ticket}", is_remember_me=True)
                if renewed:
                    return renewed

            if email and password:
                raw_cred = f"{email}:{password}".encode("utf-8")
                basic_token = base64.b64encode(raw_cred).decode("ascii")
                logged_in = await self._request_session_endpoint(f"Basic {basic_token}", is_remember_me=False)
                if logged_in:
                    return logged_in

            if allow_launcher_sync:
                try:
                    from src.core.browser_auth import get_browser_auth_manager, parse_ticket_claims
                    auth_mgr = get_browser_auth_manager()
                    if auth_mgr.try_sync_from_launcher():
                        ticket_tuple = await auth_mgr.get_valid_ticket()
                        if ticket_tuple:
                            ticket, sid, _, aid = ticket_tuple
                            claims = parse_ticket_claims(ticket)
                            final_app_id = aid or claims.get("aid") or self.app_id
                            final_sid = sid or claims.get("sid") or ""
                            self.app_id = final_app_id
                            return ticket, final_sid, final_app_id
                except Exception as e:
                    logger.debug("自動同步本機桌面版失敗: %s", e)

            return None

    async def verify_and_login_service_account(self, email: str = "", password: str = "", remember_me_ticket: str = "") -> Tuple[str, str, str]:
        """供 Web 設定頁即時驗證空殼小號並完成初次取票（會先解除舊 auth 熔斷鎖定）"""
        await self.cache_db.clear_circuit_breaker("auth")
        if remember_me_ticket.strip():
            res = await self._request_session_endpoint(f"rm_v1 t={remember_me_ticket.strip()}", is_remember_me=True)
            if res:
                return res
        if email.strip() and password:
            raw_cred = f"{email.strip()}:{password}".encode("utf-8")
            basic_token = base64.b64encode(raw_cred).decode("ascii")
            res = await self._request_session_endpoint(f"Basic {basic_token}", is_remember_me=False)
            if res:
                return res
        raise UbisoftAuthError("無法使用提供的空殼小號憑證完成授權，請檢查信箱、密碼或 RememberMeTicket 是否正確。")

    async def _invalidate_cached_session(self) -> None:
        """清除已過期的短期 Ticket（保留 rememberMeTicket 供續期使用；僅操作此通道自身狀態）"""
        if self.use_sqlite_session:
            try:
                async with self.cache_db._connect() as db:
                    await db.execute("DELETE FROM ubi_session")
                    await db.commit()
            except Exception:
                pass
        try:
            auth_mgr = self._get_auth_manager()
            session = auth_mgr.get_session_data()
            if session and session.get("ticket"):
                session["ticket"] = ""
                session["expiration"] = ""
                with open(auth_mgr.session_file, "w", encoding="utf-8") as f:
                    json.dump(session, f, indent=2)
        except Exception:
            pass

    async def renew_via_remember_me(self, force: bool = False) -> Optional[Tuple[str, str, str]]:
        """
        使用長效 rememberMeTicket (Authorization: rm_v1 t=...) 自主換發新 Ticket 與滾動 rememberMeTicket。
        - 單次呼叫最多向 Ubisoft 請求 1 次，絕不無限重試，避免觸發帳號風控鎖定。
        - 支援每通道獨立狀態檔與 SOCKS5 代理；換票失敗則回傳 None。
        """
        async with self._get_auth_lock():
            from src.core.browser_auth import parse_ticket_claims
            auth_mgr = self._get_auth_manager()

            # 雙重檢查：若其他併發協程剛完成續期（剩餘 >= 20 分鐘），非強制每日滑動續期時直接沿用新票
            if not force:
                status = auth_mgr.get_status()
                if status.get("is_authenticated") and int(status.get("remaining_seconds", 0)) >= 1200:
                    ticket_tuple = await auth_mgr.get_valid_ticket()
                    if ticket_tuple:
                        ticket, sid, _, aid = ticket_tuple
                        claims = parse_ticket_claims(ticket)
                        final_app_id = aid or claims.get("aid") or self.app_id
                        final_sid = sid or claims.get("sid") or ""
                        self.app_id = final_app_id
                        return ticket, final_sid, final_app_id

            rm_ticket = auth_mgr.get_remember_me_ticket()
            if not rm_ticket:
                rm_ticket = os.getenv(self.env_remember_me_var, "").strip()
            if not rm_ticket:
                return None

            session_data = auth_mgr.get_session_data() or {}
            stored_aid = (session_data.get("ubi_app_id") or "").strip()
            ticket_aid = parse_ticket_claims(session_data.get("ticket") or "").get("aid", "").strip()
            rm_app_id = stored_aid or ticket_aid or UBI_AUTH_APP_ID

            try:
                return await self._request_session_endpoint(
                    f"rm_v1 t={rm_ticket}",
                    is_remember_me=True,
                    ubi_app_id=rm_app_id,
                )
            except (CircuitBreakerError, UbisoftAuthError, httpx.RequestError) as exc:
                logger.warning("[%s] RememberMe 滾動續票失敗，立即停止重試: %s", self.channel_name, exc)
                return None

    async def relogin_with_credentials_and_2fa(self) -> Optional[Tuple[str, str, str]]:
        """
        第 2 層備援：當第 1 層 rm_v1 續期失敗時，若 .env 有設定此通道之 EMAIL / PASSWORD / TOTP_SECRET，
        透過專屬出口代理以純 HTTP (Basic Auth + pyotp 2FA) 完成補登並取回最新 rememberMeTicket。
        未設定帳密之通道會立即回傳 None 維持安全降級。
        """
        email, password, _ = self._get_effective_service_credentials()
        if not (email and password):
            return None

        totp_secret = self._get_channel_totp_secret()
        async with self._get_auth_lock():
            basic_token = base64.b64encode(f"{email}:{password}".encode("utf-8")).decode("utf-8")
            try:
                return await self._request_session_endpoint(
                    f"Basic {basic_token}",
                    is_remember_me=False,
                    ubi_app_id=UBI_AUTH_APP_ID,
                    totp_secret=totp_secret,
                )
            except (CircuitBreakerError, UbisoftAuthError, httpx.RequestError) as exc:
                logger.warning("[%s] 第 2 層帳密/2FA 純 HTTP 補登失敗: %s", self.channel_name, exc)
                return None

    async def get_valid_session(self) -> Tuple[str, str, str]:
        """
        獲取此通道有效之 Ubi Session (ticket, session_id, app_id)
        - 若距離真實 expiration 不足 20 分鐘且存有 rememberMeTicket，主動觸發單次 rm_v1 滾動續票。
        - 雲端模式支援 rm_v1 自主續票（失敗即拋出 CloudCredentialMaintenanceError 交由上層 Failover）。
        """
        # 1. 優先從此通道專屬之 browser_auth_manager 取得
        try:
            from src.core.browser_auth import parse_ticket_claims
            auth_mgr = self._get_auth_manager()
            status = auth_mgr.get_status()
            if status.get("is_authenticated"):
                rem_sec = int(status.get("remaining_seconds", 0))
                if rem_sec < 1200 and (auth_mgr.get_remember_me_ticket() or os.getenv(self.env_remember_me_var, "").strip()):
                    logger.info("[%s] Ticket 距離到期僅剩 %s 秒 (< 20 分鐘)，主動執行 rm_v1 滾動續票...", self.channel_name, rem_sec)
                    renewed = await self.renew_via_remember_me()
                    if renewed:
                        return renewed
                ticket_tuple = await auth_mgr.get_valid_ticket()
                if ticket_tuple:
                    ticket, session_id, _, app_id = ticket_tuple
                    claims = parse_ticket_claims(ticket)
                    final_app_id = app_id or claims.get("aid") or self.app_id
                    final_sid = session_id or claims.get("sid") or ""
                    self.app_id = final_app_id
                    return ticket, final_sid, final_app_id
        except Exception as e:
            logger.debug("[%s] 讀取憑證狀態檔時發生輕微例外: %s", self.channel_name, e)

        # 2. 僅 acc_1_jp 嘗試從 SQLite 快取讀取有效 Session（acc_2_tw 完全獨立，絕不共用）
        if self.use_sqlite_session:
            cached_session = await self.cache_db.get_valid_ubi_session(buffer_minutes=2)
            if cached_session:
                ticket, session_id, exp_dt = cached_session
                rem_sec = int((exp_dt - datetime.now(timezone.utc)).total_seconds())
                if rem_sec < 1200:
                    renewed = await self.renew_via_remember_me()
                    if renewed:
                        return renewed
                from src.core.browser_auth import parse_ticket_claims
                claims = parse_ticket_claims(ticket)
                final_app_id = claims.get("aid") or self.app_id
                final_sid = session_id or claims.get("sid") or ""
                self.app_id = final_app_id
                try:
                    from src.core.alerts import get_owner_alert_notifier
                    get_owner_alert_notifier().reset_credential_outage_state()
                except Exception:
                    pass
                return ticket, final_sid, final_app_id

        # 3. 雲端公開模式 (DEPLOY_MODE=cloud)：僅允許單次 rm_v1 滾動續票，失敗立即切維護／Failover
        if is_cloud_mode():
            renewed = await self.renew_via_remember_me()
            if renewed:
                return renewed
            raise CloudCredentialMaintenanceError(
                f"[{self.channel_name}] 通道憑證維護中，請稍候或切換備援通道。"
            )

        # 4. 本機模式：嘗試方案 C 自動取票
        acquired = await self._acquire_session_automatically(allow_launcher_sync=(self.channel_name == "acc_1_jp"))
        if acquired:
            return acquired

        # 5. 全部不可用時才提示前往 /auth
        raise UbisoftAuthError(
            f"[{self.channel_name}] 本機尚未設定服務小號或官方憑證已過期！請前往【本機驗證 (/auth)】完成登入授權。"
        )

    async def get_player_stats(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        debug_raw: bool = False,
        force_refresh: bool = False,
        write_cache: bool = True,
        known_profile_id: Optional[str] = None,
    ) -> PlayerStats:
        """
        獲取特工完整戰績數據（預設命中 4 小時快取；force_refresh=True 時強制直連 Ubisoft 並覆寫快取；
        write_cache=False 時為背景靜默模式：絕不觸碰公開快取，且若提供 known_profile_id 僅發起 1 次 stats 請求）
        """
        # 1. 查詢本地 SQLite 快取（預設 TTL 4 小時；force_refresh 或 write_cache=False 時繞過快取）
        if not force_refresh and write_cache:
            cached_result = await self.cache_db.get_cached_player(username, platform)
            if cached_result:
                player_stats, updated_at = cached_result
                logger.info("命中特工 [%s (%s)] 本地快取 (更新於: %s)", username, platform.value, updated_at.isoformat())
                return player_stats

        # 2. 檢查此通道查詢端點熔斷狀態
        cb_status = await self.cache_db.check_circuit_breaker(self._cb_query_key)
        if cb_status:
            rem_sec, reason = cb_status
            raise CircuitBreakerError(self._cb_query_key, rem_sec, reason)

        # 3. 獲取有效 Session，若遇 401 Ticket Expired：本機模式自動續期重試；雲端模式絕不自動登入
        ticket, session_id, app_id = await self.get_valid_session()

        user_id = ""
        clean_known_pid = (known_profile_id or "").strip()
        direct_stats_only = (not write_cache) and bool(clean_known_pid)
        for attempt in range(2):
            try:
                if direct_stats_only:
                    # 靜默模式且已知 profile_id：嚴格限定 1 次 API 請求，遇 404 不回退打 _fetch_profile()
                    profile_id = clean_known_pid
                    official_username = username
                    stats_dict, raw_payload = await self._fetch_stats_data(
                        profile_id,
                        ticket,
                        session_id,
                        platform=platform,
                        app_id=app_id,
                        strict_errors=True,
                    )
                else:
                    profile_id, official_username, user_id = await self._fetch_profile(
                        username, platform, ticket, session_id, app_id=app_id
                    )
                    stats_dict, raw_payload = await self._fetch_stats_data(
                        profile_id, ticket, session_id, platform=platform, app_id=app_id
                    )
                break
            except TicketExpiredError:
                await self._invalidate_cached_session()
                if attempt == 1:
                    if is_cloud_mode():
                        raise CloudCredentialMaintenanceError(
                            "系統憑證維護中（目前僅提供歷史快取查詢），請管理員從本機同步最新憑證。"
                        )
                    raise UbisoftAuthError(
                        "Ubisoft 登入憑證已過期且自動續期未能成功，請前往【本機驗證 (/auth)】檢查空殼小號或重新授權。"
                    )
                if is_cloud_mode():
                    logger.info("雲端偵測到 Ticket 收到 401，嘗試單次 rm_v1 滾動續票並重試查詢...")
                    refreshed = await self.renew_via_remember_me()
                    if not refreshed:
                        raise CloudCredentialMaintenanceError(
                            "系統憑證維護中（目前僅提供歷史快取查詢），請管理員從本機同步最新憑證。"
                        )
                else:
                    logger.info("偵測到 Ticket 已過期 (401)，正在啟動背景自動續期並重試查詢...")
                    refreshed = await self._acquire_session_automatically(allow_launcher_sync=False)
                    if not refreshed:
                        raise UbisoftAuthError(
                            "Ubisoft Ticket 已過期，請前往【本機驗證 (/auth)】設定空殼服務小號或更新憑證。"
                        )
                ticket, session_id, app_id = refreshed

        # 6. 建構 PlayerStats 物件
        player_stats = self._build_player_stats(
            profile_id=profile_id,
            official_username=official_username,
            platform=platform,
            stats_dict=stats_dict,
            raw_data=raw_payload if debug_raw else None,
        )

        # 6b. 若此平台總遊玩時間為 0 且無任何戰績，檢查同 userId 是否於其他平台有帳號，附上友善提示資訊
        has_no_stats = (
            float(player_stats.total_playtime_hours or 0.0) <= 0.0
            and int(player_stats.npc_kills or 0) == 0
            and int(player_stats.pvp_kills or 0) == 0
            and int(player_stats.weapon_hits or 0) == 0
            and int(player_stats.headshot_hits or 0) == 0
            and int(player_stats.shd_level or 0) == 0
            and int(player_stats.commendation_score or 0) == 0
            and int(player_stats.xp_ow or 0) == 0
            and int(player_stats.dz_xp or 0) == 0
        )
        if has_no_stats:
            linked_others: List[Dict[str, str]] = []
            if user_id:
                linked_others = await self._fetch_linked_other_platforms(
                    user_id=user_id,
                    current_platform=platform,
                    ticket=ticket,
                    session_id=session_id,
                    app_id=app_id,
                )
            if player_stats.raw_data is None:
                player_stats.raw_data = {}
            if isinstance(player_stats.raw_data, dict):
                player_stats.raw_data["_no_stats_on_platform"] = True
                player_stats.raw_data["_linked_other_platforms"] = linked_others
            # 無《全境封鎖 2》遊玩紀錄之空帳號不寫入正常玩家快取／戰績列表
            return player_stats

        # 7. 寫入快取與更名歷史（write_cache=False 時嚴格跳過，絕不更新 player_cache.updated_at）
        if write_cache:
            await self.cache_db.set_cached_player(player_stats)
        return player_stats

    async def _fetch_profile(
        self,
        username: str,
        platform: Platform,
        ticket: str,
        session_id: str,
        app_id: Optional[str] = None,
    ) -> Tuple[str, str, str]:
        """向 /v3/profiles 查詢使用者的 profileId、平台正式名稱與 userId（具備 AppId 自動容錯與重試）"""
        await self._throttle()
        current_app_id = app_id or self.app_id or "f35adcb5-1911-440c-b1c9-48fdc1701c68"
        headers = {
            "Content-Type": "application/json",
            "Ubi-AppId": current_app_id,
            "Ubi-SessionId": session_id,
            "Ubi-RequestedPlatformType": platform.value,
            "Authorization": f"Ubi_v1 t={ticket}",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        params = {
            "namesOnPlatform": username,
            "platformType": platform.value,
        }

        try:
            response = await self.client.get(UBI_PROFILES_URL, headers=headers, params=params)
        except httpx.RequestError as exc:
            raise UbisoftAPIError(f"向 Ubisoft 查詢特工 Profile 失敗: {exc}") from exc

        # 若遭遇 AppId 400 錯誤，嘗試候補 AppId 重試
        if response.status_code == 400 and "Ubi-AppId" in response.text:
            fallback_app_id = "f35adcb5-1911-440c-b1c9-48fdc1701c68" if current_app_id != "f35adcb5-1911-440c-b1c9-48fdc1701c68" else "314d4fef-e568-454a-ae06-43e3bece12a6"
            logger.warning("Ubi-AppId [%s] 遭伺服器拒絕，自動切換至候補 AppId [%s] 重試...", current_app_id, fallback_app_id)
            headers["Ubi-AppId"] = fallback_app_id
            self.app_id = fallback_app_id
            try:
                response = await self.client.get(UBI_PROFILES_URL, headers=headers, params=params)
            except Exception:
                pass

        if response.status_code == 401:
            raise TicketExpiredError(response.text)

        if response.status_code == 429:
            reason = f"[{self.channel_name}] HTTP 429 - 查詢 Profile 頻率過高"
            await self.cache_db.trip_circuit_breaker(self._cb_query_key, QUERY_CIRCUIT_TIMEOUT_MINUTES, reason)
            raise CircuitBreakerError(self._cb_query_key, QUERY_CIRCUIT_TIMEOUT_MINUTES * 60, reason)

        if response.status_code != 200:
            raise UbisoftAPIError(f"查詢特工 Profile 異常 (狀態碼: {response.status_code}): {response.text}")

        data = response.json()
        profiles = data.get("profiles", [])
        if not profiles:
            raise PlayerNotFoundError(f"找不到名為 [{username}] 的特工 (平台: {platform.value})，請確認拼寫是否正確！")

        profile = profiles[0]
        profile_id = profile["profileId"]
        official_name = profile.get("nameOnPlatform", username)
        user_id = str(profile.get("userId") or "")
        return profile_id, official_name, user_id

    async def _fetch_linked_other_platforms(
        self,
        user_id: str,
        current_platform: Platform,
        ticket: str,
        session_id: str,
        app_id: Optional[str] = None,
    ) -> List[Dict[str, str]]:
        """查詢同一 Ubisoft userId 底下關聯的其他遊戲平台（uplay / psn / xbl），供 0 時數誤選平台提示使用"""
        if not user_id:
            return []
        try:
            await self._throttle()
            current_app_id = app_id or self.app_id or "f35adcb5-1911-440c-b1c9-48fdc1701c68"
            headers = {
                "Content-Type": "application/json",
                "Ubi-AppId": current_app_id,
                "Ubi-SessionId": session_id,
                "Authorization": f"Ubi_v1 t={ticket}",
                "User-Agent": DEFAULT_USER_AGENT,
            }
            resp = await self.client.get(UBI_PROFILES_URL, headers=headers, params={"userId": user_id})
            if resp.status_code != 200:
                return []
            profiles = resp.json().get("profiles", [])
            supported = {"uplay", "psn", "xbl"}
            others: List[Dict[str, str]] = []
            for prof in profiles:
                pt = str(prof.get("platformType") or "").lower()
                if pt in supported and pt != current_platform.value:
                    name = str(prof.get("nameOnPlatform") or "").strip()
                    if name:
                        others.append({"platform": pt, "username": name})
            return others
        except Exception as exc:
            logger.debug("查詢 userId=%s 其他關聯平台時發生例外: %s", user_id, exc)
            return []

    async def _fetch_stats_data(
        self,
        profile_id: str,
        ticket: str,
        session_id: str,
        platform: Platform = Platform.UPLAY,
        app_id: Optional[str] = None,
        strict_errors: bool = False,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """向 Ubisoft 統計端點查詢數據（依平台自動切換官方 RETAIL spaceId 與標頭）"""
        await self._throttle()
        current_app_id = app_id or self.app_id or "f35adcb5-1911-440c-b1c9-48fdc1701c68"
        plat_value = platform.value if isinstance(platform, Platform) else str(platform or "uplay").lower()
        effective_space_id = (
            self.space_id
            if (plat_value == "uplay" and self.space_id and self.space_id != SPACE_ID)
            else get_space_id_for_platform(plat_value)
        )
        headers = {
            "Content-Type": "application/json",
            "Ubi-AppId": current_app_id,
            "Ubi-SessionId": session_id,
            "Ubi-RequestedPlatformType": plat_value,
            "Ubi-LocaleCode": "en-US",
            "Authorization": f"Ubi_v1 t={ticket}",
            "User-Agent": DEFAULT_USER_AGENT,
        }

        # 優先端點: 同時查詢 /stats (101+項完整統計，含 headshotKills) 與 /statscard
        stats_url = f"{UBI_BASE_URL}/v1/profiles/{profile_id}/stats?spaceId={effective_space_id}"
        statscard_url = f"{UBI_BASE_URL}/v1/profiles/{profile_id}/statscard?spaceId={effective_space_id}"

        combined_raw: Dict[str, Any] = {}
        extracted_stats: Dict[str, Any] = {}
        succeeded_count = 0
        saw_404 = False
        error_details: List[str] = []

        for url in [stats_url, statscard_url]:
            try:
                resp = await self.client.get(url, headers=headers)
                if resp.status_code == 200:
                    payload = resp.json()
                    combined_raw[url] = payload
                    self._extract_values_recursive(payload, extracted_stats)
                    succeeded_count += 1
                elif resp.status_code == 401:
                    raise TicketExpiredError(resp.text)
                elif resp.status_code == 429:
                    reason = f"[{self.channel_name}] HTTP 429 - 查詢統計資料速率受限"
                    await self.cache_db.trip_circuit_breaker(self._cb_query_key, QUERY_CIRCUIT_TIMEOUT_MINUTES, reason)
                    raise CircuitBreakerError(self._cb_query_key, QUERY_CIRCUIT_TIMEOUT_MINUTES * 60, reason)
                else:
                    if resp.status_code == 404:
                        saw_404 = True
                    error_details.append(f"http_{resp.status_code}")
                    combined_raw[url] = {"status_code": resp.status_code, "error_code": f"http_{resp.status_code}"}
            except (CircuitBreakerError, TicketExpiredError):
                raise
            except Exception as e:
                logger.warning("端點 %s 查詢例外: %s", url, type(e).__name__)
                error_details.append(type(e).__name__)
                combined_raw[url] = {"error_code": type(e).__name__}

        if strict_errors and succeeded_count == 0:
            if saw_404:
                raise PlayerNotFoundError(
                    f"找不到 profile_id={profile_id} ({plat_value}) 之統計資料 (HTTP 404)。"
                )
            raise UbisoftAPIError(
                f"查詢 profile_id={profile_id} ({plat_value}) 統計端點全數失敗 ({', '.join(error_details) or 'unknown'})。"
            )

        return extracted_stats, combined_raw

    def _extract_values_recursive(self, node: Any, result: Dict[str, Any]) -> None:
        """遞迴提取 JSON 樹中的 key-value 對，專門解析 /stats 與 /statscard 官方結構"""
        if isinstance(node, dict):
            # 1. 解析 /v1/profiles/{pid}/stats 結構: {"stats": {"SumNpcKills": {"value": "37023"}}}
            if "stats" in node and isinstance(node["stats"], dict):
                for stat_key, stat_obj in node["stats"].items():
                    if isinstance(stat_obj, dict) and "value" in stat_obj:
                        val = stat_obj.get("value")
                        if val is not None and val != "":
                            result[stat_key] = val
                            result[stat_key.lower()] = val

            # 2. 解析 Ubisoft Statscards 結構 (包含 statName, displayName, value)
            if "Statscards" in node and isinstance(node["Statscards"], list):
                for card in node["Statscards"]:
                    if isinstance(card, dict):
                        val = card.get("value")
                        if val is not None and val != "":
                            sn = card.get("statName")
                            if sn:
                                result[sn] = val
                                result[sn.lower()] = val
                            dn = card.get("displayName")
                            if dn:
                                result[dn] = val
                                result[dn.lower()] = val

            for k, v in node.items():
                if isinstance(v, (int, float, str, bool)):
                    # 保留原始與小寫鍵
                    result[k] = v
                    result[k.lower()] = v
                elif isinstance(v, (dict, list)):
                    self._extract_values_recursive(v, result)
        elif isinstance(node, list):
            for item in node:
                self._extract_values_recursive(item, result)

    def _resolve_stat_field(self, stats_dict: Dict[str, Any], standard_key: str, default: Any = 0) -> Any:
        """依據 STAT_FIELD_MAPPING 依序尋找可能出現的 API 欄位名稱"""
        candidate_keys = STAT_FIELD_MAPPING.get(standard_key, [standard_key])
        for key in candidate_keys:
            if key in stats_dict:
                val = stats_dict[key]
                try:
                    if isinstance(default, float):
                        return float(val)
                    if isinstance(default, int):
                        return int(float(val))
                    return val
                except (ValueError, TypeError):
                    continue
            lower_key = key.lower()
            if lower_key in stats_dict:
                val = stats_dict[lower_key]
                try:
                    if isinstance(default, float):
                        return float(val)
                    if isinstance(default, int):
                        return int(float(val))
                    return val
                except (ValueError, TypeError):
                    continue
        return default

    def _build_player_stats(
        self,
        profile_id: str,
        official_username: str,
        platform: Platform,
        stats_dict: Dict[str, Any],
        raw_data: Optional[Dict[str, Any]],
    ) -> PlayerStats:
        """組裝標準化 PlayerStats 物件並進行數值校準"""
        total_playtime_raw = self._resolve_stat_field(stats_dict, "total_playtime_hours", 0.0)
        # 若遊玩時間超過 10000（如秒數格式 TotalAbsolutePlaytime），保存精確秒數並轉換為小時
        if total_playtime_raw > 10000.0:
            total_playtime_sec = float(total_playtime_raw)
            total_playtime_hours = round(total_playtime_raw / 3600.0, 2)
        else:
            total_playtime_hours = total_playtime_raw
            total_playtime_sec = round(total_playtime_raw * 3600.0, 1)

        dz_playtime_sec = self._resolve_stat_field(stats_dict, "dz_playtime_sec", 0.0)
        pvp_playtime_sec = self._resolve_stat_field(stats_dict, "pvp_playtime_sec", 0.0)
        rogue_playtime_sec = self._resolve_stat_field(stats_dict, "rogue_playtime_sec", 0.0)
        # PvE 遊玩時間以 Total Playtime - Time played DZ - Time played PvP 計算
        dz_playtime_hours = dz_playtime_sec / 3600.0 if dz_playtime_sec > 0 else 0.0
        pvp_playtime_hours = pvp_playtime_sec / 3600.0 if pvp_playtime_sec > 0 else 0.0
        pve_playtime_hours = round(max(0.0, total_playtime_hours - dz_playtime_hours - pvp_playtime_hours), 2)

        shd_level = self._resolve_stat_field(stats_dict, "shd_level", 0)
        commendation_score = self._resolve_stat_field(stats_dict, "commendation_score", 0)
        conflict_xp = self._resolve_stat_field(stats_dict, "conflict_xp", 0)
        conflict_rank = self._resolve_stat_field(stats_dict, "conflict_rank", 0)
        dz_xp = self._resolve_stat_field(stats_dict, "dz_xp", 0)
        items_looted_raw = self._resolve_stat_field(stats_dict, "items_looted", None)
        try:
            items_looted = int(float(items_looted_raw)) if items_looted_raw is not None else None
        except (ValueError, TypeError):
            items_looted = None

        # 對外與即時查詢（npc_kills）單取 SumNpcKills（缺該欄才 fallback SumPveKills），避免重疊灌水
        raw_sum_npc: Optional[int] = None
        if "sumnpckills" in stats_dict and stats_dict["sumnpckills"] not in (None, ""):
            try:
                raw_sum_npc = int(float(stats_dict["sumnpckills"]))
            except (ValueError, TypeError):
                raw_sum_npc = None

        raw_sum_pve: Optional[int] = None
        if "sumpvekills" in stats_dict and stats_dict["sumpvekills"] not in (None, ""):
            try:
                raw_sum_pve = int(float(stats_dict["sumpvekills"]))
            except (ValueError, TypeError):
                raw_sum_pve = None

        if raw_sum_npc is not None:
            npc_kills = raw_sum_npc
        elif raw_sum_pve is not None:
            npc_kills = raw_sum_pve
        else:
            npc_kills = self._resolve_stat_field(stats_dict, "npc_kills", 0)

        # Ubisoft 官方中 SumDzKills (暗區玩家擊殺) + SumPvpKills (叛變/其他 PvP 擊殺) 合計為總 PvP 擊殺
        if "sumdzkills" in stats_dict or "sumpvpkills" in stats_dict:
            try:
                dz_k = int(float(stats_dict.get("sumdzkills", 0) or 0))
                pvp_k = int(float(stats_dict.get("sumpvpkills", 0) or 0))
                pvp_kills = dz_k + pvp_k
            except (ValueError, TypeError):
                pvp_kills = self._resolve_stat_field(stats_dict, "pvp_kills", 0)
        else:
            pvp_kills = self._resolve_stat_field(stats_dict, "pvp_kills", 0)

        rogue_kills = self._resolve_stat_field(stats_dict, "rogue_kills", 0)
        headshot_kills = self._resolve_stat_field(stats_dict, "headshot_kills", 0)
        weapon_hits = self._resolve_stat_field(stats_dict, "weapon_hits", 0)
        headshot_hits = self._resolve_stat_field(stats_dict, "headshot_hits", 0)
        critical_hits = self._resolve_stat_field(stats_dict, "critical_hits", 0)
        skill_kills = self._resolve_stat_field(stats_dict, "skill_kills", 0)
        xp_ow = self._resolve_stat_field(stats_dict, "xp_ow", 0)
        daily_kills = self._resolve_stat_field(stats_dict, "daily_kills", 0)

        # ISAC v2 完整帳號資訊與細分戰鬥統計
        longest_rogue_sec = self._resolve_stat_field(stats_dict, "longest_rogue_sec", 0.0)
        dz_level = self._resolve_stat_field(stats_dict, "dz_level", 0)
        clan_xp = self._resolve_stat_field(stats_dict, "clan_xp", 0)
        latest_gearscore = self._resolve_stat_field(stats_dict, "latest_gearscore", 0)
        e_credits = self._resolve_stat_field(stats_dict, "e_credits", 0)
        crafted_exotics = self._resolve_stat_field(stats_dict, "crafted_exotics", 0)
        bounties_completed = self._resolve_stat_field(stats_dict, "bounties_completed", 0)

        ensnare_kills = self._resolve_stat_field(stats_dict, "ensnare_kills", 0)
        burn_kills = self._resolve_stat_field(stats_dict, "burn_kills", 0)
        bleed_kills = self._resolve_stat_field(stats_dict, "bleed_kills", 0)
        shock_kills = self._resolve_stat_field(stats_dict, "shock_kills", 0)
        grenade_kills = self._resolve_stat_field(stats_dict, "grenade_kills", 0)

        demolitionist_kills = self._resolve_stat_field(stats_dict, "demolitionist_kills", 0)
        gunner_kills = self._resolve_stat_field(stats_dict, "gunner_kills", 0)
        survivalist_kills = self._resolve_stat_field(stats_dict, "survivalist_kills", 0)
        sharpshooter_kills = self._resolve_stat_field(stats_dict, "sharpshooter_kills", 0)
        firewall_kills = self._resolve_stat_field(stats_dict, "firewall_kills", 0)
        technician_kills = self._resolve_stat_field(stats_dict, "technician_kills", 0)

        black_tusk_kills = self._resolve_stat_field(stats_dict, "black_tusk_kills", 0)
        true_sons_kills = self._resolve_stat_field(stats_dict, "true_sons_kills", 0)
        outcasts_kills = self._resolve_stat_field(stats_dict, "outcasts_kills", 0)
        hyenas_kills = self._resolve_stat_field(stats_dict, "hyenas_kills", 0)

        # 武器家族擊殺：霰彈槍／衝鋒槍自 weaponFactionKills 四大陣營聚合；手槍／固定機槍直接讀取
        def _sum_weapon_family_kills(family_key: str) -> int:
            prefix = f"weaponfactionkills.weaponfamily.{family_key.lower()}.npcfaction."
            total = 0
            seen_keys = set()
            for sk, sv in stats_dict.items():
                sk_low = sk.lower()
                if sk_low.startswith(prefix) and sk_low not in seen_keys:
                    seen_keys.add(sk_low)
                    try:
                        total += int(float(sv))
                    except (ValueError, TypeError):
                        continue
            return total

        shotgun_kills = _sum_weapon_family_kills("Shotgun")
        if shotgun_kills == 0:
            shotgun_kills = self._resolve_stat_field(stats_dict, "shotgun_kills", 0)
        smg_kills = _sum_weapon_family_kills("SubMachinegun")
        if smg_kills == 0:
            smg_kills = self._resolve_stat_field(stats_dict, "smg_kills", 0)
        pistol_kills = self._resolve_stat_field(stats_dict, "pistol_kills", 0)
        mounted_weapon_kills = self._resolve_stat_field(stats_dict, "mounted_weapon_kills", 0)

        # 爆頭率校準（若未直接回傳百分比，自總命中數與爆頭命中數動態計算）
        headshot_pct = self._resolve_stat_field(stats_dict, "headshot_pct", 0.0)
        if headshot_pct == 0.0 and weapon_hits > 0 and headshot_hits > 0:
            headshot_pct = round((headshot_hits / weapon_hits) * 100.0, 2)
        elif 0.0 < headshot_pct <= 1.0:
            headshot_pct = round(headshot_pct * 100.0, 2)

        return PlayerStats(
            username=official_username,
            profile_id=profile_id,
            platform=platform,
            total_playtime_hours=total_playtime_hours,
            pve_playtime_hours=pve_playtime_hours,
            dz_playtime_sec=dz_playtime_sec,
            pvp_playtime_sec=pvp_playtime_sec,
            rogue_playtime_sec=rogue_playtime_sec,
            shd_level=shd_level,
            commendation_score=commendation_score,
            conflict_xp=conflict_xp,
            conflict_rank=conflict_rank,
            dz_xp=dz_xp,
            items_looted=items_looted,
            npc_kills=npc_kills,
            pvp_kills=pvp_kills,
            rogue_kills=rogue_kills,
            headshot_kills=headshot_kills,
            weapon_hits=weapon_hits,
            headshot_hits=headshot_hits,
            headshot_pct=headshot_pct,
            critical_hits=critical_hits,
            skill_kills=skill_kills,
            xp_ow=xp_ow,
            daily_kills=daily_kills,
            total_playtime_sec=total_playtime_sec,
            longest_rogue_sec=longest_rogue_sec,
            dz_level=dz_level,
            clan_xp=clan_xp,
            latest_gearscore=latest_gearscore,
            e_credits=e_credits,
            crafted_exotics=crafted_exotics,
            bounties_completed=bounties_completed,
            ensnare_kills=ensnare_kills,
            burn_kills=burn_kills,
            bleed_kills=bleed_kills,
            shock_kills=shock_kills,
            grenade_kills=grenade_kills,
            demolitionist_kills=demolitionist_kills,
            gunner_kills=gunner_kills,
            survivalist_kills=survivalist_kills,
            sharpshooter_kills=sharpshooter_kills,
            firewall_kills=firewall_kills,
            technician_kills=technician_kills,
            black_tusk_kills=black_tusk_kills,
            true_sons_kills=true_sons_kills,
            outcasts_kills=outcasts_kills,
            hyenas_kills=hyenas_kills,
            shotgun_kills=shotgun_kills,
            smg_kills=smg_kills,
            pistol_kills=pistol_kills,
            mounted_weapon_kills=mounted_weapon_kills,
            raw_data=raw_data,
        )

    async def lookup_profile_by_username(
        self, username: str, platform: Platform = Platform.UPLAY
    ) -> Optional[Tuple[str, str]]:
        """輕量查詢單一特工的 (profile_id, official_username)，不抓完整戰績；無有效憑證時回傳 None"""
        try:
            ticket, session_id, app_id = await self._get_valid_session()
            return await self._fetch_profile(username, platform, ticket, session_id, app_id=app_id)
        except Exception as exc:
            logger.debug("輕量查詢特工 [%s] profileId 未取得: %s", username, exc)
            return None

    async def batch_lookup_profiles_by_ids(
        self, profile_ids: list[str], batch_size: int = 20
    ) -> Dict[str, str]:
        """
        依速率限制分批呼叫 Ubisoft GET /v3/profiles?profileIds=...
        回傳 {profile_id: latest_nameOnPlatform}，供管理員一鍵檢查已認證名單改名狀態。
        """
        clean_ids = [pid.strip() for pid in profile_ids if pid and pid.strip()]
        if not clean_ids:
            return {}

        ticket, session_id, app_id = await self._get_valid_session()
        current_app_id = app_id or self.app_id or "f35adcb5-1911-440c-b1c9-48fdc1701c68"
        headers = {
            "Content-Type": "application/json",
            "Ubi-AppId": current_app_id,
            "Ubi-SessionId": session_id,
            "Authorization": f"Ubi_v1 t={ticket}",
            "User-Agent": DEFAULT_USER_AGENT,
        }

        result: Dict[str, str] = {}
        for idx in range(0, len(clean_ids), batch_size):
            chunk = clean_ids[idx : idx + batch_size]
            await self._throttle()
            try:
                resp = await self.client.get(
                    UBI_PROFILES_URL,
                    headers=headers,
                    params={"profileIds": ",".join(chunk)},
                )
            except httpx.RequestError as exc:
                raise UbisoftAPIError(f"批次查詢 Ubisoft Profile 失敗: {exc}") from exc

            if resp.status_code == 401:
                raise CloudCredentialMaintenanceError(
                    "系統憑證已過期，請先從本機推送最新憑證後再檢查改名狀態。"
                )
            if resp.status_code == 429:
                reason = "HTTP 429 - 批次檢查改名頻率過高"
                await self.cache_db.trip_circuit_breaker("query", QUERY_CIRCUIT_TIMEOUT_MINUTES, reason)
                raise CircuitBreakerError("query", QUERY_CIRCUIT_TIMEOUT_MINUTES * 60, reason)
            if resp.status_code != 200:
                raise UbisoftAPIError(f"批次查詢 Profile 異常 (HTTP {resp.status_code}): {resp.text[:200]}")

            data = resp.json()
            for prof in data.get("profiles", []):
                pid = prof.get("profileId")
                name = prof.get("nameOnPlatform")
                if pid and name:
                    result[pid] = name
        return result

    async def close(self) -> None:
        """關閉 HTTP 客戶端"""
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
