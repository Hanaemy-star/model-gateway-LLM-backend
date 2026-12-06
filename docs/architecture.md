# Архитектура и инженерные решения

## Контракт

Gateway обслуживает `POST /v1/chat/completions` в стиле OpenAI Chat Completions. Логическая модель (`model` в JSON клиента) отображается через `configs/backends.yaml` на список физических OpenAI-compatible backend endpoints. На текущем MVP реализован Ollama-адаптер; добавление других провайдеров требует расширения фабрики и конфигурации.

## Путь запроса (непотоковый)

1. FastAPI валидирует JSON и проверяет Bearer API key через SQLite (в БД хранится SHA-256 хеш секрета).
2. Redis Lua-скрипт атомарно проверяет скользящее окно 20/60 сек отдельно по `principal.id`.
3. Если `temperature=0` и запрос подходит под cache policy, проверяется TTL/LRU cache с namespace клиента; cache hit не расходует генеративную квоту.
4. На cache miss SQLite транзакционно резервирует оценку prompt bytes + message overhead + max output tokens. Отсутствие квоты — отказ.
5. Router выбирает бэкенд: weighted / least busy (общий активный счётчик) / prompt length. Health Checker исключает непригодные физические серверы.
6. Ошибки предварительного вызова обрабатываются Fallback; Circuit Breaker отвечает на отказы пользовательских запросов.
7. При успехе сохраняется `usage.total_tokens`, при отсутствии — консервативный резерв. Резерв закрывается, после чего ответ может попасть в кеш.

## Streaming

`router.open_stream()` возвращает `StreamSession(iterator, close)`. FastAPI возвращает `StreamingResponse(media_type="text/event-stream")`; SSE-байты проходят без накопления полного ответа. `relay_sse_stream()` просматривает события для `usage`, не меняя исходные байты, закрывает upstream и выполняет quota settlement по завершении/отмене. Fallback после начала выдачи ответа небезопасен и не выполняется; после передачи HTTP-заголовков статус уже не изменить.

## Отказоустойчивость

- **Circuit Breaker** изменяет состояние по реальным запросам. Декораторы потоков различают ошибки открытия и ошибки чтения.
- **Health Checker** самостоятельно опрашивает `GET /v1/models` каждые 5 секунд: 3 ошибки подряд исключают бэкенд, 2 успешных проверки подряд возвращают. Состояние одно для всех алиасов физического сервера.
- **Fallback** перебирает подходящих кандидатов при допустимых статусах и сетевых ошибках; не склеивает части разных потоковых генераций.

## Изоляция, квоты и устойчивость учёта

Ограничение количества запросов хранится в Redis (атомарный Lua). Долговременное использование токенов — SQLite с `BEGIN IMMEDIATE`, транзакциями и уникальными `reservation_id`. При штатном завершении генерации резерв освобождается. При падении самого процесса между reserve и settle требуется процедура reconciliation: это **известное ограничение**, а не решённая задача.

SQLite хранит API-ключи по хешу; новый секрет возвращается только при создании. В текущем MVP не внедрён model-level ACL; доступность логической модели контролируется общей YAML-конфигурацией, а не индивидуальными разрешениями. При публичном развертывании используйте HTTPS и непубличное управление admin credentials.

## Метрики и наблюдаемость

JSON ASGI middleware добавляет `request_id`, считает длительность до завершения StreamingResponse и логирует метод, маршрут, статус и размер ответа без сохранения секретов. Prometheus собирает задержки, статусы, попытки бэкендов, health state, inflight requests и токены (reported/estimated). Мониторинг Grafana не развёрнут до Docker-этапа.

## Точки расширения

- Новый API provider: адаптер под `BaseBackend.generate/open_stream`, запись фабрики и значение типа в YAML/Pydantic.
- Новая стратегия: выбор порядка кандидатов с учётом priority, health и физического активного счётчика; Fallback остается общей оболочкой.
- Более точный quota reservation: модельный токенизатор/подсчёт chat-template, hard budget и механизм восстановления зависших резервов.
- Production multi-worker: общий кеш и состояние health/circuit/active counters требуют явной межпроцессной синхронизации, локальные объекты на worker изолированы.


## Container runtime and provider adapters

The local development config (`configs/backends.yaml`) remains host-oriented and
continues to use the user's local Ollama ports. Docker uses a separate
`configs/backends.docker.yaml`, where service DNS names (`ollama-a`, `ollama-b`,
`llama-cpp`, `vllm`) replace host `127.0.0.1` addresses. `REDIS_URL`,
`GATEWAY_CONFIG_PATH`, and `GATEWAY_DB_PATH` are environment-configurable.

`OllamaBackend` reuses the generic `OpenAICompatibleBackend` transport. The generic
adapter supports JSON and SSE and reads an optional bearer token from an environment
variable named by `api_key_env`. The key itself is never written to YAML or logs.
The same adapter serves llama.cpp, vLLM, and OpenRouter.

`BackendConfig.health_check` controls periodic `/v1/models` probes. Local llama.cpp
and vLLM services are checked normally. OpenRouter's `openrouter/free` is a dynamic
router alias rather than a fixed model ID, so its periodic model-ID probe is
disabled; requests still require `OPENROUTER_API_KEY`.

Docker Compose keeps model weights in named volumes. The Gateway image contains
the Python application and locked runtime dependencies, not model weights.
llama.cpp and vLLM are optional profiles because they compete with Ollama for the
single 12 GB GPU.
