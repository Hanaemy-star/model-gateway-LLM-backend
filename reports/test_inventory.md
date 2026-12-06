# Аудит тестов по фактической директории проекта

Файлов: **33**, тестовых функций: **224** 
(это число функций в AST, а не количество кейсов pytest после параметризации).

| Файл | Группа | Тестовых функций | Рекомендация |
|---|---|---:|---|
| `tests/test_admin_api.py` | API, auth, quotas | 7 | Оставить до ревизии покрытия |
| `tests/test_api_keys_sqlite.py` | API, auth, quotas | 7 | Оставить до ревизии покрытия |
| `tests/test_auth_integration.py` | API, auth, quotas | 4 | Оставить до ревизии покрытия |
| `tests/test_backend_health.py` | Health | 9 | Оставить до ревизии покрытия |
| `tests/test_bound.py` | Routing, fallback, circuit | 3 | Оставить до ревизии покрытия |
| `tests/test_cache_behavior.py` | Cache | 9 | Оставить до ревизии покрытия |
| `tests/test_cache_policy.py` | Cache | 11 | Оставить до ревизии покрытия |
| `tests/test_circuit_backend.py` | Routing, fallback, circuit | 12 | Оставить до ревизии покрытия |
| `tests/test_circuit_breaker.py` | Routing, fallback, circuit | 1 | Оставить до ревизии покрытия |
| `tests/test_circuit_epoch.py` | Routing, fallback, circuit | 1 | Оставить до ревизии покрытия |
| `tests/test_circuit_epoch_concurrency.py` | Routing, fallback, circuit | 3 | Оставить до ревизии покрытия |
| `tests/test_cli.py` | Infrastructure and benchmarks | 5 | Оставить до ревизии покрытия |
| `tests/test_concurrent_fallback.py` | Other | 3 | Оставить до ревизии покрытия |
| `tests/test_fallback.py` | Routing, fallback, circuit | 6 | Оставить до ревизии покрытия |
| `tests/test_gateway.py` | Infrastructure and benchmarks | 11 | Оставить до ревизии покрытия |
| `tests/test_load_bench.py` | Infrastructure and benchmarks | 10 | Оставить до ревизии покрытия |
| `tests/test_metrics_backend.py` | Observability | 9 | Оставить до ревизии покрытия |
| `tests/test_observability.py` | Observability | 6 | Оставить до ревизии покрытия |
| `tests/test_ollama.py` | Streaming | 3 | Оставить до ревизии покрытия |
| `tests/test_priority_weighted.py` | Routing, fallback, circuit | 17 | Оставить до ревизии покрытия |
| `tests/test_quota_integration.py` | API, auth, quotas | 9 | Оставить до ревизии покрытия |
| `tests/test_quota_policy_regression.py` | API, auth, quotas | 2 | Оставить до ревизии покрытия |
| `tests/test_quota_store.py` | API, auth, quotas | 8 | Оставить до ревизии покрытия |
| `tests/test_rate_limit.py` | API, auth, quotas | 9 | Оставить до ревизии покрытия |
| `tests/test_redis_rate_limit.py` | API, auth, quotas | 5 | Оставить до ревизии покрытия |
| `tests/test_registry.py` | Routing, fallback, circuit | 4 | Оставить до ревизии покрытия |
| `tests/test_resilience_integration_updated.py` | Routing, fallback, circuit | 7 | **Ручная проверка кандидата на дубликат** |
| `tests/test_router.py` | Routing, fallback, circuit | 4 | Оставить до ревизии покрытия |
| `tests/test_router_integration.py` | Routing, fallback, circuit | 6 | Оставить до ревизии покрытия |
| `tests/test_routing_strategies.py` | Routing, fallback, circuit | 15 | Оставить до ревизии покрытия |
| `tests/test_streaming_adapter.py` | Streaming | 3 | Оставить до ревизии покрытия |
| `tests/test_streaming_http.py` | Streaming | 8 | Оставить до ревизии покрытия |
| `tests/test_streaming_routing.py` | Streaming | 7 | Оставить до ревизии покрытия |

## Идентичные тела тестов (подозрение на дубли)

Автоматически идентичных тел тестовых функций не обнаружено.

## Ошибки разбора

Нет.

Этот отчёт **не удаляет файлы**. Совпадение кода — только сигнал к ручной проверке,
ведь похожие тесты могут проверять разные контрактные условия и полезные регрессии.
