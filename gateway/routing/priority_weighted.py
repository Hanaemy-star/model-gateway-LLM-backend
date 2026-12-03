from gateway.backends.base import BaseBackend
from gateway.config import BackendRef
from gateway.routing.priority import group_by_priority
from gateway.routing.weighted import SmoothWeightedRoundRobin


class PriorityWeightedRouter:

    def __init__(
        self,
        candidates: list[BackendRef],
        backends: dict[str, BaseBackend],
    ):
        if not candidates:
            raise ValueError("At least one backend is required")

        self.balancer = []
        for priority_list in group_by_priority(candidates):
            self.balancer.append(SmoothWeightedRoundRobin(priority_list))
        
        self.backends = backends
        self.num_backends = len(candidates)
    
    def get_attempt_order(self) -> list[BaseBackend]:
        order_list = []
        for balancer in self.balancer:
            primary = balancer.next_backend()
            order_list.append(self.backends[primary.name])
            for candidate in balancer.candidates:
                if candidate != primary:
                    order_list.append(self.backends[candidate.name])
        return order_list
