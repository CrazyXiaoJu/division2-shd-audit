"""
本機官方瀏覽器一鍵驗證模組 (src/core/browser_auth.py)
透過 Playwright Persistent Context 開啟本機真實 Chromium 視窗導向 Ubisoft Connect 官網，
絕不接觸使用者密碼，登入完成後自動監聽攔截 Authorization Ticket 並存入本機，
支援免重打密碼快速續期與完整清空本機憑證。
"""

import asyncio
from datetime import datetime, timezone, timedelta
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger("shd_audit.core.browser_auth")

def atomic_write_json(target_path: Path, payload: Any) -> None:
    """以暫存檔 + fsync + os.replace 原子寫入 JSON，避免重啟或併發寫壞憑證檔"""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target_path.parent),
        prefix=f".{target_path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target_path)
    except Exception:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _resolve_session_file() -> Path:
    candidates = [
        Path("data/local_session.json"),
        Path(__file__).resolve().parent.parent.parent / "data" / "local_session.json",
        Path("shd-audit/data/local_session.json"),
    ]
    for c in candidates:
        if c.exists():
            return c
    return Path(__file__).resolve().parent.parent.parent / "data" / "local_session.json"


def _resolve_profile_dir() -> Path:
    candidates = [
        Path("data/ubi_browser_profile"),
        Path(__file__).resolve().parent.parent.parent / "data" / "ubi_browser_profile",
        Path("shd-audit/data/ubi_browser_profile"),
    ]
    for c in candidates:
        if c.exists():
            return c
    return Path(__file__).resolve().parent.parent.parent / "data" / "ubi_browser_profile"


DEFAULT_SESSION_FILE = _resolve_session_file()
DEFAULT_PROFILE_DIR = _resolve_profile_dir()
UBI_CONNECT_URL = "https://connect.ubisoft.com/"


def parse_ticket_claims(ticket: str) -> Dict[str, str]:
    """解析 JWT/JWE Ticket 的 header，擷取 aid (AppId) 與 sid (SessionId)"""
    try:
        import base64
        import json
        parts = ticket.strip().split(".")
        if len(parts) >= 1:
            header_b64 = parts[0]
            padding = 4 - len(header_b64) % 4
            if padding and padding != 4:
                header_b64 += "=" * padding
            header_json = base64.urlsafe_b64decode(header_b64).decode("utf-8")
            header_data = json.loads(header_json)
            return {
                "aid": header_data.get("aid", ""),
                "sid": header_data.get("sid", ""),
                "env": header_data.get("env", ""),
            }
    except Exception as e:
        logger.debug("解析 Ticket header 失敗: %s", e)
    return {}


class BrowserAuthManager:
    """管理本機 Playwright 瀏覽器驗證與憑證生命週期"""

    def __init__(
        self,
        session_file: Path = DEFAULT_SESSION_FILE,
        profile_dir: Path = DEFAULT_PROFILE_DIR,
        sync_global_mirrors: bool = True,
    ):
        self.session_file = session_file
        self.profile_dir = profile_dir
        self.sync_global_mirrors = bool(sync_global_mirrors)
        self._thread: Optional[threading.Thread] = None
        self._proc = None
        self._is_running: bool = False
        self._last_status: str = "IDLE"  # IDLE, RUNNING, AUTHENTICATED, EXPIRED, ERROR
        self._last_error: Optional[str] = None
        self._active_context = None

    @property
    def is_running(self) -> bool:
        if self._proc is not None:
            if self._proc.poll() is None:
                return True
            # 子行程已結束，讀取可能殘留的錯誤訊息檔
            err_file = Path("data/browser_auth_error.txt")
            if err_file.exists():
                try:
                    msg = err_file.read_text(encoding="utf-8").strip()
                    if msg:
                        self._last_error = msg[:500]
                        self._last_status = "ERROR"
                except Exception:
                    pass
            self._proc = None
            self._is_running = False
            return False
        return self._is_running and self._thread is not None and self._thread.is_alive()

    def get_session_data(self) -> Optional[Dict[str, Any]]:
        """讀取本機 local_session.json 檔案"""
        if not self.session_file.exists():
            return None
        try:
            with open(self.session_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning("讀取 local_session.json 失敗: %s", e)
            return None

    def try_sync_from_launcher(self) -> bool:
        """嘗試從本機 Ubisoft Game Launcher 快取自動同步最新 Ticket（零打擾無感同步）"""
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if not local_app_data:
            return False
        history_path = Path(local_app_data) / "Ubisoft Game Launcher" / "cache" / "http2" / "Default" / "History"
        if not history_path.exists():
            return False

        temp_path = self.session_file.parent / "temp_history_sync.db"
        try:
            shutil.copy2(history_path, temp_path)
            import sqlite3
            import urllib.parse
            conn = sqlite3.connect(temp_path)
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT url FROM urls WHERE url LIKE '%ubiTicket=%' ORDER BY last_visit_time DESC LIMIT 1")
                row = cursor.fetchone()
                if not row:
                    return False
                url = row[0]
                parsed = urllib.parse.urlparse(url)
                qs = urllib.parse.parse_qs(parsed.query)
                ticket = qs.get("ubiTicket", [""])[0]
                if not ticket:
                    return False
                session_id = qs.get("playerSessionId", [""])[0] or qs.get("sessionId", [""])[0]
                app_id = qs.get("applicationId", [""])[0]
                profile_id = qs.get("profileId", [""])[0]

                self.save_session(
                    ticket=ticket,
                    session_id=session_id,
                    profile_id=profile_id,
                    ubi_app_id=app_id,
                )
                logger.info("已成功自本機 Ubisoft Connect 自動同步最新憑證！")
                return True
            finally:
                conn.close()
        except Exception as e:
            logger.debug("自 Ubisoft Connect 同步憑證失敗: %s", e)
            return False
        finally:
            temp_path.unlink(missing_ok=True)

    def get_status(self) -> Dict[str, Any]:
        """
        獲取當前本機憑證之驗證與過期狀態
        """
        session = self.get_session_data()
        now_utc = datetime.now(timezone.utc)

        is_valid = False
        rem_sec = 0
        exp_str = None

        if session and session.get("ticket"):
            exp_str = (session.get("expiration") or "").strip()
            if exp_str:
                try:
                    exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00"))
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                    diff = (exp_dt - now_utc).total_seconds()
                    if diff > 0:
                        is_valid = True
                        rem_sec = int(diff)
                except Exception:
                    is_valid = False

        from src.config import get_deploy_mode, is_cloud_mode
        cloud_mode = is_cloud_mode()
        deploy_mode = get_deploy_mode()

        # 若目前無效或已過期，僅限本機模式嘗試自 Ubisoft Connect 桌面端快取自動無感同步
        if not is_valid and not cloud_mode:
            if self.try_sync_from_launcher():
                session = self.get_session_data()
                if session and session.get("ticket"):
                    exp_str = (session.get("expiration") or "").strip()
                    if exp_str:
                        try:
                            exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00"))
                            if exp_dt.tzinfo is None:
                                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                            diff = (exp_dt - now_utc).total_seconds()
                            if diff > 0:
                                is_valid = True
                                rem_sec = int(diff)
                        except Exception:
                            is_valid = False

        has_rm_ticket = bool(self.get_remember_me_ticket())
        svc_info = self.get_service_account_info() if not cloud_mode else {
            "configured": False,
            "email_masked": None,
            "has_remember_me": has_rm_ticket,
        }
        svc_info["has_remember_me"] = has_rm_ticket
        cloud_sync_cfg = self.get_cloud_sync_config() if not cloud_mode else {
            "configured": False,
            "cloud_url": "",
            "has_admin_key": False,
        }

        if not session or not session.get("ticket"):
            if cloud_mode:
                status_val = "MAINTENANCE"
            elif self._is_running:
                status_val = "RUNNING"
            elif svc_info["configured"]:
                status_val = "SERVICE_READY"
            else:
                status_val = "UNAUTHENTICATED"

            return {
                "deploy_mode": deploy_mode,
                "cloud_maintenance": cloud_mode,
                "is_authenticated": False,
                "is_running": self._is_running,
                "status": status_val,
                "remaining_seconds": 0,
                "expiration_iso": None,
                "profile_id": None if cloud_mode else None,
                "ticket_masked": None,
                "session_id_masked": None,
                "last_error": self._last_error,
                "has_browser_profile": False if cloud_mode else self.profile_dir.exists(),
                "service_account_configured": svc_info["configured"],
                "service_email_masked": svc_info["email_masked"],
                "has_remember_me": svc_info["has_remember_me"],
                "cloud_sync": cloud_sync_cfg,
                "auth_mode": "CLOUD_MAINTENANCE" if cloud_mode else ("SERVICE_ACCOUNT" if svc_info["configured"] else "UNAUTHENTICATED"),
            }

        ticket = session.get("ticket", "")
        masked_ticket = None if cloud_mode else ((ticket[:8] + "..." + ticket[-6:]) if len(ticket) > 16 else "********")
        sess_id = session.get("session_id", "")
        masked_sess_id = None if cloud_mode else ((sess_id[:8] + "..." + sess_id[-4:]) if len(sess_id) > 12 else sess_id)

        if cloud_mode:
            status_str = "AUTHENTICATED" if is_valid else "MAINTENANCE"
        else:
            status_str = "AUTHENTICATED" if is_valid else "EXPIRED"
            if self._is_running:
                status_str = "RUNNING"

        auth_mode = ("CLOUD_SYNCED" if is_valid else "CLOUD_MAINTENANCE") if cloud_mode else (
            "SERVICE_ACCOUNT" if svc_info["configured"] else "LOCAL_SESSION"
        )

        return {
            "deploy_mode": deploy_mode,
            "cloud_maintenance": cloud_mode and not is_valid,
            "is_authenticated": is_valid,
            "is_running": self._is_running,
            "status": status_str,
            "remaining_seconds": rem_sec,
            "expiration_iso": exp_str,
            "profile_id": None if cloud_mode else session.get("profile_id"),
            "ticket_masked": masked_ticket,
            "session_id_masked": masked_sess_id,
            "last_error": None if cloud_mode else self._last_error,
            "has_browser_profile": False if cloud_mode else self.profile_dir.exists(),
            "service_account_configured": svc_info["configured"],
            "service_email_masked": svc_info["email_masked"],
            "has_remember_me": svc_info["has_remember_me"],
            "cloud_sync": cloud_sync_cfg,
            "auth_mode": auth_mode,
        }

    @staticmethod
    def _mask_email(email: str) -> Optional[str]:
        if not email or "@" not in email:
            return None
        local, domain = email.split("@", 1)
        if len(local) <= 2:
            return f"{local[0]}***@{domain}"
        return f"{local[:2]}***{local[-1]}@{domain}"

    def get_remember_me_ticket(self) -> str:
        """取得長效 rememberMeTicket（優先從本機 session 讀取，次自 .env 讀取）"""
        session = self.get_session_data() or {}
        rm = (session.get("remember_me_ticket") or "").strip()
        if rm:
            return rm
        from src.providers.ubi_config import get_service_account_config
        return get_service_account_config().get("remember_me_ticket", "")

    def get_service_account_info(self) -> Dict[str, Any]:
        """檢查是否已設定方案 C 伺服器端空殼小號憑證（密碼絕不回傳明文）"""
        from src.providers.ubi_config import get_service_account_config
        cfg = get_service_account_config()
        has_creds = bool(cfg.get("email") and cfg.get("password"))
        has_rm = bool(self.get_remember_me_ticket())
        return {
            "configured": has_creds or has_rm,
            "has_credentials": has_creds,
            "has_remember_me": has_rm,
            "email_masked": self._mask_email(cfg.get("email", "")),
        }

    def clear_remember_me_ticket(self) -> None:
        """清除已失效的 rememberMeTicket"""
        session = self.get_session_data()
        if session and "remember_me_ticket" in session:
            session["remember_me_ticket"] = ""
            try:
                with open(self.session_file, "w", encoding="utf-8") as f:
                    json.dump(session, f, indent=2)
            except Exception:
                pass
        os.environ["UBI_REMEMBER_ME_TICKET"] = ""
        self._update_env_vars({"UBI_REMEMBER_ME_TICKET": ""})

    @staticmethod
    def _resolve_env_file() -> Path:
        candidates = [
            Path(".env"),
            Path(__file__).resolve().parent.parent.parent / ".env",
            Path("shd-audit/.env"),
        ]
        for c in candidates:
            if c.exists():
                return c
        return Path(__file__).resolve().parent.parent.parent / ".env"

    def _update_env_vars(self, updates: Dict[str, str]) -> None:
        """安全更新本機 .env 檔案與環境變數，保留既有註解與設定"""
        env_path = self._resolve_env_file()
        for k, v in updates.items():
            os.environ[k] = v

        try:
            lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
            handled = set()
            new_lines = []
            for line in lines:
                stripped = line.strip()
                matched_key = None
                if stripped and not stripped.startswith("#") and "=" in line:
                    key_part = line.split("=", 1)[0].strip()
                    if key_part in updates:
                        matched_key = key_part
                if matched_key is not None:
                    new_lines.append(f"{matched_key}={updates[matched_key]}")
                    handled.add(matched_key)
                else:
                    new_lines.append(line)

            for k, v in updates.items():
                if k not in handled:
                    new_lines.append(f"{k}={v}")

            env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        except Exception as e:
            logger.warning("更新 .env 檔案失敗: %s", e)

    def save_service_account_to_env(
        self,
        email: str = "",
        password: str = "",
        remember_me_ticket: str = "",
    ) -> None:
        """將空殼小號設定寫入本機 .env 與記憶體環境變數"""
        updates: Dict[str, str] = {}
        if email.strip():
            updates["UBI_SERVICE_EMAIL"] = email.strip()
        if password:
            updates["UBI_SERVICE_PASSWORD"] = password
        if remember_me_ticket.strip():
            updates["UBI_REMEMBER_ME_TICKET"] = remember_me_ticket.strip()
        if updates:
            self._update_env_vars(updates)

    def clear_service_account_from_env(self) -> None:
        """清除本機 .env 中的空殼小號帳密與長效憑證"""
        self._update_env_vars({
            "UBI_SERVICE_EMAIL": "",
            "UBI_SERVICE_PASSWORD": "",
            "UBI_REMEMBER_ME_TICKET": "",
        })
        self.clear_session()

    def get_cloud_sync_config(self) -> Dict[str, Any]:
        """取得本機端設定的 Oracle 雲端同步目標資訊（絕不回傳明文 Key）"""
        from src.config import get_admin_sync_key, get_cloud_sync_url
        url = get_cloud_sync_url()
        key = get_admin_sync_key()
        return {
            "configured": bool(url and key),
            "cloud_url": url,
            "has_admin_key": bool(key),
        }

    def save_cloud_sync_to_env(self, cloud_url: str, admin_key: str = "") -> None:
        """將 CLOUD_SYNC_URL 與 ADMIN_SYNC_KEY 儲存至本機 .env"""
        updates: Dict[str, str] = {"CLOUD_SYNC_URL": cloud_url.strip().rstrip("/")}
        if admin_key.strip():
            updates["ADMIN_SYNC_KEY"] = admin_key.strip()
        self._update_env_vars(updates)

    def _build_cloud_sync_payload(self) -> Dict[str, Any]:
        """建立要推送給 Oracle 雲端的憑證 Payload"""
        session = self.get_session_data()
        if not session or not session.get("ticket"):
            raise ValueError("本機尚未取得有效的 Ubisoft 憑證，請先完成登入或一秒同步！")
        return {
            "ticket": session["ticket"],
            "session_id": session.get("session_id", ""),
            "expiration": session.get("expiration"),
            "profile_id": session.get("profile_id", ""),
            "ubi_app_id": session.get("ubi_app_id", ""),
            "remember_me_ticket": session.get("remember_me_ticket", ""),
        }

    async def push_session_to_cloud(
        self,
        cloud_url: Optional[str] = None,
        admin_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """非同步將本機最新有效 Ticket 一鍵推送至 Oracle 雲端 (/api/admin/sync-session)"""
        from dotenv import load_dotenv
        from src.config import get_admin_sync_key, get_cloud_sync_url
        import httpx

        load_dotenv(override=False)
        target_url = ((cloud_url or "").strip() or get_cloud_sync_url()).strip().rstrip("/")
        key = ((admin_key or "").strip() or get_admin_sync_key()).strip()

        if not target_url or not key:
            raise ValueError("請先填寫 CLOUD_SYNC_URL (雲端網址) 與 ADMIN_SYNC_KEY (同步金鑰)！")

        payload = self._build_cloud_sync_payload()
        endpoint = (
            target_url
            if target_url.endswith("/api/admin/sync-session")
            else f"{target_url}/api/admin/sync-session"
        )
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                endpoint,
                json=payload,
                headers={"X-Admin-Key": key, "Content-Type": "application/json"},
            )
        if resp.status_code != 200:
            raise RuntimeError(f"雲端同步失敗 (HTTP {resp.status_code}): {resp.text[:200]}")
        logger.info("已成功將本機最新憑證推送同步至雲端 (%s)", target_url)
        return resp.json()

    def push_session_to_cloud_sync(self) -> Optional[Dict[str, Any]]:
        """同步版本：供本機 Playwright 執行緒於取票後自動嘗試推送至雲端"""
        from src.config import get_admin_sync_key, get_cloud_sync_url, is_cloud_mode
        if is_cloud_mode():
            return None
        target_url = get_cloud_sync_url()
        key = get_admin_sync_key()
        if not target_url or not key:
            return None
        try:
            import httpx
            payload = self._build_cloud_sync_payload()
            endpoint = (
                target_url
                if target_url.endswith("/api/admin/sync-session")
                else f"{target_url}/api/admin/sync-session"
            )
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(
                    endpoint,
                    json=payload,
                    headers={"X-Admin-Key": key, "Content-Type": "application/json"},
                )
            if resp.status_code == 200:
                logger.info("已自動將新取得的 Ticket 同步至雲端 (%s)！", target_url)
                return resp.json()
            logger.warning("自動推送至雲端失敗 (HTTP %s): %s", resp.status_code, resp.text[:150])
        except Exception as e:
            logger.warning("自動推送至雲端發生例外: %s", e)
        return None

    async def get_valid_ticket(self) -> Optional[Tuple[str, str, str, str]]:
        """
        獲取有效之 (ticket, session_id, expiration, ubi_app_id)
        若無憑證或過期則返回 None（cloud 模式絕不讀取本機桌面版快取）
        """
        from src.config import is_cloud_mode
        status = self.get_status()
        if not status["is_authenticated"]:
            if not is_cloud_mode() and self.try_sync_from_launcher():
                status = self.get_status()
            if not status["is_authenticated"]:
                return None
        session = self.get_session_data()
        if not session:
            return None
        
        ticket = session.get("ticket", "")
        claims = parse_ticket_claims(ticket)
        sid = session.get("session_id") or claims.get("sid") or ""
        aid = session.get("ubi_app_id") or claims.get("aid") or os.getenv("UBI_APP_ID", "f35adcb5-1911-440c-b1c9-48fdc1701c68")

        return ticket, sid, session.get("expiration", ""), aid

    def save_session(
        self,
        ticket: str,
        session_id: str = "",
        expiration: Optional[str] = None,
        profile_id: Optional[str] = None,
        ubi_app_id: Optional[str] = None,
        remember_me_ticket: Optional[str] = None,
    ) -> None:
        """持久化保存本機憑證（自動解析 JWT Header 的 aid 與 sid，並保留 rememberMeTicket）"""
        now_utc = datetime.now(timezone.utc)
        clean_exp = (expiration or "").strip()
        if not clean_exp:
            # Ubisoft Ubi_v1 Ticket 實際效期約 3 小時，嚴禁假設 24 小時
            clean_exp = (now_utc + timedelta(hours=3)).isoformat()
        expiration = clean_exp

        claims = parse_ticket_claims(ticket)
        detected_aid = claims.get("aid")
        detected_sid = claims.get("sid")

        final_app_id = ubi_app_id
        if not final_app_id or final_app_id == "314d4fef-e568-454a-ae06-43e3bece12a6":
            final_app_id = detected_aid or os.getenv("UBI_APP_ID", "314d4fef-e568-454a-ae06-43e3bece12a6")

        final_session_id = session_id.strip() if session_id else (detected_sid or "")

        existing = self.get_session_data() or {}
        final_rm = (
            remember_me_ticket.strip()
            if remember_me_ticket is not None and remember_me_ticket.strip()
            else existing.get("remember_me_ticket", "")
        )

        data = {
            "ticket": ticket.strip(),
            "session_id": final_session_id,
            "expiration": expiration,
            "profile_id": profile_id or "",
            "ubi_app_id": final_app_id,
            "remember_me_ticket": final_rm,
            "updated_at": now_utc.isoformat(),
        }

        atomic_write_json(self.session_file, data)

        if self.sync_global_mirrors:
            # 同步鏡像至 token_cache.json 以確保全相容（僅主通道寫入，避免多通道互相覆蓋）
            mirror_file = Path("data/token_cache.json")
            try:
                atomic_write_json(mirror_file, data)
            except Exception:
                pass

            # 同時寫入 SQLite 快取並自動解除熔斷鎖定（僅主通道寫入）
            try:
                import sqlite3
                for candidate in [Path("shd_cache.db"), Path("data/cache.db"), Path("data/shd_cache.db")]:
                    if candidate.exists():
                        with sqlite3.connect(candidate) as conn:
                            conn.execute(
                                "INSERT OR REPLACE INTO ubi_session (id, ticket, session_id, expiration, updated_at) VALUES (1, ?, ?, ?, ?)",
                                (ticket.strip(), final_session_id or "browser-session", expiration, now_utc.isoformat()),
                            )
                            conn.execute("DELETE FROM circuit_breaker")
                            conn.commit()
                        logger.info("已同步寫入 SQLite (%s) ubi_session 並解除熔斷鎖定。", candidate)
            except Exception as e:
                logger.warning("同步寫入 SQLite session 失敗: %s", e)

        logger.info("本機憑證已成功保存至 %s", self.session_file)

    def clear_session(self) -> None:
        """刪除本機 local_session.json"""
        if self.session_file.exists():
            try:
                self.session_file.unlink()
            except Exception as e:
                logger.warning("刪除 local_session.json 失敗: %s", e)

        mirror_file = Path("data/token_cache.json")
        if mirror_file.exists():
            try:
                mirror_file.unlink()
            except Exception:
                pass
        self._last_status = "IDLE"

    def reset_browser_profile(self) -> None:
        """清空本機瀏覽器紀錄目錄 (data/ubi_browser_profile)"""
        if self._active_context:
            try:
                self._active_context.close()
            except Exception:
                pass
            self._active_context = None

        if self.profile_dir.exists():
            try:
                shutil.rmtree(self.profile_dir, ignore_errors=True)
                logger.info("已清空本機瀏覽器紀錄目錄 %s", self.profile_dir)
            except Exception as e:
                logger.warning("清空瀏覽器目錄失敗: %s", e)

    def launch_browser_login(
        self,
        login_url: str = UBI_CONNECT_URL,
        is_refresh: bool = False,
    ) -> Dict[str, Any]:
        """
        以獨立子行程 (subprocess.Popen) 啟動本機真實 Chromium 視窗（DEPLOY_MODE=cloud 模式下嚴格停用），
        徹底避開 Windows 上 FastAPI/Uvicorn 非同步事件迴圈與 Playwright 衝突。
        """
        import subprocess
        import sys
        from src.config import is_cloud_mode

        if is_cloud_mode():
            return {"status": "disabled", "message": "雲端公開模式 (DEPLOY_MODE=cloud) 禁止啟動 Playwright 瀏覽器！"}

        if self.is_running:
            return {"status": "already_running", "message": "瀏覽器驗證視窗已在執行中！"}

        # 啟動前主動清理可能卡死的 lock 檔與舊錯誤紀錄
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        for lock_name in ("lockfile", "SingletonLock", "SingletonCookie", "SingletonSocket"):
            lp = self.profile_dir / lock_name
            if lp.exists():
                try:
                    lp.unlink()
                except Exception:
                    pass
        err_file = Path("data/browser_auth_error.txt")
        if err_file.exists():
            try:
                err_file.unlink()
            except Exception:
                pass

        app_root = Path(__file__).resolve().parent.parent.parent
        launcher_script = app_root / "login_browser.py"
        if not launcher_script.exists():
            self._last_status = "ERROR"
            self._last_error = f"找不到獨立瀏覽器啟動腳本: {launcher_script}"
            return {"status": "error", "message": self._last_error}

        cmd = [sys.executable, str(launcher_script), "--non-interactive", "--login-url", login_url]
        if is_refresh:
            cmd.append("--refresh")

        try:
            popen_kwargs: Dict[str, Any] = {"cwd": str(app_root)}
            if os.name == "nt":
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            self._proc = subprocess.Popen(cmd, **popen_kwargs)
            self._is_running = True
            self._last_status = "RUNNING"
            self._last_error = None
            logger.info("已透過獨立子行程 (PID=%s) 啟動本機 Chromium 登入視窗。", self._proc.pid)
        except Exception as exc:
            self._is_running = False
            self._last_status = "ERROR"
            self._last_error = f"啟動本機瀏覽器子行程失敗: {exc}"
            logger.exception("啟動本機瀏覽器子行程失敗: %s", exc)
            return {"status": "error", "message": self._last_error}

        return {
            "status": "started",
            "message": "已成功在本機啟動官方瀏覽器視窗，請於彈出的視窗中登入 Ubisoft Connect。",
        }

    def _run_sync_playwright_flow(self, login_url: str, is_refresh: bool) -> None:
        """Playwright 同步執行管線（在背景 Thread 中運行，100% 穩定彈出視窗）"""
        from playwright.sync_api import sync_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        # 啟動前主動清理可能導致 Singleton Crash 的殘留 lockfile
        lockfile = self.profile_dir / "lockfile"
        if lockfile.exists():
            try:
                lockfile.unlink()
            except Exception:
                pass

        captured_data: Dict[str, Any] = {}
        stop_event = threading.Event()

        try:
            with sync_playwright() as p:
                logger.info("正在啟動本機官方 Chromium 視窗 (%s)...", self.profile_dir)
                try:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(self.profile_dir.resolve()),
                        headless=False,
                        args=[
                            "--disable-blink-features=AutomationControlled",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--start-maximized",
                        ],
                        no_viewport=True,
                    )
                except Exception as launch_err:
                    logger.warning("首次啟動遭遇 Profile 鎖定，自動清空殘留重試: %s", launch_err)
                    try:
                        shutil.rmtree(self.profile_dir, ignore_errors=True)
                        self.profile_dir.mkdir(parents=True, exist_ok=True)
                    except Exception:
                        pass
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(self.profile_dir.resolve()),
                        headless=False,
                        args=[
                            "--disable-blink-features=AutomationControlled",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--start-maximized",
                        ],
                        no_viewport=True,
                    )

                self._active_context = context

                page = context.pages[0] if context.pages else context.new_page()

                def handle_request(req):
                    url = req.url.lower()
                    if "ubiservices.ubi.com" in url:
                        headers = req.headers
                        auth = headers.get("authorization", "")
                        if "ubi_v1 t=" in auth.lower():
                            ticket = auth.split("=", 1)[1].strip()
                            if ticket and "ticket" not in captured_data:
                                captured_data["ticket"] = ticket
                                logger.info("成功從 Request Header 攔截到有效 Ticket！")
                                if "ubi-sessionid" in headers:
                                    captured_data["session_id"] = headers["ubi-sessionid"]
                                if "ubi-appid" in headers:
                                    captured_data["ubi_app_id"] = headers["ubi-appid"]
                                stop_event.set()

                def handle_response(resp):
                    url = resp.url.lower()
                    if "ubiservices.ubi.com" in url and "sessions" in url:
                        try:
                            ctype = resp.headers.get("content-type", "")
                            if "json" in ctype and resp.status == 200:
                                data = resp.json()
                                if isinstance(data, dict) and data.get("ticket"):
                                    captured_data["ticket"] = data["ticket"]
                                    captured_data["session_id"] = data.get("sessionId", "")
                                    captured_data["expiration"] = data.get("expiration")
                                    captured_data["profile_id"] = data.get("profileId", "")
                                    if data.get("rememberMeTicket"):
                                        captured_data["remember_me_ticket"] = data["rememberMeTicket"]
                                    logger.info("成功從 Response /sessions 攔截到完整憑證！")
                                    stop_event.set()
                        except Exception:
                            pass

                page.on("request", handle_request)
                page.on("response", handle_response)

                def on_page_close(_):
                    logger.info("驗證分頁已由使用者關閉。")
                    stop_event.set()

                page.on("close", on_page_close)

                logger.info("瀏覽器導向 Ubisoft Connect: %s", login_url)
                try:
                    page.goto(login_url, wait_until="domcontentloaded", timeout=45000)
                except Exception as e:
                    logger.warning("導向頁面提示 (繼續監聽流量): %s", e)

                max_timeout = 60 if is_refresh else 300
                stop_event.wait(timeout=max_timeout)

                if "ticket" in captured_data and captured_data["ticket"]:
                    self.save_session(
                        ticket=captured_data["ticket"],
                        session_id=captured_data.get("session_id", ""),
                        expiration=captured_data.get("expiration"),
                        profile_id=captured_data.get("profile_id"),
                        ubi_app_id=captured_data.get("ubi_app_id"),
                        remember_me_ticket=captured_data.get("remember_me_ticket"),
                    )
                    self._last_status = "AUTHENTICATED"
                    self._last_error = None
                    # 若已設定 CLOUD_SYNC_URL，自動順便推送至 Oracle 雲端
                    self.push_session_to_cloud_sync()
                    logger.info("憑證捕獲完畢，正在優雅關閉 Chromium 視窗...")
                    time.sleep(1.5)
                else:
                    if not self._last_error:
                        self._last_error = "瀏覽器視窗在完成驗證前已關閉或超時"
                    self._last_status = "IDLE"

                try:
                    context.close()
                except Exception:
                    pass
                self._active_context = None

        except Exception as exc:
            logger.exception("執行本機瀏覽器驗證發生例外: %s", exc)
            self._last_error = f"瀏覽器啟動或通訊錯誤: {str(exc)}"
            self._last_status = "ERROR"
        finally:
            self._is_running = False



# 全域單例
_browser_auth_manager: Optional[BrowserAuthManager] = None


def get_browser_auth_manager() -> BrowserAuthManager:
    """取得或初始化全域 BrowserAuthManager 實例"""
    global _browser_auth_manager
    if _browser_auth_manager is None:
        _browser_auth_manager = BrowserAuthManager()
    return _browser_auth_manager
