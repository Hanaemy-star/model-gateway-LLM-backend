from gateway.backends.base import BaseBackend
from gateway.config import BackendRef
from gateway.health import BackendHealthRegistry
from gateway.routing.priority import group_by_priority
from gateway.routing.weighted import SmoothWeightedRoundRobin


class PriorityWeightedRouter:
    def __init__(
        self,
        candidates: list[BackendRef],
        backends: dict[str, BaseBackend],
        health_registry: BackendHealthRegistry | None = None,
    ):
        if not candidates:
            raise ValueError("At least one backend is required")
        self.balancer = [
            SmoothWeightedRoundRobin(group)
            for group in group_by_priority(candidates)
        ]
        self.backends = backends
        self.num_backends = len(candidates)
        self.health_registry = health_registry
        # Keep a separate weighted state for each healthy subset.
        self._filtered_balancers: dict[tuple[str, ...], SmoothWeightedRoundRobin] = {}

    def get_attempt_order(self) -> list[BaseBackend]:
        order_list = []
        for balancer in self.balancer:
            healthy = [
                candidate for candidate in balancer.candidates
                if self.health_registry is None
                or self.health_registry.is_healthy(candidate.name)
            ]
            if not healthy:
                continue

            if len(healthy) == len(balancer.candidates):
                selected = balancer.next_backend()
            else:
                key = tuple(candidate.name for candidate in healthy)
                if key not in self._filtered_balancers:
                    self._filtered_balancers[key] = SmoothWeightedRoundRobin(healthy)
                selected = self._filtered_balancers[key].next_backend()

            order_list.append(self.backends[selected.name])
            order_list.extend(
                self.backends[candidate.name]
                for candidate in healthy
                if candidate.name != selected.name
            )
        return order_list
