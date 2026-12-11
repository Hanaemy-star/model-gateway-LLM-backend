import httpx

from gateway.backends.base import BaseBackend
from gateway.backends.circuit import CircuitBreakerBackend
from gateway.backends.ollama import OllamaBackend
from gateway.backends.openai_compatible import OpenAICompatibleBackend
from gateway.config import GatewayConfig
from gateway.routing.circuit_breaker import CircuitBreaker
from gateway.backends.metrics import MetricsBackend


def build_backends(
    config: GatewayConfig,
    client: httpx.AsyncClient,
) -> dict[str, BaseBackend]:
    adapters: dict[str, BaseBackend] = {}

    for backend_name, backend_config in config.backends.items():
        backend: BaseBackend
        if backend_config.type == "ollama":
            backend = OllamaBackend(client, backend_config.endpoint_url)
        elif backend_config.type == "openai_compatible":
            backend = OpenAICompatibleBackend(
                client,
                backend_config.endpoint_url,
                api_key_env=backend_config.api_key_env,
            )
        else:
            raise ValueError(f"Неподдерживаемый тип бэкенда: {backend_config.type}")

        breaker = CircuitBreaker(failure_threshold=3, recovery_timeout=10.0)
        protected_backend = CircuitBreakerBackend(backend, breaker)
        adapters[backend_name] = MetricsBackend(protected_backend, backend_name)
    return adapters
