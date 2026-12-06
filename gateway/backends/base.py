
from abc import ABC, abstractmethod

from gateway.backends.stream import StreamSession

class BaseBackend(ABC):

    @abstractmethod
    async def generate(self, payload: dict) -> dict:
        pass

async def open_stream(
    self,
    payload: dict,
) -> StreamSession:
    raise NotImplementedError(
        "Streaming is not supported by this backend"
    )
