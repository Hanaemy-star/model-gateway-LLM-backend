import httpx
import asyncio

from gateway.backends.base import BaseBackend
from gateway.routing.router import RoundRobinRouter
from gateway.backends.stream import StreamSession
from gateway.backends.circuit import CircuitOpenError

class FallbackRouter(BaseBackend):
    def __init__(self, 
                 router: RoundRobinRouter
                 ):
        self.router = router
        self.max_attempts = router.num_backends
    
    async def generate(self, payload: dict) -> dict:
        backends_order = self.router.get_attempt_order()
        for attempt, backend in enumerate(backends_order):
            try:
                response = await backend.generate(payload)
                return response
            except (httpx.ConnectError, httpx.TimeoutException):
                if attempt == self.max_attempts - 1:
                    raise
                continue
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status not in (503, 504):
                    raise
                if attempt == self.max_attempts - 1:
                    raise
                continue


    async def open_stream(self, payload: dict) -> StreamSession:
        backends_order = self.router.get_attempt_order()
        if not backends_order:
            raise RuntimeError("No backends available")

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
                continue
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 429 or 500 <= status < 600:
                    last_exc = exc
                    continue
                raise

        assert last_exc is not None
        raise last_exc
