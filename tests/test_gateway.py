"""FastAPI contract tests against the current model-aware routing pipeline.

No network, Ollama or hard-coded upstream URL. The endpoint calls:
FastAPI -> FallbackRouter -> PriorityWeightedRouter -> ModelBoundBackend
-> CircuitBreakerBackend -> FakeBackend.
"""

import copy
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend
from gateway.config import GatewayConfig
from gateway.main import app
from gateway.routing.builder import build_model_routers
from gateway.routing.circuit_breaker import CircuitBreaker
from gateway.auth import require_api_key
from gateway.storage.api_keys import APIKeyPrincipal
from gateway.backends.stream import StreamSession


REQUEST_PAYLOAD = {
    "model": "qwen2.5:0.5b",
    "messages": [{"role": "user", "content": "Hello!"}],
    "stream": False,
}

SUCCESS_RESPONSE = {
    "id": "chatcmpl-test",
    "object": "chat.completion",
    "choices": [
        {
            "index": 0,
            "message": {
                "role": "assistant",
                "content": "Hello! How can I help you?",
            },
            "finish_reason": "stop",
        }
    ],
}


class FakeBackend(BaseBackend):
    """Fake physical adapter: returns a response or raises an upstream error."""

    def __init__(self):
        self.calls: list[dict] = []
        self.error: Exception | None = None
        self.stream_calls: list[dict] = []
        self.stream_closes = 0

    async def generate(self, payload: dict) -> dict:
        self.calls.append(copy.deepcopy(payload))
        if self.error is not None:
            raise self.error
        return copy.deepcopy(SUCCESS_RESPONSE)

    async def open_stream(self, payload: dict) -> StreamSession:
        self.stream_calls.append(copy.deepcopy(payload))
        if self.error is not None:
            raise self.error

        async def chunks():
            yield b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
            yield b'data: {"choices":[],"usage":{"total_tokens":3}}\n\n'
            yield b'data: [DONE]\n\n'

        async def close():
            self.stream_closes += 1

        return StreamSession(iterator=chunks(), close=close)


class AllowQuota:
    """HTTP contract tests should not depend on the caller's SQLite budget."""

    async def reserve(self, key_id: int, tokens: int) -> str:
        return str(uuid.uuid4())

    async def settle(self, reservation_id: str, actual_tokens: int) -> bool:
        return True


def http_error(status_code: int) -> httpx.HTTPStatusError:
    """Build the exact exception type raised by httpx.Response.raise_for_status()."""
    request = httpx.Request("POST", "http://fake-backend.test/v1/chat/completions")
    response = httpx.Response(status_code, request=request)
    return httpx.HTTPStatusError(
        f"Upstream returned HTTP {status_code}",
        request=request,
        response=response,
    )


@pytest.fixture
def gateway():
    # A deliberately single-backend test configuration makes HTTP error mapping
    # deterministic: there is no second candidate for Fallback to choose.
    config = GatewayConfig.model_validate(
        {
            "backends": {
                "fake-ollama": {
                    "type": "ollama",
                    "endpoint_url": "http://fake-backend.test/v1/chat/completions",
                    "model": "qwen2.5:0.5b",
                }
            },
            "models": {
                "qwen2.5:0.5b": {
                    "backends": [
                        {"name": "fake-ollama", "priority": 1, "weight": 1}
                    ]
                }
            },
        }
    )

    fake_backend = FakeBackend()
    protected_backend = CircuitBreakerBackend(
        backend=fake_backend,
        breaker=CircuitBreaker(failure_threshold=3, recovery_timeout=10.0),
    )
    routers = build_model_routers(config, {"fake-ollama": protected_backend})

    # Startup creates the real routing map. Replace it only inside this test,
    # then restore it so tests cannot influence one another.
    with TestClient(app) as client:
        original_routers = app.state.routers
        original_quota = app.state.quota_store
        previous_overrides = app.dependency_overrides.copy()
        client_id = uuid.uuid4().int % 1_000_000_000
        app.state.routers = routers
        app.state.quota_store = AllowQuota()
        app.dependency_overrides[require_api_key] = lambda: APIKeyPrincipal(
            id=client_id, name="gateway-test", is_admin=False
        )
        try:
            yield client, fake_backend
        finally:
            app.state.routers = original_routers
            app.state.quota_store = original_quota
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)


def assert_rejected_without_backend_call(gateway, payload, expected_status):
    client, backend = gateway
    calls_before = len(backend.calls)
    response = client.post("/v1/chat/completions", json=payload)
    assert response.status_code == expected_status
    assert len(backend.calls) == calls_before


def test_health(gateway):
    client, _ = gateway
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "llm-gateway"}


def test_successful_completion(gateway):
    client, backend = gateway
    response = client.post("/v1/chat/completions", json=REQUEST_PAYLOAD)

    assert response.status_code == 200
    assert response.json() == SUCCESS_RESPONSE
    # The model-binding decorator preserves the physical model and payload.
    assert len(backend.calls) == 1
    expected = {**REQUEST_PAYLOAD, "max_tokens": 128}
    assert backend.calls[0] == expected


def test_backend_connection_error(gateway):
    client, backend = gateway
    backend.error = httpx.ConnectError("Connection refused")
    response = client.post("/v1/chat/completions", json=REQUEST_PAYLOAD)
    assert response.status_code == 503
    assert len(backend.calls) == 1


def test_backend_timeout(gateway):
    client, backend = gateway
    backend.error = httpx.ReadTimeout("Backend timeout")
    response = client.post("/v1/chat/completions", json=REQUEST_PAYLOAD)
    assert response.status_code == 504
    assert len(backend.calls) == 1


@pytest.mark.parametrize(
    ("upstream_status", "expected_gateway_status"),
    [(500, 502), (429, 429), (501, 502)],
    ids=["internal-500", "rate-limit-429", "unhandled-501"],
)
def test_backend_http_error_mapping(gateway, upstream_status, expected_gateway_status):
    client, backend = gateway
    backend.error = http_error(upstream_status)
    response = client.post("/v1/chat/completions", json=REQUEST_PAYLOAD)
    assert response.status_code == expected_gateway_status
    assert len(backend.calls) == 1


def test_missing_model(gateway):
    payload = copy.deepcopy(REQUEST_PAYLOAD)
    del payload["model"]
    assert_rejected_without_backend_call(gateway, payload, expected_status=422)


def test_unknown_model_returns_404(gateway):
    payload = copy.deepcopy(REQUEST_PAYLOAD)
    payload["model"] = "no-such-logical-model"
    assert_rejected_without_backend_call(gateway, payload, expected_status=404)


def test_empty_messages(gateway):
    payload = copy.deepcopy(REQUEST_PAYLOAD)
    payload["messages"] = []
    assert_rejected_without_backend_call(gateway, payload, expected_status=422)


def test_incorrect_temperature(gateway):
    payload = copy.deepcopy(REQUEST_PAYLOAD)
    payload["temperature"] = 5.0
    assert_rejected_without_backend_call(gateway, payload, expected_status=422)


def test_incorrect_role(gateway):
    payload = copy.deepcopy(REQUEST_PAYLOAD)
    payload["messages"][0]["role"] = "unknown"
    assert_rejected_without_backend_call(gateway, payload, expected_status=422)


def test_stream_completes_through_gateway(gateway):
    client, backend = gateway
    payload = {**REQUEST_PAYLOAD, "stream": True}

    response = client.post("/v1/chat/completions", json=payload)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert '"content":"Hello"' in response.text
    assert "data: [DONE]" in response.text
    assert backend.calls == []
    assert len(backend.stream_calls) == 1
    assert backend.stream_calls[0]["stream"] is True
    assert backend.stream_calls[0]["stream_options"] == {"include_usage": True}
    assert backend.stream_calls[0]["max_tokens"] == 128
    assert backend.stream_closes >= 1
