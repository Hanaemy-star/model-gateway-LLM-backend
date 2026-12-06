"""Adapter for servers exposing the OpenAI Chat Completions HTTP API.

Used by llama.cpp, vLLM and hosted OpenAI-compatible providers. API keys are
read from environment variables at process startup and are never stored in YAML.
"""

import os

import httpx

from gateway.backends.base import BaseBackend
from gateway.backends.stream import StreamSession


class OpenAICompatibleBackend(BaseBackend):
    def __init__(
        self,
        client: httpx.AsyncClient,
        endpoint_url: str,
        api_key_env: str | None = None,
    ):
        self.client = client
        self.endpoint_url = endpoint_url
        self.headers: dict[str, str] = {}

        if api_key_env:
            api_key = os.getenv(api_key_env)
            if api_key:
                self.headers["Authorization"] = f"Bearer {api_key}"

    async def generate(self, payload: dict) -> dict:
        response = await self.client.post(
            self.endpoint_url,
            json=payload,
            headers=self.headers,
        )
        response.raise_for_status()
        return response.json()

    async def open_stream(self, payload: dict) -> StreamSession:
        request = self.client.build_request(
            "POST",
            self.endpoint_url,
            json=payload,
            headers=self.headers,
        )
        response = await self.client.send(request, stream=True)
        try:
            response.raise_for_status()
            return StreamSession(
                iterator=response.aiter_bytes(),
                close=response.aclose,
            )
        except BaseException:
            await response.aclose()
            raise
