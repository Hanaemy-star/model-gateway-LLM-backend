# Соответствие исходному техническому заданию (срез 06.12.2026)

Статусы отражают исходный архив проекта и изменения Docker-пакета. Результаты,
которые требуют запуска реальных контейнеров, помечены как подготовленные, но
не подтверждённые на машине пользователя до выполнения smoke-тестов.

| Требование | Статус | Комментарий |
|---|---|---|
| FastAPI OpenAI-compatible proxy | ✅ | `/v1/chat/completions`, JSON и SSE |
| Адаптеры `backends/` | 🟢 | Ollama + общий OpenAI-compatible HTTP/SSE адаптер для llama.cpp, vLLM и hosted API |
| Несколько физических LLM серверов | 🟢 | Docker config: Ollama Qwen2.5 0.5B и 1.5B |
| llama.cpp | 🟡 | Compose GPU profile и конфигурация/адаптер добавлены; требуется фактический запуск |
| vLLM | 🟡 | Compose GPU profile и конфигурация/адаптер добавлены; требуется фактический запуск |
| Cloud API | 🟡 | OpenRouter free-router adapter/config; требует личный API key и проверки внешней доступности |
| YAML alias → weighted/prioritized backends | ✅ | Локальная и Docker-конфигурации |
| Least Busy и Prompt Length | ✅ | Docker Prompt Length теперь направляет short -> 0.5B, long -> 1.5B |
| Fallback и Circuit Breaker | ✅ | Реализованы и покрыты unit/integration тестами |
| Periodic Health Checker | ✅ | 3 failures / 2 successes; authenticated probes; динамический cloud alias исключён из model-ID probe |
| SQLite API-key hashes + quota/usage | ✅ | Hash-only storage, reserve/settle, Admin API |
| Разрешённые клиенту модели в SQLite и управление ими | ❌ | Model-level ACL не реализован |
| Redis sliding window 20/60s | ✅ | Atomic Lua, per verified key ID |
| Cache deterministic `temperature=0` | ✅ | In-memory TTL LRU; не общий между workers |
| OpenAI-compatible streaming SSE | ✅ | JSON/SSE adapter поддерживает потоковую передачу |
| JSON logs, request_id | ✅ | Middleware и структурированные логи |
| Prometheus метрики | ✅ | HTTP/backend/health/tokens |
| Grafana dashboard | 🟢 | Provisioning и dashboard JSON добавлены; требуется открыть и проверить UI |
| Нагрузочные эксперименты | 🟡 | Реальные A/B/SSE измерения; полноценный количественный chaos-run отдельно |
| Dataset ShareGPT / BurstGPT | ❌ | Пока не использованы в воспроизводимых экспериментах |
| pyproject.toml + uv.lock + CLI | ✅ | `uv`, `python -m gateway serve/check` |
| pytest ≥70% business logic coverage | ✅ | Последний пользовательский прогон: 272 passed, 93.25% |
| Ruff + mypy + pre-commit | 🟡 | QA-скрипт локально проходит; mypy пока только на части кода |
| GitHub Actions тесты | ✅ | Python CI workflow |
| GitHub Actions Docker build/push | 🟢 | Job добавлен; запускается после тестов при настройке Docker Hub variable/secret |
| Dockerfile, Compose v2 | 🟢 | Файлы добавлены; требуется `docker compose config`, build и smoke-test |
| Docker Hub image | 🔴 | Не опубликован автоматически до настройки Docker Hub credentials и push |

## Важные ограничения и риски

1. Docker Compose и модели должны быть проверены на реальном хосте. NVIDIA runtime зарегистрирован в Docker, но перед запуском нужно выполнить `docker run --rm --gpus all ... nvidia-smi`.
2. llama.cpp и vLLM запускаются профилями и конкурируют за одну RTX 3060 12 GB. Для первой демонстрации использовать один дополнительный GPU backend за раз.
3. OpenRouter `openrouter/free` — динамический router alias. Для него нужен `OPENROUTER_API_KEY`; он не включён в локальный routing по умолчанию.
4. Model-level ACL для отдельных клиентов не реализован.
5. ShareGPT/BurstGPT пока не включены в воспроизводимый benchmark.
6. Docker Hub публикация требует Repository Variable `DOCKERHUB_USERNAME` и Secret `DOCKERHUB_TOKEN`, либо ручного `docker login/build/push`.
7. Перед публичной демонстрацией отозвать опубликованные в переписке тестовые API keys, создать новые и не включать `.env` в Git.
