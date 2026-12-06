"""Tests for the SSE transport boundary in gateway.backends.ollama.

Contract expected from the implementation:
    await OllamaBackend(...).open_stream(payload) -> StreamSession
    StreamSession.iterator: AsyncIterator[bytes]
    await StreamSession.close() closes upstream HTTP response

These tests make no real HTTP requests and do not require Ollama or Redis.
"""

import asyncio
import json

import httpx
import pytest

from gateway.backends.ollama import OllamaBackend

UPSTREAM_URL = "http://test-ollama/v1/chat/completions"
REQUEST = {
    "model": "qwen2.5:0.5b",
    "messages": [{"role": "user", "content": "Hi"}],
    "stream": True,
}


class TrackedStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.iterations = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.iterations += 1
            yield chunk

    async def aclose(self):
        self.closed = True


def test_open_stream_is_lazy_preserves_bytes_and_closes_response():
    async def scenario():
        frames = [
            b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n',
            b'data: [DONE]\n\n',
        ]
        body = TrackedStream(frames)
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert request.url == httpx.URL(UPSTREAM_URL)
            seen.append(json.loads(request.content))
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, stream=body
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaBackend(client, UPSTREAM_URL)
            stream = await adapter.open_stream(REQUEST)
            try:
                # Starting a stream must not read the whole model answer.
                assert body.iterations == 0
                chunks = [chunk async for chunk in stream.iterator]
                assert b"".join(chunks) == b"".join(frames)
            finally:
                await stream.close()

        assert seen == [REQUEST]
        assert body.closed

    asyncio.run(scenario())


def test_upstream_http_error_raised_before_streaming_and_connection_closed():
    async def scenario():
        body = TrackedStream([b'{"error":"overloaded"}'])

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, stream=body)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaBackend(client, UPSTREAM_URL)
            with pytest.raises(httpx.HTTPStatusError) as exc:
                await adapter.open_stream(REQUEST)
            assert exc.value.response.status_code == 503

        assert body.closed

    asyncio.run(scenario())


def test_open_stream_does_not_mutate_caller_payload():
    async def scenario():
        body = TrackedStream([b'data: [DONE]\n\n'])
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured.update(json.loads(request.content))
            return httpx.Response(200, stream=body)

        payload = dict(REQUEST)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaBackend(client, UPSTREAM_URL)
            stream = await adapter.open_stream(payload)
            try:
                _ = [item async for item in stream.iterator]
            finally:
                await stream.close()
        assert payload == REQUEST
        assert captured == REQUEST

    asyncio.run(scenario())
