"""Integration tests against a *real local Redis server*.

Contract expected from gateway.redis_rate_limit.RedisSlidingWindow:
  __init__(redis: Redis, limit: int, window_seconds: int, key_prefix: str = ...)
  async allow_request(identity: str) -> bool

Run: uv run python -m pytest tests/test_redis_rate_limit.py -v
Requires Redis listening at REDIS_URL (default redis://127.0.0.1:6379/0).
"""

import asyncio
import os
import uuid
from contextlib import asynccontextmanager

from redis.asyncio import Redis

from gateway.redis_rate_limit import RedisSlidingWindow


@asynccontextmanager
async def isolated_limiter(*, limit: int = 20, window_seconds: int = 60):
    prefix = f"test:gateway:rl:{uuid.uuid4().hex}:"
    url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    async with Redis.from_url(url, decode_responses=True) as client:
        await client.ping()
        limiter = RedisSlidingWindow(
            redis=client,
            limit=limit,
            window_seconds=window_seconds,
            key_prefix=prefix,
        )
        try:
            yield limiter
        finally:
            async for key in client.scan_iter(match=f"{prefix}*"):
                await client.delete(key)


def test_first_twenty_allowed_twenty_first_rejected():
    async def scenario():
        async with isolated_limiter(limit=20) as limiter:
            results = [await limiter.allow_request("client-a") for _ in range(21)]
            assert results == [True] * 20 + [False]

    asyncio.run(scenario())


def test_limits_are_independent_per_identity():
    async def scenario():
        async with isolated_limiter(limit=2) as limiter:
            assert await limiter.allow_request("client-a") is True
            assert await limiter.allow_request("client-a") is True
            assert await limiter.allow_request("client-a") is False
            assert await limiter.allow_request("client-b") is True
            assert await limiter.allow_request("client-b") is True
            assert await limiter.allow_request("client-b") is False

    asyncio.run(scenario())


def test_concurrent_requests_cannot_exceed_limit():
    async def scenario():
        async with isolated_limiter(limit=20) as limiter:
            results = await asyncio.gather(
                *(limiter.allow_request("client-a") for _ in range(40))
            )
            assert sum(results) == 20
            assert len(results) - sum(results) == 20

    asyncio.run(scenario())


def test_window_recovers_after_time_passes():
    async def scenario():
        async with isolated_limiter(limit=1, window_seconds=1) as limiter:
            assert await limiter.allow_request("client-a") is True
            assert await limiter.allow_request("client-a") is False
            await asyncio.sleep(1.15)
            assert await limiter.allow_request("client-a") is True

    asyncio.run(scenario())


def test_configuration_validation():
    async def scenario():
        async with Redis.from_url(
            os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"),
            decode_responses=True,
        ) as client:
            for limit, window in [(0, 60), (20, 0), (-1, 60), (True, 60), (20, True)]:
                try:
                    RedisSlidingWindow(redis=client, limit=limit, window_seconds=window)
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"Expected ValueError: limit={limit}, window={window}")

    asyncio.run(scenario())
