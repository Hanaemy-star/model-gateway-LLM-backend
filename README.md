# LLM Gateway — multi-backend OpenAI-compatible API

Асинхронный LLM-шлюз на FastAPI для управления несколькими серверами генерации через **один HTTP API**. API поддерживает JSON-ответы и SSE, маршрутизацию, отказоустойчивость, API-ключи и квоты SQLite, Redis Sliding Window, кэширование и наблюдаемость.

## Архитектура

```text
HTTP client (model alias)
  -> FastAPI /v1/chat/completions
  -> API key (SQLite hash) -> Redis sliding window (20 requests / 60 s)
  -> Deterministic cache -> SQLite token quota reservation
  -> health-aware router: priority/weighted | least-busy | prompt-length
  -> fallback + circuit breaker + backend metrics
  -> Ollama A (0.5B) / Ollama B (1.5B)
  -> JSON response or SSE relay -> quota settlement / Prometheus
```

Физические бэкенды определяются в `configs/backends.docker.yaml`, а клиент выбирает **логическое имя модели** (например, `qwen-auto`). Повторные запросы при `temperature=0` могут обслуживаться из in-memory TTL-кэша.

## Запуск с Docker — **GPU не нужен**

Нужны Docker Engine / Docker Desktop с Linux containers и Docker Compose. По умолчанию обе Ollama запускаются **на CPU**; модели загружаются в отдельные постоянные Docker volumes при первом запуске.

**Linux / WSL2:**

```bash
cp .env.example .env
./scripts/bootstrap_docker.sh
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

Если порт 8000 занят, установите `GATEWAY_PORT=18080` в `.env` и откройте `http://127.0.0.1:18080/docs`.

**Windows (Docker Desktop / WSL2):** запустите `START-WINDOWS.cmd` или `SHOW-ALL-WINDOWS.cmd` в папке проекта. `DEMO-WINDOWS.cmd` выполняет настоящие запросы к моделям и SSE, `FAILOVER-WINDOWS.cmd` проверяет недоступность Ollama A и маршрутизацию на Ollama B с автоматическим восстановлением. Подробнее — [docs/windows_one_click.md](docs/windows_one_click.md).

**Необязательное ускорение NVIDIA** для Ollama:

```bash
docker compose -f compose.yaml -f compose.gpu.yaml up -d
```

`compose.gpu.yaml` запрашивает GPU **только при явном выборе**. Также есть дополнительные GPU profiles `llama-cpp` и `vllm`, которые требуют соответствующего оборудования. Cloud OpenRouter требует собственного `OPENROUTER_API_KEY`; он не нужен для локального запуска.

## Быстрая проверка

После создания ключа администратора и клиентского ключа (см. [docs/docker_deployment.md](docs/docker_deployment.md)):

```bash
curl -sS http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen-auto","messages":[{"role":"user","content":"Say hello"}],"max_tokens":32}'
```

Для `stream:true` API возвращает OpenAI-style SSE с завершением `[DONE]`. Swagger — `/docs`, Prometheus metrics — `/metrics`.

| Сервис | URL по умолчанию |
|---|---|
| Gateway / Swagger | `http://127.0.0.1:8000/docs` |
| Prometheus | `http://127.0.0.1:9090` |
| Grafana | `http://127.0.0.1:3000` |

## Структура кода

| Путь | Роль |
|---|---|
| `gateway/main.py` | FastAPI, lifespan, HTTP endpoints, quota/rate/cache/stream orchestration |
| `gateway/backends/` | Ollama/OpenAI-compatible adapters, metrics и circuit breaker |
| `gateway/routing/` | priority-weighted, least-busy, prompt length и fallback |
| `gateway/health.py` | Периодические health probes физических бэкендов |
| `gateway/storage/` | SQLite API key hashes и token reservations |
| `gateway/redis_rate_limit.py` | Атомарный Redis Lua sliding window |
| `gateway/streaming.py` | SSE relay и учёт токенов |
| `gateway/observability/` | JSON request logs, request_id, Prometheus metrics |
| `configs/` | YAML настройки физических бэкендов и model aliases |
| `monitoring/` | Prometheus/Grafana provisioning |

## Качество и CI/CD

```bash
uv sync --locked --dev
uv run --no-sync mypy --config-file mypy.ini gateway
bash scripts/qa.sh
```

`mypy` настроен на **весь пакет `gateway/` (38 Python-модулей)**, а не только на ранее выбранные четыре. `scripts/qa.sh` выполняет линтер, type check и pytest с требованием покрытия **не ниже 70%**. GitHub Actions запускает QA на push/PR; `docker-publish` на `main` собирает и отправляет image в Docker Hub **при наличии** environment `docker` с `DOCKERHUB_USERNAME` и `DOCKERHUB_TOKEN`. Фактический статус сборки и публикации проверяется в GitHub Actions / Docker Hub; Docker image не содержит SQLite-базы и модельные веса.

## Безопасность и данные

Локальные `.env`, `data/*.sqlite*`, `*.db*`, CLI-креденшелы и `.local/` **не отслеживаются Git**. SQLite Gateway находится в отдельном persistent Docker volume `gateway-data`; модели — в `ollama-a-data` / `ollama-b-data`. Для остановки без удаления данных используйте `docker compose down` (никогда `down -v`, если хотите сохранить данные). Если рабочие ключи ранее попадали в Git, отзовите их и создайте новые: удаление текущей базы из `main` не стирает историю старых коммитов.

## Документация

- [Архитектура](docs/architecture.md)
- [Docker-развёртывание](docs/docker_deployment.md)
- [Windows one-click](docs/windows_one_click.md)
- [Нагрузочные тесты](docs/load_testing.md) и [результаты](docs/performance_results.md)
- [Статус требований и ограничения](docs/requirements_status.md)

Ограничения текущего MVP: model-level ACL на отдельные модели пока не реализован; воспроизводимый replay ShareGPT/BurstGPT также не завершён. Дополнительные llama.cpp/vLLM/cloud adapters не следует считать проверенными на конкретной машине без live smoke-test.
