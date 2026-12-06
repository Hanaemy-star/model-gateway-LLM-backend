"""Exercise the full routing/decorator chain through the FastAPI endpoint.

FastAPI -> FallbackRouter -> PriorityWeightedRouter -> ModelBoundBackend
-> CircuitBreakerBackend -> FakeBackend, with no external services.
"""

import copy
import uuid
from contextlib import contextmanager

import pytest

import httpx
from fastapi.testclient import TestClient

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend
from gateway.config import GatewayConfig
from gateway.main import app
from gateway.routing.builder import build_model_routers
from gateway.routing.circuit_breaker import CircuitBreaker, CircuitState
from gateway.routing.fallback import FallbackRouter
from gateway.routing.priority_weighted import PriorityWeightedRouter
from gateway.auth import require_api_key
from gateway.storage.api_keys import APIKeyPrincipal


@pytest.fixture(autouse=True)
def override_auth():
    """Isolate the Redis rate-limit identity for every routing test."""
    previous_overrides = app.dependency_overrides.copy()
    unique_id = uuid.uuid4().int % 1_000_000_000
    app.dependency_overrides[require_api_key] = lambda: APIKeyPrincipal(
        id=unique_id, name="router-test", is_admin=False
    )
    try:
        yield
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


class AllowQuota:
    """Quota policy is independently tested; routing tests focus on backends."""

    async def reserve(self, key_id: int, tokens: int) -> str:
        return str(uuid.uuid4())

    async def settle(self, reservation_id: str, actual_tokens: int) -> bool:
        return True


@contextmanager
def configured_test_client():
    with TestClient(app) as client:
        original_quota = app.state.quota_store
        app.state.quota_store = AllowQuota()
        try:
            yield client
        finally:
            app.state.quota_store = original_quota


class FakeBackend(BaseBackend):
    def __init__(self, name: str, error: Exception | None = None):
        self.name = name
        self.error = error
        self.received_payloads: list[dict] = []

    async def generate(self, payload: dict) -> dict:
        self.received_payloads.append(copy.deepcopy(payload))
        if self.error is not None:
            raise self.error
        return {"backend": self.name, "model": payload["model"]}


def make_routing_stack(
    error_a: Exception | None = None,
    error_b: Exception | None = None,
    failure_threshold: int = 3,
    weight_a: int = 1,
    weight_b: int = 1,
    priority_a: int = 1,
    priority_b: int = 1,
):
    config = GatewayConfig.model_validate(
        {
            "backends": {
                "server-a": {
                    "type": "ollama",
                    "endpoint_url": "http://server-a.test/v1/chat/completions",
                    "model": "physical-model-a",
                },
                "server-b": {
                    "type": "ollama",
                    "endpoint_url": "http://server-b.test/v1/chat/completions",
                    "model": "physical-model-b",
                },
            },
            "models": {
                alias: {
                    "backends": [
                        {"name": "server-a", "priority": priority_a, "weight": weight_a},
                        {"name": "server-b", "priority": priority_b, "weight": weight_b},
                    ]
                }
                for alias in ("qwen-auto", "qwen-alias")
            },
        }
    )

    raw_a = FakeBackend("A", error_a)
    raw_b = FakeBackend("B", error_b)
    breaker_a = CircuitBreaker(failure_threshold, recovery_timeout=10.0)
    breaker_b = CircuitBreaker(failure_threshold, recovery_timeout=10.0)
    backends: dict[str, BaseBackend] = {
        "server-a": CircuitBreakerBackend(raw_a, breaker_a),
        "server-b": CircuitBreakerBackend(raw_b, breaker_b),
    }
    routers = build_model_routers(config, backends)
    return routers, raw_a, raw_b, breaker_a, breaker_b


def send(client: TestClient, model: str = "qwen-auto"):
    return client.post(
        "/v1/chat/completions",
        json={
            "model": model,
            "messages": [{"role": "user", "content": "Hello!"}],
            "stream": False,
        },
    )


def test_gateway_priority_weighted_integration():
    routers, backend_a, backend_b, _, _ = make_routing_stack()

    assert isinstance(routers["qwen-auto"], FallbackRouter)
    assert isinstance(routers["qwen-auto"].router, PriorityWeightedRouter)

    with configured_test_client() as client:
        previous = app.state.routers
        app.state.routers = routers
        try:
            responses = [send(client) for _ in range(4)]
        finally:
            app.state.routers = previous

    assert all(response.status_code == 200 for response in responses)
    names = [response.json()["backend"] for response in responses]
    # Equal weights: deterministic alternation, regardless of starting backend.
    assert names in (["A", "B", "A", "B"], ["B", "A", "B", "A"])
    assert len(backend_a.received_payloads) == 2
    assert len(backend_b.received_payloads) == 2

    # ModelBoundBackend must rewrite the logical name for each physical backend.
    assert all(
        payload["model"] == "physical-model-a"
        for payload in backend_a.received_payloads
    )
    assert all(
        payload["model"] == "physical-model-b"
        for payload in backend_b.received_payloads
    )
    assert all(
        payload["messages"] == [{"role": "user", "content": "Hello!"}]
        for payload in backend_a.received_payloads + backend_b.received_payloads
    )


def test_gateway_fallback_and_circuit_breaker_integration():
    routers, backend_a, backend_b, breaker_a, breaker_b = make_routing_stack(
        error_a=httpx.ConnectError("Server A is offline"),
        failure_threshold=1,
    )

    with configured_test_client() as client:
        previous = app.state.routers
        app.state.routers = routers
        try:
            responses = [send(client) for _ in range(4)]
        finally:
            app.state.routers = previous

    assert all(response.status_code == 200 for response in responses)
    assert [r.json()["backend"] for r in responses] == ["B"] * 4
    assert breaker_a.state == CircuitState.OPEN
    assert breaker_b.state == CircuitState.CLOSED
    # A is called only once: afterwards its open circuit rejects it immediately.
    assert len(backend_a.received_payloads) == 1
    assert len(backend_b.received_payloads) == 4


def test_aliases_share_the_same_physical_circuit_breaker():
    routers, backend_a, _, breaker_a, _ = make_routing_stack(
        error_a=httpx.ConnectError("Server A is offline"),
        failure_threshold=1,
    )

    with configured_test_client() as client:
        previous = app.state.routers
        app.state.routers = routers
        try:
            # In two requests, A must be selected at least once; breaker opens.
            assert send(client, "qwen-auto").status_code == 200
            assert send(client, "qwen-auto").status_code == 200
            assert breaker_a.state == CircuitState.OPEN
            count_before = len(backend_a.received_payloads)

            # The different logical alias uses the SAME physical protection.
            assert send(client, "qwen-alias").status_code == 200
        finally:
            app.state.routers = previous

    assert len(backend_a.received_payloads) == count_before == 1


def test_gateway_weighted_distribution_through_http_endpoint():
    """Weights must affect actual API routing, not just isolated selection tests."""
    routers, backend_a, backend_b, _, _ = make_routing_stack(
        weight_a=4, weight_b=1
    )

    with configured_test_client() as client:
        previous = app.state.routers
        app.state.routers = routers
        try:
            responses = [send(client) for _ in range(10)]
        finally:
            app.state.routers = previous

    assert all(r.status_code == 200 for r in responses)
    assert [r.json()["backend"] for r in responses] == (
        ["A", "A", "B", "A", "A"] * 2
    )
    assert len(backend_a.received_payloads) == 8
    assert len(backend_b.received_payloads) == 2


def test_gateway_reserve_priority_not_used_when_primary_healthy():
    """A huge lower-priority weight must never outrank the primary group."""
    routers, backend_a, backend_b, _, _ = make_routing_stack(
        priority_a=1, priority_b=2, weight_a=1, weight_b=1000
    )

    with configured_test_client() as client:
        previous = app.state.routers
        app.state.routers = routers
        try:
            responses = [send(client) for _ in range(10)]
        finally:
            app.state.routers = previous

    assert all(r.status_code == 200 for r in responses)
    assert [r.json()["backend"] for r in responses] == ["A"] * 10
    assert len(backend_a.received_payloads) == 10
    assert len(backend_b.received_payloads) == 0


def test_gateway_uses_reserve_after_primary_connection_failure():
    """A failed higher-priority server falls back to the reserve via HTTP."""
    routers, backend_a, backend_b, breaker_a, _ = make_routing_stack(
        error_a=httpx.ConnectError("Primary is down"),
        failure_threshold=1,
        priority_a=1, priority_b=2, weight_a=1, weight_b=1000,
    )

    with configured_test_client() as client:
        previous = app.state.routers
        app.state.routers = routers
        try:
            responses = [send(client) for _ in range(3)]
        finally:
            app.state.routers = previous

    assert all(r.status_code == 200 for r in responses)
    assert [r.json()["backend"] for r in responses] == ["B"] * 3
    assert breaker_a.state == CircuitState.OPEN
    assert len(backend_a.received_payloads) == 1
    assert len(backend_b.received_payloads) == 3
