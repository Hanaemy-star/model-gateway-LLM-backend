# Docker Compose deployment

This guide deploys the Gateway, Redis, two Ollama servers, Prometheus and Grafana.
llama.cpp and vLLM are optional GPU profiles; OpenRouter is an optional hosted API.

## 0. Prerequisites

- Docker Engine and Docker Compose v2.
- **NVIDIA is optional.** The default Compose stack runs Ollama A/B on CPU.
- For optional GPU acceleration only: NVIDIA driver + NVIDIA Container Toolkit (Linux/WSL2).
- Do not start vLLM and llama.cpp together on the RTX 3060 unless you have checked available VRAM.

Only if using optional GPU mode, verify NVIDIA passthrough:

```bash
docker run --rm --gpus all nvidia/cuda:12.8.1-base-ubuntu24.04 nvidia-smi
```

If this fails, use the CPU default. The base Compose does not require GPU.
Enable GPU acceleration explicitly with `docker compose -f compose.yaml -f compose.gpu.yaml up -d`.

## 1. Configure environment

```bash
cp .env.example .env
nano .env
touch .gitignore
grep -qxF '.env' .gitignore || echo '.env' >> .gitignore
```

Set a strong `GRAFANA_ADMIN_PASSWORD`. For cloud inference, set `OPENROUTER_API_KEY`.
The cloud alias is optional; the local Ollama stack works without it.

The `.env` file is read by Compose for variable substitution and is not copied into
the Gateway image. Never commit `.env`.

## 2. Download local models

```bash
chmod +x scripts/bootstrap_docker.sh
./scripts/bootstrap_docker.sh
```

The script starts only the Redis and Ollama services, waits for both Ollama APIs,
then pulls:

- `qwen2.5:0.5b` into the `ollama-a` volume;
- `qwen2.5:1.5b` into the `ollama-b` volume.

Model weights live in Docker volumes, not in the Gateway image. The first download
requires an internet connection and can take several minutes.

## 3. Start the complete default CPU stack

```bash
docker compose up -d --build
docker compose ps
```

Default services:

- `gateway` — FastAPI proxy, published on `127.0.0.1:8000`;
- `redis` — private Compose network only;
- `ollama-a` and `ollama-b` — private Compose network only;
- `prometheus` — `127.0.0.1:9090`;
- `grafana` — `127.0.0.1:3000`.

Redis and Ollama are intentionally not published on host ports. Compose uses the
separate project name `model-gateway-stack`, so the existing `llm-gateway-redis`
container and other projects are not reused or removed. Internal traffic stays on
the new Compose network. If host port 8000 is occupied by a manually started
Gateway, set `GATEWAY_PORT=8001` in `.env` before starting the stack.

Check:

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/metrics | grep '^gateway_backend_'
docker compose logs --tail=100 gateway
```

The Gateway health endpoint confirms the HTTP process is alive. Backend readiness
is tracked separately by the background checker; after models are pulled, wait for
two successful health probes.

## 4. Create an admin key inside the container

Only do this once for a fresh `gateway-data` volume. The secret is printed once:

```bash
docker compose exec -T gateway python - <<'PY'
import asyncio
from gateway.main import DB_PATH
from gateway.storage.api_keys import SQLiteAPIKeyStore

async def main():
    store = SQLiteAPIKeyStore(DB_PATH)
    await store.initialize()
    key = await store.create_key(name="bootstrap-admin", is_admin=True)
    print(key)

asyncio.run(main())
PY
```

Save it in the current terminal without putting it into shell history:

```bash
read -rsp 'Admin key: ' ADMIN_KEY; echo
export ADMIN_KEY
```

Create a client key and save its returned secret as `GATEWAY_KEY`:

```bash
curl -sS -X POST http://127.0.0.1:8000/admin/keys \
  -H "Authorization: Bearer $ADMIN_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"name":"docker-demo-client"}'
```

Set the client key and quota:

```bash
read -rsp 'Client key: ' GATEWAY_KEY; echo
export GATEWAY_KEY
export CLIENT_ID=1  # replace with the id returned above

curl -sS -X PUT "http://127.0.0.1:8000/admin/keys/$CLIENT_ID/quota" \
  -H "Authorization: Bearer $ADMIN_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"token_limit":100000}'
```

## 5. Try both local models

```bash
curl -sS http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen2.5:0.5b","messages":[{"role":"user","content":"Say hello"}],"max_tokens":32}'

curl -sS http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen2.5:1.5b","messages":[{"role":"user","content":"Say hello"}],"max_tokens":32}'
```

`qwen-auto` chooses between the two Ollama servers with configured weights.
`qwen-by-length` sends short prompts to 0.5B and long prompts to 1.5B.

## 6. Optional llama.cpp backend

```bash
docker compose --profile llama-cpp up -d llama-cpp
docker compose logs -f llama-cpp
```

The server downloads `bartowski/Qwen2.5-1.5B-Instruct-GGUF` Q4_K_M into
`llama-cpp-cache` and serves the alias `qwen2.5-1.5b-llamacpp`.

After the Gateway health checker records two successful probes, test:

```bash
curl -sS http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen-llamacpp","messages":[{"role":"user","content":"Explain CUDA briefly"}],"max_tokens":48}'
```

## 7. Optional vLLM backend

```bash
docker compose --profile vllm up -d vllm
docker compose logs -f vllm
```

vLLM downloads `Qwen/Qwen2.5-1.5B-Instruct` into `vllm-cache` and exposes the
OpenAI-compatible endpoint. The service uses a conservative GPU memory fraction
and a 2048-token context for a 12 GB GPU.

Test it after the health checker has recorded two successful probes:

```bash
curl -sS http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen-vllm","messages":[{"role":"user","content":"Explain CUDA briefly"}],"max_tokens":48}'
```

**VRAM note:** vLLM and llama.cpp are optional profiles and both request the GPU.
Do not start them simultaneously on the RTX 3060 for the first demo. If CUDA OOM
occurs, stop the optional profile and inspect `nvidia-smi`. Ollama A/B also use
the same physical GPU.

## 8. Optional OpenRouter cloud backend

Create an API key in the OpenRouter dashboard, put it in `.env`:

```dotenv
OPENROUTER_API_KEY=sk-or-...
```

Recreate only the Gateway so the process reads the new environment variable:

```bash
docker compose up -d --force-recreate gateway
```

The logical alias `qwen-cloud` uses the `openrouter/free` router. It selects among
free models dynamically, so the exact model/provider may vary and free-tier
availability/rate limits are external. The cloud alias is not used by default
local routing. Its periodic model-ID health probe is disabled because
`openrouter/free` is a dynamic router alias rather than a fixed `/v1/models` ID.

## 9. Monitoring

- Prometheus: http://127.0.0.1:9090
- Grafana: http://127.0.0.1:3000

Grafana defaults to the user/password in `.env` (defaults are for local demo only).
The provisioned `LLM Gateway Overview` dashboard includes backend attempts,
p95 backend duration, in-flight requests, health and token throughput.

## 10. Docker Hub

Create a Docker Hub access token, then either push manually:

```bash
docker login -u YOUR_DOCKERHUB_USERNAME
docker build -t YOUR_DOCKERHUB_USERNAME/model-gateway-llm-backend:latest .
docker push YOUR_DOCKERHUB_USERNAME/model-gateway-llm-backend:latest
```

Or configure GitHub repository settings:

- Repository **Variable**: `DOCKERHUB_USERNAME`;
- Repository **Secret**: `DOCKERHUB_TOKEN` (Docker Hub access token).

The `docker-publish` job in `.github/workflows/ci.yml` runs after the Python test
job on pushes to `main` and publishes `latest` and the commit-SHA tag. The job is
skipped until `DOCKERHUB_USERNAME` is configured.

## 11. Stop safely

```bash
docker compose down
```

This stops/removes containers but keeps named volumes. Do **not** use
`docker compose down -v` unless you intentionally want to delete Redis data,
SQLite keys/quotas, model weights, Prometheus history and Grafana state.
