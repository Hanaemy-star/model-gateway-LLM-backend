"""Tests for PriorityWeightedRouter and integration with FallbackRouter.

Place in tests/test_priority_weighted.py and run:
    uv run python -m pytest tests/test_priority_weighted.py -v

Contract from the routing lesson:
    PriorityWeightedRouter(candidates: list[BackendRef], backends: dict[str, BaseBackend])
    .get_attempt_order() -> list[BaseBackend]
    .num_backends -> int

No Ollama instance, network access or GPU required.
"""

import asyncio
from collections import Counter, defaultdict

import httpx
import pytest

from gateway.backends.base import BaseBackend
from gateway.config import BackendRef
from gateway.routing.fallback import FallbackRouter
from gateway.routing.priority_weighted import PriorityWeightedRouter


class FakeBackend(BaseBackend):
    def __init__(self, name: str, outcome: Exception | None = None):
        self.name = name
        self.outcome = outcome
        self.calls = 0

    async def generate(self, payload: dict) -> dict:
        self.calls += 1
        if self.outcome is not None:
            raise self.outcome
        return {"backend": self.name}


def ref(name: str, priority: int = 1, weight: int = 1) -> BackendRef:
    return BackendRef(name=name, priority=priority, weight=weight)


def create_router(*candidates: BackendRef, **outcomes: Exception):
    backends = {
        item.name: FakeBackend(item.name, outcomes.get(item.name))
        for item in candidates
    }
    router = PriorityWeightedRouter(list(candidates), backends)
    return router, backends


def order_names(router: PriorityWeightedRouter) -> list[str]:
    return [backend.name for backend in router.get_attempt_order()]


def test_empty_candidate_list_raises_value_error():
    with pytest.raises(ValueError):
        PriorityWeightedRouter([], {})


def test_num_backends_matches_candidate_count():
    router, _ = create_router(ref("C", 3), ref("A", 1), ref("B", 1))
    assert router.num_backends == 3


def test_one_backend_is_always_selected():
    router, backends = create_router(ref("only", priority=5, weight=7))
    for _ in range(10):
        assert router.get_attempt_order() == [backends["only"]]


def test_priority_groups_are_sorted_and_ties_preserve_original_order():
    # Input intentionally NOT sorted by priority. Within priority=1 B precedes D.
    candidates = [
        ref("C", priority=3, weight=100),
        ref("B", priority=1, weight=1),
        ref("A", priority=2, weight=100),
        ref("D", priority=1, weight=4),
    ]
    router, backends = create_router(*candidates)
    assert order_names(router) == ["D", "B", "A", "C"]
    # The returned items must be actual backend adapters, not BackendRef objects.
    another_order = router.get_attempt_order()
    assert all(item is backends[item.name] for item in another_order)


def test_high_weight_at_lower_priority_never_overrides_priority():
    router, _ = create_router(
        ref("reserve", priority=2, weight=1000),
        ref("A", priority=1, weight=4),
        ref("B", priority=1, weight=1),
    )
    for _ in range(50):
        order = order_names(router)
        assert set(order[:2]) == {"A", "B"}
        assert order[-1] == "reserve"


def test_smooth_weighted_distribution_in_first_position():
    router, _ = create_router(ref("A", weight=4), ref("B", weight=1))
    first_choices = [order_names(router)[0] for _ in range(10)]
    assert first_choices == ["A", "A", "B", "A", "A"] * 2
    assert Counter(first_choices) == {"A": 8, "B": 2}


def test_equal_weights_alternate_and_preserve_input_tie_break():
    router, _ = create_router(ref("B", weight=1), ref("A", weight=1))
    first_choices = [order_names(router)[0] for _ in range(6)]
    assert first_choices == ["B", "A", "B", "A", "B", "A"]


def test_each_priority_group_keeps_its_own_smooth_weighted_state():
    router, _ = create_router(
        ref("A", priority=1, weight=4),
        ref("B", priority=1, weight=1),
        ref("C", priority=2, weight=2),
        ref("D", priority=2, weight=1),
    )
    orders = [order_names(router) for _ in range(6)]
    assert [row[0] for row in orders] == ["A", "A", "B", "A", "A", "A"]
    assert [row[2] for row in orders] == ["C", "D", "C", "C", "D", "C"]
    for row in orders:
        assert set(row[:2]) == {"A", "B"}
        assert set(row[2:]) == {"C", "D"}


def test_every_order_contains_each_candidate_exactly_once():
    router, _ = create_router(
        ref("C", priority=2, weight=50),
        ref("A", priority=1, weight=10),
        ref("D", priority=3, weight=3),
        ref("B", priority=1, weight=1),
    )
    for _ in range(100):
        names = order_names(router)
        assert len(names) == len(set(names)) == 4
        assert set(names) == {"A", "B", "C", "D"}


def test_get_attempt_order_returns_new_list_not_internal_mutable_state():
    router, _ = create_router(ref("A", weight=4), ref("B", weight=1))
    first = router.get_attempt_order()
    first.clear()
    second = router.get_attempt_order()
    assert len(second) == 2
    assert {backend.name for backend in second} == {"A", "B"}
    assert first is not second


def test_original_candidate_list_and_models_are_unchanged():
    candidates = [ref("B", priority=2, weight=100), ref("A", priority=1, weight=4)]
    before = [(item.name, item.priority, item.weight) for item in candidates]
    backends = {item.name: FakeBackend(item.name) for item in candidates}
    router = PriorityWeightedRouter(candidates, backends)
    for _ in range(20):
        router.get_attempt_order()
    assert [(item.name, item.priority, item.weight) for item in candidates] == before


def test_two_router_instances_do_not_share_smooth_weighted_state():
    candidates = [ref("A", weight=4), ref("B", weight=1)]
    first, _ = create_router(*candidates)
    second, _ = create_router(*candidates)
    assert [order_names(first)[0] for _ in range(3)] == ["A", "A", "B"]
    assert [order_names(second)[0] for _ in range(3)] == ["A", "A", "B"]


def test_router_does_not_send_requests_when_only_building_attempt_order():
    router, backends = create_router(ref("A", weight=4), ref("B", weight=1))
    for _ in range(5):
        router.get_attempt_order()
    assert all(backend.calls == 0 for backend in backends.values())


def test_fallback_stops_on_first_success_without_touching_reserve():
    router, backends = create_router(
        ref("A", priority=1, weight=4),
        ref("B", priority=1, weight=1),
        ref("reserve", priority=2, weight=100),
    )
    result = asyncio.run(FallbackRouter(router).generate({"model": "test"}))
    assert result == {"backend": "A"}
    assert [backends[name].calls for name in ("A", "B", "reserve")] == [1, 0, 0]


def test_fallback_retries_remaining_primary_before_reserve():
    router, backends = create_router(
        ref("A", priority=1, weight=4),
        ref("B", priority=1, weight=1),
        ref("reserve", priority=2, weight=100),
        A=httpx.ConnectError("A unavailable"),
    )
    result = asyncio.run(FallbackRouter(router).generate({"model": "test"}))
    assert result == {"backend": "B"}
    assert [backends[name].calls for name in ("A", "B", "reserve")] == [1, 1, 0]


def test_fallback_enters_reserve_only_after_all_primary_backends_fail():
    router, backends = create_router(
        ref("A", priority=1, weight=4),
        ref("B", priority=1, weight=1),
        ref("reserve", priority=2, weight=100),
        A=httpx.ConnectError("A unavailable"),
        B=httpx.ReadTimeout("B timed out"),
    )
    result = asyncio.run(FallbackRouter(router).generate({"model": "test"}))
    assert result == {"backend": "reserve"}
    assert [backends[name].calls for name in ("A", "B", "reserve")] == [1, 1, 1]


def test_concurrent_fallback_calls_keep_unique_per_request_order():
    traces: dict[int, list[str]] = defaultdict(list)

    class FailingBackend(BaseBackend):
        def __init__(self, name: str):
            self.name = name

        async def generate(self, payload: dict) -> dict:
            traces[payload["request_id"]].append(self.name)
            await asyncio.sleep(0)  # Deterministic opportunity for interleaving
            raise httpx.ConnectError(f"{self.name} is offline")

    router = PriorityWeightedRouter(
        [ref("A", 1, 4), ref("B", 1, 1), ref("reserve", 2, 100)],
        {name: FailingBackend(name) for name in ("A", "B", "reserve")},
    )
    fallback = FallbackRouter(router)

    async def one_request(request_id: int) -> None:
        with pytest.raises(httpx.ConnectError):
            await fallback.generate({"request_id": request_id})

    async def scenario() -> None:
        await asyncio.gather(*(one_request(i) for i in range(10)))

    asyncio.run(scenario())
    assert len(traces) == 10
    for names in traces.values():
        assert len(names) == len(set(names)) == 3
        assert set(names[:2]) == {"A", "B"}
        assert names[-1] == "reserve"
    assert Counter(names[0] for names in traces.values()) == {"A": 8, "B": 2}
