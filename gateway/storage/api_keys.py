import aiosqlite
import secrets
import hashlib

from pathlib import Path

from dataclasses import dataclass

@dataclass(frozen=True)
class APIKeyPrincipal:
    id: int
    name: str
    is_admin: bool

class SQLiteAPIKeyStore:

    def __init__(self, path: str | Path):
        self.db_path = Path(path)

    async def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS api_keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    key_hash TEXT NOT NULL UNIQUE,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    is_admin INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                    CHECK (is_active IN (0, 1)),
                    CHECK (is_admin IN (0, 1))
                );
                """
            )
            await db.commit()

    async def create_key(
        self,
        name: str,
        is_admin: bool = False,
    ) -> str:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be valid")
            
        async with aiosqlite.connect(self.db_path) as db:
            raw_key = "gw" + secrets.token_urlsafe(32)
            key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

            await db.execute(
                "INSERT INTO api_keys (name, key_hash, is_admin) VALUES(?, ?, ?)",
                (name, key_hash, int(is_admin)),
            )
            await db.commit()
            return raw_key

    async def authenticate(
        self,
        raw_key: str,
    ) -> APIKeyPrincipal | None:
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with await db.execute(
                "SELECT id, name, is_active, is_admin FROM api_keys where key_hash = ?",
                (key_hash,),
                ) as cursor:

                row = await cursor.fetchone()

                if row is None:
                    return None
                if row["is_active"] == 0:
                    return None
                return APIKeyPrincipal(
                        id=row["id"],
                        name=row["name"],
                        is_admin=bool(row["is_admin"])
                        )

    async def deactivate_key(
        self,
        key_id: int,
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE api_keys SET is_active = 0 WHERE id = ?",
                (key_id,)
                )
            await db.commit()

    async def key_exists(self, key_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM api_keys WHERE id = ?",
                (key_id,),
            ) as cursor:
                row = await cursor.fetchone()

        return row is not None
