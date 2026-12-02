"""Deterministic concurrency tests for epoch-aware CircuitBreakerBackend.

No Ollama, HTTP server, network, or pytest-asyncio plugin required.

Place in tests/test_circuit_epoch_concurrency.py and run:
    uv run python -m pytest tests/test_circuit_epoch_concurrency.py -v
"""

import asyncio
import time

import httpx
import pytest

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend
from gateway.routing.circuit_breaker import CircuitBreaker, CircuitState


class ControlledBackend(BaseBackend):
    """Independent gates let a test finish old and probe requests in any order."""

    def __init__(self, outcomes: dict[str, dict | Exception]):
        self.outcomes = outcomes
        self.calls: list[str] = []
        self.started = {name: asyncio.Event() for name in ("old", "probe")}
        self.release = {name: asyncio.Event() for name in ("old", "probe")}

    async def generate(self, payload: dict) -> dict:
        name = payload["request_id"]
        self.calls.append(name)
        if name in self.started:
            self.started[name].set()
            await self.release[name].wait()

        outcome = self.outcomes[name]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def http_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://fake-llm.test/v1/chat/completions")
    response = httpx.Response(status_code=status_code, request=request)
    return httpx.HTTPStatusError(
        f"Fake upstream HTTP {status_code}",
        request=request,
        response=response,
    )


def make_system(old_outcome: dict | Exception, probe_outcome: dict | Exception):
    inner = ControlledBackend(
        {
            "old": old_outcome,
            "trip": httpx.ConnectError("server briefly unavailable"),
            "probe": probe_outcome,
        }
    )
    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=10.0)
    protected = CircuitBreakerBackend(inner, breaker)
    return inner, breaker, protected


def expire_recovery_timeout(breaker: CircuitBreaker) -> None:
    """Advance the breaker timer without patching asyncio's own monotonic clock."""
    assert breaker.state == CircuitState.OPEN
    assert breaker.opened_at is not None
    breaker.opened_at = time.monotonic() - breaker.recovery_timeout - 1.0


async def finish_request(task: asyncio.Task, expected: dict | Exception):
    """Verify the original result/exception still reaches the caller unchanged."""
    if isinstance(expected, Exception):
        with pytest.raises(type(expected)) as caught:
            await task
        assert caught.value is expected
    else:
        result = await task
        assert result is expected


@pytest.mark.parametrize(
    "old_outcome",
    [
        pytest.param({"id": "old-success"}, id="old-success"),
        pytest.param(httpx.ConnectError("old connect failed"), id="old-connect-error"),
        pytest.param(httpx.ReadTimeout("old request timed out"), id="old-timeout"),
        pytest.param(http_error(503), id="old-http-503"),
        pytest.param(http_error(400), id="old-http-400"),
    ],
)
def test_stale_response_cannot_finish_half_open_probe(old_outcome):
    """Only the newly authorized probe may close/reopen the HALF_OPEN circuit."""

    async def scenario():
        probe_result = {"id": "probe-success"}
        inner, breaker, protected = make_system(old_outcome, probe_result)

        # First request is admitted in epoch=0 but held before completion.
        old_task = asyncio.create_task(protected.generate({"request_id": "old"}))
        await inner.started["old"].wait()
        assert breaker.state == CircuitState.CLOSED
        assert breaker.epoch == 0

        # A different request fails and opens the circuit: epoch=1.
        with pytest.raises(httpx.ConnectError):
            await protected.generate({"request_id": "trip"})
        assert breaker.state == CircuitState.OPEN
        assert breaker.epoch == 1

        # Recovery timeout passes, a new probe starts and is held in HALF_OPEN.
        expire_recovery_timeout(breaker)
        probe_task = asyncio.create_task(protected.generate({"request_id": "probe"}))
        await inner.started["probe"].wait()
        assert breaker.state == CircuitState.HALF_OPEN
        assert breaker.epoch == 1

        # NOW the ancient response arrives; it must not alter current state.
        before_count = breaker.failure_count
        before_opened_at = breaker.opened_at
        inner.release["old"].set()
        await finish_request(old_task, old_outcome)

        assert breaker.state == CircuitState.HALF_OPEN
        assert breaker.epoch == 1
        assert breaker.failure_count == before_count
        assert breaker.opened_at == before_opened_at

        # Only the actual probe's success may close the circuit.
        inner.release["probe"].set()
        await finish_request(probe_task, probe_result)
        assert breaker.state == CircuitState.CLOSED
        assert breaker.failure_count == 0
        assert breaker.epoch == 1
        assert inner.calls == ["old", "trip", "probe"]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "old_outcome",
    [
        pytest.param({"id": "very-late-success"}, id="success"),
        pytest.param(httpx.ConnectError("very late failure"), id="connect-error"),
        pytest.param(http_error(503), id="http-503"),
    ],
)
def test_old_response_cannot_modify_a_recovered_closed_circuit(old_outcome):
    """A finished probe cannot be retroactively invalidated by an old request."""

    async def scenario():
        probe_result = {"id": "healthy-again"}
        inner, breaker, protected = make_system(old_outcome, probe_result)

        old_task = asyncio.create_task(protected.generate({"request_id": "old"}))
        await inner.started["old"].wait()
        with pytest.raises(httpx.ConnectError):
            await protected.generate({"request_id": "trip"})
        assert breaker.epoch == 1

        expire_recovery_timeout(breaker)
        probe_task = asyncio.create_task(protected.generate({"request_id": "probe"}))
        await inner.started["probe"].wait()
        inner.release["probe"].set()
        await finish_request(probe_task, probe_result)
        assert breaker.state == CircuitState.CLOSED
        assert breaker.failure_count == 0

        # The old response has the same physical server, but an obsolete epoch.
        inner.release["old"].set()
        await finish_request(old_task, old_outcome)
        assert breaker.state == CircuitState.CLOSED
        assert breaker.failure_count == 0
        assert breaker.epoch == 1

    asyncio.run(scenario())


def test_old_success_cannot_cancel_a_failed_probe_and_reset_recovery_timer():
    """When a probe fails, its new OPEN epoch must survive a late old SUCCESS."""

    async def scenario():
        old_result = {"id": "old-success"}
        probe_error = httpx.ReadTimeout("probe timed out")
        inner, breaker, protected = make_system(old_result, probe_error)

        old_task = asyncio.create_task(protected.generate({"request_id": "old"}))
        await inner.started["old"].wait()
        with pytest.raises(httpx.ConnectError):
            await protected.generate({"request_id": "trip"})
        assert breaker.epoch == 1

        expire_recovery_timeout(breaker)
        probe_task = asyncio.create_task(protected.generate({"request_id": "probe"}))
        await inner.started["probe"].wait()
        inner.release["probe"].set()
        await finish_request(probe_task, probe_error)
        assert breaker.state == CircuitState.OPEN
        assert breaker.epoch == 2
        timer_after_failed_probe = breaker.opened_at

        inner.release["old"].set()
        await finish_request(old_task, old_result)
        assert breaker.state == CircuitState.OPEN
        assert breaker.epoch == 2
        assert breaker.opened_at == timer_after_failed_probe

    asyncio.run(scenario())
