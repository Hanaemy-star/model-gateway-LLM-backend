import time

from gateway.backends.stream import StreamSession
from gateway.backends.base import BaseBackend
from prometheus_client import Counter
from prometheus_client import Histogram


BACKEND_ATTEMPTS = Counter(
    "gateway_backend_attempts_total",
    "Number of backend attempts",
    ["backend", "result"],
)

BACKEND_DURATION = Histogram(
    "gateway_backend_duration_seconds",
    "Backend attempt duration in seconds",
    ["backend"],
)

class MetricsBackend(BaseBackend):
    def __init__(self,
                 backend: BaseBackend,
                 backend_name: str
                 ):
        self.backend = backend
        self.backend_name = backend_name

    async def generate(self,
                       payload: dict
                       ) -> dict:
        start = time.perf_counter()

        try:
            response = await self.backend.generate(payload)

            BACKEND_ATTEMPTS.labels(backend=self.backend_name,
                                    result="success"
                                    ).inc()
            return response
        except Exception:
            BACKEND_ATTEMPTS.labels(backend=self.backend_name,
                                    result="error"
                                    ).inc()
            raise
        finally:
            duration = time.perf_counter() - start

            BACKEND_DURATION.labels(
                            backend=self.backend_name
                            ).observe(duration)

    async def open_stream(self, payload: dict) -> StreamSession:
        start = time.perf_counter()
        try:
            session = await self.backend.open_stream(payload)
        except Exception:
            BACKEND_ATTEMPTS.labels(
                backend=self.backend_name,
                result="error",
            ).inc()
            BACKEND_DURATION.labels(
                backend=self.backend_name,
            ).observe(time.perf_counter() - start)
            raise

        recorded = False
        closed = False

        async def close_once() -> None:
            nonlocal closed, recorded
            if not recorded:
                recorded = True
                BACKEND_ATTEMPTS.labels(
                    backend=self.backend_name,
                    result="error",
                ).inc()
                BACKEND_DURATION.labels(
                    backend=self.backend_name,
                ).observe(time.perf_counter() - start)
            if not closed:
                closed = True
                await session.close()

        async def measured_iterator():
            nonlocal recorded
            try:
                async for chunk in session.iterator:
                    yield chunk
            except BaseException:
                if not recorded:
                    recorded = True
                    BACKEND_ATTEMPTS.labels(
                        backend=self.backend_name,
                        result="error",
                    ).inc()
                raise
            else:
                if not recorded:
                    recorded = True
                    BACKEND_ATTEMPTS.labels(
                        backend=self.backend_name,
                        result="success",
                    ).inc()
            finally:
                if not recorded:
                    recorded = True
                    BACKEND_ATTEMPTS.labels(
                        backend=self.backend_name,
                        result="error",
                    ).inc()
                BACKEND_DURATION.labels(
                    backend=self.backend_name,
                ).observe(time.perf_counter() - start)
                await close_once()

        return StreamSession(
            iterator=measured_iterator(),
            close=close_once,
        )
