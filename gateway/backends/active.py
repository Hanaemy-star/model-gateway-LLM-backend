"""Track requests in flight on each physical LLM backend.

The registry is shared by all logical model aliases in one Gateway process.
A streaming request remains active until its upstream session is closed.
"""

from collections.abc import Iterable
from prometheus_client import Gauge

from gateway.backends.base import BaseBackend
from gateway.backends.stream import StreamSession


BACKEND_INFLIGHT = Gauge(
    "gateway_backend_inflight_requests",
    "Number of requests currently running on each physical LLM backend",
    ["backend"],
)


class ActiveRequestRegistry:
    def __init__(self, backend_names: Iterable[str]) -> None:
        self._active: dict[str, int] = {name: 0 for name in backend_names}
        for name in self._active:
            BACKEND_INFLIGHT.labels(backend=name).set(0)

    def get(self, backend_name: str) -> int:
        return self._active[backend_name]

    def snapshot(self) -> dict[str, int]:
        return self._active.copy()

    def start(self, backend_name: str) -> None:
        self._active[backend_name] += 1
        BACKEND_INFLIGHT.labels(backend=backend_name).set(self._active[backend_name])

    def finish(self, backend_name: str) -> None:
        if self._active[backend_name] <= 0:
            raise RuntimeError(f"Active request counter underflow: {backend_name}")
        self._active[backend_name] -= 1
        BACKEND_INFLIGHT.labels(backend=backend_name).set(self._active[backend_name])


class ActiveRequestsBackend(BaseBackend):
    """Measure the whole request lifetime, not just stream opening time."""

    def __init__(
        self,
        backend: BaseBackend,
        backend_name: str,
        registry: ActiveRequestRegistry,
    ):
        self.backend = backend
        self.backend_name = backend_name
        self.registry = registry

    async def generate(self, payload: dict) -> dict:
        self.registry.start(self.backend_name)
        try:
            return await self.backend.generate(payload)
        finally:
            self.registry.finish(self.backend_name)

    async def open_stream(self, payload: dict) -> StreamSession:
        self.registry.start(self.backend_name)
        try:
            session = await self.backend.open_stream(payload)
        except BaseException:
            self.registry.finish(self.backend_name)
            raise

        closed = False

        async def close_once() -> None:
            nonlocal closed
            if closed:
                return
            closed = True
            try:
                await session.close()
            finally:
                self.registry.finish(self.backend_name)

        async def chunks():
            try:
                async for chunk in session.iterator:
                    yield chunk
            finally:
                await close_once()

        return StreamSession(iterator=chunks(), close=close_once)
