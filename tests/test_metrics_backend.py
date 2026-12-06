"""Tests for gateway.backends.metrics.MetricsBackend.

Run from the project root:
    uv run python -m pytest tests/test_metrics_backend.py -v

Tests intentionally use an isolated Prometheus registry, so repeated runs
and the rest of the project's tests don't contaminate one another.
"""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from prometheus_client import CollectorRegistry, Counter, Histogram

from gateway.backends.base import BaseBackend
import gateway.backends.metrics as metrics_module
from gateway.backends.metrics import MetricsBackend


class FakeBackend(BaseBackend):
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    async def generate(self, payload: dict) -> dict:
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.response


@pytest.fixture
def metrics_registry(monkeypatch):
    """Use fresh counters for each test, without the global registry."""
    registry = CollectorRegistry()
    attempts = Counter(
        "gateway_backend_attempts_total",
        "Number of backend attempts",
        ["backend", "result"],
        registry=registry,
    )
    duration = Histogram(
        "gateway_backend_duration_seconds",
        "Backend attempt duration in seconds",
        ["backend"],
        registry=registry,
    )
    monkeypatch.setattr(metrics_module, "BACKEND_ATTEMPTS", attempts)
    monkeypatch.setattr(metrics_module, "BACKEND_DURATION", duration)
    return registry


def attempt_count(registry, backend: str, result: str) -> float:
    return (
        registry.get_sample_value(
            "gateway_backend_attempts_total",
            {"backend": backend, "result": result},
        )
        or 0.0
    )


def duration_count(registry, backend: str) -> float:
    return (
        registry.get_sample_value(
            "gateway_backend_duration_seconds_count",
            {"backend": backend},
        )
        or 0.0
    )


def duration_sum(registry, backend: str) -> float:
    return (
        registry.get_sample_value(
            "gateway_backend_duration_seconds_sum",
            {"backend": backend},
        )
        or 0.0
    )


def make_http_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://upstream.test/v1/chat/completions")
    response = httpx.Response(status_code=status_code, request=request)
    return httpx.HTTPStatusError(f"HTTP {status_code}", request=request, response=response)


def test_success_returns_original_response_and_forwards_payload(metrics_registry):
    original_response = {"choices": [{"message": {"content": "ok"}}]}
    payload = {"model": "qwen-auto", "messages": []}
    backend = FakeBackend(response=original_response)
    wrapper = MetricsBackend(backend, "ollama-a")

    returned = asyncio.run(wrapper.generate(payload))

    assert returned is original_response, (
        "MetricsBackend must return the actual upstream response, not None"
    )
    assert backend.calls == [payload]
    assert backend.calls[0] is payload
    assert attempt_count(metrics_registry, "ollama-a", "success") == 1
    assert attempt_count(metrics_registry, "ollama-a", "error") == 0
    assert duration_count(metrics_registry, "ollama-a") == 1


def test_success_counter_increments_once_per_call(metrics_registry):
    wrapper = MetricsBackend(FakeBackend(response={"ok": True}), "ollama-a")

    for _ in range(5):
        assert asyncio.run(wrapper.generate({})) == {"ok": True}

    assert attempt_count(metrics_registry, "ollama-a", "success") == 5
    assert attempt_count(metrics_registry, "ollama-a", "error") == 0
    assert duration_count(metrics_registry, "ollama-a") == 5


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("upstream timeout"),
        RuntimeError("unexpected backend failure"),
    ],
    ids=["connect_error", "read_timeout", "runtime_error"],
)
def test_errors_are_propagated_and_counted(metrics_registry, error):
    backend = FakeBackend(error=error)
    wrapper = MetricsBackend(backend, "ollama-a")

    with pytest.raises(type(error)) as raised:
        asyncio.run(wrapper.generate({"x": 1}))

    assert raised.value is error, "The original exception must be propagated"
    assert len(backend.calls) == 1
    assert attempt_count(metrics_registry, "ollama-a", "success") == 0
    assert attempt_count(metrics_registry, "ollama-a", "error") == 1
    assert duration_count(metrics_registry, "ollama-a") == 1


@pytest.mark.parametrize("status_code", [400, 429, 503, 504])
def test_http_errors_count_as_errors_and_keep_status(metrics_registry, status_code):
    error = make_http_error(status_code)
    wrapper = MetricsBackend(FakeBackend(error=error), "ollama-b")

    with pytest.raises(httpx.HTTPStatusError) as raised:
        asyncio.run(wrapper.generate({}))

    assert raised.value is error
    assert raised.value.response.status_code == status_code
    assert attempt_count(metrics_registry, "ollama-b", "error") == 1
    assert duration_count(metrics_registry, "ollama-b") == 1


def test_duration_is_observed_on_success(metrics_registry, monkeypatch):
    samples = iter([100.0, 100.25])
    monkeypatch.setattr(metrics_module, "time", SimpleNamespace(perf_counter=lambda: next(samples)))
    wrapper = MetricsBackend(FakeBackend(response={"ok": True}), "ollama-a")

    asyncio.run(wrapper.generate({}))

    assert duration_count(metrics_registry, "ollama-a") == 1
    assert duration_sum(metrics_registry, "ollama-a") == pytest.approx(0.25)


def test_duration_is_observed_on_error(metrics_registry, monkeypatch):
    samples = iter([11.0, 12.5])
    monkeypatch.setattr(metrics_module, "time", SimpleNamespace(perf_counter=lambda: next(samples)))
    wrapper = MetricsBackend(FakeBackend(error=httpx.ConnectError("refused")), "ollama-b")

    with pytest.raises(httpx.ConnectError):
        asyncio.run(wrapper.generate({}))

    assert duration_count(metrics_registry, "ollama-b") == 1
    assert duration_sum(metrics_registry, "ollama-b") == pytest.approx(1.5)


def test_metrics_are_separated_by_physical_backend(metrics_registry):
    a = MetricsBackend(FakeBackend(response={"backend": "a"}), "ollama-a")
    b = MetricsBackend(FakeBackend(error=httpx.ConnectError("off")), "ollama-b")

    asyncio.run(a.generate({}))
    with pytest.raises(httpx.ConnectError):
        asyncio.run(b.generate({}))

    assert attempt_count(metrics_registry, "ollama-a", "success") == 1
    assert attempt_count(metrics_registry, "ollama-a", "error") == 0
    assert attempt_count(metrics_registry, "ollama-b", "success") == 0
    assert attempt_count(metrics_registry, "ollama-b", "error") == 1
    assert duration_count(metrics_registry, "ollama-a") == 1
    assert duration_count(metrics_registry, "ollama-b") == 1


def test_concurrent_calls_are_all_counted(metrics_registry):
    async def run():
        class AsyncFakeBackend(BaseBackend):
            async def generate(self, payload: dict) -> dict:
                await asyncio.sleep(0)
                return {"value": payload["value"]}

        wrapper = MetricsBackend(AsyncFakeBackend(), "ollama-a")
        return await asyncio.gather(*(wrapper.generate({"value": i}) for i in range(25)))

    results = asyncio.run(run())

    assert [item["value"] for item in results] == list(range(25))
    assert attempt_count(metrics_registry, "ollama-a", "success") == 25
    assert duration_count(metrics_registry, "ollama-a") == 25


def test_cancelled_request_is_not_counted_as_backend_error(metrics_registry):
    """Cancellation is client/task lifecycle, not evidence that Ollama failed."""
    cancelled = asyncio.CancelledError()
    wrapper = MetricsBackend(FakeBackend(error=cancelled), "ollama-a")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(wrapper.generate({}))

    assert attempt_count(metrics_registry, "ollama-a", "error") == 0
    assert attempt_count(metrics_registry, "ollama-a", "success") == 0
    assert duration_count(metrics_registry, "ollama-a") == 1
