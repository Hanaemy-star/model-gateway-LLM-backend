"""Acceptance tests for gateway.storage.quota.SQLiteQuotaStore.

This test suite uses a real temporary SQLite database, not an in-memory mock.
It does NOT require Redis, FastAPI or Ollama.

Expected public interface:
  SQLiteQuotaStore(path)
  await initialize()
  await set_limit(key_id: int, token_limit: int) -> None
  await get_snapshot(key_id: int) -> QuotaSnapshot | None
  await reserve(key_id: int, tokens: int) -> str | None
  await settle(reservation_id: str, actual_tokens: int) -> bool
  await release(reservation_id: str) -> bool

  QuotaSnapshot.key_id / .token_limit / .tokens_used / .tokens_reserved
"""

import asyncio

import pytest

from gateway.storage.api_keys import SQLiteAPIKeyStore
from gateway.storage.quota import SQLiteQuotaStore


async def make_stores(tmp_path):
    path = tmp_path / "state" / "gateway.sqlite"
    keys = SQLiteAPIKeyStore(path)
    await keys.initialize()
    quota = SQLiteQuotaStore(path)
    await quota.initialize()
    return keys, quota, path


async def add_client(keys, name="client"):
    raw_key = await keys.create_key(name)
    principal = await keys.authenticate(raw_key)
    assert principal is not None
    return principal.id


def test_quota_reserve_settle_and_persist(tmp_path):
    async def scenario():
        keys, quota, path = await make_stores(tmp_path)
        client_id = await add_client(keys)
        assert await quota.get_snapshot(client_id) is None
        assert await quota.reserve(client_id, 1) is None  # deny by default
        await quota.set_limit(client_id, 100)

        reservation_id = await quota.reserve(client_id, 70)
        assert isinstance(reservation_id, str) and reservation_id
        snapshot = await quota.get_snapshot(client_id)
        assert (
            snapshot.key_id,
            snapshot.token_limit,
            snapshot.tokens_used,
            snapshot.tokens_reserved,
        ) == (
            client_id,
            100,
            0,
            70,
        )

        assert await quota.settle(reservation_id, 45) is True
        snapshot = await quota.get_snapshot(client_id)
        assert (snapshot.token_limit, snapshot.tokens_used, snapshot.tokens_reserved) == (
            100,
            45,
            0,
        )

        reopened = SQLiteQuotaStore(path)
        await reopened.initialize()
        persisted = await reopened.get_snapshot(client_id)
        assert (persisted.token_limit, persisted.tokens_used, persisted.tokens_reserved) == (
            100,
            45,
            0,
        )

    asyncio.run(scenario())


def test_reservation_prevents_overspending_and_release_restores_budget(tmp_path):
    async def scenario():
        keys, quota, _ = await make_stores(tmp_path)
        client_id = await add_client(keys)
        await quota.set_limit(client_id, 100)

        first_id = await quota.reserve(client_id, 80)
        assert first_id is not None
        assert await quota.reserve(client_id, 21) is None
        assert await quota.release(first_id) is True
        assert await quota.release(first_id) is False  # idempotent
        second_id = await quota.reserve(client_id, 100)
        assert second_id is not None
        assert await quota.reserve(client_id, 1) is None
        assert await quota.release(second_id) is True
        snapshot = await quota.get_snapshot(client_id)
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (0, 0)

    asyncio.run(scenario())


def test_concurrent_reservations_cannot_exceed_budget(tmp_path):
    async def scenario():
        keys, quota, _ = await make_stores(tmp_path)
        client_id = await add_client(keys)
        await quota.set_limit(client_id, 100)

        ids = await asyncio.gather(*(quota.reserve(client_id, 30) for _ in range(8)))
        accepted = [item for item in ids if item is not None]
        assert len(accepted) == 3
        assert len(set(accepted)) == 3
        snapshot = await quota.get_snapshot(client_id)
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (0, 90)

    asyncio.run(scenario())


def test_keys_have_independent_budgets(tmp_path):
    async def scenario():
        keys, quota, _ = await make_stores(tmp_path)
        client_a = await add_client(keys, "alice")
        client_b = await add_client(keys, "bob")
        await quota.set_limit(client_a, 50)
        await quota.set_limit(client_b, 50)
        reserve_a = await quota.reserve(client_a, 50)
        reserve_b = await quota.reserve(client_b, 50)
        assert reserve_a is not None and reserve_b is not None
        assert await quota.reserve(client_a, 1) is None
        assert await quota.reserve(client_b, 1) is None

    asyncio.run(scenario())


def test_set_limit_preserves_spent_tokens_and_can_block_new_requests(tmp_path):
    async def scenario():
        keys, quota, _ = await make_stores(tmp_path)
        client_id = await add_client(keys)
        await quota.set_limit(client_id, 100)
        reservation = await quota.reserve(client_id, 70)
        assert reservation is not None
        assert await quota.settle(reservation, 50) is True

        await quota.set_limit(client_id, 40)
        assert await quota.reserve(client_id, 1) is None
        snapshot = await quota.get_snapshot(client_id)
        assert (snapshot.token_limit, snapshot.tokens_used, snapshot.tokens_reserved) == (40, 50, 0)

        await quota.set_limit(client_id, 65)
        new_reservation = await quota.reserve(client_id, 15)
        assert new_reservation is not None
        assert await quota.reserve(client_id, 1) is None

    asyncio.run(scenario())


def test_settle_and_release_are_idempotent_and_overage_is_accounted(tmp_path):
    async def scenario():
        keys, quota, _ = await make_stores(tmp_path)
        client_id = await add_client(keys)
        await quota.set_limit(client_id, 50)
        reservation = await quota.reserve(client_id, 40)
        assert reservation is not None

        # An underestimated prompt cost must be charged, not silently discarded.
        assert await quota.settle(reservation, 55) is True
        assert await quota.settle(reservation, 55) is False
        assert await quota.release(reservation) is False
        snapshot = await quota.get_snapshot(client_id)
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (55, 0)
        assert await quota.reserve(client_id, 1) is None

    asyncio.run(scenario())


def test_revoked_client_cannot_reserve_new_tokens(tmp_path):
    async def scenario():
        keys, quota, _ = await make_stores(tmp_path)
        client_id = await add_client(keys)
        await quota.set_limit(client_id, 100)
        await keys.deactivate_key(client_id)
        assert await quota.reserve(client_id, 10) is None

    asyncio.run(scenario())


def test_invalid_token_amounts_are_rejected(tmp_path):
    async def scenario():
        keys, quota, _ = await make_stores(tmp_path)
        client_id = await add_client(keys)
        for invalid_limit in (-1, 1.5, True):
            with pytest.raises(ValueError):
                await quota.set_limit(client_id, invalid_limit)
        await quota.set_limit(client_id, 10)
        for invalid_request in (0, -1, 1.5, True):
            with pytest.raises(ValueError):
                await quota.reserve(client_id, invalid_request)
        reservation = await quota.reserve(client_id, 10)
        for invalid_usage in (-1, 1.5, True):
            with pytest.raises(ValueError):
                await quota.settle(reservation, invalid_usage)
        assert await quota.release(reservation) is True

    asyncio.run(scenario())
