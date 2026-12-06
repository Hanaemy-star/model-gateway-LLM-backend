"""Physical backend health checks and health-aware routing (no live Ollama)."""

import asyncio
from collections import Counter

import httpx
import pytest

from gateway.backends.base import BaseBackend
from gateway.backends.stream import StreamSession
from gateway.config import BackendConfig, BackendRef, GatewayConfig
from gateway.health import (
    BackendHealthChecker,
    BackendHealthRegistry,
    models_url,
)
from gateway.routing.builder import build_model_routers
from gateway.routing.fallback import NoHealthyBackendsError
from gateway.routing.priority_weighted import PriorityWeightedRouter


class FakeBackend(BaseBackend):
    def __init__(self, name):
        self.name = name
        self.calls = 0

    async def generate(self, payload):
        self.calls += 1
        return {"backend": self.name}

    async def open_stream(self, payload):
        self.calls += 1

        async def chunks():
            yield b'data: {"ok":true}\n\n'

        async def close():
            pass

        return StreamSession(iterator=chunks(), close=close)


def settings():
    return {
        "a": BackendConfig(
            type="ollama", endpoint_url="http://a.test/v1/chat/completions", model="small"
        ),
        "b": BackendConfig(
            type="ollama", endpoint_url="http://b.test/v1/chat/completions", model="small"
        ),
    }


def test_model_urls_use_openai_compatible_path_and_preserve_api_prefix():
    assert (
        models_url("http://localhost:11434/v1/chat/completions")
        == "http://localhost:11434/v1/models"
    )
    assert (
        models_url("https://example.test/llm/v1/chat/completions?x=1")
        == "https://example.test/llm/v1/models"
    )
    with pytest.raises(ValueError):
        models_url("http://localhost:11434/api/generate")


def test_hysteresis_three_failures_two_successes_and_consecutive_streaks():
    state = BackendHealthRegistry(["a"])
    state.record_result("a", False)
    state.record_result("a", False)
    assert state.is_healthy("a")
    state.record_result("a", True)  # breaks the failure streak
    state.record_result("a", False)
    state.record_result("a", False)
    assert state.is_healthy("a")
    state.record_result("a", False)
    assert not state.is_healthy("a")
    state.record_result("a", True)
    assert not state.is_healthy("a")
    state.record_result("a", False)  # breaks recovery streak
    state.record_result("a", True)
    assert not state.is_healthy("a")
    state.record_result("a", True)
    assert state.is_healthy("a")
    assert state.snapshot()["a"]["consecutive_failures"] == 0


def test_checker_probes_each_physical_backend_once_per_round():
    calls = []

    def reply(request: httpx.Request):
        calls.append((request.url.host, request.url.path, request.method))
        if request.url.host == "a.test":
            return httpx.Response(200, json={"data": [{"id": "small"}]})
        return httpx.Response(503)

    async def run():
        registry = BackendHealthRegistry(["a", "b"])
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            checker = BackendHealthChecker(client, settings(), registry)
            for _ in range(3):
                await checker.check_once()
        assert registry.is_healthy("a")
        assert not registry.is_healthy("b")

    asyncio.run(run())
    assert Counter(calls) == Counter(
        {
            ("a.test", "/v1/models", "GET"): 3,
            ("b.test", "/v1/models", "GET"): 3,
        }
    )


def test_200_without_configured_model_does_not_count_as_healthy():
    async def run():
        registry = BackendHealthRegistry(["a"])
        cfg = {"a": settings()["a"]}
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={"data": [{"id": "wrong-model"}]})
            )
        ) as client:
            checker = BackendHealthChecker(client, cfg, registry)
            for _ in range(3):
                await checker.check_once()
        assert not registry.is_healthy("a")

    asyncio.run(run())


def test_unhealthy_backend_is_recovered_by_background_probes_alone():
    online = {"value": False}

    def reply(request):
        if online["value"]:
            return httpx.Response(200, json={"data": [{"id": "small"}]})
        return httpx.Response(503)

    async def run():
        registry = BackendHealthRegistry(["a"])
        cfg = {"a": settings()["a"]}
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            checker = BackendHealthChecker(client, cfg, registry)
            for _ in range(3):
                await checker.check_once()
            assert not registry.is_healthy("a")
            online["value"] = True
            await checker.check_once()
            assert not registry.is_healthy("a")
            await checker.check_once()
            assert registry.is_healthy("a")

    asyncio.run(run())


def test_health_aware_weighted_router_preserves_order_when_healthy():
    refs = [BackendRef(name="a", priority=1, weight=4), BackendRef(name="b", priority=1, weight=1)]
    backends = {name: FakeBackend(name) for name in ("a", "b")}
    registry = BackendHealthRegistry(backends)
    router = PriorityWeightedRouter(refs, backends, health_registry=registry)
    names = [router.get_attempt_order()[0].name for _ in range(5)]
    assert names == ["a", "a", "b", "a", "a"]
    for _ in range(3):
        registry.record_result("a", False)
    assert [b.name for b in router.get_attempt_order()] == ["b"]
    for _ in range(2):
        registry.record_result("a", True)
    assert set(b.name for b in router.get_attempt_order()) == {"a", "b"}


def test_health_filter_preserves_priority_and_fallback_order():
    refs = [
        BackendRef(name="a", priority=1, weight=4),
        BackendRef(name="b", priority=1, weight=1),
        BackendRef(name="reserve", priority=2, weight=1),
    ]
    backends = {name: FakeBackend(name) for name in ("a", "b", "reserve")}
    registry = BackendHealthRegistry(backends)
    for _ in range(3):
        registry.record_result("a", False)
    router = PriorityWeightedRouter(refs, backends, registry)
    assert [b.name for b in router.get_attempt_order()] == ["b", "reserve"]


def test_shared_physical_state_between_two_logical_aliases_and_503_if_all_down():
    cfg = GatewayConfig.model_validate(
        {
            "backends": {
                name: {
                    "type": "ollama",
                    "model": "small",
                    "endpoint_url": f"http://{name}.test/v1/chat/completions",
                }
                for name in ("a", "b")
            },
            "models": {
                alias: {
                    "backends": [
                        {"name": "a", "priority": 1, "weight": 1},
                        {"name": "b", "priority": 1, "weight": 1},
                    ]
                }
                for alias in ("first", "second")
            },
        }
    )
    backends = {name: FakeBackend(name) for name in ("a", "b")}
    registry = BackendHealthRegistry(backends)
    routers = build_model_routers(cfg, backends, health_registry=registry)
    for _ in range(3):
        registry.record_result("a", False)
    for router in routers.values():
        assert router.router.get_attempt_order() == [router.router.backends["b"]]
    for _ in range(3):
        registry.record_result("b", False)

    async def run():
        with pytest.raises(NoHealthyBackendsError):
            await routers["first"].generate({"model": "first"})
        with pytest.raises(NoHealthyBackendsError):
            await routers["second"].open_stream({"model": "second", "stream": True})

    asyncio.run(run())
    assert sum(backend.calls for backend in backends.values()) == 0


def test_periodic_task_can_start_and_stop_without_leaking():
    async def run():
        calls = 0
        second_probe_completed = asyncio.Event()

        def reply(request):
            nonlocal calls
            calls += 1

            if calls >= 2:
                second_probe_completed.set()

            return httpx.Response(
                200,
                json={"data": [{"id": "small"}]},
            )

        registry = BackendHealthRegistry(["a"])
        cfg = {"a": settings()["a"]}

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            checker = BackendHealthChecker(
                client,
                cfg,
                registry,
                interval_seconds=0.01,
            )

            checker.start()
            task = checker._task

            try:
                await asyncio.wait_for(
                    second_probe_completed.wait(),
                    timeout=2.0,
                )

                assert registry.is_healthy("a")

            finally:
                await checker.stop()

            assert task is not None
            assert task.done()
            assert checker._task is None

        return calls

    calls = asyncio.run(run())
    assert calls >= 2


def test_health_checker_sends_api_key_to_openai_compatible_probe(monkeypatch):
    monkeypatch.setenv("HEALTH_PROBE_KEY", "health-secret")
    calls = []

    def reply(request):
        calls.append(request)
        return httpx.Response(200, json={"data": [{"id": "remote-model"}]})

    async def run():
        cfg = {
            "remote": BackendConfig(
                type="openai_compatible",
                endpoint_url="https://remote.test/api/v1/chat/completions",
                model="remote-model",
                api_key_env="HEALTH_PROBE_KEY",
            )
        }
        registry = BackendHealthRegistry(["remote"])
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            checker = BackendHealthChecker(client, cfg, registry)
            await checker.check_once()
        assert registry.is_healthy("remote")

    asyncio.run(run())
    assert len(calls) == 1
    assert calls[0].url.path == "/api/v1/models"
    assert calls[0].headers["authorization"] == "Bearer health-secret"


def test_health_checker_skips_backends_with_health_check_disabled():
    calls = []

    def reply(request):
        calls.append(request)
        return httpx.Response(503)

    async def run():
        cfg = {
            "cloud": BackendConfig(
                type="openai_compatible",
                endpoint_url="https://cloud.test/api/v1/chat/completions",
                model="openrouter/free",
                health_check=False,
            )
        }
        registry = BackendHealthRegistry(["cloud"])
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            checker = BackendHealthChecker(client, cfg, registry)
            await checker.check_once()
        assert registry.is_healthy("cloud")

    asyncio.run(run())
    assert calls == []
