"""FastAPI E2E tests for Bearer authentication, tenant rate limiting and cache.

Requires the same Redis server as the running application's lifespan.
Contract: app.state.auth_store stores SQLiteAPIKeyStore instance.
Run: uv run python -m pytest tests/test_auth_integration.py -v
"""

import asyncio
import uuid

from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from gateway.cache import InMemoryTTLCache
from gateway.main import app
from gateway.storage.api_keys import SQLiteAPIKeyStore


REQUEST = {
    "model": "qwen-auto",
    "messages": [{"role": "user", "content": "Count to four"}],
    "stream": False,
    "temperature": 0,
}


class FakeRouter:
    def __init__(self):
        self.calls = 0

    async def generate(self, payload):
        self.calls += 1
        return {"id": f"reply-{self.calls}", "model": payload["model"], "choices": []}


class AllowQuota:
    """The real quota database has separate integration tests."""

    async def reserve(self, key_id: int, tokens: int) -> str:
        return str(uuid.uuid4())

    async def settle(self, reservation_id: str, actual_tokens: int) -> bool:
        return True


class RecordingLimiter:
    def __init__(self):
        self.identities = []

    async def allow_request(self, identity: str) -> bool:
        self.identities.append(identity)
        return True


class BrokenLimiter:
    async def allow_request(self, identity: str) -> bool:
        raise RedisConnectionError("Redis unavailable")


def setup_app(tmp_path):
    store = SQLiteAPIKeyStore(tmp_path / "test-auth.sqlite")
    asyncio.run(store.initialize())
    router = FakeRouter()
    limiter = RecordingLimiter()
    app.state.auth_store = store
    app.state.quota_store = AllowQuota()
    app.state.routers["qwen-auto"] = router
    app.state.rate_limiter = limiter
    app.state.cache = InMemoryTTLCache(ttl_seconds=60, max_entries=100)
    return store, router, limiter


def test_missing_or_invalid_bearer_returns_401_before_router_and_limiter(tmp_path):
    with TestClient(app) as client:
        store, router, limiter = setup_app(tmp_path)
        assert client.post("/v1/chat/completions", json=REQUEST).status_code == 401
        assert (
            client.post(
                "/v1/chat/completions",
                headers={"Authorization": "Bearer invalid-key"},
                json=REQUEST,
            ).status_code
            == 401
        )
        assert router.calls == 0
        assert limiter.identities == []


def test_valid_key_succeeds_and_deactivated_key_fails(tmp_path):
    with TestClient(app) as client:
        store, router, limiter = setup_app(tmp_path)
        raw_key = asyncio.run(store.create_key("client-A"))
        principal = asyncio.run(store.authenticate(raw_key))
        assert principal is not None
        headers = {"Authorization": f"Bearer {raw_key}"}

        ok = client.post("/v1/chat/completions", json=REQUEST, headers=headers)
        assert ok.status_code == 200
        assert router.calls == 1
        assert limiter.identities == [str(principal.id)]

        asyncio.run(store.deactivate_key(principal.id))
        revoked = client.post("/v1/chat/completions", json=REQUEST, headers=headers)
        assert revoked.status_code == 401
        assert router.calls == 1
        assert limiter.identities == [str(principal.id)]


def test_two_clients_use_distinct_rate_limit_identities_and_cache_namespaces(tmp_path):
    with TestClient(app) as client:
        store, router, limiter = setup_app(tmp_path)
        key_a = asyncio.run(store.create_key("client-A"))
        key_b = asyncio.run(store.create_key("client-B"))
        id_a = str(asyncio.run(store.authenticate(key_a)).id)
        id_b = str(asyncio.run(store.authenticate(key_b)).id)

        result_a1 = client.post(
            "/v1/chat/completions",
            json=REQUEST,
            headers={"Authorization": f"Bearer {key_a}"},
        )
        result_b1 = client.post(
            "/v1/chat/completions",
            json=REQUEST,
            headers={"Authorization": f"Bearer {key_b}"},
        )
        result_a2 = client.post(
            "/v1/chat/completions",
            json=REQUEST,
            headers={"Authorization": f"Bearer {key_a}"},
        )

        assert [x.status_code for x in (result_a1, result_b1, result_a2)] == [200, 200, 200]
        assert router.calls == 2  # A1 and B1 MISS; A2 HIT
        assert result_a1.json()["id"] == result_a2.json()["id"]
        assert result_a1.json()["id"] != result_b1.json()["id"]
        assert limiter.identities == [id_a, id_b, id_a]


def test_redis_failure_returns_503_not_500(tmp_path):
    with TestClient(app) as client:
        store, router, _ = setup_app(tmp_path)
        key = asyncio.run(store.create_key("client"))
        app.state.rate_limiter = BrokenLimiter()
        response = client.post(
            "/v1/chat/completions",
            json=REQUEST,
            headers={"Authorization": f"Bearer {key}"},
        )
        assert response.status_code == 503
        assert router.calls == 0
