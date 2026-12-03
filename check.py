from gateway.config import load_config
from gateway.backends.factory import build_backends
from gateway.routing.builder import build_model_routers

import httpx

config = load_config("configs/backends.yaml")

client = httpx.AsyncClient()

backends = build_backends(config, client)
routers = build_model_routers(config, backends)

for model_name, router in routers.items():
    print(
        model_name,
        type(router).__name__,
        type(router.router).__name__,
    )
