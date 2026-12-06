# Аудит тестового набора перед защитой

**Объём проверенных материалов.** Изучены тесты, переданные в ходе разработки, а также семь ZIP-пакетов с обновлениями. Для **окончательного** покомпонентного аудита исходником истины является именно актуальная папка `tests/` в локальном репозитории и ветке `main`; веб-кеш GitHub может показывать старый commit. Выполни `uv run python scripts/audit_tests.py` — он создаст `reports/test_inventory.md` и `reports/test_inventory.json` из реального дерева файлов, ничего не удаляя.

## Проверки и решение по известным тестам

**Оставить (важные, не эквивалентные проверки):**

| Группа | Файлы | Зачем |
|---|---|---|
| Auth/Admin/Quota | `test_admin_api.py`, `test_api_keys_sqlite.py`, `test_auth_integration.py`, `test_quota_store.py`, `test_quota_integration.py`, `test_quota_policy_regression.py` | Секреты, квоты, atomic reserve, HTTP контракты |
| Redis/Rate Limit | `test_redis_rate_limit.py`, `test_rate_limit.py`, `test_rate_limit_integration.py` | Redis sliding window + отдельная полезная проверка legacy Token Bucket |
| Routing | `test_bound.py`, `test_priority_weighted.py`, `test_registry.py`, `test_router_integration.py`, `test_routing_strategies.py` | Модельные алиасы, веса, новые стратегии, интеграция |
| Fallback/Circuit | `test_fallback.py`, `test_concurrent_fallback.py`, `test_resilience_integration.py`, `test_circuit_backend.py`, `test_circuit_epoch_concurrency.py` | В том числе конкурентность и защита эпохи |
| Backend/SSE | `test_ollama.py`, `test_streaming_adapter.py`, `test_streaming_routing.py`, `test_streaming_http.py` | Контракт backend, транспорт, SSE, утечки соединений |
| Health | `test_backend_health.py` | 3 failures / 2 successes, shared state |
| Cache | `test_cache_behavior.py`, `test_cache_policy.py` | TTL/LRU, кеширование только детерминированных запросов |
| Metrics/Logging | `test_metrics_backend.py`, `test_observability.py` | Метрики, JSON logs, request_id |
| CLI/Load | `test_cli.py`, `test_load_bench.py` | CLI, измерительный инструмент |
| HTTP Gateway | `test_gateway.py` | Реальные статусы и нормализация payload |

**Не добавлять на текущем этапе:** `test_model_permissions_sqlite.py` и `test_model_permissions_integration.py`, если они отсутствуют: эти тесты относятся к намеренно отложенной системе индивидуальных модельных ACL. Если эти файлы лежат в `tests/` и не проходят, их наличие означает незавершённую функцию — не нужно маскировать это отключением проверки доступа.

**Проверить и, если подтверждено дублирование, удалить из репозитория:** файлы с именными суффиксами `*_updated.py`, `test_gateway(1).py`, `test_gateway(3).py` и подобные копии из прежних обменов. В ранее присланных файлах действительно встречались `test_router_integration_updated.py` и `test_resilience_integration_updated.py`, но **нет доказательства, что эти копии лежат в текущей папке `tests/`**. Поэтому в ZIP нет автоматического удаления. Реальный список скрипт сформирует по файлам на диске.

**Не удалять автоматически:** unit-тесты старого Token Bucket и старых весовых алгоритмов. Хотя сейчас HTTP путь использует Redis и дополнительные маршрутизаторы, тесты могут защищать самостоятельные модули, которые всё ещё находятся в кодовой базе.

## Что улучшить в будущем

1. Добрать проверку отмены HTTP-потока в условиях реального disconnect и аварийного завершения процесса: mock-based streaming tests не равны end-to-end chaos tests.
2. Добавить отрицательные HTTP-тесты для model ACL, **когда функциональность реально будет реализована**.
3. Проверить multi-process границы SQLite/Redis/cache и восстановление незавершённых quota reservations при crash.
4. Добавить integration test отключения физического Ollama во время нагрузки на реальном окружении; pytest с моками подтверждает отдельные механизмы, но не весь процесс.
5. После Docker Compose добавить smoke test запуска/завершения всего стека и сборки образа.

## Выполненные требования тестирования

По сообщению разработчика на 06.12.2026: `255 passed`, `1 warning` (`StarletteDeprecationWarning`), суммарное покрытие `gateway` **93.25%** при необходимом минимуме **70%**. Позднее пройдены отдельные тесты пакета нагрузочного бенчмарка. Параметризация pytest увеличивает число запусков относительно количества `def test_*` в файлах — поэтому счётчик инвентаризатора не обязан совпадать с выводом pytest.

Полная проверка из корня:

```bash
uv run python scripts/audit_tests.py
uv run python -m pytest --collect-only -q
bash scripts/qa.sh
```

Если состав тестов менялся после создания отчёта, повтори скрипт и сравни список с `git ls-files 'tests/*.py'` — так будут видны неотслеживаемые и случайно добавленные файлы.
