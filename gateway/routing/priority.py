from gateway.config import BackendRef
from collections import defaultdict


def group_by_priority(candidates: list[BackendRef]) -> list[list[BackendRef]]:

    sorted_backend = sorted(candidates, key=lambda x: x.priority)
    priority_dict: defaultdict[int, list[BackendRef]] = defaultdict(list)
    for backend in sorted_backend:
        priority_dict[backend.priority].append(backend)

    return list(priority_dict.values())
