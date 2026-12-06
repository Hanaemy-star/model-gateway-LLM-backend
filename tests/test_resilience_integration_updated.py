"""Integration tests: Model Binding + Circuit Breaker + Round Robin + Fallback.

No Ollama, Docker, GPU or real HTTP requests are needed.
"""

import asyncio

import httpx
import pytest

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend
from gateway.config import GatewayConfig
from gateway.routing.builder import build_model_routers
from gateway.routing.circuit_breaker import CircuitBreaker, CircuitState
from gateway.routing.fallback import FallbackRouter


class FakeBackend(BaseBackend):
    """Record requests and optionally imitate an upstream exception."""

    def __init__(self, name: str, error: Exception | None = None):
        self.name = name
        self.error = error
        self.calls: list[dict] = []

    async def generate(self, payload: dict) -> dict:
        self.calls.append(payload.copy())
        if self.error is not None:
            raise self.error
        return {"backend": self.name, "model": payload["model"]}


def http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://upstream.test/v1/chat/completions")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"Upstream returned {status}", request=request, response=response)


def assembled_gateway(
    error_a: Exception | None = None,
    error_b: Exception | None = None,
):
    """Assemble *real* routing/decorator classes around two fake servers."""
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
    breaker_a = CircuitBreaker(failure_threshold=3, recovery_timeout=10.0)
    breaker_b = CircuitBreaker(failure_threshold=3, recovery_timeout=10.0)

    # Mimic the protected objects that Backend Factory returns.
    backends: dict[str, BaseBackend] = {
        "server-a": CircuitBreakerBackend(raw_a, breaker_a),
        "server-b": CircuitBreakerBackend(raw_b, breaker_b),
    }
    routers = build_model_routers(config, backends)
    return routers, raw_a, raw_b, breaker_a, breaker_b


def request(alias: str = "qwen-auto") -> dict:
    return {"model": alias, "messages": [{"role": "user", "content": "Hi"}]}


def test_routers_are_built_for_both_logical_models():
    routers, _, _, _, _ = assembled_gateway()
    assert set(routers) == {"qwen-auto", "qwen-alias"}
    assert all(isinstance(router, FallbackRouter) for router in routers.values())
    assert routers["qwen-auto"] is not routers["qwen-alias"]


def test_model_binding_uses_physical_model_without_mutating_input():
    routers, raw_a, raw_b, _, _ = assembled_gateway()
    original = request("qwen-alias")
    result = asyncio.run(routers["qwen-alias"].generate(original))

    assert original["model"] == "qwen-alias"
    assert result["model"] in ("physical-model-a", "physical-model-b")
    assert (
        result["model"]
        == {
            "A": "physical-model-a",
            "B": "physical-model-b",
        }[result["backend"]]
    )
    assert sum(map(len, (raw_a.calls, raw_b.calls))) == 1


def test_fallback_keeps_serving_when_one_server_is_down():
    routers, raw_a, raw_b, breaker_a, breaker_b = assembled_gateway(
        error_a=httpx.ConnectError("server-a is offline")
    )
    router = routers["qwen-auto"]

    # A new request advances the RR start by one:
    # requests 1 and 3 try A then B; requests 2 and 4 start at B.
    for _ in range(4):
        result = asyncio.run(router.generate(request()))
        assert result == {"backend": "B", "model": "physical-model-b"}

    assert len(raw_a.calls) == 2
    assert len(raw_b.calls) == 4
    assert breaker_a.state == CircuitState.CLOSED

    # Requests 5 and 6 produce one more real failure on A,
    # crossing the threshold of 3; B still serves every request.
    for _ in range(2):
        result = asyncio.run(router.generate(request()))
        assert result == {"backend": "B", "model": "physical-model-b"}

    assert len(raw_a.calls) == 3
    assert len(raw_b.calls) == 6
    assert breaker_a.state == CircuitState.OPEN
    assert breaker_b.state == CircuitState.CLOSED

    # Now the circuit must reject A without calling the real A adapter again.
    assert asyncio.run(router.generate(request()))["backend"] == "B"
    assert len(raw_a.calls) == 3
    assert len(raw_b.calls) == 7


def test_two_logical_aliases_share_the_physical_circuit_state():
    routers, raw_a, raw_b, breaker_a, _ = assembled_gateway(
        error_a=httpx.ConnectError("server-a is offline")
    )
    # Six logical requests start at A three times.
    for _ in range(6):
        asyncio.run(routers["qwen-auto"].generate(request("qwen-auto")))

    assert breaker_a.state == CircuitState.OPEN
    calls_before = len(raw_a.calls)
    assert calls_before == 3
    for _ in range(2):
        result = asyncio.run(routers["qwen-alias"].generate(request("qwen-alias")))
        assert result["backend"] == "B"

    assert len(raw_a.calls) == calls_before
    assert len(raw_b.calls) == 8


def test_http_400_does_not_trigger_fallback():
    routers, raw_a, raw_b, breaker_a, breaker_b = assembled_gateway(
        error_a=http_error(400), error_b=http_error(400)
    )
    with pytest.raises(httpx.HTTPStatusError) as exc:
        asyncio.run(routers["qwen-auto"].generate(request()))
    assert exc.value.response.status_code == 400
    assert len(raw_a.calls) + len(raw_b.calls) == 1
    assert breaker_a.state == CircuitState.CLOSED
    assert breaker_b.state == CircuitState.CLOSED


def test_all_servers_offline_exhausts_fallback_and_raises():
    routers, raw_a, raw_b, _, _ = assembled_gateway(
        error_a=httpx.ConnectError("server-a offline"),
        error_b=httpx.ConnectError("server-b offline"),
    )
    with pytest.raises(httpx.ConnectError):
        asyncio.run(routers["qwen-auto"].generate(request()))
    assert len(raw_a.calls) == 1
    assert len(raw_b.calls) == 1


def test_http_503_counts_failure_and_retries_other_server():
    routers, raw_a, raw_b, breaker_a, _ = assembled_gateway(error_a=http_error(503))
    # Two requests ensure A is reached regardless of Round Robin start index.
    for _ in range(2):
        result = asyncio.run(routers["qwen-auto"].generate(request()))
        assert result["backend"] == "B"
    assert len(raw_a.calls) >= 1
    assert breaker_a.failure_count == len(raw_a.calls)
    assert len(raw_b.calls) == 2
