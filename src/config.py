"""
全域設定與環境變數管理（支援 local 本機與 cloud Oracle 24/7 雙模式）
"""

import hmac
import os
import secrets
from typing import Dict, Optional
from dotenv import load_dotenv

load_dotenv(override=False)

_EPHEMERAL_ADMIN_WATERMARK_SECRET: Optional[str] = None


def get_deploy_mode() -> str:
    """取得部署模式：'local' (本機取票) 或 'cloud' (Oracle 24/7 公開免登入服務)"""
    mode = os.getenv("DEPLOY_MODE", "local").strip().lower()
    return "cloud" if mode == "cloud" else "local"


def is_cloud_mode() -> bool:
    """是否處於雲端公開免登入模式 (DEPLOY_MODE=cloud)"""
    return get_deploy_mode() == "cloud"


def _configured_secret(value: str) -> str:
    """忽略先前 .env.example 的替換提示，避免直接複製後啟用公開值。"""
    value = value.strip()
    return "" if value.lower().startswith("replace-with-") else value


def get_admin_sync_key() -> str:
    """取得雲端管理員同步與管理金鑰"""
    return _configured_secret(os.getenv("ADMIN_SYNC_KEY", ""))


def get_test_review_key() -> str:
    """取得審核專用金鑰（僅允許存取 /admin/reports 審核與建檔，禁止修改權重與同步憑證）"""
    return os.getenv("TEST_REVIEW_KEY", "").strip()


def get_test_review_key_role() -> str:
    """取得 TEST_REVIEW_KEY 對應之權限組（預設 senior_admin，可設 senior_admin / reviewer / triage_viewer）"""
    role = os.getenv("TEST_REVIEW_KEY_ROLE", "senior_admin").strip().lower()
    return role if role in ("senior_admin", "reviewer", "triage_viewer") else "senior_admin"


def get_owner_display_name() -> str:
    """取得站長專屬對外審核簽名（預設「站長」）"""
    return os.getenv("OWNER_DISPLAY_NAME", "站長").strip() or "站長"


def is_admin_watermark_enabled() -> bool:
    """管理後台防外洩浮水印是否啟用（預設 true，可於 .env 設為 false 關閉）"""
    raw = os.getenv("ADMIN_WATERMARK_ENABLED", "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def get_admin_watermark_secret() -> str:
    """取得管理後台浮水印簽章密鑰（未設定時自動於本行程產生隨機密鑰，絕無固定鹽值）"""
    global _EPHEMERAL_ADMIN_WATERMARK_SECRET
    configured = _configured_secret(os.getenv("ADMIN_WATERMARK_SECRET", ""))
    if configured:
        return configured
    if _EPHEMERAL_ADMIN_WATERMARK_SECRET is None:
        _EPHEMERAL_ADMIN_WATERMARK_SECRET = secrets.token_hex(32)
    return _EPHEMERAL_ADMIN_WATERMARK_SECRET


def get_cloud_sync_url() -> str:
    """取得本機推送憑證的目標 Oracle 雲端網址"""
    return os.getenv("CLOUD_SYNC_URL", "").strip().rstrip("/")


def get_owner_alert_webhook_url() -> str:
    """取得站長私人 Discord Webhook 告警網址（未設定時回傳空字串，靜默跳過）"""
    return os.getenv("OWNER_ALERT_WEBHOOK_URL", "").strip()


def get_public_base_url() -> str:
    """取得公開網站基底網址（用於 OG 預覽卡與 Discord 告警連結，未設定時預設 http://localhost:8000）"""
    return os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").strip().rstrip("/")


def get_bot_api_keys() -> Dict[str, str]:
    """解析外部 Bot 專屬金鑰設定（格式：name1:secret1,name2:secret2）"""
    raw = os.getenv("BOT_API_KEYS", "").strip()
    keys: Dict[str, str] = {}
    if not raw:
        return keys
    for entry in raw.split(","):
        item = entry.strip()
        if ":" not in item:
            continue
        name, secret = item.split(":", 1)
        clean_name = name.strip().lower()
        clean_secret = _configured_secret(secret)
        if clean_name and clean_secret:
            keys[clean_name] = clean_secret
    return keys


def verify_bot_api_key(provided_key: str) -> Optional[str]:
    """以常數時間比對驗證外部 Bot API Key，成功回傳 bot:<name>，失敗回傳 None"""
    token = (provided_key or "").strip()
    if not token:
        return None
    for bot_name, expected_secret in get_bot_api_keys().items():
        if hmac.compare_digest(token, expected_secret):
            return f"bot:{bot_name}"
    return None


def get_cache_ttl_minutes() -> int:
    """取得快取 TTL（分鐘）：優先讀 CACHE_TTL_HOURS (預設 4 小時 = 240 分鐘)"""
    hours_env = os.getenv("CACHE_TTL_HOURS", "").strip()
    if hours_env:
        try:
            return max(1, int(float(hours_env) * 60))
        except ValueError:
            pass
    mins_env = os.getenv("CACHE_TTL_MINUTES", "").strip()
    if mins_env:
        try:
            return max(1, int(mins_env))
        except ValueError:
            pass
    return 240


def get_force_refresh_cooldown_seconds() -> int:
    """手動強制更新戰績的防刷冷卻時間（秒，預設 180 秒 = 3 分鐘）"""
    try:
        return max(0, int(os.getenv("FORCE_REFRESH_COOLDOWN_SECONDS", "180")))
    except ValueError:
        return 180


def get_outbound_min_interval_seconds() -> float:
    """取得全域對 Ubisoft API 出站最小間隔秒數（預設 3.0 秒）"""
    val = os.getenv("UBI_OUTBOUND_MIN_INTERVAL_SECONDS", "").strip()
    if val:
        try:
            return max(0.0, float(val))
        except ValueError:
            pass
    return float(os.getenv("REQUEST_THROTTLE_SECONDS", "3.0"))


def get_ip_rate_limit_per_minute() -> int:
    """單一 IP 每分鐘未命中快取之最大新查詢次數（預設 10）"""
    try:
        return max(1, int(os.getenv("IP_RATE_LIMIT_PER_MINUTE", "10")))
    except ValueError:
        return 10


def get_batch_max_ids_cloud() -> int:
    """雲端模式下單次批次掃描最大 ID 數量（預設 15）"""
    try:
        return max(1, int(os.getenv("BATCH_MAX_IDS_CLOUD", "15")))
    except ValueError:
        return 15


# 向下相容模組層級常數
CACHE_TTL_HOURS = float(os.getenv("CACHE_TTL_HOURS", "4.0"))
CACHE_TTL_MINUTES = get_cache_ttl_minutes()
FORCE_REFRESH_COOLDOWN_SECONDS = get_force_refresh_cooldown_seconds()
CACHE_DB_PATH = os.getenv("CACHE_DB_PATH", "shd_cache.db")
AUTH_CIRCUIT_TIMEOUT_MINUTES = int(os.getenv("AUTH_CIRCUIT_TIMEOUT_MINUTES", "60"))
QUERY_CIRCUIT_TIMEOUT_MINUTES = int(os.getenv("QUERY_CIRCUIT_TIMEOUT_MINUTES", "15"))
REQUEST_THROTTLE_SECONDS = get_outbound_min_interval_seconds()
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")


def get_discord_oauth_config() -> Dict[str, object]:
    """讀取 Discord OAuth2 登入與單群驗證設定"""
    raw_guilds = os.getenv("DISCORD_ALLOWED_GUILD_IDS", "").strip()
    allowed_guilds = [g.strip() for g in raw_guilds.split(",") if g.strip()]
    return {
        "client_id": os.getenv("DISCORD_CLIENT_ID", "").strip(),
        "client_secret": os.getenv("DISCORD_CLIENT_SECRET", "").strip(),
        "redirect_uri": os.getenv("DISCORD_REDIRECT_URI", "").strip() or f"{get_public_base_url()}/auth/discord/callback",
        "allowed_guild_ids": allowed_guilds,
    }


def get_session_secret() -> str:
    """讀取 HttpOnly Session Cookie 簽章密鑰"""
    return _configured_secret(os.getenv("SESSION_SECRET", ""))


def get_ubi_verify_config() -> Dict[str, object]:
    """讀取認領驗證通道設定（未指定 UBI_VERIFY_CHANNEL_INDEX 時啟用全 12 通道自動輪詢）"""
    raw_idx = os.getenv("UBI_VERIFY_CHANNEL_INDEX", "").strip()
    dedicate = os.getenv("UBI_VERIFY_DEDICATE_CHANNEL", "false").strip().lower() in ("true", "1", "yes")
    dev_mock = os.getenv("CLAIM_DEV_MOCK_VERIFY", "false").strip().lower() in ("true", "1", "yes")
    try:
        max_profiles = max(1, int(os.getenv("CLAIM_MAX_PROFILES_PER_USER", "1").strip() or "1"))
    except ValueError:
        max_profiles = 1
    return {
        "channel_index": raw_idx,
        "account_name": os.getenv("UBI_VERIFY_ACCOUNT_NAME", "").strip(),
        "dedicate_channel": dedicate,
        "dev_mock_verify": dev_mock,
        "max_profiles_per_user": max_profiles,
    }


def get_recruit_config_path() -> str:
    """取得招募範本 YAML 路徑（RECRUIT_CONFIG_PATH；未設時由 loader 依序找 config/recruit.yaml 或 config/recruit.example.yaml）"""
    return os.getenv("RECRUIT_CONFIG_PATH", "").strip()


def is_recruit_enabled() -> bool:
    """是否啟用可開源通用版 /recruit 志願者招募頁面與 API（環境變數 RECRUIT_ENABLED 優先，未設時讀取 YAML enabled，預設 false）"""
    raw = os.getenv("RECRUIT_ENABLED")
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() in ("true", "1", "yes")
    try:
        from src.core.recruit_config import load_recruit_config
        return bool(load_recruit_config(get_recruit_config_path()).get("enabled", False))
    except Exception:
        return False


def is_recruit_open() -> bool:
    """是否開放志願者招募報名（RECRUIT_OPEN，預設 true）"""
    return os.getenv("RECRUIT_OPEN", "true").strip().lower() in ("true", "1", "yes")


def is_recruit_show_nav() -> bool:
    """是否在主導覽列顯示「測試招募」分頁（RECRUIT_SHOW_NAV，預設 false）"""
    return os.getenv("RECRUIT_SHOW_NAV", "false").strip().lower() in ("true", "1", "yes")


def get_recruit_max_approved() -> int:
    try:
        return max(1, int(os.getenv("RECRUIT_MAX_APPROVED", "16").strip() or "16"))
    except ValueError:
        return 16


def get_recruit_max_pending() -> int:
    try:
        return max(1, int(os.getenv("RECRUIT_MAX_PENDING", "30").strip() or "30"))
    except ValueError:
        return 30


def is_recruit_auto_approve() -> bool:
    return os.getenv("RECRUIT_AUTO_APPROVE", "true").strip().lower() in ("true", "1", "yes")


def get_recruit_webhook_url() -> str:
    return os.getenv("RECRUIT_WEBHOOK_URL", "").strip()
