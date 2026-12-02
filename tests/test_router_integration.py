"""Exercise the full routing/decorator chain through the FastAPI endpoint.

FastAPI -> FallbackRouter -> RoundRobinRouter -> ModelBoundBackend
-> CircuitBreakerBackend -> FakeBackend, with no external services.
"""

import copy

import httpx
from fastapi.testclient import TestClient

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend
from gateway.config import GatewayConfig
from gateway.main import app
from gateway.routing.builder import build_model_routers
from gateway.routing.circuit_breaker import CircuitBreaker, CircuitState
from gateway.routing.fallback import FallbackRouter
from gateway.routing.router import RoundRobinRouter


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
                        {"name": "server-a", "priority": 1, "weight": 1},
                        {"name": "server-b", "priority": 1, "weight": 1},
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


def test_gateway_round_robin_integration():
    routers, backend_a, backend_b, _, _ = make_routing_stack()

    assert isinstance(routers["qwen-auto"], FallbackRouter)
    assert isinstance(routers["qwen-auto"].router, RoundRobinRouter)

    with TestClient(app) as client:
        previous = app.state.routers
        app.state.routers = routers
        try:
            responses = [send(client) for _ in range(4)]
        finally:
            app.state.routers = previous

    assert all(response.status_code == 200 for response in responses)
    names = [response.json()["backend"] for response in responses]
    # Valid regardless of whether this RoundRobin implementation starts at A or B.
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

    with TestClient(app) as client:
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

    with TestClient(app) as client:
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
