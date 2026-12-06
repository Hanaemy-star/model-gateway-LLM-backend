"""Choose a low-load backend within each priority tier."""

from gateway.backends.active import ActiveRequestRegistry
from gateway.backends.base import BaseBackend
from gateway.config import BackendRef
from gateway.health import BackendHealthRegistry
from gateway.routing.priority_weighted import PriorityWeightedRouter


class LeastBusyRouter(PriorityWeightedRouter):
    def __init__(
        self,
        candidates: list[BackendRef],
        backends: dict[str, BaseBackend],
        active_registry: ActiveRequestRegistry,
        health_registry: BackendHealthRegistry | None = None,
    ):
        super().__init__(candidates, backends, health_registry=health_registry)
        self.active_registry = active_registry
        self._tie_turn: dict[int, int] = {}

    def get_request_order(self, payload: dict) -> list[BaseBackend]:
        order: list[BaseBackend] = []

        for index, balancer in enumerate(self.balancer):
            healthy = [
                candidate for candidate in balancer.candidates
                if self.health_registry is None
                or self.health_registry.is_healthy(candidate.name)
            ]
            if not healthy:
                continue

            # Rotate ties rather than always selecting the first server.
            turn = self._tie_turn.get(index, 0) % len(healthy)
            rotated = healthy[turn:] + healthy[:turn]
            self._tie_turn[index] = self._tie_turn.get(index, 0) + 1
            rotated.sort(key=lambda candidate: self.active_registry.get(candidate.name))
            order.extend(self.backends[candidate.name] for candidate in rotated)

        return order
