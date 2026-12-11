# LLM Gateway

**Единый OpenAI-совместимый API для нескольких LLM-бэкендов.**

LLM Gateway — асинхронный сервис на **FastAPI**, который принимает запросы на генерацию текста и распределяет их между подключёнными моделями. Клиент работает с одним HTTP-адресом и логическими именами моделей, а Gateway отвечает за маршрутизацию, доступ, лимиты, отказоустойчивость и наблюдаемость.

В стандартной Docker-конфигурации используются два локальных сервера **Ollama** с моделями **Qwen2.5 0.5B** и **Qwen2.5 1.5B**. Система запускается **без GPU**; ускорение NVIDIA и дополнительные бэкенды подключаются отдельно.

## Возможности

| Компонент | Возможности |
|---|---|
| **OpenAI-compatible API** | `POST /v1/chat/completions`, обычные JSON-ответы и потоковая генерация через SSE |
| **Многомодельная маршрутизация** | Логические имена моделей, приоритеты, weighted routing, least-busy и выбор по длине промпта |
| **Отказоустойчивость** | Health checks, fallback на доступный бэкенд, circuit breaker |
| **Контроль доступа** | API-ключи с хранением хешей в SQLite, административный API |
| **Ограничение нагрузки** | Redis Sliding Window с атомарным учётом запросов |
| **Квоты** | Резервирование и учёт токенов в SQLite |
| **Кэширование** | In-memory TTL-кэш детерминированных запросов |
| **Наблюдаемость** | Структурированные JSON-логи, `request_id`, метрики Prometheus и дашборд Grafana |
| **Проверка качества** | Ruff, `mypy` для пакета `gateway/`, pytest, покрытие кода и GitHub Actions |

## Архитектура

```text
                  Клиент / OpenAI-compatible SDK
                               |
                  POST /v1/chat/completions
                               |
                         FastAPI Gateway
                               |
                         API key / SQLite
                               |
                        Redis rate limit
                               |
                         Cache + quotas
                               |
                       Model registry
                               |
        +----------------------+----------------------+
        |                      |                      |
 Priority / weighted      Least-busy          Prompt length
        |                      |                      |
        +----------------------+----------------------+
                               |
                  Health-aware routing + fallback
                               |
                     Backend adapters
                               |
           +-------------------+-------------------+
           |                   |                   |
        Ollama A            Ollama B        OpenAI-compatible
       Qwen 0.5B           Qwen 1.5B       external backends
           |                   |                   |
           +-------------------+-------------------+
                               |
                    JSON / SSE response
                               |
                  Metrics + usage accounting
```

Физические серверы и логические имена моделей задаются в YAML (`configs/backends.docker.yaml`). Для интеграции достаточно указать URL Gateway, API-ключ и имя модели.

### Маршруты моделей

| Имя модели в запросе | Поведение |
|---|---|
| `qwen2.5:0.5b` | Прямой маршрут на Ollama A |
| `qwen2.5:1.5b` | Прямой маршрут на Ollama B |
| `qwen-auto` | Распределение между Ollama A и B с весами 4:1 и учётом доступности |
| `qwen-least-busy` | Выбор менее загруженного бэкенда |
| `qwen-by-length` | Короткие запросы — 0.5B, длинные — 1.5B; порог 256 символов |

Конфигурация также содержит маршруты для OpenAI-совместимых серверов llama.cpp, vLLM и облачного OpenRouter. Дополнительные серверы запускаются и настраиваются отдельно от локального CPU-стека.

## Быстрый запуск

### Linux / Ubuntu / WSL2

Потребуются **Docker Engine или Docker Desktop** и **Docker Compose**.

```bash
git clone https://github.com/Hanaemy-star/model-gateway-LLM-backend.git
cd model-gateway-LLM-backend

cp .env.example .env
# При необходимости настройте порт и пароль Grafana в .env

bash scripts/bootstrap_docker.sh
docker compose up -d --build
docker compose ps
```

Скрипт `bootstrap_docker.sh` запускает Redis и два Ollama-сервера и загружает модели в постоянные Docker volumes. При первом запуске требуется интернет для скачивания весов.

Проверка:

```bash
curl -fsS http://127.0.0.1:8000/health
```

Порт Gateway задаётся переменной `GATEWAY_PORT` в `.env` (по умолчанию `8000`). Например, для порта `18080` используйте `GATEWAY_PORT=18080` и адрес `http://127.0.0.1:18080`.

### Windows 10/11

Понадобится **Docker Desktop** в режиме Linux containers (WSL2).

В корне репозитория доступны готовые скрипты:

| Файл | Действие |
|---|---|
| `START-WINDOWS.cmd` | Запуск локального CPU-стека |
| `SHOW-ALL-WINDOWS.cmd` | Запуск и открытие сервисов для демонстрации |
| `DEMO-WINDOWS.cmd` | Запросы к моделям, проверка маршрутов и SSE |
| `FAILOVER-WINDOWS.cmd` | Демонстрация переключения между Ollama-серверами |
| `STOP-WINDOWS.cmd` | Остановка без удаления Docker volumes |
| `START-WINDOWS-GPU.cmd` | Запуск с ускорением NVIDIA |

Подробности: [Запуск на Windows](docs/windows_one_click.md).

### Ускорение NVIDIA

CPU используется по умолчанию. Чтобы задействовать NVIDIA GPU для двух Ollama-сервисов, примените дополнительный Compose-файл:

```bash
docker compose -f compose.yaml -f compose.gpu.yaml up -d
```

Отдельные профили `llama-cpp` и `vllm` доступны для соответствующих GPU-конфигураций. Настройка описана в [Docker Deployment](docs/docker_deployment.md).

## Использование API

Для запросов необходим клиентский API-ключ. Создание административного и клиентского ключей, а также назначение квот описаны в [инструкции развёртывания](docs/docker_deployment.md).

Сохраните полученный ключ в переменную окружения `GATEWAY_KEY` и отправьте запрос:

```bash
curl -sS http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "qwen-auto",
    "messages": [{"role": "user", "content": "Explain what an API gateway does"}],
    "max_tokens": 64
  }'
```

Для потокового ответа установите `"stream": true`. Сервер передаёт ответ в формате **Server-Sent Events (SSE)** и завершает поток событием `[DONE]`.

### Локальные адреса

| Сервис | Адрес |
|---|---|
| Gateway API | `http://127.0.0.1:8000` |
| Swagger / OpenAPI | `http://127.0.0.1:8000/docs` |
| Health endpoint | `http://127.0.0.1:8000/health` |
| Prometheus metrics | `http://127.0.0.1:8000/metrics` |
| Prometheus UI | `http://127.0.0.1:9090` |
| Grafana | `http://127.0.0.1:3000` |

В Grafana доступен дашборд **LLM Gateway Overview**: обращения к бэкендам, задержки, текущая нагрузка, состояние серверов и обработанные токены.

## Разработка и тестирование

Проект использует Python 3.12 и [`uv`](https://docs.astral.sh/uv/) для воспроизводимой установки зависимостей.

```bash
uv sync --locked --dev
uv run --no-sync mypy --config-file mypy.ini gateway
bash scripts/qa.sh
```

QA включает проверку Ruff, статическую типизацию **всего пакета `gateway/`**, проверку файлов репозитория и pytest с требованием покрытия **не менее 70%**. GitHub Actions запускает автоматические проверки на push и pull request. Для сборки и публикации Docker-образа предусмотрен job `docker-publish` с учётными данными Docker Hub.

Нагрузочные сценарии и результаты измерений находятся в [`reports/load/`](reports/load/SUMMARY.md).

## Структура репозитория

```text
gateway/              FastAPI, маршрутизация, адаптеры, хранилища и метрики
configs/              Конфигурация моделей и физических бэкендов
monitoring/           Prometheus и Grafana
scripts/              Запуск, тестирование, нагрузочные сценарии
tests/                Автоматические тесты
docs/                 Архитектура и руководства
reports/load/         Данные и сводки нагрузочных измерений
compose*.yaml         Docker Compose для CPU, Windows и NVIDIA GPU
Dockerfile            Сборка приложения
```

## Документация

- [Архитектура и компоненты](docs/architecture.md)
- [Развёртывание в Docker](docs/docker_deployment.md)
- [Windows: запуск и демонстрация](docs/windows_one_click.md)
- [Сценарий демонстрации](docs/demo_runbook.md)
- [Методика нагрузочного тестирования](docs/load_testing.md)
- [Результаты измерений](docs/performance_results.md)

## Данные и конфигурация

Локальные настройки хранятся в `.env`, API-ключи и квоты — в SQLite, данные Redis и модели Ollama — в Docker volumes. Секреты, локальные базы и файлы окружения не должны попадать в Git.

Остановить контейнеры с сохранением данных:

```bash
docker compose down
```

Команда `docker compose down -v` дополнительно удаляет volumes, включая загруженные модели и локальные данные сервисов.
