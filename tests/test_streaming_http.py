"""HTTP-level Streaming SSE integration tests for the LLM Gateway.

Put into tests/test_streaming_http.py.
Requires running Redis for FastAPI lifespan; does not require running Ollama.
Expected interface: gateway.streaming.SSEUsageTracker.feed(bytes), .total_tokens;
FastAPI StreamingResponse with streaming quotas and router.open_stream().
"""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.backends.stream import StreamSession
from gateway.cache import InMemoryTTLCache
from gateway.main import app
from gateway.storage.api_keys import SQLiteAPIKeyStore
from gateway.storage.quota import SQLiteQuotaStore
from gateway.streaming import SSEUsageTracker


PAYLOAD = {
    "model": "qwen-auto",
    "messages": [{"role": "user", "content": "Привет"}],
    "temperature": 0.0,
    "max_tokens": 16,
    "stream": True,
}


def sse_event(obj: dict) -> bytes:
    return b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n"


TOKEN_EVENT = sse_event({"object": "chat.completion.chunk", "choices": [
    {"index": 0, "delta": {"content": "Привет"}, "finish_reason": None},
]})
USAGE_EVENT = sse_event({"choices": [], "usage": {
    "prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7,
}})
DONE_EVENT = b"data: [DONE]\n\n"
NORMAL_STREAM = TOKEN_EVENT + USAGE_EVENT + DONE_EVENT


class FakeStreamRouter:
    def __init__(self, chunks=None, open_error=None):
        self.chunks = list(chunks) if chunks is not None else [TOKEN_EVENT, USAGE_EVENT, DONE_EVENT]
        self.open_error = open_error
        self.open_calls = 0
        self.generate_calls = 0
        self.close_calls = 0
        self.payload = None

    async def generate(self, payload):
        self.generate_calls += 1
        raise AssertionError("stream=True must not call generate()")

    async def open_stream(self, payload):
        self.open_calls += 1
        self.payload = payload
        if self.open_error is not None:
            raise self.open_error

        async def chunks_iter():
            for chunk in self.chunks:
                if isinstance(chunk, BaseException):
                    raise chunk
                yield chunk

        async def close():
            self.close_calls += 1

        return StreamSession(iterator=chunks_iter(), close=close)


class AllowLimiter:
    def __init__(self):
        self.calls = 0

    async def allow_request(self, identity: str) -> bool:
        self.calls += 1
        return True


def setup_client(tmp_path, router=None, quota_limit=50_000):
    path = tmp_path / "gateway-streaming.sqlite"
    keys = SQLiteAPIKeyStore(path)
    quota = SQLiteQuotaStore(path)
    asyncio.run(keys.initialize())
    asyncio.run(quota.initialize())
    api_key = asyncio.run(keys.create_key("streaming-client"))
    principal = asyncio.run(keys.authenticate(api_key))
    assert principal is not None

    if quota_limit is not None:
        asyncio.run(quota.set_limit(principal.id, quota_limit))

    router = router or FakeStreamRouter()
    limiter = AllowLimiter()
    app.state.auth_store = keys
    app.state.quota_store = quota
    app.state.rate_limiter = limiter
    app.state.cache = InMemoryTTLCache(ttl_seconds=60, max_entries=100)
    app.state.routers[PAYLOAD["model"]] = router

    return {
        "headers": {"Authorization": f"Bearer {api_key}"},
        "key_id": principal.id,
        "quota": quota,
        "router": router,
        "limiter": limiter,
    }


def snapshot(ctx):
    return asyncio.run(ctx["quota"].get_snapshot(ctx["key_id"]))


def test_usage_parser_reads_arbitrarily_split_utf8_sse_events():
    tracker = SSEUsageTracker()
    for i in range(0, len(NORMAL_STREAM), 3):
        tracker.feed(NORMAL_STREAM[i : i + 3])
    assert tracker.total_tokens == 7


def test_usage_parser_understands_crlf_and_ignores_invalid_usage():
    tracker = SSEUsageTracker()
    first = sse_event({"usage": {"total_tokens": True}}).replace(b"\n", b"\r\n")
    valid = sse_event({"usage": {"total_tokens": 9}}).replace(b"\n", b"\r\n")
    data = first + valid + b"data: [DONE]\r\n\r\n"
    for i in range(0, len(data), 2):
        tracker.feed(data[i:i+2])
    assert tracker.total_tokens == 9


def test_streaming_http_preserves_sse_and_settles_exact_usage(tmp_path):
    # Deliberately break an event in the middle to test network fragmentation.
    raw = NORMAL_STREAM
    chunks = [raw[:13], raw[13:77], raw[77:113], raw[113:]]
    router = FakeStreamRouter(chunks=chunks)

    with TestClient(app) as client:
        ctx = setup_client(tmp_path, router)
        with client.stream("POST", "/v1/chat/completions", json=PAYLOAD,
                           headers=ctx["headers"]) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            received = b"".join(response.iter_bytes())

    assert received == raw
    assert router.open_calls == 1
    assert router.generate_calls == 0
    assert router.close_calls >= 1
    assert router.payload["stream"] is True
    assert router.payload["stream_options"]["include_usage"] is True
    quota = snapshot(ctx)
    assert quota.tokens_used == 7
    assert quota.tokens_reserved == 0


def test_stream_without_usage_charges_reservation_and_closes(tmp_path):
    router = FakeStreamRouter(chunks=[TOKEN_EVENT, DONE_EVENT])
    with TestClient(app) as client:
        ctx = setup_client(tmp_path, router)
        response = client.post("/v1/chat/completions", json=PAYLOAD,
                               headers=ctx["headers"])
    assert response.status_code == 200
    quota = snapshot(ctx)
    assert quota.tokens_used >= PAYLOAD["max_tokens"]
    assert quota.tokens_reserved == 0
    assert router.close_calls >= 1


def test_stream_has_no_quota_and_never_opens_upstream(tmp_path):
    router = FakeStreamRouter()
    with TestClient(app) as client:
        ctx = setup_client(tmp_path, router, quota_limit=None)
        response = client.post("/v1/chat/completions", json=PAYLOAD,
                               headers=ctx["headers"])
    assert response.status_code == 429
    assert router.open_calls == 0
    assert snapshot(ctx) is None


def test_stream_open_connection_failure_returns_503_and_settles(tmp_path):
    router = FakeStreamRouter(open_error=httpx.ConnectError("upstream offline"))
    with TestClient(app) as client:
        ctx = setup_client(tmp_path, router)
        response = client.post("/v1/chat/completions", json=PAYLOAD,
                               headers=ctx["headers"])
    assert response.status_code == 503  # No SSE headers were committed yet.
    quota = snapshot(ctx)
    assert quota.tokens_used >= PAYLOAD["max_tokens"]
    assert quota.tokens_reserved == 0
    assert router.open_calls == 1


def test_stream_is_not_cached_even_when_temperature_is_zero(tmp_path):
    router = FakeStreamRouter()
    with TestClient(app) as client:
        ctx = setup_client(tmp_path, router)
        first = client.post("/v1/chat/completions", json=PAYLOAD,
                            headers=ctx["headers"])
        second = client.post("/v1/chat/completions", json=PAYLOAD,
                             headers=ctx["headers"])
    assert first.status_code == second.status_code == 200
    assert router.open_calls == 2
    assert ctx["limiter"].calls == 2
    quota = snapshot(ctx)
    assert quota.tokens_used == 14  # 7 tokens per streamed generation.
    assert quota.tokens_reserved == 0


def test_stream_mid_body_failure_never_leaves_pending_reservation(tmp_path):
    router = FakeStreamRouter(chunks=[TOKEN_EVENT, httpx.ReadError("connection lost")])
    with TestClient(app) as client:
        ctx = setup_client(tmp_path, router)
        with pytest.raises(Exception):
            client.post("/v1/chat/completions", json=PAYLOAD,
                        headers=ctx["headers"])
    quota = snapshot(ctx)
    assert quota.tokens_reserved == 0
    assert quota.tokens_used >= PAYLOAD["max_tokens"]
    assert router.close_calls >= 1
