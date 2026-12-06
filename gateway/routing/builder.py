from gateway.backends.base import BaseBackend
from gateway.backends.bound import ModelBoundBackend
from gateway.config import GatewayConfig
from gateway.health import BackendHealthRegistry
from gateway.registry import ModelRegistry
from gateway.routing.fallback import FallbackRouter
from gateway.routing.priority_weighted import PriorityWeightedRouter


def build_model_routers(
    config: GatewayConfig,
    backends: dict[str, BaseBackend],
    health_registry: BackendHealthRegistry | None = None,
) -> dict[str, FallbackRouter]:
    registry = ModelRegistry(config)
    routers: dict[str, FallbackRouter] = {}

    for model_name in config.models:
        candidates = registry.get_candidates(model_name)
        if not candidates:
            raise ValueError(f"У модели '{model_name}' нет доступных бэкендов")

        bound_backends: dict[str, BaseBackend] = {}
        for ref in candidates:
            adapter = backends[ref.name]
            physical_name = config.backends[ref.name].model
            bound_backends[ref.name] = ModelBoundBackend(adapter, physical_name)

        weighted_router = PriorityWeightedRouter(
            candidates,
            bound_backends,
            health_registry=health_registry,
        )
        routers[model_name] = FallbackRouter(weighted_router)

    return routers
