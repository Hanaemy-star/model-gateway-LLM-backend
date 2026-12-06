import httpx

from .base import BaseBackend

from gateway.backends.stream import StreamSession


class OllamaBackend(BaseBackend):
    def __init__(
        self,
        client: httpx.AsyncClient,
        endpoint_url: str
    ):
        
        self.client = client
        self.endpoint_url = endpoint_url

    async def generate(self, payload: dict) -> dict:
        response = await self.client.post(
                        self.endpoint_url,
                        json=payload,
                    )

        response.raise_for_status()

        return response.json()
    
    async def open_stream(
        self,
        payload: dict,
    ) -> StreamSession:
        request = self.client.build_request(
            "POST",
            self.endpoint_url,
            json=payload,
        )
        response = await self.client.send(
            request,
            stream=True,
        )
        try:
            response.raise_for_status()

            return StreamSession(
                    iterator=response.aiter_bytes(),
                    close=response.aclose,
                   )
        except:
            await response.aclose()
            raise
