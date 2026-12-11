"""Background checks of physical OpenAI-compatible LLM backends.

Checks GET /v1/models (including the configured model), rather than generating
new tokens. Results are shared across all logical model aliases.
"""

import asyncio
import logging
import os
from dataclasses import dataclass
from collections.abc import Iterable
from urllib.parse import urlsplit, urlunsplit

import httpx
from prometheus_client import Counter, Gauge

from gateway.config import BackendConfig

logger = logging.getLogger(__name__)

BACKEND_HEALTH = Gauge(
    "gateway_backend_healthy",
    "1 if a backend is available to routing, 0 otherwise",
    ["backend"],
)
BACKEND_CHECKS = Counter(
    "gateway_backend_health_checks_total",
    "Periodic health check results",
    ["backend", "result"],
)


@dataclass
class BackendHealth:
    healthy: bool = True
    consecutive_failures: int = 0
    consecutive_successes: int = 0


class BackendHealthRegistry:
    def __init__(
        self,
        backend_names: Iterable[str],
        failure_threshold: int = 3,
        recovery_threshold: int = 2,
    ):
        if failure_threshold < 1 or recovery_threshold < 1:
            raise ValueError("Health thresholds must be positive")
        self.failure_threshold = failure_threshold
        self.recovery_threshold = recovery_threshold
        self.backends = {name: BackendHealth() for name in backend_names}
        for name in self.backends:
            BACKEND_HEALTH.labels(backend=name).set(1)

    def is_healthy(self, backend_name: str) -> bool:
        return self.backends[backend_name].healthy

    def record_result(self, backend_name: str, ok: bool) -> None:
        state = self.backends[backend_name]
        old_health = state.healthy

        if ok:
            state.consecutive_failures = 0
            if state.healthy:
                state.consecutive_successes = 0
            else:
                state.consecutive_successes += 1
                if state.consecutive_successes >= self.recovery_threshold:
                    state.healthy = True
                    state.consecutive_successes = 0
        else:
            state.consecutive_successes = 0
            state.consecutive_failures += 1
            if state.consecutive_failures >= self.failure_threshold:
                state.healthy = False

        BACKEND_CHECKS.labels(
            backend=backend_name,
            result="success" if ok else "failure",
        ).inc()
        BACKEND_HEALTH.labels(backend=backend_name).set(int(state.healthy))
        if old_health != state.healthy:
            logger.warning(
                "Backend health changed: backend=%s healthy=%s",
                backend_name,
                state.healthy,
            )

    def snapshot(self) -> dict[str, dict[str, int | bool]]:
        return {
            name: {
                "healthy": state.healthy,
                "consecutive_failures": state.consecutive_failures,
                "consecutive_successes": state.consecutive_successes,
            }
            for name, state in self.backends.items()
        }


def models_url(completion_url: str) -> str:
    """Change /v1/chat/completions into /v1/models, preserving an API prefix."""
    parsed = urlsplit(completion_url)
    suffix = "/v1/chat/completions"
    if not parsed.scheme or not parsed.netloc or not parsed.path.rstrip("/").endswith(suffix):
        raise ValueError(f"Unsupported OpenAI endpoint URL: {completion_url}")
    prefix = parsed.path.rstrip("/")[: -len(suffix)]
    return urlunsplit((parsed.scheme, parsed.netloc, prefix + "/v1/models", "", ""))


class BackendHealthChecker:
    def __init__(
        self,
        client: httpx.AsyncClient,
        backends: dict[str, BackendConfig],
        registry: BackendHealthRegistry,
        interval_seconds: float = 5.0,
        timeout_seconds: float = 2.0,
    ):
        if interval_seconds <= 0 or timeout_seconds <= 0:
            raise ValueError("Health intervals and timeouts must be positive")
        if set(backends) != set(registry.backends):
            raise ValueError("Backend names in config and registry must match")
        self.client = client
        self.registry = registry
        self.interval_seconds = interval_seconds
        self.timeout_seconds = timeout_seconds
        self.probes = {
            name: (models_url(config.endpoint_url), config.model)
            for name, config in backends.items()
            if config.health_check
        }
        self.probe_headers: dict[str, dict[str, str]] = {}
        for name, config in backends.items():
            headers: dict[str, str] = {}
            if config.api_key_env:
                api_key = os.getenv(config.api_key_env)
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
            self.probe_headers[name] = headers
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._round_lock = asyncio.Lock()

    async def _probe(
        self,
        name: str,
        url: str,
        model: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        try:
            response = await self.client.get(
                url,
                headers=headers,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            body = response.json()
            models = body.get("data", []) if isinstance(body, dict) else []
            ok = isinstance(models, list) and any(
                isinstance(item, dict) and item.get("id") == model for item in models
            )
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            ok = False
            logger.debug("Health probe failed: backend=%s error=%s", name, exc)
        self.registry.record_result(name, ok)

    async def check_once(self) -> None:
        async with self._round_lock:
            await asyncio.gather(
                *(
                    self._probe(name, url, model, self.probe_headers.get(name))
                    for name, (url, model) in self.probes.items()
                )
            )

    async def _run(self) -> None:
        while not self._stop.is_set():
            await self.check_once()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                pass

    def start(self) -> None:
        if self._task is not None:
            raise RuntimeError("Health checker is already running")
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="gateway-health-checker")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        try:
            await self._task
        finally:
            self._task = None
