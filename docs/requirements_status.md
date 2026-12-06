# Соответствие исходному техническому заданию (срез 06.12.2026)

**Статусы основаны на реализованных модулях и присланных пользователем тестовых/HTTP-результатах.** Неисполненные требования обозначены явно.

| Требование | Статус | Комментарий |
|---|---|---|
| FastAPI OpenAI-compatible proxy | ✅ | `/v1/chat/completions` non-stream/stream |
| Адаптеры `backends/` | 🟡 | Общий интерфейс и адаптер Ollama. Отдельных llama.cpp/vLLM/cloud адаптеров нет |
| Несколько физических LLM серверов | ✅ | Два Ollama с Qwen2.5 0.5B; Qwen 1.5B не настроена |
| YAML alias → weighted/prioritized backends | ✅ | `configs/backends.yaml` |
| Least Busy и Prompt Length | ✅ | Реализованы; в демо оба бэкенда с одной моделью 0.5B |
| Fallback и Circuit Breaker | ✅ | Реализованы и покрыты unit/integration тестами |
| Periodic Health Checker | ✅ | 3 failures / 2 successes, `GET /v1/models` |
| SQLite API-key hashes + quota/usage | ✅ | Hash-only storage, transaction reserve/settle, Admin API |
| Разрешённые клиенту модели в SQLite и управление ими | ❌ | Отложено; нет model-level ACL в действующем MVP |
| Redis sliding window 20/60s | ✅ | Atomic Lua, per verified key ID |
| Cache deterministic `temperature=0` | ✅ | In-memory TTL LRU; не общий между workers |
| OpenAI-compatible streaming SSE | ✅ | Реальные HTTP тесты и curl |
| JSON logs, request_id | ✅ | Middleware и прометеевские метрики |
| Prometheus метрики | ✅ | HTTP/backend/health/tokens |
| Grafana dashboard | ❌ | Требует отдельного развертывания |
| Нагрузочные эксперименты | 🟡 | Реальные A/B/SSE измерения; нет количественного chaos-run с выключением бэкенда |
| Dataset ShareGPT / BurstGPT | ❌ | Пока не использованы в воспроизводимых экспериментах |
| pyproject.toml + uv.lock + CLI | ✅ | `uv`, `python -m gateway serve/check` |
| pytest ≥70% business logic coverage | ✅ | Сообщено 93.25%, 255 passed на 06.12.2026 |
| Ruff + mypy + pre-commit | 🟡 | Локальные проверки есть; mypy пока только на части кода |
| GitHub Actions тесты | 🟡 | Workflow добавлен; удалённый статус не подтверждён в переписке |
| GitHub Actions Docker image build | ❌ | Не реализовано до Docker-этапа |
| Dockerfile, Compose v2 | ❌ | Специально оставлено для совместного занятия |
| Docker Hub image | ❌ | На текущий момент не подтверждена публикация |
| README с архитектурой, запуском, ограничениями | 🟡 | Этот пакет готов; полноценный one-command multi-service запуск — после Docker |

## Риски до срока сдачи

1. По тексту задания **Docker-образ в Docker Hub должен быть загружен до 23:59 06.12.2026**; Dockerfile, Compose и CI build не готовятся этим пакетом по договорённости.
2. Текущий `gateway/main.py` и YAML используют `127.0.0.1` для Redis и Ollama; в контейнерах `localhost` указывает на **сам контейнер**. На Docker-этапе нужно вынести адреса в env/YAML и использовать сетевые имена сервисов.
3. Публично показанный тестовый ключ `demo-client` необходимо отозвать и заменить перед публикацией проекта.
4. Перед защитой следует проверить, что актуальный `git push` попал в **ветку main**, CI действительно зелёный, а демонстрация воспроизводится на свежем окружении.
