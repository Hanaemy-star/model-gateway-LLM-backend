"""Regression tests for gateway.cache.InMemoryTTLCache.

Run: uv run python -m pytest tests/test_cache_behavior.py -v
"""

import pytest
from gateway.cache import InMemoryTTLCache


def test_cache_miss():
    cache = InMemoryTTLCache(ttl_seconds=60, max_entries=2)
    assert cache.get("unknown") is None


def test_put_and_get():
    cache = InMemoryTTLCache(ttl_seconds=60, max_entries=2)
    cache.put("A", {"answer": 42})
    assert cache.get("A") == {"answer": 42}


def test_lru_read_moves_key_to_end():
    cache = InMemoryTTLCache(ttl_seconds=60, max_entries=2)
    cache.put("A", {"id": "A"})
    cache.put("B", {"id": "B"})
    assert cache.get("A") == {"id": "A"}
    cache.put("C", {"id": "C"})
    assert cache.get("B") is None
    assert cache.get("A") == {"id": "A"}
    assert cache.get("C") == {"id": "C"}


def test_put_existing_key_refreshes_lru_position():
    cache = InMemoryTTLCache(ttl_seconds=60, max_entries=2)
    cache.put("A", {"version": 1})
    cache.put("B", {"version": 1})
    cache.put("A", {"version": 2})  # A is now most recently used
    cache.put("C", {"version": 1})
    assert cache.get("A") == {"version": 2}
    assert cache.get("B") is None
    assert cache.get("C") == {"version": 1}


def test_get_returns_defensive_deep_copy():
    cache = InMemoryTTLCache(ttl_seconds=60, max_entries=2)
    cache.put("A", {"nested": {"tokens": [1]}})
    result = cache.get("A")
    result["nested"]["tokens"].append(2)
    assert cache.get("A") == {"nested": {"tokens": [1]}}


def test_put_stores_defensive_deep_copy():
    cache = InMemoryTTLCache(ttl_seconds=60, max_entries=2)
    original = {"nested": {"tokens": [1]}}
    cache.put("A", original)
    original["nested"]["tokens"].append(2)
    assert cache.get("A") == {"nested": {"tokens": [1]}}


def test_ttl_expiration_without_sleep(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("gateway.cache.time.monotonic", lambda: clock[0])
    cache = InMemoryTTLCache(ttl_seconds=10, max_entries=2)
    cache.put("A", {"answer": 1})
    clock[0] = 109.9
    assert cache.get("A") == {"answer": 1}
    clock[0] = 110.0
    assert cache.get("A") is None


def test_reject_invalid_cache_settings():
    with pytest.raises(ValueError):
        InMemoryTTLCache(ttl_seconds=0, max_entries=2)
    with pytest.raises(ValueError):
        InMemoryTTLCache(ttl_seconds=10, max_entries=0)


def test_reject_fractional_capacity():
    with pytest.raises((ValueError, TypeError)):
        InMemoryTTLCache(ttl_seconds=10, max_entries=1.5)
