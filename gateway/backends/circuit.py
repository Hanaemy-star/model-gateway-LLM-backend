import httpx
import asyncio

from gateway.backends.base import BaseBackend
from gateway.routing.circuit_breaker import CircuitBreaker
from gateway.backends.stream import StreamSession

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
            

    async def open_stream(self, payload: dict) -> StreamSession:
        if not self.breaker.allow_request():
            raise CircuitOpenError("Circuit breaker is OPEN")

        request_epoch = self.breaker.epoch

        try:
            session = await self.backend.open_stream(payload)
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

        recorded = False
        closed = False

        async def close_once() -> None:
            nonlocal closed
            if not closed:
                closed = True
                await session.close()

        async def guarded_iterator():
            nonlocal recorded
            try:
                async for chunk in session.iterator:
                    yield chunk
            except (httpx.NetworkError, httpx.TimeoutException, httpx.ProtocolError):
                if not recorded and request_epoch == self.breaker.epoch:
                    recorded = True
                    self.breaker.record_failure()
                raise
            except httpx.HTTPStatusError as exc:
                if not recorded and request_epoch == self.breaker.epoch:
                    recorded = True
                    if exc.response.status_code in (503, 504):
                        self.breaker.record_failure()
                    else:
                        self.breaker.record_success()
                raise
            except asyncio.CancelledError:
                if not recorded and request_epoch == self.breaker.epoch:
                    recorded = True
                    self.breaker.record_success()
                raise
            else:
                if not recorded and request_epoch == self.breaker.epoch:
                    recorded = True
                    self.breaker.record_success()
            finally:
                await close_once()

        return StreamSession(
            iterator=guarded_iterator(),
            close=close_once,
        )
