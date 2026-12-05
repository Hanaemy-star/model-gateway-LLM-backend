import aiosqlite
import hashlib
import uuid

from dataclasses import dataclass

from pathlib import Path

@dataclass(frozen=True)
class QuotaSnapshot:
    key_id: int
    token_limit: int
    tokens_used: int
    tokens_reserved: int

class SQLiteQuotaStore:

    def __init__(
        self,
        path: str | Path,
    ):
        self.db_path = Path(path)

    async def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS quotas (
                key_id INTEGER PRIMARY KEY,
                token_limit INTEGER NOT NULL,
                tokens_used INTEGER NOT NULL DEFAULT 0,
                tokens_reserved INTEGER NOT NULL DEFAULT 0,

                FOREIGN KEY (key_id)
                REFERENCES api_keys(id),

                CHECK (token_limit >= 0),
                CHECK (tokens_used >= 0),
                CHECK (tokens_reserved >= 0)
                );
                """
                )
            await db.commit()

            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS quota_reservations (
                reservation_id TEXT PRIMARY KEY,
                key_id INTEGER NOT NULL,
                reserved_tokens INTEGER NOT NULL,
                actual_tokens INTEGER,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (key_id)
                REFERENCES api_keys(id),

                CHECK (reserved_tokens > 0),
                CHECK (actual_tokens IS NULL OR actual_tokens >= 0),
                CHECK (status IN ('pending', 'settled', 'released'))
                );
                """
                )
            await db.commit()
            
    async def set_limit(
        self,
        key_id: int,
        token_limit: int,
    ) -> None:
        if isinstance(key_id, bool) or not isinstance(key_id, int) or key_id <= 0:
            raise ValueError("key_id must be a positive integer")

        if isinstance(token_limit, bool) or not isinstance(token_limit, int) or token_limit < 0:
            raise ValueError("token_limit must be a non-negative integer")

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO quotas (key_id, token_limit) VALUES(?, ?)
                ON CONFLICT(key_id) DO UPDATE SET
                    token_limit = excluded.token_limit
                """,
                (key_id, token_limit)
                )
            await db.commit()
            
    async def get_snapshot(
        self,
        key_id: int,
    ) -> QuotaSnapshot | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT token_limit, tokens_used, tokens_reserved FROM quotas
                    WHERE key_id = ?
                """,
                (key_id,)
                ) as cursor:

                    row = await cursor.fetchone()

            if row is None:
                return None

            return QuotaSnapshot(
                        key_id=key_id,
                        token_limit=row["token_limit"],
                        tokens_used=row["tokens_used"],
                        tokens_reserved=row["tokens_reserved"],
                        )

    async def reserve(
        self,
        key_id: int,
        tokens: int,
    ) -> str | None:
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens <= 0:
            raise ValueError("tokens must be a positive integer")
            
        async with aiosqlite.connect(self.db_path, timeout=30.0, isolation_level=None) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT token_limit, tokens_used, tokens_reserved FROM quotas WHERE key_id = ?",
                    (key_id,),
                    ) as cursor:
                    row = await cursor.fetchone()

                if row is None:
                    await db.execute("ROLLBACK")
                    return None

                async with db.execute(
                    """
                    UPDATE quotas
                    SET tokens_reserved = tokens_reserved + ?
                    WHERE key_id = ?
                      AND token_limit - tokens_used - tokens_reserved >= ?
                      AND EXISTS (
                          SELECT 1 FROM api_keys WHERE id = ? AND is_active = 1
                      );
                    """,
                    (tokens, key_id, tokens, key_id),
                    ) as update_cursor:
                        if update_cursor.rowcount == 0:
                            await db.execute("ROLLBACK")
                            return None

                reservation_id = str(uuid.uuid4())
                await db.execute(
                    """
                    INSERT INTO quota_reservations (reservation_id, key_id, reserved_tokens, status)
                    VALUES (?, ?, ?, 'pending')
                    """,
                    (reservation_id, key_id, tokens),
                    )
                await db.execute("COMMIT")

                return reservation_id 
            except Exception:
                await db.execute("ROLLBACK")
                raise

    async def settle(
        self,
        reservation_id: str,
        actual_tokens: int,
    ) -> bool:
        if isinstance(actual_tokens, bool) or not isinstance(actual_tokens, int) or actual_tokens < 0:
            raise ValueError("actual_tokens must be a non-negative integer")

        async with aiosqlite.connect(self.db_path, timeout=30.0, isolation_level=None) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    """
                    UPDATE quota_reservations
                    SET status = 'settled', actual_tokens = ?
                    WHERE reservation_id = ? AND status = 'pending'
                    RETURNING key_id, reserved_tokens
                    """,
                    (actual_tokens, reservation_id),
                ) as cursor:
                    row = await cursor.fetchone()

                if row is None:
                    await db.execute("ROLLBACK")
                    return False

                await db.execute(
                    """
                    UPDATE quotas
                    SET tokens_reserved = tokens_reserved - ?,
                        tokens_used = tokens_used + ?
                    WHERE key_id = ?
                    """,
                    (row["reserved_tokens"], actual_tokens, row["key_id"]),
                )
                await db.execute("COMMIT")
                return True
            except Exception:
                await db.execute("ROLLBACK")
                raise
    
    async def release(
        self,
        reservation_id: str,
    ) -> bool:
        async with aiosqlite.connect(self.db_path, timeout=30.0, isolation_level=None) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    """
                    UPDATE quota_reservations
                    SET status = 'released'
                    WHERE reservation_id = ? AND status = 'pending'
                    RETURNING key_id, reserved_tokens
                    """,
                    (reservation_id,),
                ) as cursor:
                    row = await cursor.fetchone()

                if row is None:
                    await db.execute("ROLLBACK")
                    return False

                await db.execute(
                    """
                    UPDATE quotas
                    SET tokens_reserved = tokens_reserved - ?
                    WHERE key_id = ?
                    """,
                    (row["reserved_tokens"], row["key_id"]),
                )
                await db.execute("COMMIT")
                return True
            except Exception:
                await db.execute("ROLLBACK")
                raise
