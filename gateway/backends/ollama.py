"""Ollama adapter.

Ollama exposes an OpenAI-compatible Chat Completions endpoint, so transport
and streaming behavior are shared with OpenAICompatibleBackend.
"""

import httpx

from gateway.backends.openai_compatible import OpenAICompatibleBackend


class OllamaBackend(OpenAICompatibleBackend):
    def __init__(self, client: httpx.AsyncClient, endpoint_url: str):
        super().__init__(client=client, endpoint_url=endpoint_url)
