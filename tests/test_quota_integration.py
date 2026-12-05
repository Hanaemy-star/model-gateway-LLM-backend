"""HTTP integration tests: per-client SQLite quota wired to FastAPI.

Requires the same Redis server as gateway.main.lifespan; real LLM calls are replaced.
Expected interface: app.state.quota_store -> SQLiteQuotaStore; auth_store, routers,
rate_limiter and cache are existing app.state dependencies.

Run: uv run python -m pytest tests/test_quota_integration.py -v
"""

import asyncio

import httpx
from fastapi.testclient import TestClient

from gateway.cache import InMemoryTTLCache
from gateway.main import app
from gateway.storage.api_keys import SQLiteAPIKeyStore
from gateway.storage.quota import SQLiteQuotaStore


REQUEST = {
    "model": "qwen-auto",
    "messages": [{"role": "user", "content": "Count to four"}],
    "temperature": 0,
    "stream": False,
    "max_tokens": 8,
}


class FakeRouter:
    def __init__(self, usage=10, failure=None):
        self.calls = 0
        self.payloads = []
        self.usage = usage
        self.failure = failure

    async def generate(self, payload):
        self.calls += 1
        self.payloads.append(payload)
        if self.failure is not None:
            raise self.failure
        response = {
            "id": f"reply-{self.calls}",
            "model": "qwen2.5:0.5b",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "1, 2, 3, 4"}}
            ],
        }
        if self.usage is not None:
            response["usage"] = {
                "prompt_tokens": 6,
                "completion_tokens": max(0, self.usage - 6),
                "total_tokens": self.usage,
            }
        return response


class AllowLimiter:
    def __init__(self):
        self.calls = 0

    async def allow_request(self, identity: str) -> bool:
        self.calls += 1
        return True


def configure(tmp_path, router=None):
    db_path = tmp_path / "gateway-test.sqlite"
    keys = SQLiteAPIKeyStore(db_path)
    quota = SQLiteQuotaStore(db_path)
    asyncio.run(keys.initialize())
    asyncio.run(quota.initialize())
    key = asyncio.run(keys.create_key("integration-client"))
    principal = asyncio.run(keys.authenticate(key))
    assert principal is not None

    router = router or FakeRouter()
    limiter = AllowLimiter()
    app.state.auth_store = keys
    app.state.quota_store = quota
    app.state.rate_limiter = limiter
    app.state.cache = InMemoryTTLCache(ttl_seconds=60, max_entries=100)
    app.state.routers["qwen-auto"] = router
    return {
        "client_id": principal.id,
        "headers": {"Authorization": f"Bearer {key}"},
        "quota": quota,
        "router": router,
        "limiter": limiter,
    }


def test_without_quota_is_429_and_does_not_call_backend(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path)
        response = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert response.status_code == 429
        assert ctx["router"].calls == 0
        assert asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"])) is None


def test_successful_request_settles_real_usage_and_clears_reservation(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path)
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10_000))
        response = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert response.status_code == 200
        assert ctx["router"].calls == 1
        assert ctx["router"].payloads[0]["max_tokens"] == 8
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert snapshot.tokens_used == 10
        assert snapshot.tokens_reserved == 0


def test_cache_hit_does_not_charge_quota_again(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path)
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10_000))
        first = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert first.status_code == 200
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10))
        second = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert second.status_code == 200
        assert first.json() == second.json()
        assert ctx["router"].calls == 1
        assert ctx["limiter"].calls == 2  # cache HIT still counts against request rate
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (10, 0)


def test_insufficient_quota_prevents_generation(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path)
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 1))
        response = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert response.status_code == 429
        assert ctx["router"].calls == 0
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (0, 0)


def test_missing_usage_is_charged_conservatively_and_never_leaves_pending_reservation(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path, FakeRouter(usage=None))
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10_000))
        response = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert response.status_code == 200
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert snapshot.tokens_used >= REQUEST["max_tokens"]
        assert snapshot.tokens_reserved == 0


def test_upstream_timeout_is_accounted_conservatively_and_returns_504(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path, FakeRouter(failure=httpx.ReadTimeout("upstream timeout")))
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10_000))
        response = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert response.status_code == 504
        assert ctx["router"].calls == 1
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert snapshot.tokens_used >= REQUEST["max_tokens"]
        assert snapshot.tokens_reserved == 0


def test_actual_usage_larger_than_reservation_is_not_discarded(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path, FakeRouter(usage=20_000))
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10_000))
        response = client.post("/v1/chat/completions", json=REQUEST, headers=ctx["headers"])
        assert response.status_code == 200
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (20_000, 0)


def test_omitted_max_tokens_gets_safe_default_before_backend(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path)
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10_000))
        request = {key: value for key, value in REQUEST.items() if key != "max_tokens"}
        response = client.post("/v1/chat/completions", json=request, headers=ctx["headers"])
        assert response.status_code == 200
        assert ctx["router"].calls == 1
        assert ctx["router"].payloads[0]["max_tokens"] == 128
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (10, 0)


def test_invalid_max_tokens_is_rejected_before_backend_and_quota(tmp_path):
    with TestClient(app) as client:
        ctx = configure(tmp_path)
        asyncio.run(ctx["quota"].set_limit(ctx["client_id"], 10_000))
        for invalid_value in [0, -1, 257, "not-a-number"]:
            request = {**REQUEST, "max_tokens": invalid_value}
            response = client.post("/v1/chat/completions", json=request, headers=ctx["headers"])
            assert response.status_code == 422
        assert ctx["router"].calls == 0
        snapshot = asyncio.run(ctx["quota"].get_snapshot(ctx["client_id"]))
        assert (snapshot.tokens_used, snapshot.tokens_reserved) == (0, 0)
