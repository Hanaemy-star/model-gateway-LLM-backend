import httpx

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitOpenError
from gateway.backends.stream import StreamSession


class NoHealthyBackendsError(httpx.ConnectError):
    """All configured backends are excluded by health checks."""


class FallbackRouter(BaseBackend):
    def __init__(self, router):
        self.router = router
        self.max_attempts = router.num_backends

    def _order(self, payload: dict) -> list[BaseBackend]:
        chooser = getattr(self.router, "get_request_order", None)
        if chooser is not None:
            return chooser(payload)
        return self.router.get_attempt_order()

    async def generate(self, payload: dict) -> dict:
        backends_order = self._order(payload)
        if not backends_order:
            raise NoHealthyBackendsError("No healthy LLM backends")

        for attempt, backend in enumerate(backends_order):
            try:
                return await backend.generate(payload)
            except (httpx.ConnectError, httpx.TimeoutException, httpx.ProtocolError):
                if attempt == len(backends_order) - 1:
                    raise
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status != 429 and not (500 <= status < 600):
                    raise
                if attempt == len(backends_order) - 1:
                    raise
        raise RuntimeError("Unreachable fallback state")

    async def open_stream(self, payload: dict) -> StreamSession:
        backends_order = self._order(payload)
        if not backends_order:
            raise NoHealthyBackendsError("No healthy LLM backends")

        last_exc: Exception | None = None
        for backend in backends_order:
            try:
                return await backend.open_stream(payload)
            except (
                httpx.ConnectError,
                httpx.TimeoutException,
                httpx.ProtocolError,
                CircuitOpenError,
            ) as exc:
                last_exc = exc
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status != 429 and not (500 <= status < 600):
                    raise
                last_exc = exc
        assert last_exc is not None
        raise last_exc
