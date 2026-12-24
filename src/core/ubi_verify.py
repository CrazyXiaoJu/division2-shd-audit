"""
認領驗證專用 Ubisoft 好友驗證客戶端（12 通道自動輪詢派發 + 單次挑戰鎖定）
- 嚴禁自行拿帳密重複打 /v3/profiles/sessions 搶 Token
- /api/claim/start 時從健康在線通道輪詢挑選 1 條（或優先使用手動指定通道），鎖定並寫入挑戰紀錄
- /api/claim/verify 時僅使用該筆挑戰綁定的單一通道既有 Session、WireProxy 與 3.0 秒節流鎖，絕不掃描其他未綁定通道
- 內建每通道 10 秒記憶體快取防止連點觸發 429
"""

from collections import OrderedDict
import logging
import random
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from src.config import get_ubi_verify_config
from src.core.ubi_client import get_ubi_client
from src.providers.ubi_config import SDK_USER_AGENT, UBI_BASE_URL

logger = logging.getLogger("shd_audit.ubi_verify")

VERIFY_CACHE_HIT_TTL_SECONDS = 10.0
VERIFY_CACHE_MISS_TTL_SECONDS = 3.0
_RELATED_IDS_CACHE_MAX = 1024
_MATCHED_DECLINE_PID_MAX = 1024


class UbiVerifyClient:
    """安全複用現有通道池進行 Claim Profile 好友邀請驗證的客戶端"""

    def __init__(self) -> None:
        self._last_verify_channel: str = ""
        # 依 channel_name 分開快取 10 秒待處理好友邀請清單
        self._pending_cache: Dict[str, Tuple[float, Set[str]]] = {}
        # 快取各通道自己的 (profile_id, name_on_platform)
        self._identity_cache: Dict[str, Tuple[str, str]] = {}
        # 快取玩家 profile_id 關聯的跨平台 ID（含 userId 與 uplay profileId），上限 1024 筆
        self._related_ids_cache: "OrderedDict[str, Set[str]]" = OrderedDict()
        # 記錄跨平台比對命中的實際好友清單 pid，供 decline_friend_request 使用，上限 1024 筆
        self._matched_decline_pid: "OrderedDict[Tuple[str, str], str]" = OrderedDict()

    @staticmethod
    def _build_headers(ticket: str, session_id: str, app_id: str) -> Dict[str, str]:
        return {
            "Authorization": f"Ubi_v1 t={ticket}",
            "Ubi-AppId": app_id,
            "Ubi-SessionId": session_id,
            "User-Agent": SDK_USER_AGENT,
            "Accept": "application/json",
        }

    async def _resolve_channel_identity(self, prov, *, need_name: bool = False) -> Tuple[str, str, str, str, str]:
        """
        取得指定通道既有 Session 的 (ticket, session_id, app_id, profile_id, name_on_platform)。
        絕不呼叫 /v3/profiles/sessions 重複登入。
        """
        ticket, session_id, app_id = await prov.get_valid_session()
        cached_pid, cached_name = self._identity_cache.get(prov.channel_name, ("", ""))

        if not cached_pid:
            try:
                sdata = prov._get_auth_manager().get_session_data() or {}
                cached_pid = str(sdata.get("profile_id") or "").strip()
            except Exception:
                cached_pid = ""

        if cached_pid and (not need_name or cached_name):
            return ticket, session_id, app_id, cached_pid, cached_name

        # 僅在缺少 profile_id 或需要自動讀取 nameOnPlatform 時，透過該通道原本的節流鎖與 WireProxy 查一次 /v3/profiles
        headers = self._build_headers(ticket, session_id, app_id)
        url = f"{UBI_BASE_URL}/v3/profiles/{cached_pid}" if cached_pid else f"{UBI_BASE_URL}/v3/profiles/me"
        await prov._throttle()
        resp = await prov.client.get(url, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"讀取驗證通道檔案資訊失敗 (HTTP {resp.status_code})")

        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("profiles"), list) and data["profiles"]:
            data = data["profiles"][0]
        pid = str((data or {}).get("profileId") or cached_pid or "").strip()
        name = str((data or {}).get("nameOnPlatform") or cached_name or "").strip()
        if not pid:
            raise RuntimeError("無法取得驗證通道的 Ubisoft Profile ID")

        self._identity_cache[prov.channel_name] = (pid, name)
        return ticket, session_id, app_id, pid, name

    async def select_verify_channel(self, *, allow_dev_mock: bool = False) -> Tuple[str, str]:
        """
        為單次認領挑戰挑選並鎖定 1 條驗證通道，回傳 (verify_channel_id, verify_account_name)：
        - 僅當 CLAIM_DEV_MOCK_VERIFY=true 且 allow_dev_mock=True（限 localhost/127.0.0.1）時回傳開發模式假帳號
        - 若手動設定 UBI_VERIFY_CHANNEL_INDEX，優先鎖定該指定通道
        - 否則從健康在線（未 PAUSED、未冷卻、持有有效 Session 且有 nameOnPlatform）的通道中輪詢 (Round-Robin) 挑出 1 條
        """
        cfg = get_ubi_verify_config()
        override_name = str(cfg.get("account_name") or "").strip()
        if allow_dev_mock and cfg.get("dev_mock_verify"):
            return ("dev_mock", override_name or "DevMock_Verify_01")

        client = get_ubi_client()
        pinned_prov = client.get_verify_channel_provider()
        if pinned_prov is not None:
            _, _, _, _, name = await self._resolve_channel_identity(pinned_prov, need_name=not bool(override_name))
            final_name = override_name or name
            if not final_name:
                raise RuntimeError("指定驗證通道缺少 nameOnPlatform")
            return (pinned_prov.channel_name, final_name)

        all_providers = client.get_channel_providers()
        candidates = [
            p for p in all_providers
            if not client.is_channel_paused(p.channel_name) and not client.is_channel_in_cooldown(p.channel_name)
        ]
        if not candidates:
            raise RuntimeError("目前無健康在線的驗證通道")

        # 隨機挑選健康通道，並儘量避開上次剛派發過的同一條（避免重啟後永遠從第 1 條開始）
        preferred = [p for p in candidates if p.channel_name != self._last_verify_channel]
        fallback = [p for p in candidates if p.channel_name == self._last_verify_channel]
        random.shuffle(preferred)
        ordered = preferred + fallback

        last_err: Optional[Exception] = None
        for prov in ordered:
            try:
                _, _, _, _, name = await self._resolve_channel_identity(prov, need_name=not bool(override_name))
                final_name = override_name or name
                if final_name:
                    self._last_verify_channel = prov.channel_name
                    return (prov.channel_name, final_name)
            except Exception as exc:
                last_err = exc
                logger.debug("隨機派發跳過未就緒驗證通道 [%s]: %s", prov.channel_name, exc)
                continue

        raise RuntimeError(f"所有在線通道皆無法取得有效驗證身份: {last_err}")

    @staticmethod
    def _extract_pending_profile_ids(payload: Any) -> Set[str]:
        """從 Ubisoft Friends API 回應解析待處理的收到好友邀請 profileId 清單"""
        items: List[Any] = []
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            for key in ("friends", "relationships", "items", "profiles"):
                val = payload.get(key)
                if isinstance(val, list):
                    items = val
                    break

        ids: Set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            status = str(item.get("state") or item.get("status") or "").strip().lower()
            if status and status not in (
                "pendingreceivedinvite",
                "pending_received_invite",
                "pendingreceived",
                "pending_received",
                "pending",
                "received",
                "incoming",
            ):
                continue
            for field in ("pid", "profileId", "userId"):
                val = str(item.get(field) or "").strip()
                if val:
                    ids.add(val.lower())
        return ids

    async def get_pending_incoming_requests(self, channel_id: str, *, target_profile_id: str = "") -> Set[str]:
        """
        僅使用挑戰鎖定的單一通道查詢待處理好友邀請清單（PendingReceivedInvite）。
        共用該通道 3.0 秒節流鎖與 WireProxy：
        - 若目標已命中快取或清單非空且未滿 10 秒，直接回傳快取
        - 若前次為空清單或尚未命中目標，最短 3 秒後即允許重試查詢，避免誤判未送出
        """
        clean_cid = (channel_id or "").strip()
        if not clean_cid:
            raise RuntimeError("挑戰紀錄缺少鎖定的驗證通道 ID")

        now_mono = time.monotonic()
        cached = self._pending_cache.get(clean_cid)
        if cached:
            cached_ts, cached_ids = cached
            age = now_mono - cached_ts
            target_low = (target_profile_id or "").strip().lower()
            if target_low and target_low in cached_ids and age < VERIFY_CACHE_HIT_TTL_SECONDS:
                return set(cached_ids)
            ttl = VERIFY_CACHE_HIT_TTL_SECONDS if (cached_ids and not target_low) else VERIFY_CACHE_MISS_TTL_SECONDS
            if age < ttl:
                return set(cached_ids)

        client = get_ubi_client()
        prov = client.get_verify_channel_provider(channel_id=clean_cid)
        if prov is None:
            raise RuntimeError(f"找不到挑戰鎖定的驗證通道: {clean_cid}")

        ticket, session_id, app_id, verify_pid, _ = await self._resolve_channel_identity(prov, need_name=False)
        headers = self._build_headers(ticket, session_id, app_id)
        url = f"{UBI_BASE_URL}/v3/profiles/{verify_pid}/friends"

        await prov._throttle()
        resp = await prov.client.get(url, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"查詢待處理好友邀請失敗 (HTTP {resp.status_code})")

        ids = self._extract_pending_profile_ids(resp.json())
        self._pending_cache[clean_cid] = (time.monotonic(), ids)
        return set(ids)

    async def resolve_related_ids(self, profile_id: str, *, channel_id: str) -> Set[str]:
        """
        解析指定 profile_id 同一個 Ubisoft 帳號底下關聯的所有識別碼（包含 userId 與跨平台 uplay/psn/xbl profileId）。
        用於家機玩家（psn/xbl）透過 Ubisoft Connect 送出好友邀請時，好友清單回傳 uplay profileId 而非平台 profileId 的相容比對。
        """
        pid_low = (profile_id or "").strip().lower()
        if not pid_low:
            return set()
        if pid_low in self._related_ids_cache:
            self._related_ids_cache.move_to_end(pid_low)
            return set(self._related_ids_cache[pid_low])

        related: Set[str] = {pid_low}
        clean_cid = (channel_id or "").strip()
        if not clean_cid:
            return related

        try:
            client = get_ubi_client()
            prov = client.get_verify_channel_provider(channel_id=clean_cid)
            if prov is None:
                return related

            ticket, session_id, app_id, _, _ = await self._resolve_channel_identity(prov, need_name=False)
            headers = self._build_headers(ticket, session_id, app_id)

            await prov._throttle()
            resp = await prov.client.get(
                f"{UBI_BASE_URL}/v3/profiles",
                headers=headers,
                params={"profileIds": profile_id.strip()},
            )
            user_id = ""
            if resp.status_code == 200:
                profiles = (resp.json() or {}).get("profiles") or []
                for p in profiles:
                    if not isinstance(p, dict):
                        continue
                    p_pid = str(p.get("profileId") or "").strip().lower()
                    p_uid = str(p.get("userId") or "").strip()
                    if p_pid:
                        related.add(p_pid)
                    if p_uid:
                        related.add(p_uid.lower())
                        if not user_id:
                            user_id = p_uid

            if user_id:
                await prov._throttle()
                resp_u = await prov.client.get(
                    f"{UBI_BASE_URL}/v3/profiles",
                    headers=headers,
                    params={"userId": user_id},
                )
                if resp_u.status_code == 200:
                    u_profiles = (resp_u.json() or {}).get("profiles") or []
                    for p in u_profiles:
                        if not isinstance(p, dict):
                            continue
                        p_pid = str(p.get("profileId") or "").strip().lower()
                        p_uid = str(p.get("userId") or "").strip().lower()
                        if p_pid:
                            related.add(p_pid)
                        if p_uid:
                            related.add(p_uid)
        except Exception as exc:
            logger.debug("解析跨平台關聯 ID 失敗 (channel=%s, pid=%s): %s", clean_cid, profile_id, exc)

        self._related_ids_cache[pid_low] = set(related)
        self._related_ids_cache.move_to_end(pid_low)
        while len(self._related_ids_cache) > _RELATED_IDS_CACHE_MAX:
            self._related_ids_cache.popitem(last=False)
        return related

    async def is_friend_request_pending(self, requester_profile_id: str, *, channel_id: str, allow_dev_mock: bool = False) -> bool:
        """僅查詢挑戰鎖定單一通道是否收到指定特工的好友邀請（支援家機跨平台 uplay profileId / userId 自動比對）"""
        cfg = get_ubi_verify_config()
        if allow_dev_mock and cfg.get("dev_mock_verify"):
            return True
        pid = (requester_profile_id or "").strip().lower()
        if not pid:
            return False
        pending_ids = await self.get_pending_incoming_requests(channel_id=channel_id, target_profile_id=pid)
        if pid in pending_ids:
            return True
        if not pending_ids:
            return False

        related_ids = await self.resolve_related_ids(requester_profile_id, channel_id=channel_id)
        matched = related_ids & pending_ids
        if matched:
            cache_key = (channel_id.strip(), pid)
            self._matched_decline_pid[cache_key] = next(iter(matched))
            self._matched_decline_pid.move_to_end(cache_key)
            while len(self._matched_decline_pid) > _MATCHED_DECLINE_PID_MAX:
                self._matched_decline_pid.popitem(last=False)
            return True
        return False

    async def decline_friend_request(self, requester_profile_id: str, *, channel_id: str, allow_dev_mock: bool = False) -> bool:
        """僅於挑戰鎖定單一通道拒絕指定特工的好友邀請（維持 0 好友、不佔名額，共用通道節流鎖）"""
        cfg = get_ubi_verify_config()
        if allow_dev_mock and cfg.get("dev_mock_verify"):
            return True
        pid = (requester_profile_id or "").strip()
        clean_cid = (channel_id or "").strip()
        if not pid or not clean_cid:
            return False
        target_pid = self._matched_decline_pid.pop((clean_cid, pid.lower()), pid)
        try:
            client = get_ubi_client()
            prov = client.get_verify_channel_provider(channel_id=clean_cid)
            if prov is None:
                return False
            ticket, session_id, app_id, verify_pid, _ = await self._resolve_channel_identity(prov, need_name=False)
            headers = self._build_headers(ticket, session_id, app_id)
            url = f"{UBI_BASE_URL}/v3/profiles/{verify_pid}/friends/{target_pid}"
            await prov._throttle()
            resp = await prov.client.delete(url, headers=headers)
            if clean_cid in self._pending_cache:
                self._pending_cache[clean_cid][1].discard(pid.lower())
                self._pending_cache[clean_cid][1].discard(target_pid.lower())
            if resp.status_code in (200, 204, 404):
                return True
            logger.warning("拒絕好友邀請回應異常 (HTTP %s, channel=%s, pid=%s)", resp.status_code, clean_cid, target_pid)
            return False
        except Exception as exc:
            logger.warning("拒絕好友邀請時發生例外 (channel=%s, pid=%s): %s", clean_cid, target_pid, exc)
            return False


_ubi_verify_client: Optional[UbiVerifyClient] = None


def get_ubi_verify_client() -> UbiVerifyClient:
    """取得全域認領驗證客戶端單例"""
    global _ubi_verify_client
    if _ubi_verify_client is None:
        _ubi_verify_client = UbiVerifyClient()
    return _ubi_verify_client
