from unittest.mock import patch

from gateway.routing.circuit_breaker import (
    CircuitBreaker,
    CircuitState,
)


def test_epoch_increments_on_new_open():

    breaker = CircuitBreaker(
        failure_threshold=2,
        recovery_timeout=10.0,
    )

    assert breaker.epoch == 0

    with patch(
        "gateway.routing.circuit_breaker.time.monotonic"
    ) as clock:

        clock.return_value = 100.0

        # Первая ошибка
        breaker.record_failure()

        assert breaker.epoch == 0

        # Вторая ошибка: CLOSED → OPEN
        breaker.record_failure()

        assert breaker.state == CircuitState.OPEN
        assert breaker.epoch == 1

        # Поздняя ошибка во время OPEN
        breaker.record_failure()

        assert breaker.epoch == 1

        # Прошло 11 секунд
        clock.return_value = 111.0

        assert breaker.allow_request() is True
        assert breaker.state == CircuitState.HALF_OPEN

        # Переход в HALF_OPEN не создаёт новое поколение
        assert breaker.epoch == 1

        # Пробный запрос завершился ошибкой
        breaker.record_failure()

        assert breaker.state == CircuitState.OPEN
        assert breaker.epoch == 2
