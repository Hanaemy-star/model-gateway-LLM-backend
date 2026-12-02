import httpx

from gateway.backends.base import BaseBackend
from gateway.routing.circuit_breaker import CircuitBreaker


# error handler
class CircuitOpenError(httpx.ConnectError):
    pass

class CircuitBreakerBackend(BaseBackend):
    def __init__(self,
                 backend: BaseBackend,
                 breaker: CircuitBreaker
                 ):

        self.backend = backend
        self.breaker = breaker

    async def generate(self, payload: dict) -> dict:
        if self.breaker.allow_request():
            request_epoch = self.breaker.epoch
            try:
                response = await self.backend.generate(payload)
            except (httpx.ConnectError, httpx.TimeoutException):
                if request_epoch == self.breaker.epoch:
                    self.breaker.record_failure()
                raise
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                if status_code in (503, 504):
                    if request_epoch == self.breaker.epoch:
                        self.breaker.record_failure()
                    raise
                if request_epoch == self.breaker.epoch:
                    self.breaker.record_success()
                raise
            if request_epoch == self.breaker.epoch:
                self.breaker.record_success()
            return response
        raise CircuitOpenError("Circuit breaker is OPEN")
            
