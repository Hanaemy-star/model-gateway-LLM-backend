"""Конкурентные тесты FallbackRouter. Не требуются Ollama, сервер или GPU."""

import asyncio
from collections import defaultdict

import httpx

from gateway.backends.base import BaseBackend
from gateway.routing.fallback import FallbackRouter
from gateway.routing.router import RoundRobinRouter


class FakeBackend(BaseBackend):
    def __init__(self, name, calls, *, fail=False):
        self.name = name
        self.calls = calls
        self.fail = fail

    async def generate(self, payload: dict) -> dict:
        self.calls[payload["request_id"]].append(self.name)
        # Принудительно даём другим корутинам возможность работать.
        await asyncio.sleep(0)
        if self.fail:
            raise httpx.ConnectError(f"{self.name} is unavailable")
        return {"backend": self.name, "request_id": payload["request_id"]}


def test_concurrent_requests_rotate_first_candidate():
    """Стартовые бэкенды 6 запросов: A, B, C, A, B, C."""

    async def scenario():
        calls = defaultdict(list)
        backends = [FakeBackend(name, calls) for name in ("A", "B", "C")]
        fallback = FallbackRouter(RoundRobinRouter(backends))

        results = await asyncio.gather(
            *(fallback.generate({"request_id": f"r{i}"}) for i in range(6))
        )

        assert [response["backend"] for response in results] == [
            "A", "B", "C", "A", "B", "C"
        ]
        assert all(len(calls[f"r{i}"]) == 1 for i in range(6))

    asyncio.run(scenario())


def test_interleaved_fallback_never_retries_the_same_backend():
    """Два одновременных запроса при отказе обоих серверов обходят A/B ровно по разу."""

    async def scenario():
        calls = defaultdict(list)
        both_started = asyncio.Event()
        unblock = asyncio.Event()
        attempts = 0

        class PausingFailedBackend(BaseBackend):
            def __init__(self, name):
                self.name = name

            async def generate(self, payload: dict) -> dict:
                nonlocal attempts
                calls[payload["request_id"]].append(self.name)
                attempts += 1
                if attempts == 2:
                    both_started.set()
                await unblock.wait()
                raise httpx.ConnectError(f"{self.name} unavailable")

        fallback = FallbackRouter(
            RoundRobinRouter([PausingFailedBackend("A"), PausingFailedBackend("B")])
        )
        first = asyncio.create_task(fallback.generate({"request_id": "r1"}))
        second = asyncio.create_task(fallback.generate({"request_id": "r2"}))
        try:
            await asyncio.wait_for(both_started.wait(), timeout=2)
        finally:
            unblock.set()

        outcomes = await asyncio.wait_for(
            asyncio.gather(first, second, return_exceptions=True), timeout=2
        )
        assert all(isinstance(outcome, httpx.ConnectError) for outcome in outcomes)
        assert calls["r1"] == ["A", "B"]
        assert calls["r2"] == ["B", "A"]

    asyncio.run(scenario())


def test_delayed_first_request_keeps_its_own_fallback_order():
    """Пока r1 ждёт A, r2 проходит через B. После отказа r1 обязан перейти на B."""

    async def scenario():
        calls = defaultdict(list)
        first_in_a = asyncio.Event()
        let_a_fail = asyncio.Event()

        class SlowFailedA(BaseBackend):
            async def generate(self, payload: dict) -> dict:
                calls[payload["request_id"]].append("A")
                first_in_a.set()
                await let_a_fail.wait()
                raise httpx.ConnectError("A unavailable")

        fallback = FallbackRouter(
            RoundRobinRouter([SlowFailedA(), FakeBackend("B", calls)])
        )
        first = asyncio.create_task(fallback.generate({"request_id": "r1"}))
        try:
            await asyncio.wait_for(first_in_a.wait(), timeout=2)
            # r1 сейчас ожидает ответа A. r2 меняет общий индекс, но не план r1.
            second_result = await asyncio.wait_for(
                fallback.generate({"request_id": "r2"}), timeout=2
            )
        finally:
            let_a_fail.set()

        first_result = await asyncio.wait_for(first, timeout=2)
        assert second_result["backend"] == "B"
        assert first_result["backend"] == "B"
        assert calls["r1"] == ["A", "B"]
        assert calls["r2"] == ["B"]

    asyncio.run(scenario())
