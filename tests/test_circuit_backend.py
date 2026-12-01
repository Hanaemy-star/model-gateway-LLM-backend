"""Tests for CircuitBreakerBackend; no Ollama, GPU or network required.

Place this file at tests/test_circuit_backend.py and run:
    uv run python -m pytest tests/test_circuit_backend.py -v
"""

import asyncio
from unittest.mock import patch

import httpx
import pytest

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend, CircuitOpenError
from gateway.routing.circuit_breaker import CircuitBreaker, CircuitState


PAYLOAD = {"model": "qwen-auto", "messages": [{"role": "user", "content": "Hi"}]}


class FakeBackend(BaseBackend):
    """Fake server whose successive calls return results or raise exceptions."""

    def __init__(self, *outcomes: dict | Exception):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.received_payloads: list[dict] = []

    async def generate(self, payload: dict) -> dict:
        self.calls += 1
        self.received_payloads.append(payload)
        if not self.outcomes:
            raise AssertionError("FakeBackend got an unexpected extra request")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://upstream.test/v1/chat/completions")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(
        f"Upstream HTTP {status}", request=request, response=response
    )


def make_protected(
    backend: BaseBackend,
    threshold: int = 2,
    timeout: float = 10.0,
) -> tuple[CircuitBreakerBackend, CircuitBreaker]:
    breaker = CircuitBreaker(failure_threshold=threshold, recovery_timeout=timeout)
    return CircuitBreakerBackend(backend, breaker), breaker


def run(coro):
    return asyncio.run(coro)


def test_decorator_obeys_backend_interface_and_fallback_error_contract():
    inner = FakeBackend({"ok": True})
    protected, _ = make_protected(inner)

    assert isinstance(protected, BaseBackend)
    assert issubclass(CircuitOpenError, httpx.ConnectError)


def test_healthy_request_delegates_response_without_changing_payload():
    answer = {"choices": [{"message": {"content": "Hello"}}]}
    inner = FakeBackend(answer)
    protected, breaker = make_protected(inner)

    result = run(protected.generate(PAYLOAD))

    assert result is answer
    assert inner.calls == 1
    assert inner.received_payloads == [PAYLOAD]
    assert breaker.state == CircuitState.CLOSED
    assert breaker.failure_count == 0


@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ReadTimeout])
def test_network_failure_counts_and_preserves_original_exception(error_type):
    original_error = error_type("temporarily offline")
    inner = FakeBackend(original_error)
    protected, breaker = make_protected(inner, threshold=2)

    with pytest.raises(error_type) as caught:
        run(protected.generate(PAYLOAD))

    assert caught.value is original_error
    assert inner.calls == 1
    assert breaker.failure_count == 1
    assert breaker.state == CircuitState.CLOSED


@pytest.mark.parametrize("status", [503, 504])
def test_temporary_http_status_counts_as_failure(status):
    original_error = http_error(status)
    inner = FakeBackend(original_error)
    protected, breaker = make_protected(inner, threshold=2)

    with pytest.raises(httpx.HTTPStatusError) as caught:
        run(protected.generate(PAYLOAD))

    assert caught.value is original_error
    assert breaker.failure_count == 1
    assert breaker.state == CircuitState.CLOSED


@pytest.mark.parametrize("status", [400, 404, 422, 429])
def test_non_temporary_http_status_propagates_but_does_not_count(status):
    original_error = http_error(status)
    inner = FakeBackend(httpx.ConnectError("old failure"), original_error)
    protected, breaker = make_protected(inner, threshold=3)

    with pytest.raises(httpx.ConnectError):
        run(protected.generate(PAYLOAD))
    assert breaker.failure_count == 1

    with pytest.raises(httpx.HTTPStatusError) as caught:
        run(protected.generate(PAYLOAD))

    assert caught.value is original_error
    # According to our agreed policy, an HTTP reply other than 503/504
    # proves the server is reachable and resets consecutive failures.
    assert breaker.failure_count == 0
    assert breaker.state == CircuitState.CLOSED
    assert inner.calls == 2


def test_success_after_error_resets_consecutive_failure_count():
    inner = FakeBackend(httpx.ConnectError("offline"), {"ok": True})
    protected, breaker = make_protected(inner, threshold=2)

    with pytest.raises(httpx.ConnectError):
        run(protected.generate(PAYLOAD))
    assert breaker.failure_count == 1

    assert run(protected.generate(PAYLOAD)) == {"ok": True}
    assert breaker.failure_count == 0
    assert breaker.state == CircuitState.CLOSED


def test_open_circuit_rejects_without_calling_backend_or_counting_failure():
    inner = FakeBackend(httpx.ConnectError("offline"), httpx.ConnectError("offline"))
    protected, breaker = make_protected(inner, threshold=2)

    with patch("gateway.routing.circuit_breaker.time.monotonic", return_value=100.0):
        for _ in range(2):
            with pytest.raises(httpx.ConnectError):
                run(protected.generate(PAYLOAD))

    assert breaker.state == CircuitState.OPEN
    assert breaker.failure_count == 2
    assert breaker.opened_at == 100.0

    with patch("gateway.routing.circuit_breaker.time.monotonic", return_value=105.0):
        with pytest.raises(CircuitOpenError):
            run(protected.generate(PAYLOAD))

    assert inner.calls == 2  # There was no third HTTP/LLM request.
    assert breaker.state == CircuitState.OPEN
    assert breaker.failure_count == 2
    assert breaker.opened_at == 100.0  # Rejection doesn't postpone recovery.


def test_successful_half_open_probe_closes_circuit():
    inner = FakeBackend(httpx.ConnectError("offline"), {"ok": True})
    protected, breaker = make_protected(inner, threshold=1, timeout=10.0)

    with patch("gateway.routing.circuit_breaker.time.monotonic") as clock:
        clock.return_value = 100.0
        with pytest.raises(httpx.ConnectError):
            run(protected.generate(PAYLOAD))
        assert breaker.state == CircuitState.OPEN

        clock.return_value = 109.9
        with pytest.raises(CircuitOpenError):
            run(protected.generate(PAYLOAD))
        assert inner.calls == 1

        clock.return_value = 110.0
        assert run(protected.generate(PAYLOAD)) == {"ok": True}

    assert inner.calls == 2
    assert breaker.state == CircuitState.CLOSED
    assert breaker.failure_count == 0
    assert breaker.opened_at is None


@pytest.mark.parametrize("failed_probe", [httpx.ConnectError("offline"), http_error(503)])
def test_failed_half_open_probe_reopens_and_resets_recovery_timer(failed_probe):
    inner = FakeBackend(httpx.ConnectError("first failure"), failed_probe)
    protected, breaker = make_protected(inner, threshold=1, timeout=10.0)

    with patch("gateway.routing.circuit_breaker.time.monotonic") as clock:
        clock.return_value = 100.0
        with pytest.raises(httpx.ConnectError):
            run(protected.generate(PAYLOAD))

        clock.return_value = 111.0
        with pytest.raises((httpx.ConnectError, httpx.HTTPStatusError)):
            run(protected.generate(PAYLOAD))

        assert breaker.state == CircuitState.OPEN
        assert breaker.opened_at == 111.0
        assert inner.calls == 2

        clock.return_value = 115.0
        with pytest.raises(CircuitOpenError):
            run(protected.generate(PAYLOAD))

        assert inner.calls == 2


def test_http_400_during_half_open_probe_closes_but_preserves_http_error():
    client_error = http_error(400)
    inner = FakeBackend(httpx.ConnectError("offline"), client_error)
    protected, breaker = make_protected(inner, threshold=1, timeout=10.0)

    with patch("gateway.routing.circuit_breaker.time.monotonic") as clock:
        clock.return_value = 100.0
        with pytest.raises(httpx.ConnectError):
            run(protected.generate(PAYLOAD))

        clock.return_value = 111.0
        with pytest.raises(httpx.HTTPStatusError) as caught:
            run(protected.generate(PAYLOAD))

    assert caught.value is client_error
    assert breaker.state == CircuitState.CLOSED
    assert breaker.failure_count == 0
    assert breaker.opened_at is None
    assert inner.calls == 2


def test_only_one_probe_allowed_while_half_open_request_is_in_flight():
    class WaitingBackend(BaseBackend):
        def __init__(self):
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.calls = 0

        async def generate(self, payload: dict) -> dict:
            self.calls += 1
            self.started.set()
            await self.release.wait()
            return {"ok": True}

    async def scenario():
        inner = WaitingBackend()
        protected, breaker = make_protected(inner, threshold=1, timeout=10.0)

        # Open the circuit without a real request, as if a failure just happened.
        with patch("gateway.routing.circuit_breaker.time.monotonic", return_value=100.0):
            breaker.record_failure()
        assert breaker.state == CircuitState.OPEN

        with patch("gateway.routing.circuit_breaker.time.monotonic", return_value=111.0):
            first = asyncio.create_task(protected.generate(PAYLOAD))
            await inner.started.wait()  # First probe is inside the backend.
            assert breaker.state == CircuitState.HALF_OPEN

            with pytest.raises(CircuitOpenError):
                await protected.generate(PAYLOAD)
            assert inner.calls == 1

            inner.release.set()
            assert await first == {"ok": True}

        assert breaker.state == CircuitState.CLOSED
        assert inner.calls == 1

    run(scenario())


def test_two_wrappers_with_one_shared_breaker_share_failure_state():
    """Simulates two logical-model bindings that use the same physical server."""
    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=10.0)
    failing = FakeBackend(httpx.ConnectError("offline"))
    second = FakeBackend({"ok": True})
    protected_a = CircuitBreakerBackend(failing, breaker)
    protected_b = CircuitBreakerBackend(second, breaker)

    with patch("gateway.routing.circuit_breaker.time.monotonic", return_value=100.0):
        with pytest.raises(httpx.ConnectError):
            run(protected_a.generate(PAYLOAD))

        assert breaker.state == CircuitState.OPEN
        with pytest.raises(CircuitOpenError):
            run(protected_b.generate(PAYLOAD))

    assert second.calls == 0  # Shared physical health state blocks both.
