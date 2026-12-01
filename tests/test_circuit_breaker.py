from unittest.mock import patch

from gateway.routing.circuit_breaker import (
    CircuitBreaker,
    CircuitState,
)


def test_failed_probe_reopens_circuit_after_late_success():
    breaker = CircuitBreaker(
        failure_threshold=3,
        recovery_timeout=10,
    )

    with patch(
        "gateway.routing.circuit_breaker.time.monotonic"
    ) as clock:

        clock.return_value = 100.0

        for _ in range(3):
            breaker.record_failure()

        assert breaker.state == CircuitState.OPEN

        # Поздний ответ от старого запроса
        breaker.record_success()

        assert breaker.failure_count == 3

        # Прошло 11 секунд
        clock.return_value = 111.0

        assert breaker.allow_request() is True
        assert breaker.state == CircuitState.HALF_OPEN

        # Пробный запрос закончился ошибкой
        breaker.record_failure()

        assert breaker.state == CircuitState.OPEN
        assert breaker.opened_at == 111.0

        # Поздняя ошибка не должна продлить таймер
        clock.return_value = 115.0
        breaker.record_failure()

        assert breaker.opened_at == 111.0
