"""Streaming routing contracts: put into tests/test_streaming_routing.py.

Designed to test the real gateway layers with synthetic, asynchronous byte
streams. No local Ollama/Redis required. Run: uv run pytest tests/test_streaming_routing.py -v
"""

import asyncio
import copy

import httpx
import pytest

from gateway.backends.base import BaseBackend
from gateway.backends.bound import ModelBoundBackend
from gateway.backends.circuit import CircuitBreakerBackend, CircuitOpenError
from gateway.backends.metrics import MetricsBackend
from gateway.backends.stream import StreamSession
from gateway.routing.circuit_breaker import CircuitBreaker, CircuitState
from gateway.routing.fallback import FallbackRouter


class FakeStreamBackend(BaseBackend):
    def __init__(self, chunks=None, open_error=None):
        self.chunks = chunks if chunks is not None else [b"data: ok\n\n", b"data: [DONE]\n\n"]
        self.open_error = open_error
        self.open_calls = []
        self.close_calls = 0

    async def generate(self, payload: dict) -> dict:
        raise AssertionError("Non-streaming generate must not be used")

    async def open_stream(self, payload: dict) -> StreamSession:
        self.open_calls.append(copy.deepcopy(payload))
        if self.open_error is not None:
            raise self.open_error

        async def chunks_iter():
            for item in self.chunks:
                if isinstance(item, BaseException):
                    raise item
                yield item

        async def close():
            self.close_calls += 1

        return StreamSession(iterator=chunks_iter(), close=close)


class FakePriority:
    def __init__(self, *backends):
        self.backends = backends
        self.num_backends = len(backends)

    def get_attempt_order(self):
        return list(self.backends)


async def consume(session: StreamSession) -> bytes:
    try:
        return b"".join([chunk async for chunk in session.iterator])
    finally:
        await session.close()


def test_model_bound_open_stream_uses_physical_model_without_mutation():
    async def scenario():
        backend = FakeStreamBackend()
        bound = ModelBoundBackend(backend, "qwen2.5:0.5b")
        payload = {
            "model": "qwen-auto",
            "messages": [{"role": "user", "content": "Hi"}],
            "stream": True,
        }
        original = copy.deepcopy(payload)

        session = await bound.open_stream(payload)
        assert await consume(session) == b"data: ok\n\ndata: [DONE]\n\n"
        assert backend.open_calls[0]["model"] == "qwen2.5:0.5b"
        assert backend.open_calls[0]["stream"] is True
        assert payload == original
        assert backend.close_calls >= 1

    asyncio.run(scenario())


def test_fallback_retries_before_stream_opens():
    async def scenario():
        failed = FakeStreamBackend(open_error=httpx.ConnectError("backend A down"))
        healthy = FakeStreamBackend(chunks=[b"data: B\n\n", b"data: [DONE]\n\n"])
        router = FallbackRouter(FakePriority(failed, healthy))

        session = await router.open_stream({"stream": True})
        assert await consume(session) == b"data: B\n\ndata: [DONE]\n\n"
        assert len(failed.open_calls) == 1
        assert len(healthy.open_calls) == 1
        assert healthy.close_calls >= 1

    asyncio.run(scenario())


def test_fallback_retries_http_503_before_stream_opens():
    async def scenario():
        request = httpx.Request("POST", "http://upstream-a/v1/chat/completions")
        response = httpx.Response(503, request=request)
        failed = FakeStreamBackend(
            open_error=httpx.HTTPStatusError("unavailable", request=request, response=response)
        )
        healthy = FakeStreamBackend()
        router = FallbackRouter(FakePriority(failed, healthy))

        assert b"[DONE]" in await consume(await router.open_stream({"stream": True}))
        assert len(failed.open_calls) == 1
        assert len(healthy.open_calls) == 1

    asyncio.run(scenario())


def test_no_fallback_after_stream_is_open_even_if_body_fails():
    async def scenario():
        first = FakeStreamBackend(chunks=[b"data: first\n\n", httpx.ReadError("connection lost")])
        second = FakeStreamBackend(chunks=[b"data: second\n\n"])
        router = FallbackRouter(FakePriority(first, second))
        session = await router.open_stream({"stream": True})
        try:
            with pytest.raises(httpx.ReadError):
                await consume(session)
        finally:
            await session.close()
        assert len(first.open_calls) == 1
        assert second.open_calls == []  # Mixing tokens from another backend is forbidden.
        assert first.close_calls >= 1

    asyncio.run(scenario())


def test_circuit_open_failure_then_blocks_new_streams():
    async def scenario():
        failed = FakeStreamBackend(open_error=httpx.ConnectError("offline"))
        breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=60.0)
        wrapped = CircuitBreakerBackend(failed, breaker)

        with pytest.raises(httpx.ConnectError):
            await wrapped.open_stream({"stream": True})
        assert breaker.state == CircuitState.OPEN
        with pytest.raises(CircuitOpenError):
            await wrapped.open_stream({"stream": True})
        assert len(failed.open_calls) == 1

    asyncio.run(scenario())


def test_metrics_and_circuit_wrappers_do_not_swallow_stream():
    async def scenario():
        underlying = FakeStreamBackend(
            chunks=[b"data: one\n\n", b"data: two\n\n", b"data: [DONE]\n\n"]
        )
        breaker = CircuitBreaker(failure_threshold=3, recovery_timeout=10.0)
        wrapped = MetricsBackend(CircuitBreakerBackend(underlying, breaker), "test-stream-routing")

        session = await wrapped.open_stream({"stream": True})
        assert await consume(session) == b"data: one\n\ndata: two\n\ndata: [DONE]\n\n"
        assert breaker.state == CircuitState.CLOSED
        assert len(underlying.open_calls) == 1
        assert underlying.close_calls >= 1

    asyncio.run(scenario())


def test_circuit_records_network_failure_during_stream_body():
    async def scenario():
        underlying = FakeStreamBackend(
            chunks=[b"data: first\n\n", httpx.ReadError("upstream disconnected")]
        )
        breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=60.0)
        wrapped = CircuitBreakerBackend(underlying, breaker)

        session = await wrapped.open_stream({"stream": True})
        with pytest.raises(httpx.ReadError):
            await consume(session)
        assert breaker.state == CircuitState.OPEN
        assert underlying.close_calls >= 1

    asyncio.run(scenario())
