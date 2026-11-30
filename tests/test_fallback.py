"""Unit tests for FallbackRouter. No Ollama, GPU, or network required."""

import asyncio

import httpx
import pytest

from gateway.backends.base import BaseBackend
from gateway.routing.fallback import FallbackRouter
from gateway.routing.router import RoundRobinRouter


class FakeBackend(BaseBackend):
    def __init__(self, name: str, outcome: dict | Exception):
        self.name = name
        self.outcome = outcome
        self.calls = 0

    async def generate(self, payload: dict) -> dict:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def http_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://localhost/mock")
    response = httpx.Response(status_code, request=request)
    return httpx.HTTPStatusError(
        f"Upstream returned {status_code}", request=request, response=response
    )


def run_fallback(*backends: FakeBackend) -> dict:
    router = RoundRobinRouter(list(backends))
    return asyncio.run(FallbackRouter(router).generate({"model": "qwen-auto"}))


def test_retry_connection_error_then_success():
    broken = FakeBackend("A", httpx.ConnectError("offline"))
    healthy = FakeBackend("B", {"backend": "B"})

    assert run_fallback(broken, healthy) == {"backend": "B"}
    assert (broken.calls, healthy.calls) == (1, 1)


def test_all_connection_errors_propagate_original_exception():
    a = FakeBackend("A", httpx.ConnectError("A offline"))
    b = FakeBackend("B", httpx.ConnectError("B offline"))

    with pytest.raises(httpx.ConnectError, match="B offline"):
        run_fallback(a, b)
    assert (a.calls, b.calls) == (1, 1)


def test_retry_http_503_then_success():
    unavailable = FakeBackend("A", http_error(503))
    healthy = FakeBackend("B", {"backend": "B"})

    assert run_fallback(unavailable, healthy) == {"backend": "B"}
    assert (unavailable.calls, healthy.calls) == (1, 1)


def test_http_400_does_not_retry():
    invalid = FakeBackend("A", http_error(400))
    healthy = FakeBackend("B", {"backend": "B"})

    with pytest.raises(httpx.HTTPStatusError) as exc:
        run_fallback(invalid, healthy)
    assert exc.value.response.status_code == 400
    assert (invalid.calls, healthy.calls) == (1, 0)


def test_all_http_504_propagate_last_error():
    a = FakeBackend("A", http_error(504))
    b = FakeBackend("B", http_error(504))

    with pytest.raises(httpx.HTTPStatusError) as exc:
        run_fallback(a, b)
    assert exc.value.response.status_code == 504
    assert (a.calls, b.calls) == (1, 1)


def test_timeout_retries_next_backend():
    slow = FakeBackend("A", httpx.ReadTimeout("timed out"))
    healthy = FakeBackend("B", {"backend": "B"})

    assert run_fallback(slow, healthy) == {"backend": "B"}
    assert (slow.calls, healthy.calls) == (1, 1)
