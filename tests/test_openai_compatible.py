"""Generic OpenAI-compatible adapter tests; no live inference service required."""

import json

import httpx
import pytest

from gateway.backends.factory import build_backends
from gateway.backends.openai_compatible import OpenAICompatibleBackend
from gateway.backends.ollama import OllamaBackend
from gateway.config import GatewayConfig


ENDPOINT = "https://upstream.test/v1/chat/completions"
PAYLOAD = {
    "model": "physical-model",
    "messages": [{"role": "user", "content": "hello"}],
    "stream": False,
}
RESPONSE = {
    "id": "chatcmpl-test",
    "object": "chat.completion",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "hello"}}],
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_openai_compatible_generate_sends_bearer_token(monkeypatch):
    monkeypatch.setenv("TEST_UPSTREAM_API_KEY", "secret-value")
    received = {}

    def handler(request: httpx.Request) -> httpx.Response:
        received["authorization"] = request.headers.get("authorization")
        received["payload"] = json.loads(request.content)
        return httpx.Response(200, json=RESPONSE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(
            client,
            ENDPOINT,
            api_key_env="TEST_UPSTREAM_API_KEY",
        )
        result = await backend.generate(PAYLOAD)

    assert result == RESPONSE
    assert received["authorization"] == "Bearer secret-value"
    assert received["payload"] == PAYLOAD


@pytest.mark.anyio
async def test_openai_compatible_generate_without_key_does_not_send_auth(monkeypatch):
    monkeypatch.delenv("MISSING_UPSTREAM_API_KEY", raising=False)
    received = {}

    def handler(request: httpx.Request) -> httpx.Response:
        received["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, json=RESPONSE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(
            client,
            ENDPOINT,
            api_key_env="MISSING_UPSTREAM_API_KEY",
        )
        await backend.generate(PAYLOAD)

    assert received["authorization"] is None


@pytest.mark.anyio
async def test_openai_compatible_stream_forwards_auth_and_closes_response(monkeypatch):
    monkeypatch.setenv("TEST_STREAM_API_KEY", "stream-secret")
    received = {}

    def handler(request: httpx.Request) -> httpx.Response:
        received["authorization"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b'data: {"choices":[]}\\n\\ndata: [DONE]\\n\\n',
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(
            client,
            ENDPOINT,
            api_key_env="TEST_STREAM_API_KEY",
        )
        session = await backend.open_stream({**PAYLOAD, "stream": True})
        content = b"".join([chunk async for chunk in session.iterator])
        await session.close()

    assert received["authorization"] == "Bearer stream-secret"
    assert b"data: [DONE]" in content


@pytest.mark.anyio
async def test_openai_compatible_propagates_upstream_status():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(client, ENDPOINT)
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await backend.generate(PAYLOAD)

    assert exc_info.value.response.status_code == 503


def test_factory_builds_openai_compatible_backend():
    config = GatewayConfig.model_validate(
        {
            "backends": {
                "remote": {
                    "type": "openai_compatible",
                    "endpoint_url": ENDPOINT,
                    "model": "remote-model",
                }
            },
            "models": {
                "remote-model": {"backends": [{"name": "remote", "priority": 1, "weight": 1}]}
            },
        }
    )

    async def scenario():
        async with httpx.AsyncClient() as client:
            return build_backends(config, client)

    import asyncio

    backends = asyncio.run(scenario())
    # Factory decorators preserve the same shared backend contract.
    assert isinstance(backends["remote"].backend.backend, OpenAICompatibleBackend)


def test_ollama_adapter_remains_backward_compatible():
    async def scenario():
        async with httpx.AsyncClient() as client:
            return OllamaBackend(client, ENDPOINT)

    import asyncio

    assert isinstance(asyncio.run(scenario()), OllamaBackend)
