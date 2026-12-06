# План 10-минутной технической демонстрации

**Главное:** показывать работающее приложение, реальные HTTP-ответы и код; не слайды. Рекомендуемый запуск для демонстрации — `docker compose up -d --build`; перед показом модели должны быть загружены скриптом `scripts/bootstrap_docker.sh`.

| Время | Действие | Что объяснить |
|---|---|---|
| 0:00–1:00 | `docker compose ps`, `curl /health`, открыть `/docs`, показать структуру `gateway/` | Один API над несколькими физическими LLM и воспроизводимый multi-service запуск |
| 1:00–2:30 | Показать `configs/backends.docker.yaml`, `gateway/backends/openai_compatible.py`, `gateway/routing/builder.py` | Логические имена, веса/приоритеты, общий OpenAI-compatible адаптер для Ollama/llama.cpp/vLLM/cloud |
| 2:30–3:30 | `curl POST /v1/chat/completions` | Authentication, Redis 20/60s, SQLite quota reserve/settle, Ollama JSON |
| 3:30–4:30 | `curl -N` с `stream:true` | StreamingResponse, SSE, управление ресурсами и usage |
| 4:30–5:30 | `GET /admin/backends/health`, `/metrics`, открыть Grafana | Hysteresis 3/2, Circuit Breaker, Prometheus и dashboard |
| 5:30–7:00 | Если безопасно: остановить `ollama-a`, дождаться unhealthy, отправить запрос, вернуть сервер | Fallback и восстановление; использовать отдельное окно терминала |
| 7:00–8:00 | Показать `docs/performance_results.md` | Реальные latency / throughput / TTFT, 16 успешных запросов, ограничения выборки |
| 8:00–9:00 | `bash scripts/qa.sh`; показать coverage + GitHub Actions | 93.25% покрытие, mock HTTP-тесты и проверка CI |
| 9:00–10:00 | Известные ограничения и публикация | Указать model-level ACL и ShareGPT/BurstGPT как незакрытые пункты; показать Docker Hub image и ограничения GPU profiles |

## Быстрые команды

```bash
curl -sS http://127.0.0.1:8000/health
curl -sS -H "Authorization: Bearer $ADMIN_KEY" http://127.0.0.1:8000/admin/backends/health
curl -sS http://127.0.0.1:8000/metrics | grep -E 'gateway_backend_healthy|gateway_backend_inflight_requests'
```

Для JSON/SSE-запросов воспользуйтесь копируемыми командами из README и переменной `GATEWAY_KEY`. Для Docker-стека используйте конфигурацию `configs/backends.docker.yaml`. **Не показывайте секреты в терминале/видео.** Проверяйте, что тестовый клиент имеет квоту и что окна Redis Rate Limiting не исчерпаны. Перед демонстрацией отказа сохраняйте контролируемый способ перезапуска сервисов через `docker compose up -d ollama-a ollama-b`.

## Вопросы, к которым стоит подготовиться

**Почему Sliding Window в Redis?** Атомарный Lua и общий state между workers; Python-memory bucket не решает межпроцессную синхронизацию.

**Почему quotas в SQLite и с reservation?** Транзакционная консистентность и защита от превышения бюджета при параллельных запросах. Нужен механизм восстановления после crash.

**Почему health-check и circuit breaker отдельно?** Первый проверяет сервер даже без пользовательских запросов; второй защищает от повторяющихся отказов реального workload.

**Когда запрещён fallback?** После начала передачи SSE-фрагментов от одного сервера: нельзя смешивать два ответа.

**Почему Least Busy в эксперименте быстрее?** Это наблюдение в коротком тесте, не универсальная гарантия. Условия и размер выборки указаны в отчёте.

**Почему llama.cpp и vLLM не включены в default Compose profile?** Они конкурируют за единственную RTX 3060 12 GB; запуск по отдельным профилям позволяет продемонстрировать каждый адаптер, не перегружая VRAM.
