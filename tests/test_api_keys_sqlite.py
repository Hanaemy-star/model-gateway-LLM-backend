"""Production SQLite API-key storage acceptance tests.

Contract gateway/storage/api_keys.py:
  APIKeyPrincipal: frozen dataclass with id:int, name:str, is_admin:bool
  SQLiteAPIKeyStore(path)
  await .initialize()
  await .create_key(name: str, is_admin: bool = False) -> str
  await .authenticate(raw_key: str) -> APIKeyPrincipal | None
  await .deactivate_key(key_id: int) -> None

Run: uv run python -m pytest tests/test_api_keys_sqlite.py -v
"""

import asyncio
import hashlib
import sqlite3

import pytest

from gateway.storage.api_keys import SQLiteAPIKeyStore


def test_create_key_authenticate_and_persist(tmp_path):
    db_path = tmp_path / "state" / "gateway.sqlite"

    async def scenario():
        store = SQLiteAPIKeyStore(db_path)
        await store.initialize()
        raw_key = await store.create_key("first-client")
        assert isinstance(raw_key, str)
        assert len(raw_key) >= 32
        principal = await store.authenticate(raw_key)
        assert principal is not None
        assert isinstance(principal.id, int)
        assert principal.name == "first-client"
        assert principal.is_admin is False

        # A fresh store instance must still find keys in the same DB file.
        reopened_store = SQLiteAPIKeyStore(db_path)
        await reopened_store.initialize()
        assert await reopened_store.authenticate(raw_key) == principal

    asyncio.run(scenario())
    assert db_path.is_file()


def test_raw_key_is_not_stored_in_sqlite(tmp_path):
    db_path = tmp_path / "gateway.sqlite"

    async def scenario():
        store = SQLiteAPIKeyStore(db_path)
        await store.initialize()
        return await store.create_key("client-A")

    raw_key = asyncio.run(scenario())
    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            "SELECT key_hash FROM api_keys WHERE name = ?", ("client-A",)
        ).fetchone()
    assert row is not None
    stored_hash = row[0]
    assert stored_hash != raw_key
    assert stored_hash == hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def test_distinct_clients_get_distinct_keys_and_ids(tmp_path):
    async def scenario():
        store = SQLiteAPIKeyStore(tmp_path / "gateway.sqlite")
        await store.initialize()
        key_a = await store.create_key("client-A")
        key_b = await store.create_key("client-B")
        assert key_a != key_b
        a = await store.authenticate(key_a)
        b = await store.authenticate(key_b)
        assert a is not None and b is not None
        assert a.id != b.id
        assert a.name == "client-A"
        assert b.name == "client-B"

    asyncio.run(scenario())


def test_unknown_key_and_empty_key_are_rejected(tmp_path):
    async def scenario():
        store = SQLiteAPIKeyStore(tmp_path / "gateway.sqlite")
        await store.initialize()
        assert await store.authenticate("does-not-exist") is None
        assert await store.authenticate("") is None

    asyncio.run(scenario())


def test_deactivated_key_is_rejected(tmp_path):
    async def scenario():
        store = SQLiteAPIKeyStore(tmp_path / "gateway.sqlite")
        await store.initialize()
        raw_key = await store.create_key("to-revoke")
        principal = await store.authenticate(raw_key)
        assert principal is not None
        await store.deactivate_key(principal.id)
        assert await store.authenticate(raw_key) is None

    asyncio.run(scenario())


def test_admin_flag_is_recorded(tmp_path):
    async def scenario():
        store = SQLiteAPIKeyStore(tmp_path / "gateway.sqlite")
        await store.initialize()
        raw_key = await store.create_key("admin", is_admin=True)
        principal = await store.authenticate(raw_key)
        assert principal is not None
        assert principal.is_admin is True

    asyncio.run(scenario())


def test_blank_name_is_not_accepted(tmp_path):
    async def scenario():
        store = SQLiteAPIKeyStore(tmp_path / "gateway.sqlite")
        await store.initialize()
        with pytest.raises(ValueError):
            await store.create_key("   ")

    asyncio.run(scenario())
