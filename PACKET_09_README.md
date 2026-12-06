# Gateway Docker + model support package

This archive overlays the project root. It contains the Dockerfile/Compose stack,
the OpenAI-compatible adapter used by llama.cpp/vLLM/OpenRouter, Docker-specific
routing config, model bootstrap script, Prometheus/Grafana provisioning, tests,
and updated documentation.

## Apply

From the repository root:

```bash
unzip -o ~/Downloads/gateway_packet_09_docker_models.zip
```

Review the files listed in `PACKET_09_MANIFEST.txt`, then run:

```bash
cp .env.example .env
# Set OPENROUTER_API_KEY only if you want to test the optional cloud alias.
# Set a strong GRAFANA_ADMIN_PASSWORD.
touch .gitignore
grep -qxF '.env' .gitignore || echo '.env' >> .gitignore

chmod +x scripts/bootstrap_docker.sh
./scripts/bootstrap_docker.sh
docker compose config
docker compose up -d --build
docker compose ps
```

The Compose project name is `model-gateway-stack`, intentionally distinct from
the existing `llm-gateway-redis` container. Redis and Ollama are not published
on host ports, so existing host Redis/Ollama processes are not removed or reused.

## Models included

- Ollama A: `qwen2.5:0.5b`
- Ollama B: `qwen2.5:1.5b`
- llama.cpp profile: `bartowski/Qwen2.5-1.5B-Instruct-GGUF:Q4_K_M`
- vLLM profile: `Qwen/Qwen2.5-1.5B-Instruct`
- OpenRouter cloud alias: `openrouter/free` (requires `OPENROUTER_API_KEY`)

llama.cpp and vLLM are optional GPU profiles. Start one at a time on the RTX 3060
12 GB to avoid VRAM contention:

```bash
docker compose --profile llama-cpp up -d llama-cpp
# or
docker compose --profile vllm up -d vllm
```

## Required final verification on the project machine

```bash
uv run python -m pytest -q
bash scripts/qa.sh
docker compose config
docker compose up -d --build
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/metrics | grep '^gateway_backend_'
```

The current tool environment ran 25 targeted adapter/health/Docker tests, Python
compile checks, YAML/JSON parsing, and `bash -n` successfully. It did not have
Redis/aiosqlite or a Docker daemon, so the complete suite and real Docker image
build must be run on the user's Ubuntu machine.

## Docker Hub publication

For GitHub Actions, add:
- Repository Variable `DOCKERHUB_USERNAME`
- Repository Secret `DOCKERHUB_TOKEN` (Docker Hub access token)

The `docker-publish` job then builds and pushes `latest` and a commit-SHA tag
after the Python test job succeeds. For manual publication see
`docs/docker_deployment.md`.

Never commit `.env`; revoke any API key previously exposed in chat before
publishing or demonstrating the project.
