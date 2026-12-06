# Аудит тестового набора перед защитой

Аудит основан на фактическом архиве `gateway-current-source.tar.gz`, который пользователь загрузил 06.12.2026, и на добавлениях Docker-пакета. В текущем снимке после добавлений находится 35 файлов `tests/test_*.py`.

## Текущая инвентаризация

| Группа | Файлы | Назначение |
|---|---|---|
| Auth/Admin/Quota | `test_admin_api.py`, `test_api_keys_sqlite.py`, `test_auth_integration.py`, `test_quota_integration.py`, `test_quota_policy_regression.py`, `test_quota_store.py` | Хеширование ключей, административные маршруты, reserve/settle квот |
| Redis/Rate Limit | `test_rate_limit.py`, `test_redis_rate_limit.py` | Локальная логика rate-limit и Redis Sliding Window |
| Routing | `test_bound.py`, `test_priority_weighted.py`, `test_registry.py`, `test_router.py`, `test_router_integration.py`, `test_routing_strategies.py` | Привязка логических моделей, веса, приоритеты, least-busy, prompt-length |
| Fallback/Circuit | `test_fallback.py`, `test_concurrent_fallback.py`, `test_circuit_backend.py`, `test_circuit_breaker.py`, `test_circuit_epoch.py`, `test_circuit_epoch_concurrency.py`, `test_resilience_integration_updated.py` | Fallback, circuit breaker, epochs и конкурентность |
| Backend/SSE | `test_ollama.py`, `test_openai_compatible.py`, `test_streaming_adapter.py`, `test_streaming_routing.py`, `test_streaming_http.py` | Ollama и общий OpenAI-compatible адаптер, auth headers, SSE и закрытие ресурсов |
| Health | `test_backend_health.py` | 3 failures / 2 successes, shared state, bearer probe, отключённый model-ID probe |
| Cache | `test_cache_behavior.py`, `test_cache_policy.py` | TTL/LRU и детерминированное кеширование |
| Metrics/Logging | `test_metrics_backend.py`, `test_observability.py` | Backend metrics, JSON logs, request_id |
| CLI/Load | `test_cli.py`, `test_load_bench.py` | CLI и нагрузочный инструмент |
| HTTP Gateway | `test_gateway.py` | HTTP-контракты, ошибки, валидация, JSON/SSE |
| Docker | `test_docker_config.py`, `test_docker_artifacts.py` | YAML-конфигурация Docker моделей, профили Compose и наличие файлов |

## Решения по удалению

**Сейчас ничего не удалять.**

В текущем архиве есть `tests/test_resilience_integration_updated.py`, но нет соответствующего `tests/test_resilience_integration.py`. Поэтому нельзя автоматически объявлять `_updated`-файл дубликатом. Оставить его, пока не выполнено сравнение содержимого с историей Git.

Также не удалять `test_rate_limit.py`, `test_circuit_breaker.py`, `test_circuit_epoch.py` или `test_router.py` только потому, что существуют более новые интеграционные тесты: они проверяют отдельные уровни логики.

Если после запуска `scripts/audit_tests.py` будут найдены дополнительные локальные файлы с суффиксами `(1)`, `(2)`, `_old`, `_updated`, сравнить их содержимое и историю Git вручную. Не отключать падающие тесты ради зелёного статуса.

## Результаты проверок

Последний полный прогон, сообщённый пользователем до Docker-изменений: **272 passed**, 1 warning (`StarletteDeprecationWarning`), покрытие `gateway` **93,25%**.

После добавления OpenAI-compatible адаптера и Docker-конфигурации выбранный regression-набор (Ollama, generic adapter, health, Docker config/artifacts) прошёл: **25 passed**. Полный `scripts/qa.sh` после наложения пакета нужно повторить на машине проекта, где установлены все зависимости и Redis.

## Что осталось улучшить

1. Полный прогон `bash scripts/qa.sh` после применения Docker-пакета.
2. Smoke-test сборки Gateway image и `docker compose up`.
3. Проверка llama.cpp и vLLM профилей по одному на RTX 3060.
4. Интеграционный тест отключения физического бэкенда в реальном Compose-стеке.
5. Model-level ACL для отдельных клиентских ключей — это отдельная незакрытая функция исходного ТЗ.

Команды:

```bash
uv run python scripts/audit_tests.py
uv run python -m pytest --collect-only -q
bash scripts/qa.sh
docker compose config
```
