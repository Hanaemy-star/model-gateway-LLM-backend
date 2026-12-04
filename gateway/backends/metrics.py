import time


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

