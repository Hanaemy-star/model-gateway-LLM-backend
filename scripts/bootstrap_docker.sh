#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

echo "[1/4] Starting Redis and Ollama services..."
docker compose up -d redis ollama-a ollama-b

wait_for_ollama() {
    local service="$1"
    local attempt
    for attempt in $(seq 1 60); do
        if docker compose exec -T -e OLLAMA_HOST=http://127.0.0.1:11434 "$service" ollama list >/dev/null 2>&1; then
            return 0
        fi
        sleep 2
    done
    echo "Ollama service $service did not become ready" >&2
    return 1
}

echo "[2/4] Waiting for Ollama A..."
wait_for_ollama ollama-a

echo "[3/4] Waiting for Ollama B..."
wait_for_ollama ollama-b

echo "[4/4] Pulling configured models..."
docker compose exec -T -e OLLAMA_HOST=http://127.0.0.1:11434 ollama-a ollama pull qwen2.5:0.5b
docker compose exec -T -e OLLAMA_HOST=http://127.0.0.1:11434 ollama-b ollama pull qwen2.5:1.5b

echo "Models are ready. Start the full stack with:"
echo "  docker compose up -d --build"
