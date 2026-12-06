# LLM Gateway — OpenAI-compatible multi-backend proxy

Асинхронный API-шлюз на FastAPI для локальных LLM-бэкендов. Клиент отправляет стандартный `POST /v1/chat/completions`, а шлюз выбирает физический сервер, выполняет запрос и возвращает OpenAI-compatible JSON или SSE-поток. Проект предназначен для изучения инфраструктуры LLM: маршрутизации, отказоустойчивости, контроля доступа, квот и наблюдаемости.

> **Текущее MVP:** два экземпляра **Ollama** с `qwen2.5:0.5b`, один HTTP API Gateway и Redis. В задании также перечислены llama.cpp, vLLM, облачный API и Qwen 1.5B — отдельные адаптеры и конфигурации для этих вариантов в текущем MVP **не реализованы**. Подробнее: [соответствие ТЗ](docs/requirements_status.md).

## Архитектура

```mermaid
flowchart TD
  C[HTTP client / OpenAI-compatible API] --> F[FastAPI]
  F --> A[Bearer API key\nSQLite SHA-256]
  A --> R[Redis sliding window\n20 req / 60 s / client]
  R --> K{Deterministic cache hit?}
  K -->|yes| OUT[JSON response]
  K -->|no| Q[SQLite token quota\natomic reserve]
  Q --> B[Model routing: weighted / least-busy / prompt-length]
  B --> H[Shared health registry\n3 failures / 2 successes]
  H --> FB[Fallback + circuit breaker + metrics]
  FB --> OA[Ollama A :11434]
  FB --> OB[Ollama B :11435]
  OA --> US[JSON / SSE streaming + usage]
  OB --> US
  US --> S[Settle quota; release reservation]
  S --> OUT
  F -.-> P[Prometheus /metrics + JSON logs with request_id]
  F -.-> ADM[Admin API /admin/keys]
```

Система разделяет **логическую модель** (имя от клиента, например `qwen-auto`) и **физический бэкенд** (`ollama-a`/`ollama-b`). Конфигурация находится в [`configs/backends.yaml`](configs/backends.yaml). Все алиасы используют общее состояние Health Checker, Circuit Breaker и счётчики активных запросов физических серверов.

## Возможности

- **Маршрутизация:** weighted с приоритетами, least-busy по активным HTTP/Streaming-запросам, выбор бэкенда по длине промпта.
- **Устойчивость:** fallback до начала потокового ответа, circuit breaker для ошибок запросов, фоновый health-check `GET /v1/models` каждые 5 секунд (исключение после 3 ошибок; восстановление после 2 успехов).
- **API-ключи:** SHA-256 хеши случайных секретов в SQLite; Bearer authentication; права администратора для Admin API.
- **Ограничения:** Redis Sliding Window (20/60s на API-ключ), SQLite-квоты токенов с резервированием и списанием, in-memory TTL/LRU кеш для детерминированных запросов `temperature=0`.
- **Streaming:** `stream=true`, проксирование OpenAI-compatible SSE без накопления полного ответа; учёт usage или консервативного резерва при его отсутствии.
- **Наблюдаемость:** Prometheus `/metrics`, JSON-логи запросов с `request_id`, метрики бэкендов, длительности и токенов.
- **Инструменты:** `uv`, CLI, pytest/respx, Ruff, mypy (частичное покрытие), pre-commit, GitHub Actions CI.

## Требования и запуск локально (без Docker)

- Python **3.12+** и `uv`.
- Redis на `127.0.0.1:6379`.
- Два HTTP-сервера Ollama на `127.0.0.1:11434` и `127.0.0.1:11435` с моделью `qwen2.5:0.5b` (либо поправьте YAML на реально доступные порты/модели).
- Для производительных экспериментов: GPU рекомендуется, но не обязателен для API и мок-тестов.

Пример проверки внешних зависимостей:

```bash
redis-cli ping  # PONG
curl -fsS http://127.0.0.1:11434/v1/models
curl -fsS http://127.0.0.1:11435/v1/models
```

Установка и запуск Gateway из корня репозитория:

```bash
uv sync --locked --dev
uv run python -m gateway serve
```

CLI поддерживает `--port 8080` и `--host 127.0.0.1`. Это **одна команда запуска самого Gateway**, но на текущем этапе Redis и Ollama должны быть запущены отдельно. **Полный запуск всех компонентов одной командой появится после Docker Compose**; готовую контейнеризацию этот README не имитирует.

Проверить работоспособность:

```bash
curl -sS http://127.0.0.1:8000/health
curl -sS http://127.0.0.1:8000/metrics | head
```

## Первый административный ключ

Первый администратор создаётся только **локально**, не через общедоступный HTTP API. Если административный ключ уже создан, не запускайте повторно этот bootstrap.

```bash
uv run python - <<'PY'
import asyncio
from gateway.main import DB_PATH
from gateway.storage.api_keys import SQLiteAPIKeyStore

async def main():
    store = SQLiteAPIKeyStore(DB_PATH)
    await store.initialize()
    key = await store.create_key(name="bootstrap-admin", is_admin=True)
    print("Сохраните секретный административный ключ один раз:", key)

asyncio.run(main())
PY
```

Не передавайте ключ в Git, логи, снимки экрана или публичные отчёты. Можно безопасно прочитать его в переменную текущей shell-сессии:

```bash
read -rsp 'Admin key: ' ADMIN_KEY; echo
export ADMIN_KEY
```

Создать обычного клиента:

```bash
curl -sS -X POST http://127.0.0.1:8000/admin/keys \
  -H "Authorization: Bearer $ADMIN_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"name":"demo-client"}'
```

**Секрет из ответа показывается только один раз.** Сохраните его локально как `GATEWAY_KEY` через `read -rsp ...`. Сохраните `id` клиента как `CLIENT_ID`.

Назначить ему квоту (пример с `CLIENT_ID=3` — подставьте настоящий ID):

```bash
curl -sS -X PUT "http://127.0.0.1:8000/admin/keys/$CLIENT_ID/quota" \
  -H "Authorization: Bearer $ADMIN_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"token_limit":100000}'
```

## Примеры OpenAI-compatible API

Обычная генерация (модель `qwen-auto` выбирает физический бэкенд через Weighted Routing):

```bash
curl -sS -w '\nHTTP %{http_code}\n' \
  http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen-auto","messages":[{"role":"user","content":"Explain gradient descent"}],"temperature":0.7,"max_tokens":32}'
```

Streaming SSE без буферизации `curl`:

```bash
curl -N -sS http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen-auto","messages":[{"role":"user","content":"Explain gradient descent step by step"}],"stream":true,"max_tokens":64,"temperature":0.7}'
```

Логические имена в демонстрационной YAML:

| Имя модели | Стратегия |
|---|---|
| `qwen-auto` | weighted, приоритет 1, веса A:B = 4:1 |
| `qwen2.5:0.5b` | weighted, тот же пул |
| `qwen-least-busy` | least-busy |
| `qwen-by-length` | prompt-length; порог 256 символов |

**В демо обе физические инстанции запускают 0.5B**: режим prompt-length различает серверы, но не разные размеры модели.

### Административные маршруты

| Метод | Путь | Эффект |
|---|---|---|
| POST | `/admin/keys` | Создать клиентский ключ (`201`) |
| DELETE | `/admin/keys/{id}` | Отозвать ключ (`204`) |
| PUT | `/admin/keys/{id}/quota` | Установить общий бюджет |
| GET | `/admin/keys/{id}/quota` | Прочитать usage / reserve |
| GET | `/admin/backends/health` | Состояние двух бэкендов |

Все маршруты `/admin/*` требуют административного ключа.

## Тестирование и качество

```bash
uv run python -m pytest -q
bash scripts/qa.sh
uv run python -m pytest -q --cov=gateway --cov-report=term-missing:skip-covered --cov-fail-under=70
```

**Последний сообщённый результат локальной проверки (06.12.2026):** 255 passed, 1 warning, покрытие `gateway` **93,25%**. Нагрузочный модуль отдельно прошёл тесты после этого прогона; суммарное число тестов могло измениться. Предупреждение `StarletteDeprecationWarning` относится к версии `TestClient/httpx` и не является падением pytest.

GitHub Actions запускает тесты с Redis и имитацией API для health-check. Статус удалённого CI следует проверить во вкладке Actions. **Сборка и публикация Docker-образа в CI пока не добавлена.**

## Нагрузочные эксперименты

Реальные измерения 06.12.2026: 6 запросов weighted, 6 least-busy, 4 streaming, concurrency=2; каждый запрос завершён HTTP 200. Результаты и оговорки — в [отчёте](docs/performance_results.md), методика и сценарий отказа сервера — в [инструкции](docs/load_testing.md).

```bash
uv run python scripts/load_bench.py --model qwen-auto --label weighted --requests 6 --concurrency 2 --require-healthy 2
uv run python scripts/load_bench.py --model qwen-least-busy --label least_busy --requests 6 --concurrency 2 --require-healthy 2
uv run python scripts/load_bench.py --model qwen-auto --label streaming --stream --requests 4 --concurrency 2 --require-healthy 2
```

Проверка **отказа**: остановить один Ollama-сервер, дождаться трёх ошибок Health Checker, убедиться, что запросы обслуживаются оставшимся; восстановить сервер, дождаться двух успехов. Не выключайте оба сервера одновременно, если хотите продемонстрировать Fallback.

## Структура репозитория

```text
gateway/
  main.py                 HTTP endpoints + application lifespan
  admin.py                Admin HTTP API
  auth.py                 Bearer authentication / authorization
  backends/               OpenAI-compatible adapter, decorators, metrics
  routing/                Weighted, least-busy, prompt-length, fallback
  storage/                SQLite API keys and token quotas
  redis_rate_limit.py     Redis sliding-window Lua script
  cache.py                In-memory TTL/LRU cache
  health.py               Background backend health-check
  streaming.py            SSE streaming / usage settlement
  observability/          JSON logs, request_id, HTTP/LLM metrics
configs/backends.yaml     Physical backends and model routing
scripts/                  QA, benchmark and reporting
tests/                    pytest tests with HTTP mocks
docs/                     Architecture, measurements and limitations
```

## Принятые решения и ограничения

План демонстрации: [10 минут с работающим Gateway](docs/demo_runbook.md).

Подробно: [архитектурные решения](docs/architecture.md), [соответствие исходному заданию](docs/requirements_status.md), [аудит тестов](docs/test_audit.md).

Ключевые ограничения MVP: один SQLite-файл (не кластерная БД), in-memory кеш (не общий между worker-процессами), не реализованы управление доступом к моделям клиента и отдельные адаптеры llama.cpp/vLLM/cloud, нет Grafana и Docker Compose на текущем шаге; `max_tokens` ограничен текущей схемой, оценка стоимости входных токенов приближённая; возможны незавершённые резервы при аварийном завершении процесса; здоровье `GET /v1/models` не гарантирует корректности генерации. До публичного размещения нужны HTTPS, безопасное управление секретами и дополнительные испытания.

> **Безопасность:** ранее тестовый клиентский API-ключ был опубликован в переписке. Перед развертыванием отзовите его и выдайте новый. Для полноценной сдачи по исходному ТЗ также нужны Dockerfile, Compose и Docker Hub — это отдельный ещё не завершённый этап.
