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

