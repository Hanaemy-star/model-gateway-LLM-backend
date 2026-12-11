import copy
import time
from collections import OrderedDict
from typing import Any


class InMemoryTTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int):
        if ttl_seconds <= 0:
            raise ValueError("time to live must be greater then zero")
        if isinstance(max_entries, bool) or not isinstance(max_entries, int):
            raise TypeError("capacity must be an integer")
        if max_entries <= 0:
            raise ValueError("time to live must be greater then zero")

        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self.cache_order: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()

    def get(self, key: str) -> dict | None:
        if self.cache_order.get(key) is None:
            return None
        if time.monotonic() - self.cache_order[key][0] >= self.ttl_seconds:
            self.cache_order.pop(key)
            return None
        self.cache_order.move_to_end(key, last=True)

        return copy.deepcopy(self.cache_order[key][1])

    def put(self, key: str, value: dict) -> None:
        self.cache_order[key] = (time.monotonic(), copy.deepcopy(value))
        self.cache_order.move_to_end(key)
        if len(self.cache_order) > self.max_entries:
            self.cache_order.popitem(last=False)
