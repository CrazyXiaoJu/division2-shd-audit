"""
SQLite 快取與資料持久化模組（基於 aiosqlite）
管理 Ubi Session、玩家戰績快取、歷史快照與更名追蹤紀錄
"""

import json
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Tuple
import aiosqlite

from src.models import PlayerStats, Platform
from src.config import CACHE_DB_PATH, get_cache_ttl_minutes


class CacheDB:
    """以 SQLite 管理 session、戰績快取、歷史快照與更名紀錄之資料庫控制器"""

    def __init__(self, db_path: str = CACHE_DB_PATH):
        self.db_path = db_path
        self._wal_configured = False

    async def init_db(self) -> None:
        """初始化資料庫綱要、啟用 SQLite WAL 模式並建立資料表"""
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            if not self._wal_configured:
                await db.execute("PRAGMA journal_mode=WAL;")
                await db.execute("PRAGMA synchronous=NORMAL;")
                await db.execute("PRAGMA temp_store=MEMORY;")
                await db.execute("PRAGMA busy_timeout=5000;")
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

            # 3. player_snapshots: 歷史戰績快照（比對數據暴衝）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS player_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    shd_level INTEGER,
                    total_playtime_hours REAL,
                    npc_kills INTEGER,
                    pvp_kills INTEGER,
                    stats_json TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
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

            # 既有資料庫平滑補欄位（向後相容）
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
        async with aiosqlite.connect(self.db_path) as db:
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
        async with aiosqlite.connect(self.db_path) as db:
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

        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            async with db.execute("SELECT COUNT(*) FROM player_cache") as cursor:
                row = await cursor.fetchone()
                return int(row[0]) if row else 0

    async def set_cached_player(self, player: PlayerStats) -> None:
        """寫入玩家查詢快取，並同步寫入歷史快照與更名紀錄"""
        await self.init_db()
        now_utc = datetime.now(timezone.utc)
        now_str = now_utc.isoformat()
        platform_str = player.platform.value if isinstance(player.platform, Platform) else str(player.platform)
        stats_json = player.model_dump_json()

        async with aiosqlite.connect(self.db_path) as db:
            # 寫入快取表
            await db.execute("""
                INSERT OR REPLACE INTO player_cache 
                (profile_id, username_lower, platform, stats_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
            """, (player.profile_id, player.username.lower(), platform_str, stats_json, now_str))

            # 寫入歷史快照
            await db.execute("""
                INSERT INTO player_snapshots 
                (profile_id, username, platform, shd_level, total_playtime_hours, npc_kills, pvp_kills, stats_json, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                player.profile_id,
                player.username,
                platform_str,
                player.shd_level,
                player.total_playtime_hours,
                player.npc_kills,
                player.pvp_kills,
                stats_json,
                now_str
            ))

            # 寫入或更新更名紀錄
            await db.execute("""
                INSERT INTO nickname_history (profile_id, username, platform, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, username, platform) DO UPDATE SET
                    last_seen = excluded.last_seen
            """, (player.profile_id, player.username, platform_str, now_str, now_str))

            await db.commit()

    # ==========================================
    # 3. 曾用名歷史追蹤
    # ==========================================
    async def get_nickname_history(self, profile_id: str) -> List[str]:
        """獲取特定 profile_id 的所有歷史暱稱清單（按時間遞減排序）"""
        await self.init_db()
        async with aiosqlite.connect(self.db_path) as db:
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
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("""
                SELECT username, shd_level, total_playtime_hours, npc_kills, pvp_kills, recorded_at
                FROM player_snapshots
                WHERE profile_id = ?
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
        async with aiosqlite.connect(self.db_path) as db:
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
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT OR REPLACE INTO circuit_breaker (target, locked_until, reason)
                VALUES (?, ?, ?)
            """, (target, locked_until.isoformat(), reason))
            await db.commit()

    async def clear_circuit_breaker(self, target: str) -> None:
        """手動解除熔斷狀態"""
        await self.init_db()
        async with aiosqlite.connect(self.db_path) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
                return self._row_to_report_dict(row) if row else None

    async def list_community_reports(self, status: Optional[str] = None, limit: int = 200) -> List[dict]:
        """列出社群舉報佇列（可依狀態篩選）"""
        await self.init_db()
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
                return [self._row_to_report_dict(r) for r in rows]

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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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

    async def update_community_report_triage(
        self,
        report_id: int,
        triage_note: str,
        triage_by: str,
    ) -> Optional[dict]:
        """更新待審舉報之初審內部備註與初審簽署人"""
        await self.init_db()
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            await db.execute(
                """
                UPDATE community_reports
                SET triage_note = ?, triage_by = ?
                WHERE id = ?
                """,
                (triage_note.strip(), triage_by.strip(), report_id),
            )
            await db.commit()
        return await self.get_community_report(report_id)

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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
            async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
            async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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

        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            await db.execute(
                "UPDATE admin_keys SET last_used_at = ? WHERE id = ?",
                (now_iso, key_id),
            )
            await db.commit()

    async def list_admin_keys(self) -> List[dict]:
        """列出所有已發放之專屬金鑰（不回傳雜湊與明文）"""
        await self.init_db()
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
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
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            cursor = await db.execute(
                "UPDATE admin_keys SET is_active = 0 WHERE id = ?",
                (key_id,),
            )
            await db.commit()
            return cursor.rowcount > 0

