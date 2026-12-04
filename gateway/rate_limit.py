import time
import math


class TokenBucketRateLimiter:

    def __init__(
        self,
        capacity: int,
        refill_rate: float,
    ):
        if isinstance(capacity, bool) or not isinstance(capacity, int):
            raise ValueError("capacity must be a number")
        if not math.isfinite(capacity) or capacity <= 0:
            raise ValueError("capacity must be positive and finite")
        if isinstance(refill_rate, bool) or not isinstance(refill_rate, (int, float)):
            raise ValueError("refill_rate must be a number")
        if not math.isfinite(refill_rate) or refill_rate <= 0:
            raise ValueError("refill_rate must be positive and finite")    
        self.capacity = capacity
        self.refill_rate = refill_rate

        self.tokens = float(capacity)
        self.last_refill = time.monotonic()

    def allow_request(self) -> bool:
        elapsed_time = time.monotonic() - self.last_refill

        self.tokens = min(self.capacity, self.tokens + elapsed_time * self.refill_rate)

        self.last_refill = time.monotonic()

        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False
