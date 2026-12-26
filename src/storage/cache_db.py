"""
SQLite 快取與資料持久化模組（基於 aiosqlite）
管理 Ubi Session、玩家戰績快取、歷史快照與更名追蹤紀錄
"""

import asyncio
import hashlib
import json
import os
import random
import re
import sqlite3
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple
import aiosqlite

_READ_SESSION_CTX: ContextVar[Optional[Tuple[str, asyncio.AbstractEventLoop, aiosqlite.Connection]]] = ContextVar(
    "shd_cache_db_read_session",
    default=None,
)

from src.models import PlayerStats, Platform
from src.config import CACHE_DB_PATH, get_cache_ttl_minutes

VALID_SNAPSHOT_SOURCE_TYPES = frozenset({
    "passive_24h",
    "t0_lock",
    "appeal_poll",
    "spot_check",
    "manual",
})
PUBLIC_SNAPSHOT_SOURCE_TYPES = ("passive_24h", "manual")
VALID_MONITOR_MODES = frozenset({"APPEAL_WATCH", "SILENT_OBSERVE", "WHITELIST_SPOTCHECK"})
VALID_MONITOR_STATUSES = frozenset({
    "ACTIVE",
    "READY_FOR_REVIEW",
    "NEEDS_REVIEW",
    "CLOSED_APPROVED",
    "REJECTED",
    "PAUSED",
})
OPEN_MONITOR_STATUSES = ("ACTIVE", "READY_FOR_REVIEW", "NEEDS_REVIEW", "PAUSED")
_SYS_RNG = random.SystemRandom()


def utc_now_iso(dt: Optional[datetime] = None) -> str:
    """統一輸出定長 UTC ISO-8601 字串 (YYYY-MM-DDTHH:MM:SSZ)，避免 +00:00 與 Z 混用導致 SQLite 排序誤判。"""
    target = dt or datetime.now(timezone.utc)
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    else:
        target = target.astimezone(timezone.utc)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_iso(raw: Optional[str]) -> Optional[datetime]:
    """解析 UTC ISO 時間字串（相容 Z 與 +00:00 與舊版無時區字串）。"""
    s = str(raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _extract_snapshot_fields(player: PlayerStats) -> Dict[str, Any]:
    """從 PlayerStats 萃取寫入 player_snapshots 的標準化欄位。"""
    total_pt = float(player.total_playtime_hours or 0.0)
    dz_h = round(float(player.dz_playtime_sec or 0.0) / 3600.0, 2)
    pve_h = float(player.pve_playtime_hours or 0.0)
    if pve_h <= 0.0 and total_pt > 0.0:
        pve_h = round(max(0.0, total_pt - dz_h), 2)
    items_looted = int(player.items_looted) if player.items_looted is not None else None
    return {
        "pve_hours": pve_h,
        "dz_hours": dz_h,
        "hits": int(player.weapon_hits or 0),
        "items_looted": items_looted,
        "commendation": int(player.commendation_score or 0),
        "crafted_exotics": int(player.crafted_exotics or 0),
    }


def _row_to_snapshot_dict(row) -> Dict[str, Any]:
    """將 player_snapshots 查詢列轉為統一 dict，並對舊版 hits==0 快照執行 stats_json fallback。"""
    (
        snap_id,
        profile_id,
        username,
        platform,
        shd_level,
        total_pt,
        playtime_hours,
        pve_hours,
        dz_hours,
        npc_kills,
        pvp_kills,
        headshots,
        hits,
        open_world_xp,
        clan_xp,
        items_looted,
        commendation,
        crafted_exotics,
        source_type,
        captured_at,
        recorded_at,
        stats_json,
    ) = row

    pt = float(playtime_hours or total_pt or 0.0)
    hs = int(headshots or 0)
    w_hits = int(hits or 0)
    ow_xp = int(open_world_xp or 0)
    cl_xp = int(clan_xp or 0)
    pve_h = float(pve_hours or 0.0)
    dz_h = float(dz_hours or 0.0)
    comm = int(commendation or 0)
    exotics = int(crafted_exotics or 0)
    items_val = int(items_looted) if items_looted is not None else None
    raw_json_str = str(stats_json or "{}")

    if raw_json_str and raw_json_str != "{}":
        needs_fallback = (w_hits <= 0) or (hs == 0) or (ow_xp == 0 and cl_xp == 0)
        if needs_fallback:
            try:
                raw = json.loads(raw_json_str)
                if w_hits <= 0:
                    w_hits = int(raw.get("weapon_hits", 0) or 0)
                if hs == 0:
                    hs = int(raw.get("headshot_hits", 0) or 0)
                if ow_xp == 0:
                    ow_xp = int(raw.get("xp_ow", 0) or 0)
                if cl_xp == 0:
                    cl_xp = int(raw.get("clan_xp", 0) or 0)
                if items_val is None and raw.get("items_looted") is not None:
                    items_val = int(raw.get("items_looted"))
                if comm == 0:
                    comm = int(raw.get("commendation_score", 0) or 0)
                if exotics == 0:
                    exotics = int(raw.get("crafted_exotics", 0) or 0)
                if dz_h == 0.0 and raw.get("dz_playtime_sec"):
                    dz_h = round(float(raw.get("dz_playtime_sec") or 0.0) / 3600.0, 2)
                if pve_h == 0.0:
                    pve_h = float(raw.get("pve_playtime_hours") or 0.0) or round(max(0.0, pt - dz_h), 2)
            except Exception:
                pass

    ts_raw = (captured_at or "").strip() or (recorded_at or "").strip()
    dt = parse_utc_iso(ts_raw)
    ts_norm = utc_now_iso(dt) if dt else ts_raw

    return {
        "id": int(snap_id),
        "profile_id": str(profile_id or ""),
        "username": str(username or ""),
        "platform": str(platform or "uplay"),
        "shd_level": int(shd_level or 0),
        "playtime_hours": pt,
        "total_playtime_hours": pt,
        "pve_hours": pve_h,
        "dz_hours": dz_h,
        "npc_kills": int(npc_kills or 0),
        "pvp_kills": int(pvp_kills or 0),
        "headshots": hs,
        "hits": w_hits,
        "open_world_xp": ow_xp,
        "clan_xp": cl_xp,
        "items_looted": items_val,
        "commendation": comm,
        "crafted_exotics": exotics,
        "source_type": str(source_type or "passive_24h"),
        "captured_at": ts_norm,
        "recorded_at": str(recorded_at or ts_norm),
        "stats_json": raw_json_str,
    }

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
VALID_NAME_STYLES = ("none", "solid", "gradient", "holographic")
VALID_BADGE_STYLES = ("gold", "cyan", "purple", "crimson", "custom", "preset", "solid", "gradient", "holographic")
CLAIMED_ALLOWED_NAME_STYLES = VALID_NAME_STYLES
CLAIMED_ALLOWED_BADGE_STYLES = VALID_BADGE_STYLES
VALID_SYSTEM_PLAYSTYLE_TAG_CODES = frozenset({
    "SKILL_BUILD_OXIDIZER",
    "STATUS_EFFECT_ECLIPSE",
    "HEADHUNTER_SNIPER",
    "ALL_RED_STRIKER",
    "ROGUE_AGENT_REDACTED",
    "DZ_VETERAN_HUNTER",
    "CONFLICT_VETERAN",
    "FACTION_BLACK_TUSK",
    "FACTION_TRUE_SONS",
    "FACTION_OUTCASTS",
    "FACTION_HYENAS",
    "MILLION_NPC_SLAYER",
    "WASHINGTON_FOSSIL",
    "COMMENDATION_COLLECTOR",
    "BOUNTY_HUNTER",
    "GRENADE_MANIAC",
    "EXOTIC_CRAFTER",
    "LOOT_HOARDER",
})
MAX_CLAIMED_TITLES_PER_PROFILE = 3
DEFAULT_HOLO_COLORS = ("#7DD3FC", "#C084FC", "#F472B6")
TW_TZ = timezone(timedelta(hours=8))

_HTML_TAG_RE = re.compile(r"<[^>]*>")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\ufeff]")


def sanitize_claimed_custom_title(title_text: Optional[str], max_len: int = 24) -> str:
    """純文字過濾與字數限制（移除 HTML 標籤、角括號、零寬與控制字元，防止 XSS 與空白濫用）"""
    raw = str(title_text or "")
    cleaned = _HTML_TAG_RE.sub("", raw)
    cleaned = cleaned.replace("<", "").replace(">", "")
    cleaned = _CONTROL_CHAR_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned[:max_len]


def _validate_hex_color(val: Optional[str], field_label: str) -> str:
    """驗證 HEX 色碼格式 (#RRGGBB)，防止 CSS 注入；空字串直接回傳空字串"""
    cleaned = (val or "").strip()
    if not cleaned:
        return ""
    if not HEX_COLOR_RE.match(cleaned):
        raise ValueError(f"{field_label} 須為合法 HEX 色碼（例如 #FF6B00）")
    return cleaned.upper()


def normalize_custom_name_style(
    name_style: Optional[str] = "none",
    primary: Optional[str] = "",
    secondary: Optional[str] = "",
    tertiary: Optional[str] = "",
) -> Tuple[str, str, str, str]:
    """標準化與驗證玩家 ID 顏色特效參數"""
    style = (name_style or "none").strip().lower()
    if style not in VALID_NAME_STYLES:
        raise ValueError("無效的名稱特效風格，僅支援 none / solid / gradient / holographic")

    c1 = _validate_hex_color(primary, "主色 (primary)")
    c2 = _validate_hex_color(secondary, "第二色 (secondary)")
    c3 = _validate_hex_color(tertiary, "第三色 (tertiary)")

    if style == "none":
        return ("none", "", "", "")
    if style == "solid":
        if not c1:
            raise ValueError("純色特效須提供主色 HEX 色碼")
        return ("solid", c1, "", "")
    if style == "gradient":
        if not c1 or not c2:
            raise ValueError("漸層特效須提供起點色與終點色 HEX 色碼")
        return ("gradient", c1, c2, "")
    # holographic
    if not c1:
        c1 = DEFAULT_HOLO_COLORS[0]
    if not c2:
        c2 = DEFAULT_HOLO_COLORS[1]
    if not c3:
        c3 = DEFAULT_HOLO_COLORS[2]
    return ("holographic", c1, c2, c3)


def normalize_custom_badge_style(
    badge_style: Optional[str] = "gold",
    badge_custom_color: Optional[str] = "",
    badge_color_primary: Optional[str] = "",
    badge_color_secondary: Optional[str] = "",
    badge_color_tertiary: Optional[str] = "",
) -> Tuple[str, str, str, str, str]:
    """標準化與驗證專屬稱號徽章配色（支援四色預設、preset、solid/custom、gradient、holographic）"""
    style = (badge_style or "gold").strip().lower()
    if style not in VALID_BADGE_STYLES:
        raise ValueError("無效的稱號配色，僅支援 gold / cyan / purple / crimson / preset / solid / gradient / holographic")

    raw_c1 = badge_color_primary or badge_custom_color
    c1 = _validate_hex_color(raw_c1, "徽章主色 (badge_color_primary)")
    c2 = _validate_hex_color(badge_color_secondary, "徽章第二色 (badge_color_secondary)")
    c3 = _validate_hex_color(badge_color_tertiary, "徽章第三色 (badge_color_tertiary)")

    if style == "preset":
        return ("gold", "", "", "", "")
    if style in ("gold", "cyan", "purple", "crimson"):
        return (style, "", "", "", "")
    if style in ("custom", "solid"):
        if not c1:
            raise ValueError("選擇純色徽章配色時須提供合法 HEX 色碼")
        return (style, c1, c1, "", "")
    if style == "gradient":
        if not c1 or not c2:
            raise ValueError("選擇雙色漸層徽章配色時須提供起點色與終點色 HEX 色碼")
        return ("gradient", c1, c1, c2, "")
    # holographic
    c1 = c1 or DEFAULT_HOLO_COLORS[0]
    c2 = c2 or DEFAULT_HOLO_COLORS[1]
    c3 = c3 or DEFAULT_HOLO_COLORS[2]
    return ("holographic", c1, c1, c2, c3)


class CacheDB:
    """以 SQLite 管理 session、戰績快取、歷史快照與更名紀錄之資料庫控制器"""

    def __init__(self, db_path: str = CACHE_DB_PATH):
        self.db_path = db_path
        self._wal_configured = False

    @asynccontextmanager
    async def _connect(self, timeout: float = 10.0):
        """開啟 SQLite 連線並確保每次連線皆套用 busy_timeout=5000ms 與 foreign_keys=ON。"""
        async with aiosqlite.connect(self.db_path, timeout=timeout) as db:
            await db.execute("PRAGMA busy_timeout=5000;")
            await db.execute("PRAGMA foreign_keys = ON;")
            yield db

    @asynccontextmanager
    async def read_session(self, timeout: float = 10.0):
        """請求級唯讀連線重用上下文（基於 ContextVar，僅在同一 db_path 與 event loop 內重用）。"""
        await self.init_db()
        loop = asyncio.get_running_loop()
        existing = _READ_SESSION_CTX.get()
        if existing is not None and existing[0] == self.db_path and existing[1] is loop:
            yield existing[2]
            return
        async with self._connect(timeout=timeout) as db:
            token = _READ_SESSION_CTX.set((self.db_path, loop, db))
            try:
                yield db
            finally:
                _READ_SESSION_CTX.reset(token)

    @asynccontextmanager
    async def _read_connect(self, timeout: float = 10.0):
        """若處於對應 db_path 與 event loop 的 read_session 內則重用該唯讀連線，否則開啟獨立連線。"""
        ctx = _READ_SESSION_CTX.get()
        if ctx is not None:
            loop = asyncio.get_running_loop()
            if ctx[0] == self.db_path and ctx[1] is loop:
                db = ctx[2]
                prev_row_factory = db.row_factory
                db.row_factory = None
                try:
                    yield db
                finally:
                    db.row_factory = prev_row_factory
                return
        async with self._connect(timeout=timeout) as db:
            yield db

    async def init_db(self) -> None:
        """初始化資料庫綱要、啟用 SQLite WAL 模式並建立資料表"""
        async with self._connect() as db:
            if not self._wal_configured:
                await db.execute("PRAGMA journal_mode=WAL;")
                await db.execute("PRAGMA synchronous=NORMAL;")
                await db.execute("PRAGMA temp_store=MEMORY;")
                await db.execute("PRAGMA cache_size=-16000;")
                self._wal_configured = True
            # 1. ubi_session: 儲存登入憑證 ticket、session_id 與過期時間 (跨重啟復用)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS ubi_session (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    ticket TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    expiration TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            # 2. player_cache: 玩家查詢結果快取
            await db.execute("""
                CREATE TABLE IF NOT EXISTS player_cache (
                    profile_id TEXT NOT NULL,
                    username_lower TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    stats_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (profile_id, platform)
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_player_cache_user_plat 
                ON player_cache(username_lower, platform)
            """)

            # 3. player_snapshots: 歷史戰績快照（比對老帳號近期區間暴衝，24 小時節流寫入）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS player_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    shd_level INTEGER DEFAULT 0,
                    total_playtime_hours REAL DEFAULT 0,
                    npc_kills INTEGER DEFAULT 0,
                    pvp_kills INTEGER DEFAULT 0,
                    stats_json TEXT NOT NULL DEFAULT '{}',
                    recorded_at TEXT NOT NULL,
                    playtime_hours REAL DEFAULT 0,
                    headshots INTEGER DEFAULT 0,
                    open_world_xp INTEGER DEFAULT 0,
                    clan_xp INTEGER DEFAULT 0,
                    captured_at TEXT DEFAULT ''
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_snapshots_profile 
                ON player_snapshots(profile_id, recorded_at)
            """)

            # 4. nickname_history: 綁定永久不變的 profileId (UUID)，追蹤玩家更名歷史
            await db.execute("""
                CREATE TABLE IF NOT EXISTS nickname_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    UNIQUE(profile_id, username, platform)
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_nicknames_profile 
                ON nickname_history(profile_id)
            """)

            # 5. circuit_breaker: API 熔斷狀態表（防風控冷卻）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS circuit_breaker (
                    target TEXT PRIMARY KEY,
                    locked_until TEXT NOT NULL,
                    reason TEXT NOT NULL
                )
            """)

            # 6. community_reports: 訪客人工舉報佇列
            await db.execute("""
                CREATE TABLE IF NOT EXISTS community_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    target_username TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    profile_id TEXT DEFAULT '',
                    category TEXT NOT NULL,
                    evidence_urls TEXT NOT NULL,
                    description TEXT NOT NULL,
                    reporter_note TEXT DEFAULT '',
                    reporter_ip_hash TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT,
                    admin_note TEXT DEFAULT '',
                    reviewed_by TEXT DEFAULT '',
                    triage_note TEXT DEFAULT '',
                    triage_by TEXT DEFAULT ''
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_reports_status_created
                ON community_reports(status, created_at DESC)
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_reports_ip_created
                ON community_reports(reporter_ip_hash, created_at DESC)
            """)

            # 6b. report_review_notes: 舉報／申覆案件多條時間軸初審備註（向下相容保留 community_reports.triage_note）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS report_review_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    report_id INTEGER NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_report_review_notes_report_id
                ON report_review_notes(report_id, created_at ASC, id ASC)
            """)

            # 7. verified_records: 人工認證紀錄（作弊者／同夥／觀察／白名單，以 profile_id 為唯一鍵，追蹤歷史名稱）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS verified_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL UNIQUE,
                    current_username TEXT NOT NULL,
                    username_history TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    record_type TEXT NOT NULL,
                    evidence_urls TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT DEFAULT '',
                    verifier_name TEXT DEFAULT '',
                    verified_date TEXT DEFAULT ''
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_verified_username
                ON verified_records(current_username COLLATE NOCASE)
            """)

            # 8. admin_keys: 可發放與撤銷之專屬審核金鑰（僅存 SHA-256 雜湊、前 8 碼與綁定專屬簽名）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS admin_keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    signature_name TEXT NOT NULL DEFAULT '',
                    key_hash TEXT NOT NULL UNIQUE,
                    key_prefix TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'reviewer',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT
                )
            """)

            # 9. admin_audit_logs: 不可竄改之管理員操作稽核日誌 (Append-only，僅允許新增與查詢)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS admin_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_signature TEXT NOT NULL,
                    actor_role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_username TEXT DEFAULT '',
                    target_profile_id TEXT DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_audit_logs_created
                ON admin_audit_logs(created_at DESC)
            """)

            # 既有資料庫平滑補欄位（向後相容）
            async with db.execute("PRAGMA table_info(player_snapshots)") as cur:
                snap_cols = {row[1] for row in await cur.fetchall()}
            if "playtime_hours" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN playtime_hours REAL DEFAULT 0")
            if "headshots" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN headshots INTEGER DEFAULT 0")
            if "open_world_xp" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN open_world_xp INTEGER DEFAULT 0")
            if "clan_xp" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN clan_xp INTEGER DEFAULT 0")
            if "captured_at" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN captured_at TEXT DEFAULT ''")
            if "pve_hours" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN pve_hours REAL DEFAULT 0")
            if "dz_hours" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN dz_hours REAL DEFAULT 0")
            if "hits" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN hits INTEGER DEFAULT 0")
            if "items_looted" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN items_looted INTEGER")
            if "commendation" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN commendation INTEGER DEFAULT 0")
            if "crafted_exotics" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN crafted_exotics INTEGER DEFAULT 0")
            if "source_type" not in snap_cols:
                await db.execute("ALTER TABLE player_snapshots ADD COLUMN source_type TEXT NOT NULL DEFAULT 'passive_24h'")
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_snapshots_profile_captured
                ON player_snapshots(profile_id, captured_at)
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_snapshots_profile_source_captured
                ON player_snapshots(profile_id, source_type, captured_at)
            """)
            await db.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_protect_audit_snapshots
                BEFORE DELETE ON player_snapshots
                WHEN OLD.source_type IN ('t0_lock', 'appeal_poll', 'spot_check', 'manual')
                BEGIN
                    SELECT RAISE(ABORT, 'Cannot delete protected audit snapshot');
                END
            """)

            # 11. monitored_targets: v2.2 近期活躍區間監測、白名單觀察與發證後靜默抽檢任務表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS monitored_targets (
                    target_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    platform TEXT NOT NULL CHECK (platform IN ('uplay', 'psn', 'xbl')),
                    username TEXT NOT NULL,
                    mode TEXT NOT NULL CHECK (mode IN ('APPEAL_WATCH', 'SILENT_OBSERVE', 'WHITELIST_SPOTCHECK')),
                    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (
                        status IN ('ACTIVE', 'READY_FOR_REVIEW', 'NEEDS_REVIEW', 'CLOSED_APPROVED', 'REJECTED', 'PAUSED')
                    ),
                    t0_snapshot_id INTEGER NOT NULL REFERENCES player_snapshots(id),
                    prior_t0_snapshot_id INTEGER REFERENCES player_snapshots(id),
                    last_snapshot_id INTEGER NOT NULL REFERENCES player_snapshots(id),
                    linked_report_id INTEGER,
                    discord_user_id TEXT,
                    target_min_hours REAL NOT NULL,
                    target_min_days INTEGER NOT NULL,
                    target_distinct_active_days INTEGER NOT NULL DEFAULT 5,
                    active_days_count INTEGER NOT NULL DEFAULT 0,
                    extended_count INTEGER NOT NULL DEFAULT 0,
                    last_delta_json TEXT NOT NULL DEFAULT '{}',
                    traffic_light TEXT NOT NULL DEFAULT 'PENDING' CHECK (
                        traffic_light IN ('PENDING', 'GREEN', 'YELLOW', 'RED')
                    ),
                    consecutive_errors INTEGER NOT NULL DEFAULT 0,
                    last_polled_at TEXT,
                    next_poll_at TEXT NOT NULL,
                    review_notified_at TEXT,
                    approved_at TEXT,
                    approved_by TEXT NOT NULL DEFAULT '',
                    rejected_at TEXT,
                    cooldown_until TEXT,
                    enrolled_by TEXT NOT NULL DEFAULT '',
                    admin_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            await db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_monitored_open_profile
                ON monitored_targets(profile_id, platform)
                WHERE status IN ('ACTIVE', 'READY_FOR_REVIEW', 'NEEDS_REVIEW', 'PAUSED')
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_monitored_poll_queue
                ON monitored_targets(status, next_poll_at)
            """)
            async with db.execute("PRAGMA table_info(community_reports)") as cur:
                rep_cols = {row[1] for row in await cur.fetchall()}
            if "reviewed_by" not in rep_cols:
                await db.execute("ALTER TABLE community_reports ADD COLUMN reviewed_by TEXT DEFAULT ''")
            if "triage_note" not in rep_cols:
                await db.execute("ALTER TABLE community_reports ADD COLUMN triage_note TEXT DEFAULT ''")
            if "triage_by" not in rep_cols:
                await db.execute("ALTER TABLE community_reports ADD COLUMN triage_by TEXT DEFAULT ''")

            async with db.execute("PRAGMA table_info(verified_records)") as cur:
                ver_cols = {row[1] for row in await cur.fetchall()}
            if "updated_by" not in ver_cols:
                await db.execute("ALTER TABLE verified_records ADD COLUMN updated_by TEXT DEFAULT ''")
            if "verifier_name" not in ver_cols:
                await db.execute("ALTER TABLE verified_records ADD COLUMN verifier_name TEXT DEFAULT ''")
            if "verified_date" not in ver_cols:
                await db.execute("ALTER TABLE verified_records ADD COLUMN verified_date TEXT DEFAULT ''")

            async with db.execute("PRAGMA table_info(admin_keys)") as cur:
                ak_cols = {row[1] for row in await cur.fetchall()}
            if "signature_name" not in ak_cols:
                await db.execute("ALTER TABLE admin_keys ADD COLUMN signature_name TEXT NOT NULL DEFAULT ''")
                await db.execute("UPDATE admin_keys SET signature_name = label WHERE signature_name = '' OR signature_name IS NULL")

            # 10. custom_titles: 後台手動頒發之永久專屬稱號（綁定 profile_id，獨立於 4 小時快取）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS custom_titles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL DEFAULT 'uplay',
                    title_text TEXT NOT NULL,
                    badge_style TEXT NOT NULL DEFAULT 'gold',
                    description TEXT NOT NULL DEFAULT '',
                    granted_by TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    name_style TEXT DEFAULT 'none',
                    name_color_primary TEXT DEFAULT '',
                    name_color_secondary TEXT DEFAULT '',
                    name_color_tertiary TEXT DEFAULT '',
                    badge_custom_color TEXT DEFAULT '',
                    badge_color_primary TEXT DEFAULT '',
                    badge_color_secondary TEXT DEFAULT '',
                    badge_color_tertiary TEXT DEFAULT ''
                )
            """)
            async with db.execute("PRAGMA table_info(custom_titles)") as cur:
                ct_cols = {row[1] for row in await cur.fetchall()}
            if "name_style" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN name_style TEXT DEFAULT 'none'")
            if "name_color_primary" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN name_color_primary TEXT DEFAULT ''")
            if "name_color_secondary" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN name_color_secondary TEXT DEFAULT ''")
            if "name_color_tertiary" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN name_color_tertiary TEXT DEFAULT ''")
            if "badge_custom_color" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN badge_custom_color TEXT DEFAULT ''")
            if "badge_color_primary" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN badge_color_primary TEXT DEFAULT ''")
            if "badge_color_secondary" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN badge_color_secondary TEXT DEFAULT ''")
            if "badge_color_tertiary" not in ct_cols:
                await db.execute("ALTER TABLE custom_titles ADD COLUMN badge_color_tertiary TEXT DEFAULT ''")
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_custom_titles_profile
                ON custom_titles(profile_id)
            """)

            # 11. system_telemetry: 輕量事件計數（Bot API 呼叫、通道異常／429，供每週健康簡報統計）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS system_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_telemetry_type_time
                ON system_telemetry(event_type, created_at)
            """)

            # 12. system_kv: 系統持久化狀態（例如每週健康簡報最後發送週次，防止重啟重複發送）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS system_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            # 13. daily_usage_stats: 每日輕量真人使用統計彙總（不存任何明文 IP 或個資）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS daily_usage_stats (
                    stat_date TEXT PRIMARY KEY,
                    human_web_queries INTEGER NOT NULL DEFAULT 0,
                    human_uv_count INTEGER NOT NULL DEFAULT 0,
                    png_exports INTEGER NOT NULL DEFAULT 0,
                    script_requests INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
            """)

            # 14. daily_uv_hashes: 單日不重複訪客單向 SHA-256 雜湊暫存表（自動清除 2 天前舊資料）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS daily_uv_hashes (
                    stat_date TEXT NOT NULL,
                    uv_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (stat_date, uv_hash)
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_daily_uv_hashes_date
                ON daily_uv_hashes(stat_date)
            """)

            # 15. users: Discord OAuth2 單群驗證登入使用者
            await db.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    discord_user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL DEFAULT '',
                    global_name TEXT NOT NULL DEFAULT '',
                    avatar TEXT NOT NULL DEFAULT '',
                    guild_id TEXT NOT NULL DEFAULT '',
                    guild_nickname TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            # 16. claimed_profiles: 已通過空頭帳號好友驗證認領的 Ubisoft Profile
            await db.execute("""
                CREATE TABLE IF NOT EXISTS claimed_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ubi_profile_id TEXT NOT NULL UNIQUE,
                    ubi_username TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL DEFAULT 'uplay',
                    discord_user_id TEXT NOT NULL,
                    guild_id TEXT NOT NULL DEFAULT '',
                    custom_title TEXT NOT NULL DEFAULT '',
                    name_effect TEXT NOT NULL DEFAULT '{}',
                    title_effect TEXT NOT NULL DEFAULT '{}',
                    custom_titles_json TEXT NOT NULL DEFAULT '[]',
                    hide_system_tags INTEGER NOT NULL DEFAULT 0,
                    hidden_system_tags TEXT NOT NULL DEFAULT '[]',
                    verified_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            async with db.execute("PRAGMA table_info(claimed_profiles)") as cur:
                cp_cols = {row[1] for row in await cur.fetchall()}
            if "custom_titles_json" not in cp_cols:
                await db.execute("ALTER TABLE claimed_profiles ADD COLUMN custom_titles_json TEXT NOT NULL DEFAULT '[]'")
            if "hide_system_tags" not in cp_cols:
                await db.execute("ALTER TABLE claimed_profiles ADD COLUMN hide_system_tags INTEGER NOT NULL DEFAULT 0")
            if "hidden_system_tags" not in cp_cols:
                await db.execute("ALTER TABLE claimed_profiles ADD COLUMN hidden_system_tags TEXT NOT NULL DEFAULT '[]'")
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_claimed_profiles_discord
                ON claimed_profiles(discord_user_id)
            """)

            # 17. claim_challenges: 待驗證的空頭帳號好友邀請暫存紀錄（10 分鐘效期，鎖定單一驗證通道）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS claim_challenges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    discord_user_id TEXT NOT NULL,
                    guild_id TEXT NOT NULL DEFAULT '',
                    ubi_profile_id TEXT NOT NULL,
                    ubi_username TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'uplay',
                    verify_channel_id TEXT NOT NULL DEFAULT '',
                    verify_account_name TEXT NOT NULL DEFAULT '',
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                )
            """)
            async with db.execute("PRAGMA table_info(claim_challenges)") as cur:
                cc_cols = {row[1] for row in await cur.fetchall()}
            if "verify_channel_id" not in cc_cols:
                await db.execute("ALTER TABLE claim_challenges ADD COLUMN verify_channel_id TEXT NOT NULL DEFAULT ''")
            if "verify_account_name" not in cc_cols:
                await db.execute("ALTER TABLE claim_challenges ADD COLUMN verify_account_name TEXT NOT NULL DEFAULT ''")
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_claim_challenges_discord_pid
                ON claim_challenges(discord_user_id, ubi_profile_id)
            """)

            await db.commit()

    # ==========================================
    # 1. Ubi Session 管理
    # ==========================================
    async def get_valid_ubi_session(self, buffer_minutes: int = 5) -> Optional[Tuple[str, str, datetime]]:
        """
        獲取仍未過期（扣除緩衝時間）之 Ubi Session
        
        :param buffer_minutes: 提早失效的安全緩衝時間（預設 5 分鐘）
        :return: (ticket, session_id, expiration) 或 None
        """
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                "SELECT ticket, session_id, expiration FROM ubi_session WHERE id = 1"
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    return None

                ticket, session_id, exp_str = row
                try:
                    exp_dt = datetime.fromisoformat(exp_str)
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                except Exception:
                    return None

                now_utc = datetime.now(timezone.utc)
                # 僅在過期前 buffer_minutes 以前視為有效，否則需要刷新
                if exp_dt - now_utc > timedelta(minutes=buffer_minutes):
                    return ticket, session_id, exp_dt

                return None

    async def save_ubi_session(self, ticket: str, session_id: str, expiration: str) -> None:
        """持久化保存最新 Ubi 登入憑證"""
        await self.init_db()
        now_str = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            await db.execute("""
                INSERT OR REPLACE INTO ubi_session (id, ticket, session_id, expiration, updated_at)
                VALUES (1, ?, ?, ?, ?)
            """, (ticket, session_id, expiration, now_str))
            await db.commit()

    # ==========================================
    # 2. Player Cache 管理
    # ==========================================
    async def get_cached_player(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        ttl_minutes: Optional[int] = None,
        allow_stale: bool = False,
    ) -> Optional[Tuple[PlayerStats, datetime]]:
        """
        根據使用者名稱與平台查詢快取戰績

        :param allow_stale: 若為 True，即使超過 TTL 仍回傳歷史快取（供雲端憑證維護中降級用）
        :return: (PlayerStats, updated_at) 或 None（快取過期或未命中）
        """
        await self.init_db()
        if ttl_minutes is None:
            ttl_minutes = get_cache_ttl_minutes()

        username_lower = username.lower()
        platform_str = platform.value if isinstance(platform, Platform) else str(platform)

        async with self._read_connect() as db:
            async with db.execute("""
                SELECT stats_json, updated_at FROM player_cache
                WHERE username_lower = ? AND platform = ?
                ORDER BY updated_at DESC LIMIT 1
            """, (username_lower, platform_str)) as cursor:
                row = await cursor.fetchone()
                if not row:
                    return None

                stats_json, updated_at_str = row
                updated_at = datetime.fromisoformat(updated_at_str)
                if updated_at.tzinfo is None:
                    updated_at = updated_at.replace(tzinfo=timezone.utc)

                # TTL 過期驗證（allow_stale=True 時允許回傳過期歷史快取）
                now_utc = datetime.now(timezone.utc)
                if not allow_stale and (now_utc - updated_at > timedelta(minutes=ttl_minutes)):
                    return None

                try:
                    data = json.loads(stats_json)
                    player_stats = PlayerStats.model_validate(data)
                    return player_stats, updated_at
                except Exception:
                    return None

    async def get_cache_count(self) -> int:
        """取得目前快取資料庫中的特工總數"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute("SELECT COUNT(*) FROM player_cache") as cursor:
                row = await cursor.fetchone()
                return int(row[0]) if row else 0

    async def get_latest_cached_players_for_benchmark(self) -> Tuple[List[PlayerStats], set]:
        """
        讀取 SQLite 快取中每位獨立特工的最新一筆戰績（依 profile_id 去重）與已確認黑名單集合，
        供正常玩家母體 PR 百分位數統計使用。
        """
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT platform, profile_id, stats_json, updated_at
                FROM player_cache
                ORDER BY updated_at DESC
                """
            ) as cursor:
                rows = await cursor.fetchall()

            async with db.execute(
                """
                SELECT profile_id
                FROM verified_records
                WHERE record_type IN ('confirmed_cheater', 'cheater_companion')
                """
            ) as cursor:
                bl_rows = await cursor.fetchall()

        import asyncio
        blacklisted_ids = {str(r[0]).strip() for r in bl_rows if r and r[0]}

        def _parse_rows() -> List[PlayerStats]:
            seen_keys = set()
            parsed_players: List[PlayerStats] = []
            for plat, pid, stats_json, _ in rows:
                clean_plat = str(plat or "uplay").strip().lower()
                clean_pid = str(pid or "").strip()
                dedup_key = (clean_plat, clean_pid)
                if not clean_pid or dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                try:
                    parsed_players.append(PlayerStats.model_validate(json.loads(stats_json)))
                except Exception:
                    continue
            return parsed_players

        players = await asyncio.to_thread(_parse_rows)
        return players, blacklisted_ids

    async def set_cached_player(self, player: PlayerStats) -> None:
        """寫入玩家查詢快取，並依 24 小時節流條件寫入歷史快照與更名紀錄"""
        await self.init_db()
        now_utc = datetime.now(timezone.utc)
        now_str = utc_now_iso(now_utc)
        cache_now_str = now_utc.isoformat()
        platform_str = player.platform.value if isinstance(player.platform, Platform) else str(player.platform)
        stats_json = player.model_dump_json()
        extra = _extract_snapshot_fields(player)

        async with self._connect() as db:
            # 寫入快取表（保留微秒精度以維持 audit LRU key 失效精確度）
            await db.execute("""
                INSERT OR REPLACE INTO player_cache 
                (profile_id, username_lower, platform, stats_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
            """, (player.profile_id, player.username.lower(), platform_str, stats_json, cache_now_str))

            # 檢查距離上次公開快照是否超過 24 小時（0 時數／無戰績不寫入；僅看 passive_24h/manual，避免靜默輪詢干擾）
            should_capture = float(player.total_playtime_hours or 0.0) > 0.0
            if should_capture:
                async with db.execute(
                    """
                    SELECT COALESCE(NULLIF(captured_at, ''), recorded_at) AS ts
                    FROM player_snapshots
                    WHERE profile_id = ? AND source_type IN ('passive_24h', 'manual')
                    ORDER BY ts DESC
                    LIMIT 1
                    """,
                    (player.profile_id,),
                ) as cursor:
                    last_row = await cursor.fetchone()
                    if last_row and last_row[0]:
                        last_dt = parse_utc_iso(last_row[0])
                        if last_dt is not None and (now_utc - last_dt) < timedelta(hours=24):
                            should_capture = False

            if should_capture:
                await db.execute("""
                    INSERT INTO player_snapshots (
                        profile_id, username, platform, shd_level, total_playtime_hours,
                        npc_kills, pvp_kills, stats_json, recorded_at,
                        playtime_hours, headshots, open_world_xp, clan_xp, captured_at,
                        pve_hours, dz_hours, hits, items_looted, commendation, crafted_exotics, source_type
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'passive_24h')
                """, (
                    player.profile_id,
                    player.username,
                    platform_str,
                    player.shd_level,
                    player.total_playtime_hours,
                    player.npc_kills,
                    player.pvp_kills,
                    stats_json,
                    now_str,
                    player.total_playtime_hours,
                    player.headshot_hits,
                    player.xp_ow,
                    player.clan_xp,
                    now_str,
                    extra["pve_hours"],
                    extra["dz_hours"],
                    extra["hits"],
                    extra["items_looted"],
                    extra["commendation"],
                    extra["crafted_exotics"],
                ))

            # 寫入或更新更名紀錄
            await db.execute("""
                INSERT INTO nickname_history (profile_id, username, platform, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, username, platform) DO UPDATE SET
                    last_seen = excluded.last_seen
            """, (player.profile_id, player.username, platform_str, now_str, now_str))

            await db.commit()
        try:
            from web.routes import clear_audit_response_cache
            clear_audit_response_cache(player.username)
        except Exception:
            pass

    async def insert_player_snapshot(
        self,
        player: PlayerStats,
        captured_at: Optional[datetime] = None,
        source_type: str = "manual",
    ) -> int:
        """明確寫入一筆玩家歷史快照並回傳新寫入之 rowid（供測試、手動補錄或背景監測使用）"""
        if source_type not in VALID_SNAPSHOT_SOURCE_TYPES:
            raise ValueError(f"無效的 source_type: {source_type}")
        await self.init_db()
        ts_str = utc_now_iso(captured_at)
        platform_str = player.platform.value if isinstance(player.platform, Platform) else str(player.platform)
        stats_json = player.model_dump_json()
        extra = _extract_snapshot_fields(player)
        async with self._connect() as db:
            cursor = await db.execute("""
                INSERT INTO player_snapshots (
                    profile_id, username, platform, shd_level, total_playtime_hours,
                    npc_kills, pvp_kills, stats_json, recorded_at,
                    playtime_hours, headshots, open_world_xp, clan_xp, captured_at,
                    pve_hours, dz_hours, hits, items_looted, commendation, crafted_exotics, source_type
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                player.profile_id,
                player.username,
                platform_str,
                player.shd_level,
                player.total_playtime_hours,
                player.npc_kills,
                player.pvp_kills,
                stats_json,
                ts_str,
                player.total_playtime_hours,
                player.headshot_hits,
                player.xp_ow,
                player.clan_xp,
                ts_str,
                extra["pve_hours"],
                extra["dz_hours"],
                extra["hits"],
                extra["items_looted"],
                extra["commendation"],
                extra["crafted_exotics"],
                source_type,
            ))
            await db.commit()
            return int(cursor.lastrowid)

    async def get_public_snapshots(self, profile_id: str, limit: int = 60) -> List[dict]:
        """公開快照專用查詢（強制白名單隔離：僅允許 passive_24h 與 manual，嚴禁洩漏靜默／申訴／抽檢快照）。"""
        if not profile_id:
            return []
        await self.init_db()
        safe_limit = max(1, min(int(limit or 60), 500))
        async with self._read_connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, username, platform, shd_level, total_playtime_hours,
                       playtime_hours, pve_hours, dz_hours, npc_kills, pvp_kills,
                       headshots, hits, open_world_xp, clan_xp, items_looted,
                       commendation, crafted_exotics, source_type, captured_at, recorded_at, stats_json
                FROM player_snapshots
                WHERE profile_id = ? AND source_type IN ('passive_24h', 'manual')
                ORDER BY COALESCE(NULLIF(captured_at, ''), recorded_at) DESC, id DESC
                LIMIT ?
                """,
                (profile_id.strip(), safe_limit),
            ) as cursor:
                rows = await cursor.fetchall()
        # 轉為時間升序（最舊 → 最新）方便區間計算
        return [_row_to_snapshot_dict(r) for r in reversed(rows)]

    async def get_snapshot_by_id(self, snapshot_id: int) -> Optional[dict]:
        """依 snapshot_id 讀取單筆快照（僅供內部監測與管理後台使用）。"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, username, platform, shd_level, total_playtime_hours,
                       playtime_hours, pve_hours, dz_hours, npc_kills, pvp_kills,
                       headshots, hits, open_world_xp, clan_xp, items_looted,
                       commendation, crafted_exotics, source_type, captured_at, recorded_at, stats_json
                FROM player_snapshots
                WHERE id = ?
                """,
                (int(snapshot_id),),
            ) as cursor:
                row = await cursor.fetchone()
        return _row_to_snapshot_dict(row) if row else None

    async def get_snapshots_for_monitoring(
        self,
        profile_id: str,
        from_snapshot_id: int,
        limit: int = 500,
    ) -> List[dict]:
        """讀取指定起點快照（含）之後的所有快照，依時間升序排列（僅供內部監測引擎與管理後台使用）。"""
        if not profile_id:
            return []
        await self.init_db()
        safe_limit = max(1, min(int(limit or 500), 2000))
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, username, platform, shd_level, total_playtime_hours,
                       playtime_hours, pve_hours, dz_hours, npc_kills, pvp_kills,
                       headshots, hits, open_world_xp, clan_xp, items_looted,
                       commendation, crafted_exotics, source_type, captured_at, recorded_at, stats_json
                FROM player_snapshots
                WHERE profile_id = ? AND id >= ?
                ORDER BY COALESCE(NULLIF(captured_at, ''), recorded_at) ASC, id ASC
                LIMIT ?
                """,
                (profile_id.strip(), int(from_snapshot_id), safe_limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [_row_to_snapshot_dict(r) for r in rows]

    async def compute_snapshot_delta(
        self,
        profile_id: str,
        current_player: Optional[PlayerStats] = None,
    ) -> Optional[dict]:
        """
        計算歷史快照區間增量趨勢（Snapshot Delta）：
        當該特工有 >= 2 筆快照且比對區間遊玩時數差 >= 1.0 小時時回傳增量統計與近期暴衝警示。
        """
        if not profile_id:
            return None
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT playtime_hours, total_playtime_hours, headshots, npc_kills,
                       open_world_xp, clan_xp, stats_json,
                       COALESCE(NULLIF(captured_at, ''), recorded_at) AS ts
                FROM player_snapshots
                WHERE profile_id = ? AND source_type IN ('passive_24h', 'manual')
                ORDER BY ts DESC
                LIMIT 60
                """,
                (profile_id.strip(),),
            ) as cursor:
                rows = await cursor.fetchall()

        if len(rows) < 2:
            return None

        parsed = []
        for r in rows:
            pt = float(r[0] or r[1] or 0.0)
            hs = int(r[2] or 0)
            kills = int(r[3] or 0)
            ow_xp = int(r[4] or 0)
            cl_xp = int(r[5] or 0)
            # 若為舊版快照（新欄位為 0），嘗試從 stats_json 補讀 headshots / xp
            if hs == 0 and r[6]:
                try:
                    raw = json.loads(r[6])
                    hs = int(raw.get("headshot_hits", 0) or 0)
                    ow_xp = ow_xp or int(raw.get("xp_ow", 0) or 0)
                    cl_xp = cl_xp or int(raw.get("clan_xp", 0) or 0)
                except Exception:
                    pass
            try:
                dt = datetime.fromisoformat(r[7])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            parsed.append({
                "pt": pt,
                "hs": hs,
                "kills": kills,
                "ow_xp": ow_xp,
                "clan_xp": cl_xp,
                "dt": dt,
            })

        if len(parsed) < 2:
            return None

        latest = parsed[0]
        # 優先挑選 7–30 天內且 delta_playtime >= 2.0h 的最遠基準點；
        # 其次挑選 7–30 天內且 delta_playtime >= 0.1h 的最遠基準點；
        # 若無則依序找最近一筆 delta_playtime >= 2.0h 或 >= 0.1h 的歷史快照。
        baseline = None
        for min_pt in (2.0, 0.1):
            for cand in parsed[1:]:
                days_diff = (latest["dt"] - cand["dt"]).total_seconds() / 86400.0
                delta_pt_cand = latest["pt"] - cand["pt"]
                if 7.0 <= days_diff <= 30.0 and delta_pt_cand >= min_pt:
                    baseline = cand  # 持續往更早找，落在 7–30 天內最遠者
            if baseline is not None:
                break
        if baseline is None:
            for min_pt in (2.0, 0.1):
                for cand in parsed[1:]:
                    if (latest["pt"] - cand["pt"]) >= min_pt:
                        baseline = cand
                        break
                if baseline is not None:
                    break

        if baseline is None:
            return None

        delta_pt = round(latest["pt"] - baseline["pt"], 2)
        if delta_pt < 0.1:
            return None

        delta_hs = max(0, latest["hs"] - baseline["hs"])
        delta_kills = max(0, latest["kills"] - baseline["kills"])
        delta_ow_xp = max(0, latest["ow_xp"] - baseline["ow_xp"])
        delta_clan_xp = max(0, latest["clan_xp"] - baseline["clan_xp"])

        hs_ph = round(delta_hs / delta_pt, 1)
        kills_ph = round(delta_kills / delta_pt, 1)
        ow_xp_ph = round(delta_ow_xp / delta_pt, 0)
        clan_xp_ph = round(delta_clan_xp / delta_pt, 0)

        lifetime_hs_ph = (
            float(current_player.headshots_per_hour)
            if current_player is not None
            else (latest["hs"] / latest["pt"] if latest["pt"] > 0 else 0.0)
        )
        # 最小時間門檻保護：區間新增時數必須 >= 2.0 小時才允許觸發近期暴衝警示
        is_short_interval = delta_pt < 2.0
        is_recent_spike = (not is_short_interval) and (hs_ph >= 1000.0) and (lifetime_hs_ph < 1000.0)
        spike_warning = (
            f"[近期暴衝警示] 該特工全生涯平均看似正常，但近期區間時均爆頭飆升至 {hs_ph:,.1f} 次/小時，疑似老號近期開掛或找代刷"
            if is_recent_spike
            else ""
        )
        short_interval_note = (
            "區間新增時數未滿 2 小時，短期波動較大僅供參考"
            if is_short_interval
            else ""
        )

        tw_tz = timezone(timedelta(hours=8))
        return {
            "snapshot_count": len(parsed),
            "from_date": baseline["dt"].astimezone(tw_tz).strftime("%Y/%m/%d"),
            "to_date": latest["dt"].astimezone(tw_tz).strftime("%Y/%m/%d"),
            "from_iso": baseline["dt"].isoformat(),
            "to_iso": latest["dt"].isoformat(),
            "delta_playtime_hours": delta_pt,
            "delta_headshots": delta_hs,
            "delta_npc_kills": delta_kills,
            "delta_headshots_per_hour": hs_ph,
            "delta_npc_kills_per_hour": kills_ph,
            "delta_open_world_xp_per_hour": ow_xp_ph,
            "delta_clan_xp_per_hour": clan_xp_ph,
            "lifetime_headshots_per_hour": round(lifetime_hs_ph, 1),
            "is_short_interval": is_short_interval,
            "short_interval_note": short_interval_note,
            "is_recent_spike": is_recent_spike,
            "spike_warning": spike_warning,
        }

    async def compute_previous_delta(
        self,
        profile_id: str,
        current_player: Optional[PlayerStats] = None,
    ) -> Optional[dict]:
        """
        計算「與前一次有效歷史快照相比」的輕量增量（專供網頁版 /api/audit 顯示，不觸發額外 API 請求）。
        """
        if not profile_id:
            return None
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT playtime_hours, total_playtime_hours, npc_kills,
                       COALESCE(NULLIF(captured_at, ''), recorded_at) AS ts
                FROM player_snapshots
                WHERE profile_id = ? AND source_type IN ('passive_24h', 'manual')
                ORDER BY ts DESC
                LIMIT 10
                """,
                (profile_id.strip(),),
            ) as cursor:
                rows = await cursor.fetchall()

        if not rows:
            return None

        parsed = []
        for r in rows:
            pt = float(r[0] or r[1] or 0.0)
            kills = int(r[2] or 0)
            try:
                dt = datetime.fromisoformat(r[3])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            parsed.append({"pt": pt, "kills": kills, "dt": dt})

        if not parsed:
            return None

        if current_player is not None:
            curr_pt = float(current_player.total_playtime_hours or 0.0)
            curr_kills = int(current_player.npc_kills or 0)
            curr_dt = datetime.now(timezone.utc)
        else:
            curr_pt = parsed[0]["pt"]
            curr_kills = parsed[0]["kills"]
            curr_dt = parsed[0]["dt"]

        prev = None
        for cand in parsed:
            if cand["dt"] >= curr_dt:
                continue
            d_pt = round(curr_pt - cand["pt"], 1)
            d_kills = curr_kills - cand["kills"]
            if d_pt >= 0.0 and d_kills >= 0 and (d_pt >= 0.1 or d_kills > 0):
                prev = cand
                break

        if prev is None:
            return None

        delta_pt = round(max(0.0, curr_pt - prev["pt"]), 1)
        delta_kills = max(0, int(curr_kills - prev["kills"]))
        if delta_pt < 0.1 and delta_kills <= 0:
            return None

        days_ago = max(0, int(round((curr_dt - prev["dt"]).total_seconds() / 86400.0)))
        tw_tz = timezone(timedelta(hours=8))
        return {
            "days_ago": days_ago,
            "delta_playtime_hours": delta_pt,
            "delta_npc_kills": delta_kills,
            "from_date": prev["dt"].astimezone(tw_tz).strftime("%Y/%m/%d"),
        }

    # ==========================================
    # 3. 曾用名歷史追蹤
    # ==========================================
    async def get_nickname_history(self, profile_id: str) -> List[str]:
        """獲取特定 profile_id 的所有歷史暱稱清單（按時間遞減排序）"""
        await self.init_db()
        async with self._read_connect() as db:
            async with db.execute("""
                SELECT username FROM nickname_history
                WHERE profile_id = ?
                ORDER BY last_seen DESC
            """, (profile_id,)) as cursor:
                rows = await cursor.fetchall()
                return [row[0] for row in rows]

    async def get_recent_snapshots(self, profile_id: str, limit: int = 5) -> List[dict]:
        """獲取最近幾次快照紀錄"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute("""
                SELECT username, shd_level, total_playtime_hours, npc_kills, pvp_kills, recorded_at
                FROM player_snapshots
                WHERE profile_id = ? AND source_type IN ('passive_24h', 'manual')
                ORDER BY id DESC
                LIMIT ?
            """, (profile_id, limit)) as cursor:
                rows = await cursor.fetchall()
                snapshots = []
                for row in rows:
                    snapshots.append({
                        "username": row[0],
                        "shd_level": row[1],
                        "total_playtime_hours": row[2],
                        "npc_kills": row[3],
                        "pvp_kills": row[4],
                        "recorded_at": row[5],
                    })
                return snapshots

    # ==========================================
    # 4. Circuit Breaker (熔斷器狀態管理)
    # ==========================================
    async def check_circuit_breaker(self, target: str) -> Optional[Tuple[int, str]]:
        """
        檢查目標（如 'auth' 或 'query'）是否正處於熔斷冷卻中
        
        :return: (剩餘冷卻秒數, 熔斷原因) 或 None（未熔斷）
        """
        await self.init_db()
        async with self._connect() as db:
            async with db.execute("""
                SELECT locked_until, reason FROM circuit_breaker
                WHERE target = ?
            """, (target,)) as cursor:
                row = await cursor.fetchone()
                if not row:
                    return None

                locked_until_str, reason = row
                try:
                    locked_until = datetime.fromisoformat(locked_until_str)
                    if locked_until.tzinfo is None:
                        locked_until = locked_until.replace(tzinfo=timezone.utc)
                except Exception:
                    return None

                now_utc = datetime.now(timezone.utc)
                remaining_sec = int((locked_until - now_utc).total_seconds())
                if remaining_sec > 0:
                    return remaining_sec, reason

                # 已過期，清理紀錄
                await db.execute("DELETE FROM circuit_breaker WHERE target = ?", (target,))
                await db.commit()
                return None

    async def trip_circuit_breaker(self, target: str, timeout_minutes: int, reason: str) -> None:
        """觸發熔斷並鎖定指定時間（分鐘）"""
        await self.init_db()
        now_utc = datetime.now(timezone.utc)
        locked_until = now_utc + timedelta(minutes=timeout_minutes)
        async with self._connect() as db:
            await db.execute("""
                INSERT OR REPLACE INTO circuit_breaker (target, locked_until, reason)
                VALUES (?, ?, ?)
            """, (target, locked_until.isoformat(), reason))
            await db.commit()

    async def clear_circuit_breaker(self, target: str) -> None:
        """手動解除熔斷狀態"""
        await self.init_db()
        async with self._connect() as db:
            await db.execute("DELETE FROM circuit_breaker WHERE target = ?", (target,))
            await db.commit()

    # ==========================================
    # 5. 社群檢舉佇列 (community_reports)
    # ==========================================
    @staticmethod
    def _row_to_report_dict(row) -> dict:
        try:
            urls = json.loads(row[5]) if row[5] else []
        except Exception:
            urls = []
        return {
            "id": row[0],
            "target_username": row[1],
            "platform": row[2],
            "profile_id": row[3] or "",
            "category": row[4],
            "evidence_urls": urls,
            "description": row[6],
            "reporter_note": row[7] or "",
            "reporter_ip_hash": row[8],
            "status": row[9],
            "created_at": row[10],
            "reviewed_at": row[11],
            "admin_note": row[12] or "",
            "reviewed_by": row[13] or "" if len(row) > 13 else "",
            "triage_note": row[14] or "" if len(row) > 14 else "",
            "triage_by": row[15] or "" if len(row) > 15 else "",
        }

    async def count_recent_reports_by_ip(self, ip_hash: str, window_seconds: int = 3600) -> int:
        """計算單一 IP 雜湊在指定時間視窗內送出的舉報筆數"""
        await self.init_db()
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=window_seconds)).isoformat()
        async with self._connect() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM community_reports WHERE reporter_ip_hash = ? AND created_at >= ?",
                (ip_hash, cutoff),
            ) as cursor:
                row = await cursor.fetchone()
                return int(row[0]) if row else 0

    async def create_community_report(
        self,
        target_username: str,
        platform: str,
        profile_id: str,
        category: str,
        evidence_urls: List[str],
        description: str,
        reporter_note: str,
        reporter_ip_hash: str,
    ) -> dict:
        """新增一筆訪客舉報至待審佇列"""
        await self.init_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            cursor = await db.execute(
                """
                INSERT INTO community_reports (
                    target_username, platform, profile_id, category,
                    evidence_urls, description, reporter_note, reporter_ip_hash,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    target_username,
                    platform,
                    profile_id or "",
                    category,
                    json.dumps(evidence_urls, ensure_ascii=False),
                    description,
                    reporter_note or "",
                    reporter_ip_hash,
                    now_iso,
                ),
            )
            report_id = cursor.lastrowid
            await db.commit()
        return await self.get_community_report(int(report_id))

    async def get_community_report(self, report_id: int) -> Optional[dict]:
        """依 ID 取得單筆舉報"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, target_username, platform, profile_id, category,
                       evidence_urls, description, reporter_note, reporter_ip_hash,
                       status, created_at, reviewed_at, admin_note, reviewed_by,
                       triage_note, triage_by
                FROM community_reports WHERE id = ?
                """,
                (report_id,),
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    return None
                rep = self._row_to_report_dict(row)
                notes_map = await self._fetch_review_notes_map(db, [rep])
                rep_notes = notes_map.get(int(rep["id"]), [])
                rep["notes"] = rep_notes
                rep["note_count"] = len(rep_notes)
                return rep

    async def list_community_reports(self, status: Optional[str] = None, limit: int = 200) -> List[dict]:
        """列出社群舉報佇列（可依狀態篩選）"""
        await self.init_db()
        async with self._connect() as db:
            if status:
                sql = """
                    SELECT id, target_username, platform, profile_id, category,
                           evidence_urls, description, reporter_note, reporter_ip_hash,
                           status, created_at, reviewed_at, admin_note, reviewed_by,
                           triage_note, triage_by
                    FROM community_reports WHERE status = ?
                    ORDER BY created_at DESC LIMIT ?
                """
                params = (status, limit)
            else:
                sql = """
                    SELECT id, target_username, platform, profile_id, category,
                           evidence_urls, description, reporter_note, reporter_ip_hash,
                           status, created_at, reviewed_at, admin_note, reviewed_by,
                           triage_note, triage_by
                    FROM community_reports
                    ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,
                             created_at DESC
                    LIMIT ?
                """
                params = (limit,)
            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
                reports = [self._row_to_report_dict(r) for r in rows]
                notes_map = await self._fetch_review_notes_map(db, reports)
                for r in reports:
                    rep_notes = notes_map.get(int(r["id"]), [])
                    r["notes"] = rep_notes
                    r["note_count"] = len(rep_notes)
                return reports

    async def update_community_report_status(
        self,
        report_id: int,
        status: str,
        admin_note: str = "",
        profile_id: Optional[str] = None,
        reviewed_by: str = "",
    ) -> Optional[dict]:
        """更新舉報審核狀態（approved / rejected）並記錄審核操作者"""
        await self.init_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            if profile_id is not None:
                await db.execute(
                    """
                    UPDATE community_reports
                    SET status = ?, reviewed_at = ?, admin_note = ?, profile_id = ?, reviewed_by = ?
                    WHERE id = ?
                    """,
                    (status, now_iso, admin_note, profile_id, reviewed_by, report_id),
                )
            else:
                await db.execute(
                    """
                    UPDATE community_reports
                    SET status = ?, reviewed_at = ?, admin_note = ?, reviewed_by = ?
                    WHERE id = ?
                    """,
                    (status, now_iso, admin_note, reviewed_by, report_id),
                )
            await db.commit()
        return await self.get_community_report(report_id)

    async def _fetch_review_notes_map(
        self,
        db: aiosqlite.Connection,
        reports: List[dict],
    ) -> Dict[int, List[dict]]:
        """批次讀取 report_review_notes，並對尚未遷入之舊 triage_note 提供無損相容顯示。"""
        if not reports:
            return {}
        report_ids = [int(r["id"]) for r in reports if r.get("id") is not None]
        if not report_ids:
            return {}
        placeholders = ",".join("?" for _ in report_ids)
        notes_map: Dict[int, List[dict]] = {rid: [] for rid in report_ids}
        async with db.execute(
            f"""
            SELECT id, report_id, author, content, created_at, updated_at
            FROM report_review_notes
            WHERE report_id IN ({placeholders})
            ORDER BY created_at ASC, id ASC
            """,
            tuple(report_ids),
        ) as cur:
            for row in await cur.fetchall():
                rid = int(row[1])
                notes_map.setdefault(rid, []).append({
                    "id": int(row[0]),
                    "report_id": rid,
                    "author": str(row[2] or ""),
                    "content": str(row[3] or ""),
                    "created_at": str(row[4] or ""),
                    "updated_at": str(row[5] or ""),
                    "is_edited": bool(row[5] and row[4] and str(row[5]) != str(row[4])),
                    "is_legacy": False,
                })

        for r in reports:
            rid = int(r["id"])
            if notes_map.get(rid):
                continue
            legacy_note = str(r.get("triage_note") or "").strip()
            if legacy_note:
                ts = str(r.get("reviewed_at") or r.get("created_at") or "")
                notes_map[rid] = [{
                    "id": 0,
                    "report_id": rid,
                    "author": str(r.get("triage_by") or ""),
                    "content": legacy_note,
                    "created_at": ts,
                    "updated_at": ts,
                    "is_edited": False,
                    "is_legacy": True,
                }]
        return notes_map

    async def _sync_latest_triage_summary(self, db: aiosqlite.Connection, report_id: int) -> None:
        """將最新一條 report_review_notes 同步回 community_reports.triage_note / triage_by 以維持向下相容。"""
        async with db.execute(
            """
            SELECT author, content
            FROM report_review_notes
            WHERE report_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (report_id,),
        ) as cur:
            row = await cur.fetchone()
        if row:
            await db.execute(
                "UPDATE community_reports SET triage_by = ?, triage_note = ? WHERE id = ?",
                (str(row[0] or ""), str(row[1] or ""), report_id),
            )
        else:
            await db.execute(
                "UPDATE community_reports SET triage_by = '', triage_note = '' WHERE id = ?",
                (report_id,),
            )

    async def list_report_review_notes(self, report_id: int) -> List[dict]:
        """取得單筆舉報之多條初審備註時間軸（含舊欄位無損相容）。"""
        rep = await self.get_community_report(report_id)
        if not rep:
            return []
        return list(rep.get("notes") or [])

    async def add_report_review_note(
        self,
        report_id: int,
        author: str,
        content: str,
    ) -> dict:
        """新增一條初審備註至 report_review_notes（若原本僅有舊 triage_note，先無損遷移保留）。"""
        await self.init_db()
        clean_author = author.strip()
        clean_content = content.strip()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM report_review_notes WHERE report_id = ?",
                (report_id,),
            ) as cur:
                existing_count = int((await cur.fetchone())[0])
            if existing_count == 0:
                async with db.execute(
                    "SELECT triage_note, triage_by, created_at FROM community_reports WHERE id = ?",
                    (report_id,),
                ) as cur:
                    rep_row = await cur.fetchone()
                if rep_row:
                    old_note = str(rep_row[0] or "").strip()
                    old_author = str(rep_row[1] or "").strip()
                    old_ts = str(rep_row[2] or now_iso)
                    if old_note:
                        await db.execute(
                            """
                            INSERT INTO report_review_notes (report_id, author, content, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (report_id, old_author, old_note, old_ts, old_ts),
                        )

            cur = await db.execute(
                """
                INSERT INTO report_review_notes (report_id, author, content, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (report_id, clean_author, clean_content, now_iso, now_iso),
            )
            note_id = int(cur.lastrowid)
            await self._sync_latest_triage_summary(db, report_id)
            await db.commit()

        return {
            "id": note_id,
            "report_id": report_id,
            "author": clean_author,
            "content": clean_content,
            "created_at": now_iso,
            "updated_at": now_iso,
            "is_edited": False,
            "is_legacy": False,
        }

    async def update_report_review_note(
        self,
        report_id: int,
        note_id: int,
        content: str,
    ) -> Optional[dict]:
        """更新指定單條初審備註並更新 updated_at。"""
        await self.init_db()
        clean_content = content.strip()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            async with db.execute(
                "SELECT id, report_id, author, created_at FROM report_review_notes WHERE id = ? AND report_id = ?",
                (note_id, report_id),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                return None
            await db.execute(
                "UPDATE report_review_notes SET content = ?, updated_at = ? WHERE id = ? AND report_id = ?",
                (clean_content, now_iso, note_id, report_id),
            )
            await self._sync_latest_triage_summary(db, report_id)
            await db.commit()
            return {
                "id": int(row[0]),
                "report_id": int(row[1]),
                "author": str(row[2] or ""),
                "content": clean_content,
                "created_at": str(row[3] or ""),
                "updated_at": now_iso,
                "is_edited": True,
                "is_legacy": False,
            }

    async def delete_report_review_note(self, report_id: int, note_id: int) -> bool:
        """刪除指定單條初審備註並同步最新摘要回 community_reports。"""
        await self.init_db()
        async with self._connect() as db:
            cur = await db.execute(
                "DELETE FROM report_review_notes WHERE id = ? AND report_id = ?",
                (note_id, report_id),
            )
            if cur.rowcount == 0:
                return False
            await self._sync_latest_triage_summary(db, report_id)
            await db.commit()
            return True

    async def update_community_report_triage(
        self,
        report_id: int,
        triage_note: str,
        triage_by: str,
    ) -> Optional[dict]:
        """向下相容介面：寫入初審內部備註（非空時同步追加至 report_review_notes）"""
        clean_note = triage_note.strip()
        clean_by = triage_by.strip()
        if clean_note:
            await self.add_report_review_note(
                report_id=report_id,
                author=clean_by,
                content=clean_note,
            )
            return await self.get_community_report(report_id)
        await self.init_db()
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE community_reports
                SET triage_note = ?, triage_by = ?
                WHERE id = ?
                """,
                ("", clean_by, report_id),
            )
            await db.commit()
        return await self.get_community_report(report_id)

    async def find_matching_pending_reports(
        self,
        profile_id: str,
        target_username: str,
        platform: Optional[str] = None,
        *,
        only_category: Optional[str] = None,
        exclude_category: Optional[str] = None,
    ) -> List[dict]:
        """查詢同目標（依 profile_id 或不分大小寫 target_username）之所有待審舉報／申覆（支援依分類隔離）"""
        await self.init_db()
        clean_pid = (profile_id or "").strip()
        clean_name = (target_username or "").strip().lower()
        clean_plat = (platform or "").strip().lower()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, target_username, platform, profile_id, category,
                       evidence_urls, description, reporter_note, reporter_ip_hash,
                       status, created_at, reviewed_at, admin_note, reviewed_by,
                       triage_note, triage_by
                FROM community_reports
                WHERE status = 'pending'
                ORDER BY created_at DESC
                """
            ) as cursor:
                rows = await cursor.fetchall()
        matched: List[dict] = []
        for r in rows:
            rep = self._row_to_report_dict(r)
            rep_cat = str(rep.get("category") or "").strip()
            if only_category and rep_cat != only_category:
                continue
            if exclude_category and rep_cat == exclude_category:
                continue
            if clean_pid and rep["profile_id"] and rep["profile_id"].strip() == clean_pid:
                matched.append(rep)
                continue
            if clean_name and rep["target_username"].strip().lower() == clean_name:
                if not clean_plat or rep["platform"].strip().lower() == clean_plat:
                    matched.append(rep)
        return matched

    # ==========================================
    # 6. 人工認證作弊紀錄與歷史名稱追蹤 (verified_records)
    # ==========================================
    @staticmethod
    def _row_to_verified_dict(row) -> dict:
        try:
            history = json.loads(row[3]) if row[3] else []
        except Exception:
            history = []
        try:
            urls = json.loads(row[6]) if row[6] else []
        except Exception:
            urls = []
        return {
            "id": row[0],
            "profile_id": row[1],
            "current_username": row[2],
            "username_history": history,
            "platform": row[4],
            "record_type": row[5],
            "evidence_urls": urls,
            "summary": row[7] or "",
            "created_at": row[8],
            "updated_at": row[9],
            "updated_by": row[10] or "" if len(row) > 10 else "",
            "verifier_name": row[11] or "" if len(row) > 11 else "",
            "verified_date": row[12] or "" if len(row) > 12 else "",
        }

    @staticmethod
    def _merge_username_history(history: List[dict], username: str, now_iso: str) -> List[dict]:
        """合併並更新已認證名單之歷史名稱時間軸（不分大小寫比對）"""
        clean = username.strip()
        if not clean:
            return history
        updated = False
        result: List[dict] = []
        for entry in history:
            item = dict(entry)
            if item.get("username", "").lower() == clean.lower():
                item["username"] = clean
                item["last_seen"] = now_iso
                updated = True
            result.append(item)
        if not updated:
            result.append({"username": clean, "first_seen": now_iso, "last_seen": now_iso})
        return result

    async def get_verified_record_by_profile_id(self, profile_id: str) -> Optional[dict]:
        """以永久不變的 profile_id 查詢人工認證紀錄"""
        await self.init_db()
        if not profile_id:
            return None
        async with self._read_connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, current_username, username_history,
                       platform, record_type, evidence_urls, summary, created_at, updated_at, updated_by,
                       verifier_name, verified_date
                FROM verified_records WHERE profile_id = ?
                """,
                (profile_id.strip(),),
            ) as cursor:
                row = await cursor.fetchone()
                return self._row_to_verified_dict(row) if row else None

    async def find_verified_record_by_username(
        self, username: str, platform: Optional[str] = None
    ) -> Optional[dict]:
        """以當前名稱或歷史曾用名反查人工認證紀錄（供改名後查舊 ID 命中）"""
        await self.init_db()
        clean_lower = username.strip().lower()
        if not clean_lower:
            return None
        async with self._connect() as db:
            if platform:
                sql = """
                    SELECT id, profile_id, current_username, username_history,
                           platform, record_type, evidence_urls, summary, created_at, updated_at, updated_by,
                           verifier_name, verified_date
                    FROM verified_records WHERE platform = ?
                """
                params = (platform.lower(),)
            else:
                sql = """
                    SELECT id, profile_id, current_username, username_history,
                           platform, record_type, evidence_urls, summary, created_at, updated_at, updated_by,
                           verifier_name, verified_date
                    FROM verified_records
                """
                params = ()
            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
                for row in rows:
                    rec = self._row_to_verified_dict(row)
                    if rec["current_username"].lower() == clean_lower:
                        return rec
                    for item in rec["username_history"]:
                        if str(item.get("username", "")).lower() == clean_lower:
                            return rec
        return None

    async def upsert_verified_record(
        self,
        profile_id: str,
        current_username: str,
        platform: str,
        record_type: str,
        evidence_urls: List[str],
        summary: str = "",
        merge_evidence: bool = True,
        updated_by: str = "",
        verifier_name: str = "",
        verified_date: str = "",
    ) -> dict:
        """新增或更新人工認證紀錄（含作弊者／同夥／觀察／白名單），自動保留並擴充 username_history"""
        await self.init_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        existing = await self.get_verified_record_by_profile_id(profile_id)
        if existing:
            history = self._merge_username_history(existing["username_history"], current_username, now_iso)
            if merge_evidence:
                merged_urls = list(dict.fromkeys(existing["evidence_urls"] + evidence_urls))
            else:
                merged_urls = list(dict.fromkeys(evidence_urls))
            async with self._connect() as db:
                await db.execute(
                    """
                    UPDATE verified_records
                    SET current_username = ?, username_history = ?, platform = ?,
                        record_type = ?, evidence_urls = ?, summary = ?, updated_at = ?, updated_by = ?,
                        verifier_name = ?, verified_date = ?
                    WHERE profile_id = ?
                    """,
                    (
                        current_username.strip(),
                        json.dumps(history, ensure_ascii=False),
                        platform.lower(),
                        record_type,
                        json.dumps(merged_urls, ensure_ascii=False),
                        summary.strip(),
                        now_iso,
                        updated_by,
                        (verifier_name or "").strip(),
                        (verified_date or "").strip(),
                        profile_id.strip(),
                    ),
                )
                await db.commit()
        else:
            history = [{"username": current_username.strip(), "first_seen": now_iso, "last_seen": now_iso}]
            dedup_urls = list(dict.fromkeys(evidence_urls))
            async with self._connect() as db:
                await db.execute(
                    """
                    INSERT INTO verified_records (
                        profile_id, current_username, username_history, platform,
                        record_type, evidence_urls, summary, created_at, updated_at, updated_by,
                        verifier_name, verified_date
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile_id.strip(),
                        current_username.strip(),
                        json.dumps(history, ensure_ascii=False),
                        platform.lower(),
                        record_type,
                        json.dumps(dedup_urls, ensure_ascii=False),
                        summary.strip(),
                        now_iso,
                        now_iso,
                        updated_by,
                        (verifier_name or "").strip(),
                        (verified_date or "").strip(),
                    ),
                )
                await db.commit()
        return await self.get_verified_record_by_profile_id(profile_id)

    async def record_verified_username_sighting(
        self, profile_id: str, observed_username: str
    ) -> Tuple[Optional[dict], bool]:
        """
        僅針對已存在於 verified_records 的 profile_id 記錄改名：
        若最新名稱與 current_username 不同，寫入 username_history 並更新 current_username。
        :return: (更新後紀錄或 None, 是否發生改名)
        """
        existing = await self.get_verified_record_by_profile_id(profile_id)
        if not existing:
            return None, False

        clean = observed_username.strip()
        if not clean:
            return existing, False

        now_iso = datetime.now(timezone.utc).isoformat()
        renamed = existing["current_username"].lower() != clean.lower()
        new_history = self._merge_username_history(existing["username_history"], clean, now_iso)

        async with self._connect() as db:
            await db.execute(
                """
                UPDATE verified_records
                SET current_username = ?, username_history = ?, updated_at = ?
                WHERE profile_id = ?
                """,
                (
                    clean,
                    json.dumps(new_history, ensure_ascii=False),
                    now_iso,
                    profile_id.strip(),
                ),
            )
            await db.commit()

        updated_rec = await self.get_verified_record_by_profile_id(profile_id)
        return updated_rec, renamed

    async def list_verified_records(self, limit: int = 500) -> List[dict]:
        """列出所有人工認證紀錄"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, current_username, username_history,
                       platform, record_type, evidence_urls, summary, created_at, updated_at, updated_by,
                       verifier_name, verified_date
                FROM verified_records
                ORDER BY updated_at DESC LIMIT ?
                """,
                (limit,),
            ) as cursor:
                rows = await cursor.fetchall()
                return [self._row_to_verified_dict(r) for r in rows]

    async def delete_verified_record(self, profile_id: str) -> bool:
        """撤銷並刪除指定 profile_id 之人工認證紀錄"""
        await self.init_db()
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM verified_records WHERE profile_id = ?",
                (profile_id.strip(),),
            )
            await db.commit()
            return cursor.rowcount > 0

    # ==========================================
    # 7. 專屬審核金鑰管理 (admin_keys)
    # ==========================================
    @staticmethod
    def _row_to_admin_key_dict(row) -> dict:
        label = row[1]
        sig = (row[7] or "").strip() if len(row) > 7 else ""
        return {
            "id": row[0],
            "label": label,
            "signature_name": sig or label,
            "key_prefix": row[2],
            "role": row[3],
            "is_active": bool(row[4]),
            "created_at": row[5],
            "last_used_at": row[6],
        }

    async def create_admin_key(
        self,
        label: str,
        key_hash: str,
        key_prefix: str,
        role: str = "reviewer",
        signature_name: str = "",
    ) -> dict:
        """新增一組專屬審核金鑰（僅存 SHA-256 雜湊、前 8 碼與綁定專屬簽名）"""
        await self.init_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_label = label.strip()
        clean_sig = (signature_name or "").strip() or clean_label
        async with self._connect() as db:
            cursor = await db.execute(
                """
                INSERT INTO admin_keys (label, signature_name, key_hash, key_prefix, role, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (clean_label, clean_sig, key_hash, key_prefix, role, now_iso),
            )
            key_id = int(cursor.lastrowid)
            await db.commit()
        return await self.get_admin_key_by_id(key_id)

    async def get_admin_key_by_id(self, key_id: int) -> Optional[dict]:
        """依 ID 取得金鑰資訊（不含雜湊）"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, label, key_prefix, role, is_active, created_at, last_used_at, signature_name
                FROM admin_keys WHERE id = ?
                """,
                (key_id,),
            ) as cursor:
                row = await cursor.fetchone()
                return self._row_to_admin_key_dict(row) if row else None

    async def get_active_admin_key_by_hash(self, key_hash: str) -> Optional[dict]:
        """以 SHA-256 雜湊查詢啟用中的專屬金鑰"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, label, key_prefix, role, is_active, created_at, last_used_at, signature_name
                FROM admin_keys WHERE key_hash = ? AND is_active = 1
                """,
                (key_hash,),
            ) as cursor:
                row = await cursor.fetchone()
                return self._row_to_admin_key_dict(row) if row else None

    async def touch_admin_key_last_used(self, key_id: int) -> None:
        """更新金鑰最後使用時間"""
        await self.init_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            await db.execute(
                "UPDATE admin_keys SET last_used_at = ? WHERE id = ?",
                (now_iso, key_id),
            )
            await db.commit()

    async def list_admin_keys(self) -> List[dict]:
        """列出所有已發放之專屬金鑰（不回傳雜湊與明文）"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, label, key_prefix, role, is_active, created_at, last_used_at, signature_name
                FROM admin_keys
                ORDER BY is_active DESC, created_at DESC
                """
            ) as cursor:
                rows = await cursor.fetchall()
                return [self._row_to_admin_key_dict(r) for r in rows]

    async def revoke_admin_key(self, key_id: int) -> bool:
        """停用並撤銷指定 ID 的專屬金鑰"""
        await self.init_db()
        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE admin_keys SET is_active = 0 WHERE id = ?",
                (key_id,),
            )
            await db.commit()
            return cursor.rowcount > 0

    # ==========================================
    # 8. 不可竄改之管理員操作稽核日誌 (admin_audit_logs, Append-only)
    # ==========================================
    async def append_admin_audit_log(
        self,
        actor_signature: str,
        actor_role: str,
        action: str,
        target_username: str = "",
        target_profile_id: str = "",
        summary: str = "",
    ) -> int:
        """寫入一筆不可竄改之管理員操作稽核日誌（Append-only，絕不提供修改或刪除）"""
        await self.init_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            cursor = await db.execute(
                """
                INSERT INTO admin_audit_logs (
                    actor_signature, actor_role, action,
                    target_username, target_profile_id, summary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (actor_signature or "未知").strip(),
                    (actor_role or "unknown").strip(),
                    (action or "unknown").strip(),
                    (target_username or "").strip(),
                    (target_profile_id or "").strip(),
                    (summary or "").strip(),
                    now_iso,
                ),
            )
            log_id = int(cursor.lastrowid)
            await db.commit()
            return log_id

    async def list_admin_audit_logs(
        self,
        actor_signature: Optional[str] = None,
        action: Optional[str] = None,
        limit: int = 200,
    ) -> List[dict]:
        """查詢管理員操作稽核日誌（支援依操作者簽名與動作類型篩選）"""
        await self.init_db()
        clauses = []
        params: list = []
        if actor_signature and actor_signature.strip():
            clauses.append("actor_signature LIKE ?")
            params.append(f"%{actor_signature.strip()}%")
        if action and action.strip():
            clauses.append("action = ?")
            params.append(action.strip())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        async with self._connect() as db:
            async with db.execute(
                f"""
                SELECT id, actor_signature, actor_role, action,
                       target_username, target_profile_id, summary, created_at
                FROM admin_audit_logs
                {where_sql}
                ORDER BY id DESC
                LIMIT ?
                """,
                tuple(params),
            ) as cursor:
                rows = await cursor.fetchall()
        return [
            {
                "id": r[0],
                "actor_signature": r[1],
                "actor_role": r[2],
                "action": r[3],
                "target_username": r[4] or "",
                "target_profile_id": r[5] or "",
                "summary": r[6] or "",
                "created_at": r[7],
            }
            for r in rows
        ]

    # ==========================================
    # 10. 永久專屬稱號 (custom_titles，獨立於快取)
    # ==========================================
    @staticmethod
    def _row_to_custom_title(row) -> dict:
        b_custom = (row[13] or "") if len(row) > 13 else ""
        b_c1 = (row[14] or b_custom) if len(row) > 14 else b_custom
        return {
            "id": row[0],
            "profile_id": row[1],
            "display_name": row[2] or "",
            "platform": row[3] or "uplay",
            "title_text": row[4],
            "badge_style": row[5] or "gold",
            "description": row[6] or "",
            "granted_by": row[7] or "",
            "created_at": row[8],
            "name_style": (row[9] or "none") if len(row) > 9 else "none",
            "name_color_primary": (row[10] or "") if len(row) > 10 else "",
            "name_color_secondary": (row[11] or "") if len(row) > 11 else "",
            "name_color_tertiary": (row[12] or "") if len(row) > 12 else "",
            "badge_custom_color": b_custom,
            "badge_color_primary": b_c1,
            "badge_color_secondary": (row[15] or "") if len(row) > 15 else "",
            "badge_color_tertiary": (row[16] or "") if len(row) > 16 else "",
        }

    async def add_custom_title(
        self,
        profile_id: str,
        display_name: str,
        platform: str,
        title_text: str,
        badge_style: str = "gold",
        description: str = "",
        granted_by: str = "站長",
        name_style: str = "none",
        name_color_primary: str = "",
        name_color_secondary: str = "",
        name_color_tertiary: str = "",
        badge_custom_color: str = "",
        badge_color_primary: str = "",
        badge_color_secondary: str = "",
        badge_color_tertiary: str = "",
    ) -> dict:
        """頒發一筆綁定 Ubisoft profile_id 的永久專屬稱號"""
        await self.init_db()
        pid = (profile_id or "").strip()
        if not pid:
            raise ValueError("profile_id 不可為空")
        clean_title = (title_text or "").strip()[:48]
        if not clean_title:
            raise ValueError("稱號文字不可為空")
        style, b_custom, bc1, bc2, bc3 = normalize_custom_badge_style(
            badge_style, badge_custom_color, badge_color_primary, badge_color_secondary, badge_color_tertiary
        )
        n_style, c1, c2, c3 = normalize_custom_name_style(
            name_style, name_color_primary, name_color_secondary, name_color_tertiary
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            cursor = await db.execute(
                """
                INSERT INTO custom_titles
                    (profile_id, display_name, platform, title_text, badge_style, description, granted_by, created_at,
                     name_style, name_color_primary, name_color_secondary, name_color_tertiary,
                     badge_custom_color, badge_color_primary, badge_color_secondary, badge_color_tertiary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    (display_name or "").strip()[:64],
                    (platform or "uplay").strip().lower(),
                    clean_title,
                    style,
                    (description or "").strip()[:240],
                    (granted_by or "站長").strip()[:48],
                    now_iso,
                    n_style,
                    c1,
                    c2,
                    c3,
                    b_custom,
                    bc1,
                    bc2,
                    bc3,
                ),
            )
            new_id = int(cursor.lastrowid)
            await db.commit()
        return {
            "id": new_id,
            "profile_id": pid,
            "display_name": (display_name or "").strip()[:64],
            "platform": (platform or "uplay").strip().lower(),
            "title_text": clean_title,
            "badge_style": style,
            "description": (description or "").strip()[:240],
            "granted_by": (granted_by or "站長").strip()[:48],
            "created_at": now_iso,
            "name_style": n_style,
            "name_color_primary": c1,
            "name_color_secondary": c2,
            "name_color_tertiary": c3,
            "badge_custom_color": b_custom,
            "badge_color_primary": bc1,
            "badge_color_secondary": bc2,
            "badge_color_tertiary": bc3,
        }

    async def update_custom_title(
        self,
        title_id: int,
        *,
        title_text: Optional[str] = None,
        badge_style: Optional[str] = None,
        description: Optional[str] = None,
        name_style: Optional[str] = None,
        name_color_primary: Optional[str] = None,
        name_color_secondary: Optional[str] = None,
        name_color_tertiary: Optional[str] = None,
        badge_custom_color: Optional[str] = None,
        badge_color_primary: Optional[str] = None,
        badge_color_secondary: Optional[str] = None,
        badge_color_tertiary: Optional[str] = None,
    ) -> Optional[dict]:
        """更新既有永久專屬稱號的文字、徽章配色或玩家名稱顏色特效"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, display_name, platform, title_text,
                       badge_style, description, granted_by, created_at,
                       name_style, name_color_primary, name_color_secondary, name_color_tertiary,
                       badge_custom_color, badge_color_primary, badge_color_secondary, badge_color_tertiary
                FROM custom_titles
                WHERE id = ?
                """,
                (int(title_id),),
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                return None

            existing = self._row_to_custom_title(row)
            new_title = (title_text if title_text is not None else existing["title_text"]).strip()[:48]
            if not new_title:
                raise ValueError("稱號文字不可為空")
            eff_badge = badge_style if badge_style is not None else existing["badge_style"]
            eff_b_custom = badge_custom_color if badge_custom_color is not None else existing["badge_custom_color"]
            eff_bc1 = badge_color_primary if badge_color_primary is not None else (
                badge_custom_color if badge_custom_color is not None else existing["badge_color_primary"]
            )
            eff_bc2 = badge_color_secondary if badge_color_secondary is not None else existing["badge_color_secondary"]
            eff_bc3 = badge_color_tertiary if badge_color_tertiary is not None else existing["badge_color_tertiary"]
            new_badge, new_b_custom, bc1, bc2, bc3 = normalize_custom_badge_style(
                eff_badge, eff_b_custom, eff_bc1, eff_bc2, eff_bc3
            )
            new_desc = (description if description is not None else existing["description"]).strip()[:240]

            eff_style = name_style if name_style is not None else existing["name_style"]
            eff_c1 = name_color_primary if name_color_primary is not None else existing["name_color_primary"]
            eff_c2 = name_color_secondary if name_color_secondary is not None else existing["name_color_secondary"]
            eff_c3 = name_color_tertiary if name_color_tertiary is not None else existing["name_color_tertiary"]
            n_style, c1, c2, c3 = normalize_custom_name_style(eff_style, eff_c1, eff_c2, eff_c3)

            await db.execute(
                """
                UPDATE custom_titles
                SET title_text = ?, badge_style = ?, description = ?,
                    name_style = ?, name_color_primary = ?, name_color_secondary = ?, name_color_tertiary = ?,
                    badge_custom_color = ?, badge_color_primary = ?, badge_color_secondary = ?, badge_color_tertiary = ?
                WHERE id = ?
                """,
                (new_title, new_badge, new_desc, n_style, c1, c2, c3, new_b_custom, bc1, bc2, bc3, int(title_id)),
            )
            await db.commit()

        existing.update({
            "title_text": new_title,
            "badge_style": new_badge,
            "description": new_desc,
            "name_style": n_style,
            "name_color_primary": c1,
            "name_color_secondary": c2,
            "name_color_tertiary": c3,
            "badge_custom_color": new_b_custom,
            "badge_color_primary": bc1,
            "badge_color_secondary": bc2,
            "badge_color_tertiary": bc3,
        })
        return existing

    async def get_custom_titles_for_profile(self, profile_id: str) -> List[dict]:
        """取得指定 Ubisoft profile_id 擁有的所有永久專屬稱號"""
        pid = (profile_id or "").strip()
        if not pid:
            return []
        await self.init_db()
        async with self._read_connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, display_name, platform, title_text,
                       badge_style, description, granted_by, created_at,
                       name_style, name_color_primary, name_color_secondary, name_color_tertiary,
                       badge_custom_color, badge_color_primary, badge_color_secondary, badge_color_tertiary
                FROM custom_titles
                WHERE profile_id = ?
                ORDER BY id ASC
                """,
                (pid,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._row_to_custom_title(r) for r in rows]

    async def list_custom_titles(self, limit: int = 300) -> List[dict]:
        """列出所有已頒發之永久專屬稱號（最新在前）"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, display_name, platform, title_text,
                       badge_style, description, granted_by, created_at,
                       name_style, name_color_primary, name_color_secondary, name_color_tertiary,
                       badge_custom_color, badge_color_primary, badge_color_secondary, badge_color_tertiary
                FROM custom_titles
                ORDER BY id DESC
                LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._row_to_custom_title(r) for r in rows]

    async def delete_custom_title(self, title_id: int) -> Optional[dict]:
        """移除指定 ID 的永久專屬稱號並回傳被刪除紀錄（供寫入稽核日誌）"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, profile_id, display_name, platform, title_text,
                       badge_style, description, granted_by, created_at,
                       name_style, name_color_primary, name_color_secondary, name_color_tertiary,
                       badge_custom_color, badge_color_primary, badge_color_secondary, badge_color_tertiary
                FROM custom_titles
                WHERE id = ?
                """,
                (int(title_id),),
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                return None
            await db.execute("DELETE FROM custom_titles WHERE id = ?", (int(title_id),))
            await db.commit()
        return self._row_to_custom_title(row)

    # ==========================================
    # 11. 系統週報遙測計數與持久化 KV
    # ==========================================
    async def record_telemetry_event(self, event_type: str, detail: str = "") -> None:
        """寫入一筆輕量系統事件（例如 bot_api_call、channel_error、rate_limit_429）"""
        try:
            await self.init_db()
            now_iso = datetime.now(timezone.utc).isoformat()
            async with self._connect(timeout=5.0) as db:
                await db.execute(
                    "INSERT INTO system_telemetry (event_type, detail, created_at) VALUES (?, ?, ?)",
                    ((event_type or "").strip()[:40], (detail or "").strip()[:120], now_iso),
                )
                await db.commit()
        except Exception:
            pass

    async def get_kv(self, key: str) -> Optional[str]:
        """讀取 system_kv 持久化設定值"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute("SELECT value FROM system_kv WHERE key = ?", (key,)) as cursor:
                row = await cursor.fetchone()
        return row[0] if row else None

    async def set_kv(self, key: str, value: str) -> None:
        """寫入或更新 system_kv 持久化設定值"""
        await self.init_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            await db.execute(
                """
                INSERT INTO system_kv (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, str(value), now_iso),
            )
            await db.commit()

    async def get_weekly_report_db_stats(self, days: int = 7) -> dict:
        """彙整過去 N 天之資料庫與遙測統計，供 Discord 每週系統健康簡報使用"""
        await self.init_db()
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))).isoformat()
        async with self._connect() as db:
            async with db.execute("SELECT COUNT(*) FROM player_cache") as c:
                total_players = int((await c.fetchone())[0])
            async with db.execute(
                "SELECT COUNT(DISTINCT profile_id) FROM nickname_history WHERE first_seen >= ?",
                (cutoff_iso,),
            ) as c:
                new_players_7d = int((await c.fetchone())[0])
            async with db.execute("SELECT COUNT(*) FROM community_reports WHERE status = 'pending'") as c:
                pending_reports = int((await c.fetchone())[0])
            async with db.execute("SELECT COUNT(*) FROM verified_records WHERE record_type = 'verified_clean'") as c:
                whitelist_count = int((await c.fetchone())[0])
            async with db.execute("SELECT COUNT(*) FROM custom_titles") as c:
                custom_titles_count = int((await c.fetchone())[0])
            async with db.execute(
                "SELECT COUNT(*) FROM system_telemetry WHERE event_type = 'bot_api_call' AND created_at >= ?",
                (cutoff_iso,),
            ) as c:
                bot_calls_7d = int((await c.fetchone())[0])
            async with db.execute(
                "SELECT COUNT(*) FROM system_telemetry WHERE event_type = 'channel_error' AND created_at >= ?",
                (cutoff_iso,),
            ) as c:
                channel_errors_7d = int((await c.fetchone())[0])
            async with db.execute(
                "SELECT COUNT(*) FROM system_telemetry WHERE event_type = 'rate_limit_429' AND created_at >= ?",
                (cutoff_iso,),
            ) as c:
                rate_limit_429_7d = int((await c.fetchone())[0])
            channel_stats_7d: Dict[str, Dict[str, int]] = {}
            async with db.execute(
                """
                SELECT detail, event_type, COUNT(*)
                FROM system_telemetry
                WHERE event_type IN ('channel_query', 'rate_limit_429') AND created_at >= ? AND detail != ''
                GROUP BY detail, event_type
                """,
                (cutoff_iso,),
            ) as c:
                async for detail, ev_type, cnt in c:
                    entry = channel_stats_7d.setdefault(str(detail), {"queries": 0, "rate_limit_429": 0})
                    if ev_type == "channel_query":
                        entry["queries"] += int(cnt)
                    elif ev_type == "rate_limit_429":
                        entry["rate_limit_429"] += int(cnt)
        return {
            "total_players": total_players,
            "new_players_7d": new_players_7d,
            "pending_reports": pending_reports,
            "whitelist_count": whitelist_count,
            "custom_titles_count": custom_titles_count,
            "bot_calls_7d": bot_calls_7d,
            "channel_errors_7d": channel_errors_7d,
            "rate_limit_429_7d": rate_limit_429_7d,
            "channel_stats_7d": channel_stats_7d,
            **(await self._get_daily_usage_7d_fields(days=days)),
        }

    @staticmethod
    def _get_uv_hash_salt() -> str:
        """取得伺服器端 UV 去重雜湊鹽值（絕不寫入資料庫或日誌）。"""
        return (
            os.getenv("USAGE_HASH_SALT", "").strip()
            or os.getenv("ADMIN_KEY", "").strip()
            or os.getenv("ADMIN_SYNC_KEY", "").strip()
            or os.getenv("BOT_API_KEYS", "").strip()
            or "shd-audit-uv-ephemeral-salt"
        )

    @staticmethod
    def get_today_stat_date() -> str:
        """取得台灣時區 (UTC+8) 當日日期字串 YYYY-MM-DD。"""
        return datetime.now(TW_TZ).strftime("%Y-%m-%d")

    @classmethod
    def compute_daily_uv_hash(
        cls, ip: str, user_agent: str, stat_date: Optional[str] = None
    ) -> str:
        """計算單日不重複訪客之單向 SHA-256 雜湊（日期 + IP + User-Agent + 伺服器端鹽值）。"""
        day_str = stat_date or cls.get_today_stat_date()
        salt = cls._get_uv_hash_salt()
        raw = f"{day_str}|{(ip or '').strip()}|{(user_agent or '').strip()}|{salt}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def record_daily_usage(
        self,
        stat_date: Optional[str] = None,
        *,
        human_web_queries: int = 0,
        png_exports: int = 0,
        script_requests: int = 0,
        uv_hash: Optional[str] = None,
        uv_keep_days: int = 2,
    ) -> None:
        """非阻塞記錄每日輕量使用統計（失敗時靜默忽略，絕不影響主查詢）。"""
        try:
            await self.init_db()
            day_str = (stat_date or self.get_today_stat_date()).strip()[:10]
            now_iso = datetime.now(timezone.utc).isoformat()
            hq = max(0, int(human_web_queries))
            pe = max(0, int(png_exports))
            sr = max(0, int(script_requests))
            async with self._connect(timeout=5.0) as db:
                uv_inc = 0
                if uv_hash:
                    cur = await db.execute(
                        "INSERT OR IGNORE INTO daily_uv_hashes (stat_date, uv_hash, created_at) VALUES (?, ?, ?)",
                        (day_str, str(uv_hash)[:64], now_iso),
                    )
                    if cur.rowcount and cur.rowcount > 0:
                        uv_inc = 1
                        cutoff_dt = datetime.strptime(day_str, "%Y-%m-%d").date() - timedelta(days=max(1, int(uv_keep_days)))
                        await db.execute(
                            "DELETE FROM daily_uv_hashes WHERE stat_date < ?",
                            (cutoff_dt.strftime("%Y-%m-%d"),),
                        )

                await db.execute(
                    """
                    INSERT INTO daily_usage_stats (
                        stat_date, human_web_queries, human_uv_count, png_exports, script_requests, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(stat_date) DO UPDATE SET
                        human_web_queries = human_web_queries + excluded.human_web_queries,
                        human_uv_count = human_uv_count + excluded.human_uv_count,
                        png_exports = png_exports + excluded.png_exports,
                        script_requests = script_requests + excluded.script_requests,
                        updated_at = excluded.updated_at
                    """,
                    (day_str, hq, uv_inc, pe, sr, now_iso),
                )
                await db.commit()
        except Exception:
            pass

    async def cleanup_old_uv_hashes(
        self, keep_days: int = 2, reference_date: Optional[str] = None
    ) -> int:
        """清理超過指定天數的舊單日 UV 雜湊，僅保留近期去重用暫存資料。"""
        await self.init_db()
        ref_str = reference_date or self.get_today_stat_date()
        cutoff_dt = datetime.strptime(ref_str, "%Y-%m-%d").date() - timedelta(days=max(1, int(keep_days)))
        async with self._connect(timeout=5.0) as db:
            cur = await db.execute(
                "DELETE FROM daily_uv_hashes WHERE stat_date < ?",
                (cutoff_dt.strftime("%Y-%m-%d"),),
            )
            await db.commit()
            return int(cur.rowcount or 0)

    async def _get_daily_usage_7d_fields(self, days: int = 7) -> dict:
        """內部輔助：彙整近 N 天每日使用統計供週報嵌入。"""
        cutoff_date = (datetime.now(TW_TZ).date() - timedelta(days=max(1, int(days)) - 1)).strftime("%Y-%m-%d")
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT
                    COALESCE(SUM(human_web_queries), 0),
                    COALESCE(SUM(human_uv_count), 0),
                    COALESCE(SUM(png_exports), 0),
                    COALESCE(SUM(script_requests), 0)
                FROM daily_usage_stats
                WHERE stat_date >= ?
                """,
                (cutoff_date,),
            ) as c:
                row = await c.fetchone()
        return {
            "human_web_queries_7d": int(row[0]) if row else 0,
            "human_uv_7d": int(row[1]) if row else 0,
            "png_exports_7d": int(row[2]) if row else 0,
            "script_requests_7d": int(row[3]) if row else 0,
        }

    async def get_usage_stats_summary(self, days: int = 7) -> dict:
        """取得今日與近 N 天的真人使用熱度統計（含 Bot API 呼叫與腳本請求數）。"""
        await self.init_db()
        now_tw = datetime.now(TW_TZ)
        today_str = now_tw.strftime("%Y-%m-%d")
        cutoff_date = (now_tw.date() - timedelta(days=max(1, int(days)) - 1)).strftime("%Y-%m-%d")
        today_start_utc = now_tw.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
        cutoff_7d_utc = (datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))).isoformat()

        async with self._connect() as db:
            async with db.execute(
                """
                SELECT human_web_queries, human_uv_count, png_exports, script_requests
                FROM daily_usage_stats WHERE stat_date = ?
                """,
                (today_str,),
            ) as c:
                t_row = await c.fetchone()

            async with db.execute(
                """
                SELECT
                    COALESCE(SUM(human_web_queries), 0),
                    COALESCE(SUM(human_uv_count), 0),
                    COALESCE(SUM(png_exports), 0),
                    COALESCE(SUM(script_requests), 0)
                FROM daily_usage_stats WHERE stat_date >= ?
                """,
                (cutoff_date,),
            ) as c:
                w_row = await c.fetchone()

            async with db.execute(
                "SELECT COUNT(*) FROM system_telemetry WHERE event_type = 'bot_api_call' AND created_at >= ?",
                (today_start_utc,),
            ) as c:
                bot_today = int((await c.fetchone())[0])

            async with db.execute(
                "SELECT COUNT(*) FROM system_telemetry WHERE event_type = 'bot_api_call' AND created_at >= ?",
                (cutoff_7d_utc,),
            ) as c:
                bot_7d = int((await c.fetchone())[0])

        return {
            "today_date": today_str,
            "today": {
                "human_web_queries": int(t_row[0]) if t_row else 0,
                "human_uv_count": int(t_row[1]) if t_row else 0,
                "png_exports": int(t_row[2]) if t_row else 0,
                "bot_api_calls": bot_today,
                "script_requests": int(t_row[3]) if t_row else 0,
            },
            "last_7d": {
                "human_web_queries": int(w_row[0]) if w_row else 0,
                "human_uv_count": int(w_row[1]) if w_row else 0,
                "png_exports": int(w_row[2]) if w_row else 0,
                "bot_api_calls": bot_7d,
                "script_requests": int(w_row[3]) if w_row else 0,
            },
        }

    async def prune_stale_player_cache(self, max_age_days: int = 30) -> int:
        """
        定期清理超過 N 天未更新的純玩家戰績快取列並執行 PRAGMA optimize（可重建資料）。
        嚴格不觸及 community_reports、verified_records、admin_audit_logs、custom_titles、nickname_history。
        """
        await self.init_db()
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=max(1, int(max_age_days)))).isoformat()
        async with self._connect() as db:
            cur = await db.execute(
                "DELETE FROM player_cache WHERE updated_at < ?",
                (cutoff_iso,),
            )
            deleted = int(cur.rowcount or 0)
            await db.execute("PRAGMA optimize;")
            await db.commit()
        return deleted

    # ==========================================
    # 12. Discord 使用者與 Claim Profile 認領管理
    # ==========================================
    async def upsert_discord_user(
        self,
        discord_user_id: str,
        username: str,
        global_name: str = "",
        avatar: str = "",
        guild_id: str = "",
        guild_nickname: str = "",
    ) -> dict:
        """寫入或更新通過單群驗證的 Discord 使用者資料"""
        await self.init_db()
        uid = (discord_user_id or "").strip()
        if not uid:
            raise ValueError("discord_user_id 不可為空")
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            await db.execute(
                """
                INSERT INTO users
                    (discord_user_id, username, global_name, avatar, guild_id, guild_nickname, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(discord_user_id) DO UPDATE SET
                    username = excluded.username,
                    global_name = excluded.global_name,
                    avatar = excluded.avatar,
                    guild_id = excluded.guild_id,
                    guild_nickname = excluded.guild_nickname,
                    updated_at = excluded.updated_at
                """,
                (
                    uid,
                    (username or "").strip()[:64],
                    (global_name or "").strip()[:64],
                    (avatar or "").strip()[:128],
                    (guild_id or "").strip()[:32],
                    (guild_nickname or "").strip()[:64],
                    now_iso,
                    now_iso,
                ),
            )
            await db.commit()
        return await self.get_discord_user(uid) or {}

    async def get_discord_user(self, discord_user_id: str) -> Optional[dict]:
        """讀取已驗證的 Discord 使用者資料"""
        uid = (discord_user_id or "").strip()
        if not uid:
            return None
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT discord_user_id, username, global_name, avatar, guild_id, guild_nickname, created_at, updated_at
                FROM users
                WHERE discord_user_id = ?
                """,
                (uid,),
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return None
        return {
            "discord_user_id": row[0],
            "username": row[1],
            "global_name": row[2],
            "avatar": row[3],
            "guild_id": row[4],
            "guild_nickname": row[5],
            "created_at": row[6],
            "updated_at": row[7],
        }

    @staticmethod
    def _row_to_claimed_profile(row) -> dict:
        try:
            name_eff = json.loads(row[7] or "{}")
            if not isinstance(name_eff, dict):
                name_eff = {}
        except Exception:
            name_eff = {}
        try:
            title_eff = json.loads(row[8] or "{}")
            if not isinstance(title_eff, dict):
                title_eff = {}
        except Exception:
            title_eff = {}
        custom_titles_list: List[dict] = []
        if len(row) > 11 and row[11]:
            try:
                parsed = json.loads(row[11] or "[]")
                if isinstance(parsed, list):
                    custom_titles_list = [x for x in parsed if isinstance(x, dict) and (x.get("title_text") or "").strip()]
            except Exception:
                custom_titles_list = []
        legacy_title = (row[6] or "").strip()
        if not custom_titles_list and legacy_title:
            custom_titles_list = [{
                "title_text": legacy_title,
                "badge_style": title_eff.get("badge_style") or "gold",
                "badge_custom_color": title_eff.get("badge_custom_color") or "",
                "badge_color_primary": title_eff.get("badge_color_primary") or title_eff.get("badge_custom_color") or "",
                "badge_color_secondary": title_eff.get("badge_color_secondary") or "",
                "badge_color_tertiary": title_eff.get("badge_color_tertiary") or "",
            }]
        hide_sys = bool(row[12]) if len(row) > 12 else False
        hidden_tags_list: List[str] = []
        if len(row) > 13 and row[13]:
            try:
                parsed_hidden = json.loads(row[13] or "[]")
                if isinstance(parsed_hidden, list):
                    seen_h = set()
                    for item in parsed_hidden:
                        code = str(item or "").strip().upper()
                        if code and re.match(r"^[A-Z0-9_-]{1,64}$", code) and code not in seen_h:
                            seen_h.add(code)
                            hidden_tags_list.append(code)
            except Exception:
                hidden_tags_list = []
        return {
            "id": row[0],
            "ubi_profile_id": row[1],
            "ubi_username": row[2],
            "platform": row[3] or "uplay",
            "discord_user_id": row[4],
            "guild_id": row[5] or "",
            "custom_title": legacy_title,
            "name_effect": name_eff,
            "title_effect": title_eff,
            "custom_titles": custom_titles_list[:MAX_CLAIMED_TITLES_PER_PROFILE],
            "hide_system_tags": hide_sys,
            "hidden_system_tags": hidden_tags_list,
            "verified_at": row[9],
            "updated_at": row[10],
        }

    async def create_claim_challenge(
        self,
        discord_user_id: str,
        guild_id: str,
        ubi_profile_id: str,
        ubi_username: str,
        platform: str = "uplay",
        verify_channel_id: str = "",
        verify_account_name: str = "",
        ttl_minutes: int = 10,
    ) -> dict:
        """建立或重設一筆 10 分鐘效期的好友驗證待處理挑戰（鎖定單一驗證通道與帳號名稱）"""
        await self.init_db()
        uid = (discord_user_id or "").strip()
        pid = (ubi_profile_id or "").strip()
        uname = (ubi_username or "").strip()
        vch = (verify_channel_id or "").strip()[:64]
        vname = (verify_account_name or "").strip()[:64]
        if not uid or not pid or not uname:
            raise ValueError("挑戰參數不可為空")
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        exp_iso = (now_dt + timedelta(minutes=max(1, int(ttl_minutes)))).isoformat()
        async with self._connect() as db:
            await db.execute(
                "DELETE FROM claim_challenges WHERE expires_at < ? OR (discord_user_id = ? AND ubi_profile_id = ? AND status = 'pending')",
                (now_iso, uid, pid),
            )
            cur = await db.execute(
                """
                INSERT INTO claim_challenges
                    (discord_user_id, guild_id, ubi_profile_id, ubi_username, platform,
                     verify_channel_id, verify_account_name, expires_at, created_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (uid, (guild_id or "").strip()[:32], pid, uname[:64], (platform or "uplay").strip().lower(), vch, vname, exp_iso, now_iso),
            )
            cid = int(cur.lastrowid)
            await db.commit()
        return {
            "challenge_id": cid,
            "discord_user_id": uid,
            "guild_id": (guild_id or "").strip(),
            "ubi_profile_id": pid,
            "ubi_username": uname,
            "platform": (platform or "uplay").strip().lower(),
            "verify_channel_id": vch,
            "verify_account_name": vname,
            "expires_at": exp_iso,
            "created_at": now_iso,
            "status": "pending",
        }

    async def get_active_claim_challenge(self, discord_user_id: str, ubi_profile_id: str) -> Optional[dict]:
        """取得尚未過期的待驗證挑戰紀錄"""
        await self.init_db()
        uid = (discord_user_id or "").strip()
        pid = (ubi_profile_id or "").strip()
        if not uid or not pid:
            return None
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, discord_user_id, guild_id, ubi_profile_id, ubi_username, platform,
                       verify_channel_id, verify_account_name, expires_at, created_at, status
                FROM claim_challenges
                WHERE discord_user_id = ? AND ubi_profile_id = ? AND status = 'pending'
                ORDER BY id DESC
                LIMIT 1
                """,
                (uid, pid),
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return None
        try:
            exp_dt = datetime.fromisoformat(row[8])
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp_dt:
                return None
        except Exception:
            return None
        return {
            "challenge_id": row[0],
            "discord_user_id": row[1],
            "guild_id": row[2],
            "ubi_profile_id": row[3],
            "ubi_username": row[4],
            "platform": row[5],
            "verify_channel_id": row[6] or "",
            "verify_account_name": row[7] or "",
            "expires_at": row[8],
            "created_at": row[9],
            "status": row[10],
        }

    async def complete_claim_profile(
        self,
        *,
        ubi_profile_id: str,
        ubi_username: str,
        platform: str,
        discord_user_id: str,
        guild_id: str,
    ) -> dict:
        """完成認領驗證：寫入 claimed_profiles 並將對應 challenge 標記為 verified"""
        await self.init_db()
        pid = (ubi_profile_id or "").strip()
        uid = (discord_user_id or "").strip()
        if not pid or not uid:
            raise ValueError("ubi_profile_id 與 discord_user_id 不可為空")
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            async with db.execute(
                "SELECT discord_user_id FROM claimed_profiles WHERE ubi_profile_id = ?",
                (pid,),
            ) as cur:
                existing = await cur.fetchone()
            if existing and existing[0] != uid:
                raise PermissionError("此 Ubisoft Profile 已被其他 Discord 帳號認領")

            await db.execute(
                """
                INSERT INTO claimed_profiles
                    (ubi_profile_id, ubi_username, platform, discord_user_id, guild_id,
                     custom_title, name_effect, title_effect, verified_at, updated_at)
                VALUES (?, ?, ?, ?, ?, '', '{}', '{}', ?, ?)
                ON CONFLICT(ubi_profile_id) DO UPDATE SET
                    ubi_username = excluded.ubi_username,
                    platform = excluded.platform,
                    guild_id = excluded.guild_id,
                    updated_at = excluded.updated_at
                """,
                (
                    pid,
                    (ubi_username or "").strip()[:64],
                    (platform or "uplay").strip().lower(),
                    uid,
                    (guild_id or "").strip()[:32],
                    now_iso,
                    now_iso,
                ),
            )
            await db.execute(
                """
                UPDATE claim_challenges
                SET status = 'verified'
                WHERE discord_user_id = ? AND ubi_profile_id = ? AND status = 'pending'
                """,
                (uid, pid),
            )
            await db.commit()
        return await self.get_claimed_profile(pid) or {}

    async def get_claimed_profile(self, ubi_profile_id: str) -> Optional[dict]:
        """依 Ubisoft profile_id 讀取認領紀錄"""
        pid = (ubi_profile_id or "").strip()
        if not pid:
            return None
        await self.init_db()
        async with self._read_connect() as db:
            async with db.execute(
                """
                SELECT id, ubi_profile_id, ubi_username, platform, discord_user_id, guild_id,
                       custom_title, name_effect, title_effect, verified_at, updated_at, custom_titles_json, hide_system_tags, hidden_system_tags
                FROM claimed_profiles
                WHERE ubi_profile_id = ?
                """,
                (pid,),
            ) as cursor:
                row = await cursor.fetchone()
        return self._row_to_claimed_profile(row) if row else None

    async def get_claimed_profiles_for_user(self, discord_user_id: str) -> List[dict]:
        """列出指定 Discord 使用者已認領的所有 Ubisoft Profiles"""
        uid = (discord_user_id or "").strip()
        if not uid:
            return []
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT id, ubi_profile_id, ubi_username, platform, discord_user_id, guild_id,
                       custom_title, name_effect, title_effect, verified_at, updated_at, custom_titles_json, hide_system_tags, hidden_system_tags
                FROM claimed_profiles
                WHERE discord_user_id = ?
                ORDER BY verified_at DESC
                """,
                (uid,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._row_to_claimed_profile(r) for r in rows]

    async def update_claimed_profile_style(
        self,
        *,
        ubi_profile_id: str,
        discord_user_id: str,
        custom_title: str = "",
        name_style: str = "none",
        name_color_primary: str = "",
        name_color_secondary: str = "",
        name_color_tertiary: str = "",
        badge_style: str = "gold",
        badge_custom_color: str = "",
        badge_color_primary: str = "",
        badge_color_secondary: str = "",
        badge_color_tertiary: str = "",
        custom_titles: Optional[List[dict]] = None,
        hide_system_tags: Optional[bool] = None,
        hidden_system_tags: Optional[List[str]] = None,
    ) -> dict:
        """更新已綁定 Profile 的自訂稱號（最多 3 個）與名稱／稱號特效（全面開放完整特效，嚴格驗證擁有權與 XSS 過濾）"""
        await self.init_db()
        pid = (ubi_profile_id or "").strip()
        uid = (discord_user_id or "").strip()
        existing = await self.get_claimed_profile(pid)
        if not existing:
            raise LookupError("找不到此 Ubisoft Profile 的綁定紀錄")
        if existing["discord_user_id"] != uid:
            raise PermissionError("僅限綁定本人修改此特工檔案設定")

        raw_name_style = (name_style or "none").strip().lower()
        if raw_name_style not in CLAIMED_ALLOWED_NAME_STYLES:
            raise ValueError("無效的名稱特效風格")

        n_style, nc1, nc2, nc3 = normalize_custom_name_style(
            raw_name_style, name_color_primary, name_color_secondary, name_color_tertiary
        )
        name_effect_obj = {
            "style": n_style,
            "primary": nc1,
            "secondary": nc2,
            "tertiary": nc3,
        }

        normalized_titles: List[dict] = []
        if custom_titles is not None:
            if len(custom_titles) > MAX_CLAIMED_TITLES_PER_PROFILE:
                raise ValueError(
                    f"每人最多可自行新增{MAX_CLAIMED_TITLES_PER_PROFILE}個自訂稱號，{MAX_CLAIMED_TITLES_PER_PROFILE}個以上請聯繫站長或管理員申請"
                )
            for item in custom_titles:
                if not isinstance(item, dict):
                    continue
                clean_t = sanitize_claimed_custom_title(item.get("title_text"), max_len=24)
                if not clean_t:
                    raise ValueError("稱號文字不可為空")
                b_style, b_custom, bc1, bc2, bc3 = normalize_custom_badge_style(
                    item.get("badge_style") or "gold",
                    item.get("badge_custom_color") or "",
                    item.get("badge_color_primary") or "",
                    item.get("badge_color_secondary") or "",
                    item.get("badge_color_tertiary") or "",
                )
                normalized_titles.append({
                    "title_text": clean_t,
                    "badge_style": b_style,
                    "badge_custom_color": b_custom,
                    "badge_color_primary": bc1,
                    "badge_color_secondary": bc2,
                    "badge_color_tertiary": bc3,
                })
        else:
            clean_title = sanitize_claimed_custom_title(custom_title, max_len=24)
            b_style, b_custom, bc1, bc2, bc3 = normalize_custom_badge_style(
                (badge_style or "gold").strip().lower(),
                badge_custom_color,
                badge_color_primary,
                badge_color_secondary,
                badge_color_tertiary,
            )
            if clean_title:
                normalized_titles.append({
                    "title_text": clean_title,
                    "badge_style": b_style,
                    "badge_custom_color": b_custom,
                    "badge_color_primary": bc1,
                    "badge_color_secondary": bc2,
                    "badge_color_tertiary": bc3,
                })

        primary_title_text = normalized_titles[0]["title_text"] if normalized_titles else ""
        if normalized_titles:
            t0 = normalized_titles[0]
            title_effect_obj = {
                "badge_style": t0["badge_style"],
                "badge_custom_color": t0["badge_custom_color"],
                "badge_color_primary": t0["badge_color_primary"],
                "badge_color_secondary": t0["badge_color_secondary"],
                "badge_color_tertiary": t0["badge_color_tertiary"],
            }
        else:
            title_effect_obj = {
                "badge_style": "gold",
                "badge_custom_color": "",
                "badge_color_primary": "",
                "badge_color_secondary": "",
                "badge_color_tertiary": "",
            }

        new_hide_sys = int(bool(hide_system_tags)) if hide_system_tags is not None else int(bool(existing.get("hide_system_tags")))
        if hidden_system_tags is not None:
            norm_hidden: List[str] = []
            seen_h = set()
            for raw_code in hidden_system_tags[:30]:
                code = str(raw_code or "").strip().upper()
                if not code:
                    continue
                if code not in VALID_SYSTEM_PLAYSTYLE_TAG_CODES:
                    raise ValueError(f"無效的系統流派稱號代碼: {code[:32]}")
                if code not in seen_h:
                    seen_h.add(code)
                    norm_hidden.append(code)
            if hide_system_tags is None:
                new_hide_sys = 0
        else:
            norm_hidden = list(existing.get("hidden_system_tags") or [])

        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE claimed_profiles
                SET custom_title = ?, name_effect = ?, title_effect = ?, custom_titles_json = ?, hide_system_tags = ?, hidden_system_tags = ?, updated_at = ?
                WHERE ubi_profile_id = ? AND discord_user_id = ?
                """,
                (
                    primary_title_text,
                    json.dumps(name_effect_obj, ensure_ascii=False),
                    json.dumps(title_effect_obj, ensure_ascii=False),
                    json.dumps(normalized_titles, ensure_ascii=False),
                    new_hide_sys,
                    json.dumps(norm_hidden, ensure_ascii=False),
                    now_iso,
                    pid,
                    uid,
                ),
            )
            await db.commit()
        return await self.get_claimed_profile(pid) or {}

    async def unbind_claimed_profile(
        self,
        *,
        ubi_profile_id: str,
        discord_user_id: str,
        cooldown_minutes: int = 10,
    ) -> dict:
        """
        解除綁定指定的 Ubisoft Profile（僅限綁定本人操作）：
        - 嚴格檢查擁有權
        - 同一 Discord 使用者解綁後 cooldown_minutes（預設 10 分鐘）內不可連續反覆解綁
        - 僅刪除 claimed_profiles 紀錄，絕不觸及管理員後台頒發之 custom_titles
        """
        await self.init_db()
        pid = (ubi_profile_id or "").strip()
        uid = (discord_user_id or "").strip()
        existing = await self.get_claimed_profile(pid)
        if not existing:
            raise LookupError("找不到此 Ubisoft Profile 的綁定紀錄")
        if existing["discord_user_id"] != uid:
            raise PermissionError("僅限綁定本人解除此特工檔案綁定")

        kv_key = f"claim_unbind_last:{uid}"
        last_raw = await self.get_kv(kv_key)
        now_dt = datetime.now(timezone.utc)
        if last_raw:
            try:
                last_dt = datetime.fromisoformat(last_raw)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                elapsed = (now_dt - last_dt).total_seconds()
                cooldown_sec = max(60, int(cooldown_minutes) * 60)
                if elapsed < cooldown_sec:
                    rem_min = max(1, int((cooldown_sec - elapsed + 59) // 60))
                    raise RuntimeError(f"剛解除綁定過，請於 {rem_min} 分鐘後再試")
            except RuntimeError:
                raise
            except Exception:
                pass

        async with self._connect() as db:
            await db.execute(
                "DELETE FROM claimed_profiles WHERE ubi_profile_id = ? AND discord_user_id = ?",
                (pid, uid),
            )
            await db.execute(
                "DELETE FROM claim_challenges WHERE discord_user_id = ? AND ubi_profile_id = ?",
                (uid, pid),
            )
            await db.commit()

        await self.set_kv(kv_key, now_dt.isoformat())
        return existing

    async def get_v2_overview_stats(self, search: str = "", limit: int = 200) -> Dict[str, Any]:
        """取得 V2.0 綁定與營運統計總覽（唯讀，不含任何 OAuth Token / Secret / 敏感欄位）"""
        await self.init_db()
        now_dt = datetime.now(timezone.utc)
        cutoff_dt = now_dt - timedelta(hours=24)
        cutoff_iso = cutoff_dt.isoformat()
        now_iso = now_dt.isoformat()
        clean_search = (search or "").strip().lower()
        safe_limit = max(1, min(500, int(limit or 200)))

        def _is_recent(raw_ts: Optional[str]) -> bool:
            if not raw_ts:
                return False
            try:
                dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt >= cutoff_dt
            except Exception:
                return str(raw_ts) >= cutoff_iso

        async with self._connect() as db:
            async with db.execute("SELECT COUNT(*) FROM users") as c:
                users_total = int((await c.fetchone())[0] or 0)
            async with db.execute("SELECT created_at FROM users") as c:
                users_24h = sum(1 for (ts,) in await c.fetchall() if _is_recent(ts))

            async with db.execute("SELECT COUNT(*) FROM player_cache") as c:
                cached_players_total = int((await c.fetchone())[0] or 0)
            async with db.execute("SELECT updated_at FROM player_cache") as c:
                cached_players_24h = sum(1 for (ts,) in await c.fetchall() if _is_recent(ts))

            async with db.execute(
                "SELECT status, created_at, expires_at FROM claim_challenges"
            ) as c:
                challenge_rows = await c.fetchall()

            async with db.execute(
                """
                SELECT cp.id, cp.ubi_profile_id, cp.ubi_username, cp.platform, cp.discord_user_id, cp.guild_id,
                       cp.custom_title, cp.name_effect, cp.title_effect, cp.verified_at, cp.updated_at,
                       cp.custom_titles_json, cp.hide_system_tags, cp.hidden_system_tags,
                       u.username AS dc_username, u.global_name AS dc_global_name
                FROM claimed_profiles cp
                LEFT JOIN users u ON u.discord_user_id = cp.discord_user_id
                ORDER BY cp.verified_at DESC
                """
            ) as c:
                profile_rows = await c.fetchall()

        # 統計近 24 小時好友驗證挑戰狀態
        ch_24h_total = 0
        ch_verified = 0
        ch_expired = 0
        ch_failed = 0
        ch_pending = 0
        for status_val, created_at, expires_at in challenge_rows:
            if not _is_recent(created_at):
                continue
            ch_24h_total += 1
            st = str(status_val or "").strip().lower()
            if st in ("verified", "completed", "success"):
                ch_verified += 1
            elif st == "expired":
                ch_expired += 1
            elif st in ("failed", "rejected", "cancelled"):
                ch_failed += 1
            elif st == "pending":
                if expires_at and str(expires_at) < now_iso:
                    ch_expired += 1
                else:
                    ch_pending += 1
            else:
                ch_failed += 1

        ch_success_rate = round((ch_verified / ch_24h_total) * 100.0, 1) if ch_24h_total > 0 else 0.0

        # 統計 claimed_profiles 個人化功能與搜尋過濾
        claimed_24h = 0
        name_effect_enabled_count = 0
        name_effect_breakdown: Dict[str, int] = {}
        custom_title_profiles_count = 0
        custom_title_total_badges = 0
        hide_system_tags_count = 0
        items: List[dict] = []

        for row in profile_rows:
            parsed = self._row_to_claimed_profile(row[:14])
            dc_username = str(row[14] or "").strip()
            dc_global_name = str(row[15] or "").strip()
            dc_display = dc_global_name or dc_username or "Discord 使用者"

            if _is_recent(parsed.get("verified_at")):
                claimed_24h += 1

            n_eff = parsed.get("name_effect") or {}
            n_style = str(n_eff.get("style") or "none").strip().lower()
            if n_style and n_style != "none":
                name_effect_enabled_count += 1
                name_effect_breakdown[n_style] = name_effect_breakdown.get(n_style, 0) + 1

            titles_list = parsed.get("custom_titles") or []
            title_texts = [str(t.get("text") or "").strip() for t in titles_list if str(t.get("text") or "").strip()]
            if not title_texts and parsed.get("custom_title"):
                title_texts = [str(parsed["custom_title"]).strip()]
            if title_texts:
                custom_title_profiles_count += 1
                custom_title_total_badges += len(title_texts)

            hidden_tags = parsed.get("hidden_system_tags") or []
            is_hiding = bool(parsed.get("hide_system_tags")) or len(hidden_tags) > 0
            if is_hiding:
                hide_system_tags_count += 1

            if clean_search:
                haystack = " ".join([
                    str(parsed.get("ubi_username") or ""),
                    str(parsed.get("ubi_profile_id") or ""),
                    dc_username,
                    dc_global_name,
                ]).lower()
                if clean_search not in haystack:
                    continue

            if len(items) < safe_limit:
                t_eff = parsed.get("title_effect") or {}
                items.append({
                    "ubi_profile_id": parsed["ubi_profile_id"],
                    "ubi_username": parsed["ubi_username"],
                    "platform": parsed["platform"],
                    "discord_display_name": dc_display,
                    "verified_at": parsed["verified_at"],
                    "updated_at": parsed["updated_at"],
                    "name_effect_style": n_style,
                    "title_effect_style": str(t_eff.get("style") or "gold"),
                    "custom_titles": title_texts,
                    "hide_system_tags": bool(parsed.get("hide_system_tags")),
                    "hidden_system_tags": hidden_tags,
                })

        return {
            "kpi": {
                "users_total": users_total,
                "users_24h": users_24h,
                "claimed_profiles_total": len(profile_rows),
                "claimed_profiles_24h": claimed_24h,
                "cached_players_total": cached_players_total,
                "cached_players_24h": cached_players_24h,
                "challenges_24h": {
                    "total": ch_24h_total,
                    "verified": ch_verified,
                    "expired": ch_expired,
                    "failed": ch_failed,
                    "pending": ch_pending,
                    "success_rate_pct": ch_success_rate,
                },
            },
            "customization": {
                "name_effect_enabled_count": name_effect_enabled_count,
                "name_effect_breakdown": name_effect_breakdown,
                "custom_title_profiles_count": custom_title_profiles_count,
                "custom_title_total_badges": custom_title_total_badges,
                "hide_system_tags_count": hide_system_tags_count,
            },
            "profiles": items,
            "total_matched": len(items),
        }

    # ==========================================================================
    # 11. v2.2 近期活躍區間監測、白名單觀察與靜默隨機抽檢 (monitored_targets)
    # ==========================================================================

    @staticmethod
    def _row_to_monitored_target_dict(row) -> Dict[str, Any]:
        (
            target_id,
            profile_id,
            platform,
            username,
            mode,
            status,
            t0_snapshot_id,
            prior_t0_snapshot_id,
            last_snapshot_id,
            linked_report_id,
            discord_user_id,
            target_min_hours,
            target_min_days,
            target_distinct_active_days,
            active_days_count,
            extended_count,
            last_delta_json,
            traffic_light,
            consecutive_errors,
            last_polled_at,
            next_poll_at,
            review_notified_at,
            approved_at,
            approved_by,
            rejected_at,
            cooldown_until,
            enrolled_by,
            admin_note,
            created_at,
            updated_at,
        ) = row
        try:
            last_delta = json.loads(last_delta_json or "{}")
            if not isinstance(last_delta, dict):
                last_delta = {}
        except Exception:
            last_delta = {}
        return {
            "target_id": int(target_id),
            "profile_id": str(profile_id),
            "platform": str(platform),
            "username": str(username),
            "mode": str(mode),
            "status": str(status),
            "t0_snapshot_id": int(t0_snapshot_id),
            "prior_t0_snapshot_id": int(prior_t0_snapshot_id) if prior_t0_snapshot_id is not None else None,
            "last_snapshot_id": int(last_snapshot_id),
            "linked_report_id": int(linked_report_id) if linked_report_id is not None else None,
            "discord_user_id": str(discord_user_id) if discord_user_id is not None else None,
            "target_min_hours": float(target_min_hours),
            "target_min_days": int(target_min_days),
            "target_distinct_active_days": int(target_distinct_active_days),
            "active_days_count": int(active_days_count),
            "extended_count": int(extended_count),
            "last_delta_json": str(last_delta_json or "{}"),
            "last_delta": last_delta,
            "traffic_light": str(traffic_light),
            "consecutive_errors": int(consecutive_errors or 0),
            "last_polled_at": last_polled_at,
            "next_poll_at": str(next_poll_at),
            "review_notified_at": review_notified_at,
            "approved_at": approved_at,
            "approved_by": str(approved_by or ""),
            "rejected_at": rejected_at,
            "cooldown_until": cooldown_until,
            "enrolled_by": str(enrolled_by or ""),
            "admin_note": str(admin_note or ""),
            "created_at": str(created_at),
            "updated_at": str(updated_at),
        }

    _MONITORED_TARGET_SELECT_COLS = """
        target_id, profile_id, platform, username, mode, status,
        t0_snapshot_id, prior_t0_snapshot_id, last_snapshot_id,
        linked_report_id, discord_user_id,
        target_min_hours, target_min_days, target_distinct_active_days,
        active_days_count, extended_count, last_delta_json, traffic_light,
        consecutive_errors, last_polled_at, next_poll_at, review_notified_at,
        approved_at, approved_by, rejected_at, cooldown_until,
        enrolled_by, admin_note, created_at, updated_at
    """

    @staticmethod
    def generate_random_watch_targets() -> Tuple[float, int]:
        """產生隨機觀察目標：15.0~25.0 小時（取 1 位小數）與 14~25 天。"""
        min_hours = round(_SYS_RNG.uniform(15.0, 25.0), 1)
        min_days = _SYS_RNG.randint(14, 25)
        return min_hours, min_days

    @staticmethod
    def generate_next_spotcheck_iso(now_dt: Optional[datetime] = None) -> str:
        """依據 .env 設定的 SPOTCHECK_MIN_INTERVAL_DAYS / SPOTCHECK_MAX_INTERVAL_DAYS 產生隨機下次抽檢時間。"""
        base = now_dt or datetime.now(timezone.utc)
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        try:
            min_days = max(1, int(os.getenv("SPOTCHECK_MIN_INTERVAL_DAYS", "14")))
        except ValueError:
            min_days = 14
        try:
            max_days = max(min_days, int(os.getenv("SPOTCHECK_MAX_INTERVAL_DAYS", "45")))
        except ValueError:
            max_days = max(min_days, 45)
        days = _SYS_RNG.randint(min_days, max_days)
        hours = _SYS_RNG.randint(0, 23)
        minutes = _SYS_RNG.randint(0, 59)
        return utc_now_iso(base + timedelta(days=days, hours=hours, minutes=minutes))

    async def create_monitored_target_atomic(
        self,
        player: PlayerStats,
        mode: str = "SILENT_OBSERVE",
        enrolled_by: str = "",
        admin_note: str = "",
        linked_report_id: Optional[int] = None,
        discord_user_id: Optional[str] = None,
        target_min_hours: Optional[float] = None,
        target_min_days: Optional[int] = None,
        target_distinct_active_days: int = 5,
        next_poll_at: Optional[str] = None,
        captured_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """在單一 BEGIN IMMEDIATE 交易內寫入 t0_lock 快照並建立 monitored_targets（撞唯一索引會拋出 sqlite3.IntegrityError）。"""
        if mode not in VALID_MONITOR_MODES:
            raise ValueError(f"無效的監測模式: {mode}")
        await self.init_db()
        now_dt = captured_at or datetime.now(timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        now_iso = utc_now_iso(now_dt)
        platform_str = player.platform.value if isinstance(player.platform, Platform) else str(player.platform).strip().lower()
        if platform_str not in ("uplay", "psn", "xbl"):
            raise ValueError(f"無效的平台: {platform_str}")

        rand_h, rand_d = self.generate_random_watch_targets()
        min_h = round(float(target_min_hours), 1) if target_min_hours is not None else rand_h
        min_d = int(target_min_days) if target_min_days is not None else rand_d
        distinct_days = max(1, int(target_distinct_active_days or 5))

        if next_poll_at:
            poll_iso = utc_now_iso(parse_utc_iso(next_poll_at) or now_dt)
        elif mode == "WHITELIST_SPOTCHECK":
            poll_iso = self.generate_next_spotcheck_iso(now_dt)
        else:
            try:
                watch_h = max(1, int(os.getenv("DELTA_WATCH_INTERVAL_HOURS", "24")))
            except ValueError:
                watch_h = 24
            poll_iso = utc_now_iso(now_dt + timedelta(hours=watch_h))

        stats_json = player.model_dump_json()
        extra = _extract_snapshot_fields(player)

        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                snap_cur = await db.execute(
                    """
                    INSERT INTO player_snapshots (
                        profile_id, username, platform, shd_level, total_playtime_hours,
                        npc_kills, pvp_kills, stats_json, recorded_at,
                        playtime_hours, headshots, open_world_xp, clan_xp, captured_at,
                        pve_hours, dz_hours, hits, items_looted, commendation, crafted_exotics, source_type
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 't0_lock')
                    """,
                    (
                        player.profile_id,
                        player.username,
                        platform_str,
                        player.shd_level,
                        player.total_playtime_hours,
                        player.npc_kills,
                        player.pvp_kills,
                        stats_json,
                        now_iso,
                        player.total_playtime_hours,
                        player.headshot_hits,
                        player.xp_ow,
                        player.clan_xp,
                        now_iso,
                        extra["pve_hours"],
                        extra["dz_hours"],
                        extra["hits"],
                        extra["items_looted"],
                        extra["commendation"],
                        extra["crafted_exotics"],
                    ),
                )
                t0_id = int(snap_cur.lastrowid)

                tgt_cur = await db.execute(
                    """
                    INSERT INTO monitored_targets (
                        profile_id, platform, username, mode, status,
                        t0_snapshot_id, prior_t0_snapshot_id, last_snapshot_id,
                        linked_report_id, discord_user_id,
                        target_min_hours, target_min_days, target_distinct_active_days,
                        active_days_count, extended_count, last_delta_json, traffic_light,
                        consecutive_errors, last_polled_at, next_poll_at, review_notified_at,
                        approved_at, approved_by, rejected_at, cooldown_until,
                        enrolled_by, admin_note, created_at, updated_at
                    ) VALUES (
                        ?, ?, ?, ?, 'ACTIVE',
                        ?, NULL, ?,
                        ?, ?,
                        ?, ?, ?,
                        0, 0, '{}', 'PENDING',
                        0, NULL, ?, NULL,
                        NULL, '', NULL, NULL,
                        ?, ?, ?, ?
                    )
                    """,
                    (
                        player.profile_id,
                        platform_str,
                        player.username,
                        mode,
                        t0_id,
                        t0_id,
                        linked_report_id,
                        discord_user_id,
                        min_h,
                        min_d,
                        distinct_days,
                        poll_iso,
                        enrolled_by.strip()[:80],
                        admin_note.strip()[:500],
                        now_iso,
                        now_iso,
                    ),
                )
                target_id = int(tgt_cur.lastrowid)
                await db.commit()
            except Exception:
                await db.rollback()
                raise

        created = await self.get_monitored_target(target_id)
        assert created is not None
        return created

    async def get_monitored_target(self, target_id: int) -> Optional[Dict[str, Any]]:
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                f"SELECT {self._MONITORED_TARGET_SELECT_COLS} FROM monitored_targets WHERE target_id = ?",
                (int(target_id),),
            ) as cursor:
                row = await cursor.fetchone()
        return self._row_to_monitored_target_dict(row) if row else None

    async def get_open_monitored_target(self, profile_id: str, platform: str) -> Optional[Dict[str, Any]]:
        """查詢同一玩家目前進行中（ACTIVE / READY_FOR_REVIEW / NEEDS_REVIEW / PAUSED）的監測任務。"""
        await self.init_db()
        async with self._connect() as db:
            async with db.execute(
                f"""
                SELECT {self._MONITORED_TARGET_SELECT_COLS}
                FROM monitored_targets
                WHERE profile_id = ? AND platform = ?
                  AND status IN ('ACTIVE', 'READY_FOR_REVIEW', 'NEEDS_REVIEW', 'PAUSED')
                LIMIT 1
                """,
                (profile_id.strip(), platform.strip().lower()),
            ) as cursor:
                row = await cursor.fetchone()
        return self._row_to_monitored_target_dict(row) if row else None

    async def get_latest_rejected_cooldown(self, profile_id: str, platform: str) -> Optional[str]:
        """查詢玩家最近一次遭駁回申訴的 cooldown_until（若仍在冷卻期內）。"""
        await self.init_db()
        now_iso = utc_now_iso()
        async with self._connect() as db:
            async with db.execute(
                """
                SELECT cooldown_until
                FROM monitored_targets
                WHERE profile_id = ? AND platform = ?
                  AND status = 'REJECTED'
                  AND cooldown_until IS NOT NULL
                  AND cooldown_until > ?
                ORDER BY cooldown_until DESC
                LIMIT 1
                """,
                (profile_id.strip(), platform.strip().lower(), now_iso),
            ) as cursor:
                row = await cursor.fetchone()
        return str(row[0]) if row and row[0] else None

    async def list_monitored_targets(
        self,
        mode: Optional[str] = None,
        status: Optional[str] = None,
        include_silent: bool = True,
        search: str = "",
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        await self.init_db()
        clauses = []
        params: List[Any] = []
        if not include_silent:
            clauses.append("mode != 'SILENT_OBSERVE'")
        if mode and mode.strip():
            clauses.append("mode = ?")
            params.append(mode.strip().upper())
        if status and status.strip():
            clauses.append("status = ?")
            params.append(status.strip().upper())
        if search and search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(username LIKE ? COLLATE NOCASE OR profile_id LIKE ? COLLATE NOCASE)")
            params.extend([like, like])
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        safe_limit = max(1, min(int(limit or 200), 1000))
        params.append(safe_limit)
        async with self._connect() as db:
            async with db.execute(
                f"""
                SELECT {self._MONITORED_TARGET_SELECT_COLS}
                FROM monitored_targets
                {where_sql}
                ORDER BY
                    CASE status
                        WHEN 'NEEDS_REVIEW' THEN 0
                        WHEN 'READY_FOR_REVIEW' THEN 1
                        WHEN 'ACTIVE' THEN 2
                        WHEN 'PAUSED' THEN 3
                        ELSE 4
                    END ASC,
                    updated_at DESC
                LIMIT ?
                """,
                params,
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._row_to_monitored_target_dict(r) for r in rows]

    async def count_needs_review_targets(self, include_silent: bool = True) -> int:
        await self.init_db()
        sql = "SELECT COUNT(*) FROM monitored_targets WHERE status = 'NEEDS_REVIEW'"
        if not include_silent:
            sql += " AND mode != 'SILENT_OBSERVE'"
        async with self._connect() as db:
            async with db.execute(sql) as cursor:
                row = await cursor.fetchone()
        return int(row[0] or 0) if row else 0

    async def get_due_monitored_targets(
        self,
        now_iso: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """取出已到期且為 ACTIVE 狀態的監測目標，按 next_poll_at 升序排列。"""
        await self.init_db()
        ts = now_iso or utc_now_iso()
        safe_limit = max(1, min(int(limit or 20), 200))
        async with self._connect() as db:
            async with db.execute(
                f"""
                SELECT {self._MONITORED_TARGET_SELECT_COLS}
                FROM monitored_targets
                WHERE status = 'ACTIVE' AND next_poll_at <= ?
                ORDER BY next_poll_at ASC
                LIMIT ?
                """,
                (ts, safe_limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._row_to_monitored_target_dict(r) for r in rows]

    async def postpone_monitored_target_stale_poll(
        self,
        target_id: int,
        next_poll_at: str,
        last_polled_at: Optional[str] = None,
    ) -> None:
        """Ubisoft API 舊快取（ΔPlaytime == 0）：不寫快照，僅延後 next_poll_at 並歸零連續錯誤。"""
        await self.init_db()
        now_iso = last_polled_at or utc_now_iso()
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE monitored_targets
                SET last_polled_at = ?,
                    next_poll_at = ?,
                    consecutive_errors = 0,
                    updated_at = ?
                WHERE target_id = ?
                """,
                (now_iso, next_poll_at, now_iso, int(target_id)),
            )
            await db.commit()

    async def update_monitored_target_after_poll(
        self,
        target_id: int,
        new_snapshot_id: int,
        active_days_count: int,
        last_delta_json: str,
        traffic_light: str,
        new_status: str,
        next_poll_at: str,
        last_polled_at: Optional[str] = None,
        review_notified_at: Optional[str] = None,
        advance_t0_to_snapshot_id: Optional[int] = None,
        latest_username: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """輪詢成功後更新監測任務狀態；若 advance_t0_to_snapshot_id 非空，執行清白抽檢起點推進並清除髒狀態。"""
        await self.init_db()
        now_iso = last_polled_at or utc_now_iso()
        async with self._connect() as db:
            if advance_t0_to_snapshot_id is not None:
                # 清除髒狀態通則：t0 滾動推進時同步重設 traffic_light / last_delta_json / review_notified_at / consecutive_errors
                await db.execute(
                    """
                    UPDATE monitored_targets
                    SET t0_snapshot_id = ?,
                        last_snapshot_id = ?,
                        active_days_count = 0,
                        last_delta_json = '{}',
                        traffic_light = 'PENDING',
                        status = ?,
                        consecutive_errors = 0,
                        last_polled_at = ?,
                        next_poll_at = ?,
                        review_notified_at = NULL,
                        username = COALESCE(NULLIF(?, ''), username),
                        updated_at = ?
                    WHERE target_id = ?
                    """,
                    (
                        int(advance_t0_to_snapshot_id),
                        int(advance_t0_to_snapshot_id),
                        new_status,
                        now_iso,
                        next_poll_at,
                        (latest_username or "").strip(),
                        now_iso,
                        int(target_id),
                    ),
                )
            else:
                await db.execute(
                    """
                    UPDATE monitored_targets
                    SET last_snapshot_id = ?,
                        active_days_count = ?,
                        last_delta_json = ?,
                        traffic_light = ?,
                        status = ?,
                        consecutive_errors = 0,
                        last_polled_at = ?,
                        next_poll_at = ?,
                        review_notified_at = COALESCE(?, review_notified_at),
                        username = COALESCE(NULLIF(?, ''), username),
                        updated_at = ?
                    WHERE target_id = ?
                    """,
                    (
                        int(new_snapshot_id),
                        int(active_days_count),
                        last_delta_json,
                        traffic_light,
                        new_status,
                        now_iso,
                        next_poll_at,
                        review_notified_at,
                        (latest_username or "").strip(),
                        now_iso,
                        int(target_id),
                    ),
                )
            await db.commit()
        return await self.get_monitored_target(target_id)

    async def record_monitored_target_poll_error(
        self,
        target_id: int,
        is_404: bool = False,
        now_dt: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """記錄單筆輪詢錯誤、套用指數退避 min(6h * 2^(err-1), 7d)，並在 404>=3 或一般錯誤>=5 時熔斷為 PAUSED。"""
        await self.init_db()
        base = now_dt or datetime.now(timezone.utc)
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        now_iso = utc_now_iso(base)

        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT status, consecutive_errors FROM monitored_targets WHERE target_id = ?",
                    (int(target_id),),
                ) as cursor:
                    row = await cursor.fetchone()
                if not row:
                    await db.rollback()
                    return {"found": False, "status": "", "consecutive_errors": 0, "newly_paused": False, "next_poll_at": now_iso}
                prev_status = str(row[0])
                new_err = int(row[1] or 0) + 1
                try:
                    base_backoff_h = max(1, int(os.getenv("BG_POLL_ERROR_BACKOFF_BASE_HOURS", "6")))
                except ValueError:
                    base_backoff_h = 6
                try:
                    max_backoff_h = max(base_backoff_h, int(os.getenv("BG_POLL_ERROR_BACKOFF_MAX_HOURS", "168")))
                except ValueError:
                    max_backoff_h = max(base_backoff_h, 168)
                backoff_hours = min(base_backoff_h * (2 ** (new_err - 1)), max_backoff_h)
                next_poll_iso = utc_now_iso(base + timedelta(hours=backoff_hours))
                should_pause = (is_404 and new_err >= 3) or (new_err >= 5)
                new_status = "PAUSED" if should_pause else prev_status
                newly_paused = should_pause and prev_status != "PAUSED"
                await db.execute(
                    """
                    UPDATE monitored_targets
                    SET consecutive_errors = ?,
                        last_polled_at = ?,
                        next_poll_at = ?,
                        status = ?,
                        updated_at = ?
                    WHERE target_id = ?
                    """,
                    (new_err, now_iso, next_poll_iso, new_status, now_iso, int(target_id)),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

        return {
            "found": True,
            "status": new_status,
            "consecutive_errors": new_err,
            "newly_paused": newly_paused,
            "next_poll_at": next_poll_iso,
        }

    async def is_profile_verified_clean(self, profile_id: str) -> bool:
        """檢查指定 profile_id 目前於 verified_records 是否仍為 verified_clean 白名單。"""
        rec = await self.get_verified_record_by_profile_id(profile_id)
        return bool(rec and rec.get("record_type") == "verified_clean")

    async def close_active_spotchecks_for_profile(
        self,
        profile_id: str,
        platform: Optional[str] = None,
        reason: str = "",
    ) -> int:
        """跨表同步：當白名單遭撤銷／改分類時，同步關閉進行中的 WHITELIST_SPOTCHECK 任務為 REJECTED。"""
        await self.init_db()
        now_iso = utc_now_iso()
        clean_reason = (reason or "").strip()[:500]
        async with self._connect() as db:
            if platform and platform.strip():
                cursor = await db.execute(
                    """
                    UPDATE monitored_targets
                    SET status = 'REJECTED',
                        rejected_at = COALESCE(rejected_at, ?),
                        admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END,
                        updated_at = ?
                    WHERE profile_id = ? AND platform = ?
                      AND mode = 'WHITELIST_SPOTCHECK'
                      AND status IN ('ACTIVE', 'READY_FOR_REVIEW', 'NEEDS_REVIEW', 'PAUSED')
                    """,
                    (now_iso, clean_reason, clean_reason, now_iso, profile_id.strip(), platform.strip().lower()),
                )
            else:
                cursor = await db.execute(
                    """
                    UPDATE monitored_targets
                    SET status = 'REJECTED',
                        rejected_at = COALESCE(rejected_at, ?),
                        admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END,
                        updated_at = ?
                    WHERE profile_id = ?
                      AND mode = 'WHITELIST_SPOTCHECK'
                      AND status IN ('ACTIVE', 'READY_FOR_REVIEW', 'NEEDS_REVIEW', 'PAUSED')
                    """,
                    (now_iso, clean_reason, clean_reason, now_iso, profile_id.strip()),
                )
            await db.commit()
            return int(cursor.rowcount or 0)

    async def decide_approve_whitelist(
        self,
        target_id: int,
        actor: str,
        signature_name: str,
        admin_note: str = "",
        next_poll_at: Optional[str] = None,
        verified_date: str = "",
    ) -> Optional[Dict[str, Any]]:
        """人工核准白名單：寫入 verified_records(verified_clean)、轉 WHITELIST_SPOTCHECK、維持 ACTIVE、COALESCE 推進 t0 並清髒狀態。"""
        await self.init_db()
        tgt = await self.get_monitored_target(target_id)
        if not tgt:
            return None
        now_dt = datetime.now(timezone.utc)
        now_iso = utc_now_iso(now_dt)
        poll_iso = next_poll_at or self.generate_next_spotcheck_iso(now_dt)
        v_date = verified_date or datetime.now(TW_TZ).strftime("%Y-%m-%d")
        note = (admin_note or "").strip()[:500]
        summary_text = note or "通過 SHD-Audit 近期活躍區間觀察，人工核准認證白名單。"

        await self.upsert_verified_record(
            profile_id=tgt["profile_id"],
            current_username=tgt["username"],
            platform=tgt["platform"],
            record_type="verified_clean",
            evidence_urls=[],
            summary=summary_text,
            merge_evidence=True,
            updated_by=actor,
            verifier_name=signature_name,
            verified_date=v_date,
        )

        linked_report_id = tgt.get("linked_report_id")
        reviewer = actor or signature_name
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    UPDATE monitored_targets
                    SET mode = 'WHITELIST_SPOTCHECK',
                        status = 'ACTIVE',
                        t0_snapshot_id = COALESCE(last_snapshot_id, t0_snapshot_id),
                        last_snapshot_id = COALESCE(last_snapshot_id, t0_snapshot_id),
                        active_days_count = 0,
                        traffic_light = 'PENDING',
                        last_delta_json = '{}',
                        review_notified_at = NULL,
                        consecutive_errors = 0,
                        approved_at = ?,
                        approved_by = ?,
                        next_poll_at = ?,
                        admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END,
                        updated_at = ?
                    WHERE target_id = ?
                    """,
                    (now_iso, signature_name or actor, poll_iso, note, note, now_iso, int(target_id)),
                )
                if linked_report_id is not None:
                    await db.execute(
                        """
                        UPDATE community_reports
                        SET status = 'approved',
                            reviewed_at = ?,
                            reviewed_by = ?,
                            admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END
                        WHERE id = ? AND status = 'pending'
                        """,
                        (now_iso, reviewer, note, note, int(linked_report_id)),
                    )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return await self.get_monitored_target(target_id)

    async def decide_extend_watch(
        self,
        target_id: int,
        extra_hours: float = 10.0,
        extra_days: int = 7,
        actor: str = "",
        admin_note: str = "",
        next_poll_at: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """延長觀察期：增加 target_min_hours/days、extended_count += 1、強制降回 ACTIVE 並套用清除髒狀態通則。"""
        await self.init_db()
        tgt = await self.get_monitored_target(target_id)
        if not tgt:
            return None
        now_dt = datetime.now(timezone.utc)
        now_iso = utc_now_iso(now_dt)
        try:
            watch_h = max(1, int(os.getenv("DELTA_WATCH_INTERVAL_HOURS", "24")))
        except ValueError:
            watch_h = 24
        poll_iso = next_poll_at or utc_now_iso(now_dt + timedelta(hours=watch_h))
        note = (admin_note or "").strip()[:500]
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE monitored_targets
                SET target_min_hours = ROUND(target_min_hours + ?, 1),
                    target_min_days = target_min_days + ?,
                    extended_count = extended_count + 1,
                    status = 'ACTIVE',
                    traffic_light = 'PENDING',
                    last_delta_json = '{}',
                    review_notified_at = NULL,
                    consecutive_errors = 0,
                    next_poll_at = ?,
                    admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END,
                    updated_at = ?
                WHERE target_id = ?
                """,
                (float(extra_hours), int(extra_days), poll_iso, note, note, now_iso, int(target_id)),
            )
            await db.commit()
        return await self.get_monitored_target(target_id)

    async def decide_reject_appeal(
        self,
        target_id: int,
        actor: str = "",
        admin_note: str = "",
        cooldown_days: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """駁回申訴：強制轉為 REJECTED、寫入 rejected_at 與 cooldown_until。"""
        await self.init_db()
        tgt = await self.get_monitored_target(target_id)
        if not tgt:
            return None
        now_dt = datetime.now(timezone.utc)
        now_iso = utc_now_iso(now_dt)
        if cooldown_days is None:
            try:
                cooldown_days = max(1, int(os.getenv("APPEAL_COOLDOWN_DAYS", "30")))
            except ValueError:
                cooldown_days = 30
        cooldown_iso = utc_now_iso(now_dt + timedelta(days=int(cooldown_days)))
        note = (admin_note or "").strip()[:500]
        linked_report_id = tgt.get("linked_report_id")
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    UPDATE monitored_targets
                    SET status = 'REJECTED',
                        rejected_at = ?,
                        cooldown_until = ?,
                        admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END,
                        updated_at = ?
                    WHERE target_id = ?
                    """,
                    (now_iso, cooldown_iso, note, note, now_iso, int(target_id)),
                )
                if linked_report_id is not None:
                    await db.execute(
                        """
                        UPDATE community_reports
                        SET status = 'rejected',
                            reviewed_at = ?,
                            reviewed_by = ?,
                            admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END
                        WHERE id = ? AND status = 'pending'
                        """,
                        (now_iso, actor, note, note, int(linked_report_id)),
                    )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return await self.get_monitored_target(target_id)

    async def decide_revoke_whitelist(
        self,
        target_id: int,
        actor: str = "",
        admin_note: str = "",
        cooldown_days: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """人工撤銷白名單：同步刪除 verified_records 並關閉任務為 REJECTED（含冷卻期）。"""
        await self.init_db()
        tgt = await self.get_monitored_target(target_id)
        if not tgt:
            return None
        now_dt = datetime.now(timezone.utc)
        now_iso = utc_now_iso(now_dt)
        if cooldown_days is None:
            try:
                cooldown_days = max(1, int(os.getenv("APPEAL_COOLDOWN_DAYS", "30")))
            except ValueError:
                cooldown_days = 30
        cooldown_iso = utc_now_iso(now_dt + timedelta(days=int(cooldown_days)))
        note = (admin_note or "").strip()[:500]
        linked_report_id = tgt.get("linked_report_id")
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    "DELETE FROM verified_records WHERE profile_id = ?",
                    (tgt["profile_id"],),
                )
                await db.execute(
                    """
                    UPDATE monitored_targets
                    SET status = 'REJECTED',
                        rejected_at = ?,
                        cooldown_until = ?,
                        admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END,
                        updated_at = ?
                    WHERE target_id = ?
                    """,
                    (now_iso, cooldown_iso, note, note, now_iso, int(target_id)),
                )
                if linked_report_id is not None:
                    await db.execute(
                        """
                        UPDATE community_reports
                        SET status = 'rejected',
                            reviewed_at = ?,
                            reviewed_by = ?,
                            admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END
                        WHERE id = ? AND status = 'pending'
                        """,
                        (now_iso, actor, note, note, int(linked_report_id)),
                    )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return await self.get_monitored_target(target_id)

    async def submit_whitelist_appeal_atomic(
        self,
        player: PlayerStats,
        discord_user_id: str,
        category: str,
        evidence_urls: List[str],
        description: str,
        reporter_note: str,
        reporter_ip_hash: str,
        upgrade_silent_target_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        單一 BEGIN IMMEDIATE 交易原子落庫：
        1. 寫入新 t0_lock 快照
        2. 建立 community_reports 申訴單
        3. 新建或原地升級 SILENT_OBSERVE -> APPEAL_WATCH（備份 prior_t0_snapshot_id、重設 T0 與所有髒狀態）
        並發連點撞 idx_monitored_open_profile 時會拋出 sqlite3.IntegrityError 交由路由轉 409。
        """
        await self.init_db()
        now_dt = datetime.now(timezone.utc)
        now_iso = utc_now_iso(now_dt)
        platform_str = player.platform.value if isinstance(player.platform, Platform) else str(player.platform).strip().lower()
        rand_h, rand_d = self.generate_random_watch_targets()
        try:
            watch_h = max(1, int(os.getenv("DELTA_WATCH_INTERVAL_HOURS", "24")))
        except ValueError:
            watch_h = 24
        next_poll_iso = utc_now_iso(now_dt + timedelta(hours=watch_h))
        stats_json = player.model_dump_json()
        extra = _extract_snapshot_fields(player)
        urls_json = json.dumps(evidence_urls or [], ensure_ascii=False)

        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                # 1. 寫入新 t0_lock 快照
                snap_cur = await db.execute(
                    """
                    INSERT INTO player_snapshots (
                        profile_id, username, platform, shd_level, total_playtime_hours,
                        npc_kills, pvp_kills, stats_json, recorded_at,
                        playtime_hours, headshots, open_world_xp, clan_xp, captured_at,
                        pve_hours, dz_hours, hits, items_looted, commendation, crafted_exotics, source_type
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 't0_lock')
                    """,
                    (
                        player.profile_id,
                        player.username,
                        platform_str,
                        player.shd_level,
                        player.total_playtime_hours,
                        player.npc_kills,
                        player.pvp_kills,
                        stats_json,
                        now_iso,
                        player.total_playtime_hours,
                        player.headshot_hits,
                        player.xp_ow,
                        player.clan_xp,
                        now_iso,
                        extra["pve_hours"],
                        extra["dz_hours"],
                        extra["hits"],
                        extra["items_looted"],
                        extra["commendation"],
                        extra["crafted_exotics"],
                    ),
                )
                t0_id = int(snap_cur.lastrowid)

                # 2. 建立 community_reports 申訴單
                rep_cur = await db.execute(
                    """
                    INSERT INTO community_reports (
                        target_username, platform, profile_id, category,
                        evidence_urls, description, reporter_note,
                        reporter_ip_hash, status, admin_note, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?)
                    """,
                    (
                        player.username,
                        platform_str,
                        player.profile_id,
                        category,
                        urls_json,
                        description,
                        reporter_note,
                        reporter_ip_hash,
                        now_iso,
                    ),
                )
                report_id = int(rep_cur.lastrowid)

                # 3. 新建或原地升級 SILENT_OBSERVE -> APPEAL_WATCH
                upgraded = False
                if upgrade_silent_target_id is not None:
                    upd_cur = await db.execute(
                        """
                        UPDATE monitored_targets
                        SET prior_t0_snapshot_id = t0_snapshot_id,
                            t0_snapshot_id = ?,
                            last_snapshot_id = ?,
                            mode = 'APPEAL_WATCH',
                            status = 'ACTIVE',
                            linked_report_id = ?,
                            discord_user_id = ?,
                            username = ?,
                            target_min_hours = ?,
                            target_min_days = ?,
                            target_distinct_active_days = 5,
                            active_days_count = 0,
                            extended_count = 0,
                            last_delta_json = '{}',
                            traffic_light = 'PENDING',
                            consecutive_errors = 0,
                            review_notified_at = NULL,
                            next_poll_at = ?,
                            updated_at = ?
                        WHERE target_id = ?
                          AND mode = 'SILENT_OBSERVE'
                          AND status IN ('ACTIVE', 'READY_FOR_REVIEW', 'NEEDS_REVIEW', 'PAUSED')
                        """,
                        (
                            t0_id,
                            t0_id,
                            report_id,
                            str(discord_user_id),
                            player.username,
                            rand_h,
                            rand_d,
                            next_poll_iso,
                            now_iso,
                            int(upgrade_silent_target_id),
                        ),
                    )
                    if upd_cur.rowcount and upd_cur.rowcount > 0:
                        upgraded = True
                        target_id = int(upgrade_silent_target_id)

                if not upgraded:
                    tgt_cur = await db.execute(
                        """
                        INSERT INTO monitored_targets (
                            profile_id, platform, username, mode, status,
                            t0_snapshot_id, prior_t0_snapshot_id, last_snapshot_id,
                            linked_report_id, discord_user_id,
                            target_min_hours, target_min_days, target_distinct_active_days,
                            active_days_count, extended_count, last_delta_json, traffic_light,
                            consecutive_errors, last_polled_at, next_poll_at, review_notified_at,
                            approved_at, approved_by, rejected_at, cooldown_until,
                            enrolled_by, admin_note, created_at, updated_at
                        ) VALUES (
                            ?, ?, ?, 'APPEAL_WATCH', 'ACTIVE',
                            ?, NULL, ?,
                            ?, ?,
                            ?, ?, 5,
                            0, 0, '{}', 'PENDING',
                            0, NULL, ?, NULL,
                            NULL, '', NULL, NULL,
                            'self_appeal', '', ?, ?
                        )
                        """,
                        (
                            player.profile_id,
                            platform_str,
                            player.username,
                            t0_id,
                            t0_id,
                            report_id,
                            str(discord_user_id),
                            rand_h,
                            rand_d,
                            next_poll_iso,
                            now_iso,
                            now_iso,
                        ),
                    )
                    target_id = int(tgt_cur.lastrowid)

                await db.commit()
            except Exception:
                await db.rollback()
                raise

        created_rep = await self.get_community_report(report_id)
        return {
            "report": created_rep,
            "report_id": report_id,
            "target_id": target_id,
            "t0_snapshot_id": t0_id,
            "upgraded_from_silent": upgraded,
        }




