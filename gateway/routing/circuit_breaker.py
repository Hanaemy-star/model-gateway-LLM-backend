from enum import Enum


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"

class CircuitBreaker:
    def __init__(self, failure_threshold: int):
        if failure_threshold <= 0:
            raise ValueError("Порог должен быть больше нуля")

        self.failure_threshold = failure_threshold
        self.failure_count = 0
        self.state = CircuitState.CLOSED

    def record_failer(self) -> None:
        self.failure_count += 1