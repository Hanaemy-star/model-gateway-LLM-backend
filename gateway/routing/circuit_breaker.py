import time
from enum import Enum


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    def __init__(self, failure_threshold: int, recovery_timeout: float):
        if failure_threshold <= 0:
            raise ValueError("Threshold must be greater than zero")
        if recovery_timeout <= 0:
            raise ValueError("Timeout must be greater than zero")
        self.recovery_timeout = recovery_timeout
        self.opened_at: float | None = None
        self.failure_threshold = failure_threshold
        self.failure_count = 0
        self.state = CircuitState.CLOSED
        self.epoch = 0

    def record_failure(self) -> None:
        if self.state == CircuitState.CLOSED:
            self.failure_count += 1
            if self.failure_count >= self.failure_threshold:
                self.state = CircuitState.OPEN
                self.opened_at = time.monotonic()
                self.epoch += 1

        elif self.state == CircuitState.HALF_OPEN:
            self.failure_count = self.failure_threshold
            self.state = CircuitState.OPEN
            self.opened_at = time.monotonic()
            self.epoch += 1

    def record_success(self) -> None:
        if self.state == CircuitState.HALF_OPEN:
            self.failure_count = 0
            self.state = CircuitState.CLOSED
            self.opened_at = None
        elif self.state == CircuitState.CLOSED:
            self.failure_count = 0

    def allow_request(self) -> bool:
        state = self.state
        if state == CircuitState.CLOSED:
            return True
        elif state == CircuitState.OPEN:
            if (self.opened_at is not None and time.monotonic() - self.opened_at) >= self.recovery_timeout:
                self.state = CircuitState.HALF_OPEN
                return True
            return False
        elif state == CircuitState.HALF_OPEN:
            return False
        return False
