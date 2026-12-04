"""Tests for gateway.rate_limit.TokenBucketRateLimiter.

Contract: TokenBucketRateLimiter(capacity: int, refill_rate: float)
          .allow_request() -> bool
One permitted request spends exactly one token.
"""

from unittest.mock import patch

import pytest
from gateway.rate_limit import TokenBucketRateLimiter


@pytest.fixture
def fake_clock():
    now = [100.0]
    with patch("gateway.rate_limit.time.monotonic", side_effect=lambda: now[0]):
        yield now


def test_first_requests_use_initial_capacity(fake_clock):
    limiter = TokenBucketRateLimiter(capacity=3, refill_rate=1.0)
    assert [limiter.allow_request() for _ in range(4)] == [True, True, True, False]


def test_one_second_refills_one_token(fake_clock):
    limiter = TokenBucketRateLimiter(capacity=2, refill_rate=1.0)
    assert limiter.allow_request()
    assert limiter.allow_request()
    assert not limiter.allow_request()
    fake_clock[0] += 1.0
    assert limiter.allow_request()
    assert not limiter.allow_request()


def test_partial_refill_accumulates_between_calls(fake_clock):
    limiter = TokenBucketRateLimiter(capacity=1, refill_rate=2.0)
    assert limiter.allow_request()
    fake_clock[0] += 0.2
    assert not limiter.allow_request()
    fake_clock[0] += 0.3
    assert limiter.allow_request()
    assert not limiter.allow_request()


def test_rejected_calls_do_not_consume_tokens(fake_clock):
    limiter = TokenBucketRateLimiter(capacity=1, refill_rate=1.0)
    assert limiter.allow_request()
    for _ in range(5):
        assert not limiter.allow_request()
    fake_clock[0] += 1.0
    assert limiter.allow_request()
    assert not limiter.allow_request()


def test_refill_never_exceeds_capacity(fake_clock):
    limiter = TokenBucketRateLimiter(capacity=2, refill_rate=100.0)
    fake_clock[0] += 1000.0
    assert limiter.allow_request()
    assert limiter.allow_request()
    assert not limiter.allow_request()


def test_independent_limiter_instances(fake_clock):
    first = TokenBucketRateLimiter(capacity=1, refill_rate=1.0)
    second = TokenBucketRateLimiter(capacity=1, refill_rate=1.0)
    assert first.allow_request()
    assert not first.allow_request()
    assert second.allow_request()
    assert not second.allow_request()


def test_no_refill_without_elapsed_time(fake_clock):
    limiter = TokenBucketRateLimiter(capacity=1, refill_rate=0.25)
    assert limiter.allow_request()
    for _ in range(10):
        assert not limiter.allow_request()


@pytest.mark.parametrize("capacity", [0, -1, 1.5, True])
def test_reject_invalid_capacity(capacity):
    with pytest.raises(ValueError):
        TokenBucketRateLimiter(capacity=capacity, refill_rate=1.0)


@pytest.mark.parametrize("refill_rate", [0, -1, float("nan"), float("inf"), True])
def test_reject_invalid_refill_rate(refill_rate):
    with pytest.raises(ValueError):
        TokenBucketRateLimiter(capacity=1, refill_rate=refill_rate)
