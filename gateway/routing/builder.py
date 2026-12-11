from gateway.backends.active import ActiveRequestRegistry, ActiveRequestsBackend
from gateway.backends.base import BaseBackend
from gateway.backends.bound import ModelBoundBackend
from gateway.config import GatewayConfig
from gateway.health import BackendHealthRegistry
from gateway.registry import ModelRegistry
from gateway.routing.fallback import FallbackRouter
from gateway.routing.least_busy import LeastBusyRouter
from gateway.routing.priority_weighted import PriorityWeightedRouter
from gateway.routing.prompt_length import PromptLengthRouter


def build_model_routers(
    config: GatewayConfig,
    backends: dict[str, BaseBackend],
    health_registry: BackendHealthRegistry | None = None,
    active_registry: ActiveRequestRegistry | None = None,
) -> dict[str, FallbackRouter]:
    registry = ModelRegistry(config)
    routers: dict[str, FallbackRouter] = {}

    if active_registry is None:
        active_registry = ActiveRequestRegistry(config.backends)

    # One physical adapter / active counter is shared across all model aliases.
    tracked_backends = {
        name: ActiveRequestsBackend(backends[name], name, active_registry)
        for name in config.backends
    }

    for model_name, model_config in config.models.items():
        candidates = registry.get_candidates(model_name)
        if not candidates:
            raise ValueError(f"У модели '{model_name}' нет доступных бэкендов")

        bound_backends: dict[str, BaseBackend] = {}
        for ref in candidates:
            physical_name = config.backends[ref.name].model
            bound_backends[ref.name] = ModelBoundBackend(
                tracked_backends[ref.name],
                physical_name,
            )

        router: PriorityWeightedRouter
        if model_config.strategy == "least_busy":
            router = LeastBusyRouter(
                candidates,
                bound_backends,
                active_registry,
                health_registry=health_registry,
            )
        elif model_config.strategy == "prompt_length":
            short_backend = model_config.short_backend
            long_backend = model_config.long_backend
            assert short_backend is not None and long_backend is not None
            router = PromptLengthRouter(
                candidates,
                bound_backends,
                short_backend=short_backend,
                long_backend=long_backend,
                threshold_chars=model_config.prompt_threshold_chars,
                health_registry=health_registry,
            )
        else:
            router = PriorityWeightedRouter(
                candidates,
                bound_backends,
                health_registry=health_registry,
            )

        routers[model_name] = FallbackRouter(router)

    return routers
