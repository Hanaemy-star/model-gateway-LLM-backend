import httpx

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend
from gateway.backends.ollama import OllamaBackend
from gateway.config import GatewayConfig
from gateway.routing.circuit_breaker import CircuitBreaker
from gateway.backends.metrics import MetricsBackend

def build_backends(
    config: GatewayConfig,
    client: httpx.AsyncClient,
) -> dict[str, BaseBackend]:
    adapters = {}

    for backend_name, backend_config in config.backends.items():
        if backend_config.type == "ollama":
            backend = OllamaBackend(client, backend_config.endpoint_url)
            breaker = CircuitBreaker(failure_threshold=3, recovery_timeout=10.0)
            protected_backend = CircuitBreakerBackend(backend, breaker)
            
            adapters[backend_name] = MetricsBackend(protected_backend, backend_name)
        else:
            raise ValueError(
                f"Неподдерживаемый тип бэкенда: {backend_config.type}"
            )
    return adapters
