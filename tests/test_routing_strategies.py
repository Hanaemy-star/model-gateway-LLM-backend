"""Least-busy and prompt-length routing: no Redis or live Ollama required."""

import asyncio

import httpx
import pytest
from pydantic import ValidationError

from gateway.backends.active import ActiveRequestRegistry, ActiveRequestsBackend
from gateway.backends.base import BaseBackend
from gateway.backends.stream import StreamSession
from gateway.config import BackendRef, GatewayConfig
from gateway.health import BackendHealthRegistry
from gateway.routing.builder import build_model_routers
from gateway.routing.fallback import NoHealthyBackendsError
from gateway.routing.least_busy import LeastBusyRouter
from gateway.routing.priority_weighted import PriorityWeightedRouter
from gateway.routing.prompt_length import PromptLengthRouter, prompt_length


class FakeBackend(BaseBackend):
    def __init__(self, name, error=None):
        self.name = name
        self.error = error
        self.calls = []
        self.close_calls = 0

    async def generate(self, payload):
        self.calls.append(payload.copy())
        if self.error is not None:
            raise self.error
        return {"backend": self.name}

    async def open_stream(self, payload):
        self.calls.append(payload.copy())
        if self.error is not None:
            raise self.error

        async def chunks():
            yield b'data: {"choices": []}\n\n'
            yield b"data: [DONE]\n\n"

        async def close():
            self.close_calls += 1

        return StreamSession(iterator=chunks(), close=close)


class BlockingBackend(FakeBackend):
    def __init__(self, name):
        super().__init__(name)
        self.started = asyncio.Event()
        self.resume = asyncio.Event()

    async def generate(self, payload):
        self.calls.append(payload.copy())
        self.started.set()
        await self.resume.wait()
        return {"backend": self.name}


def config(strategy="weighted", **options):
    return GatewayConfig.model_validate(
        {
            "backends": {
                name: {
                    "type": "ollama",
                    "endpoint_url": f"http://{name}.example/v1/chat/completions",
                    "model": f"physical-{name}",
                }
                for name in ("a", "b")
            },
            "models": {
                alias: {
                    "strategy": strategy,
                    "backends": [
                        {"name": "a", "priority": 1, "weight": 1},
                        {"name": "b", "priority": 1, "weight": 1},
                    ],
                    **options,
                }
                for alias in ("first", "second")
            },
        }
    )


def payload(text="Hi", *, model="first"):
    return {"model": model, "messages": [{"role": "user", "content": text}]}


def test_existing_weighted_behavior_is_default_and_still_alternates():
    cfg = config()
    backends = {name: FakeBackend(name) for name in ("a", "b")}
    routers = build_model_routers(cfg, backends)
    assert isinstance(routers["first"].router, PriorityWeightedRouter)

    async def scenario():
        return [(await routers["first"].generate(payload()))["backend"] for _ in range(4)]

    assert asyncio.run(scenario()) == ["a", "b", "a", "b"]


def test_least_busy_ties_rotate_between_equal_load_backends():
    cfg = config("least_busy")
    backends = {name: FakeBackend(name) for name in ("a", "b")}
    routers = build_model_routers(cfg, backends)
    assert isinstance(routers["first"].router, LeastBusyRouter)

    async def scenario():
        return [(await routers["first"].generate(payload()))["backend"] for _ in range(4)]

    assert asyncio.run(scenario()) == ["a", "b", "a", "b"]


def test_least_busy_counts_real_active_work_across_logical_aliases():
    async def scenario():
        busy = BlockingBackend("a")
        free = FakeBackend("b")
        active = ActiveRequestRegistry(["a", "b"])
        routers = build_model_routers(
            config("least_busy"),
            {"a": busy, "b": free},
            active_registry=active,
        )
        first = asyncio.create_task(routers["first"].generate(payload()))
        await asyncio.wait_for(busy.started.wait(), timeout=1.0)
        assert active.snapshot() == {"a": 1, "b": 0}

        # A second alias must see the same busy physical server.
        second = await routers["second"].generate(payload(model="second"))
        assert second == {"backend": "b"}
        assert active.snapshot() == {"a": 1, "b": 0}
        busy.resume.set()
        assert await first == {"backend": "a"}
        assert active.snapshot() == {"a": 0, "b": 0}
        assert busy.calls[0]["model"] == "physical-a"
        assert free.calls[0]["model"] == "physical-b"

    asyncio.run(scenario())


def test_open_stream_remains_active_until_closed_even_before_reading():
    async def scenario():
        inner = FakeBackend("a")
        state = ActiveRequestRegistry(["a"])
        wrapped = ActiveRequestsBackend(inner, "a", state)
        session = await wrapped.open_stream(payload())
        assert state.get("a") == 1
        await session.close()
        await session.close()  # Closing twice is safe.
        assert state.get("a") == 0
        assert inner.close_calls == 1

    asyncio.run(scenario())


def test_streaming_active_during_iteration_and_freed_on_success():
    async def scenario():
        state = ActiveRequestRegistry(["a"])
        inner = FakeBackend("a")
        wrapper = ActiveRequestsBackend(inner, "a", state)
        session = await wrapper.open_stream(payload())
        assert state.get("a") == 1
        parts = []
        async for part in session.iterator:
            assert state.get("a") == 1
            parts.append(part)
        assert len(parts) == 2
        assert state.get("a") == 0
        await session.close()
        assert inner.close_calls == 1

    asyncio.run(scenario())


def test_failed_generate_and_failed_stream_open_reset_active_count():
    async def scenario():
        state = ActiveRequestRegistry(["a"])
        broken = ActiveRequestsBackend(
            FakeBackend("a", httpx.ConnectError("offline")),
            "a",
            state,
        )
        with pytest.raises(httpx.ConnectError):
            await broken.generate(payload())
        assert state.get("a") == 0
        with pytest.raises(httpx.ConnectError):
            await broken.open_stream(payload())
        assert state.get("a") == 0

    asyncio.run(scenario())


def test_prompt_length_all_messages_and_both_boundaries():
    assert prompt_length({"messages": [{"content": "short"}, {"content": "example"}]}) == 12
    assert (
        prompt_length(
            {
                "messages": [
                    {
                        "content": [
                            {"type": "text", "text": "abc"},
                            {"type": "image_url", "image_url": {"url": "x"}},
                        ]
                    }
                ]
            }
        )
        == 3
    )

    cfg = config("prompt_length", short_backend="a", long_backend="b", prompt_threshold_chars=8)
    backends = {name: FakeBackend(name) for name in ("a", "b")}
    routers = build_model_routers(cfg, backends)
    assert isinstance(routers["first"].router, PromptLengthRouter)

    async def scenario():
        short = await routers["first"].generate(payload("12345678"))
        long = await routers["first"].generate(payload("123456789"))
        return short, long

    short, long = asyncio.run(scenario())
    assert short == {"backend": "a"}
    assert long == {"backend": "b"}


def test_prompt_length_falls_back_if_selected_backend_unhealthy():
    cfg = config("prompt_length", short_backend="a", long_backend="b", prompt_threshold_chars=3)
    health = BackendHealthRegistry(["a", "b"])
    for _ in range(3):
        health.record_result("b", False)
    backends = {name: FakeBackend(name) for name in ("a", "b")}
    routers = build_model_routers(cfg, backends, health_registry=health)
    assert asyncio.run(routers["first"].generate(payload("long prompt"))) == {"backend": "a"}
    assert backends["b"].calls == []


def test_least_busy_does_not_send_requests_to_unhealthy_backend():
    cfg = config("least_busy")
    health = BackendHealthRegistry(["a", "b"])
    for _ in range(3):
        health.record_result("a", False)
    backends = {name: FakeBackend(name) for name in ("a", "b")}
    routers = build_model_routers(cfg, backends, health_registry=health)
    assert asyncio.run(routers["first"].generate(payload())) == {"backend": "b"}
    assert backends["a"].calls == []


def test_no_healthy_backends_raise_in_both_strategies():
    for strategy, opts in [
        ("least_busy", {}),
        ("prompt_length", {"short_backend": "a", "long_backend": "b"}),
    ]:
        state = BackendHealthRegistry(["a", "b"])
        for name in ("a", "b"):
            for _ in range(3):
                state.record_result(name, False)
        routers = build_model_routers(
            config(strategy, **opts),
            {name: FakeBackend(name) for name in ("a", "b")},
            health_registry=state,
        )
        with pytest.raises(NoHealthyBackendsError):
            asyncio.run(routers["first"].generate(payload()))


def test_prompt_length_preserves_priority_before_preference():
    refs = [
        BackendRef(name="a", priority=1, weight=1),
        BackendRef(name="b", priority=2, weight=1),
    ]
    backend_a = FakeBackend("a")
    backend_b = FakeBackend("b")
    router = PromptLengthRouter(
        refs,
        {"a": backend_a, "b": backend_b},
        short_backend="a",
        long_backend="b",
        threshold_chars=3,
    )
    assert router.get_request_order(payload("long")) == [backend_a, backend_b]


def test_fallback_still_retries_on_connection_failure_under_new_strategies():
    for strategy, opts in [
        ("least_busy", {}),
        ("prompt_length", {"short_backend": "a", "long_backend": "b", "prompt_threshold_chars": 3}),
    ]:
        broken = FakeBackend("a", httpx.ConnectError("offline"))
        working = FakeBackend("b")
        routers = build_model_routers(config(strategy, **opts), {"a": broken, "b": working})
        assert asyncio.run(routers["first"].generate(payload("Hi"))) == {"backend": "b"}


def test_streaming_fallback_preserves_last_good_stream_and_releases_counters():
    async def scenario():
        backends = {
            "a": FakeBackend("a", httpx.ConnectError("offline")),
            "b": FakeBackend("b"),
        }
        active = ActiveRequestRegistry(backends)
        routers = build_model_routers(
            config("least_busy"),
            backends,
            active_registry=active,
        )
        session = await routers["first"].open_stream(payload())
        assert active.snapshot() == {"a": 0, "b": 1}
        output = b"".join([part async for part in session.iterator])
        await session.close()
        assert output.endswith(b"[DONE]\n\n")
        assert active.snapshot() == {"a": 0, "b": 0}

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "bad",
    [
        {"strategy": "prompt_length"},
        {"strategy": "prompt_length", "short_backend": "a", "long_backend": "a"},
        {"strategy": "prompt_length", "short_backend": "a", "long_backend": "unknown"},
        {"strategy": "nonexistent"},
        {
            "strategy": "prompt_length",
            "short_backend": "a",
            "long_backend": "b",
            "prompt_threshold_chars": 0,
        },
    ],
)
def test_invalid_routing_configs_fail_early(bad):
    with pytest.raises(ValidationError):
        config(**bad)


def test_duplicate_physical_candidate_is_rejected():
    cfg = {
        "backends": {
            "a": {
                "type": "ollama",
                "endpoint_url": "http://a/v1/chat/completions",
                "model": "small",
            }
        },
        "models": {
            "alias": {
                "backends": [
                    {"name": "a", "priority": 1, "weight": 1},
                    {"name": "a", "priority": 1, "weight": 1},
                ]
            }
        },
    }
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate(cfg)
