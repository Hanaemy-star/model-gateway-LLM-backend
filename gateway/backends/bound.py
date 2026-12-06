from gateway.backends.base import BaseBackend
from gateway.backends.stream import StreamSession

class ModelBoundBackend(BaseBackend):
    def __init__(
        self,
        backend: BaseBackend,
        physical_model: str
    ):

        self.backend = backend
        self.model = physical_model

    async def generate(self, payload: dict) -> dict:
        payload_copy = payload.copy()
        payload_copy["model"] = self.model

        return await self.backend.generate(payload_copy)

    async def open_stream(
            self,
            payload: dict,
    ) -> StreamSession:
        payload_copy = payload.copy()
        payload_copy["model"] = self.model

        return await self.backend.open_stream(payload_copy)
