import httpx
import asyncio

from gateway.backends.base import BaseBackend
from gateway.routing.router import RoundRobinRouter


class FallbackRouter(BaseBackend):
    def __init__(self, 
                 router: RoundRobinRouter
                 ):
        self.router = router
        self.max_attempts = router.num_backends
    
    async def generate(self, payload: dict) -> dict:
        for attempt in range(self.max_attempts):
            try:
                response = await self.router.generate(payload)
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