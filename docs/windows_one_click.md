# Windows — one-click LLM Gateway (Docker Desktop)

This package is an additive Windows launcher for the original MIPT LLM Gateway.
It does not replace `gateway/`, change the FastAPI API or claim to implement missing requirements.

## Preconditions

- Windows 10/11 x64, WSL2-compatible hardware, Docker Desktop installed and running using **Linux containers / WSL2**. 16 GB RAM is recommended for the two local LLM containers on CPU (small Qwen models may work with less if enough free RAM/swap). Keep at least 8 GB of free disk space for Docker images, layers, caches and models; actual requirement varies.
- Internet is required **during the first setup** to download Docker images, Gateway dependencies and the two Qwen models. On later starts, named volumes preserve weights.
- If you want NVIDIA GPU mode, first confirm Docker Desktop GPU passthrough with a CUDA container. Windows GPU passthrough is supported only with the WSL2 backend and compatible NVIDIA drivers.
- Do not use the GPU button on an Intel/AMD integrated-GPU-only laptop. The default Compose is CPU-compatible; GPU is added only by `compose.gpu.yaml`.

## First launch

1. Install Docker Desktop and choose WSL2 Linux containers.
2. Clone `https://github.com/Hanaemy-star/model-gateway-LLM-backend` (or extract the full bundle), place these files at the **project root** beside `compose.yaml`.
3. For a single-button start **plus live demo**, double-click `SHOW-ALL-WINDOWS.cmd`. Or, to inspect startup separately, double-click `START-WINDOWS.cmd`. The launcher starts Redis, two Ollama servers, downloads `qwen2.5:0.5b` and `qwen2.5:1.5b` if missing, builds Gateway, starts Prometheus + Grafana, checks HTTP health, creates admin and demo client keys, grants token quota, and opens Swagger.
4. If you did not use SHOW-ALL, double-click `DEMO-WINDOWS.cmd`. It sends real JSON completion requests through five aliases, checks backend health, SQLite quota and Prometheus metrics, writes `.local/demo-report.html`, opens it in your browser, and performs a real SSE request with `curl.exe`.
5. Optionally double-click `FAILOVER-WINDOWS.cmd` (both Ollama servers must first be healthy). It stops Ollama A, waits until the health checker excludes it, sends a request via the available Ollama B, and **always restarts** Ollama A.
6. Use `STOP-WINDOWS.cmd` when finished. It runs `docker compose down`, **never `-v`**, preserving all named volumes.

## Files

- `SHOW-ALL-WINDOWS.cmd` — one-click CPU start + real demo report/SSE (recommended for defense).
- `START-WINDOWS.cmd` — start CPU stack only; convenient for first-time debugging.
- `START-WINDOWS-GPU.cmd` — one-click GPU start (only if GPU is available inside Docker).
- `DEMO-WINDOWS.cmd` — real request report and SSE test; reads DPAPI-encrypted local API keys.
- `FAILOVER-WINDOWS.cmd` — isolated failover experiment with automatic recovery.
- `STOP-WINDOWS.cmd` — safe shutdown keeping model weights and SQLite.
- `compose.windows-cpu.yaml` — backwards-compatible CPU override (no GPU required in the base Compose).
- `compose.gpu.yaml` — optional NVIDIA GPU override for Ollama A/B.
- `scripts/windows/launcher.ps1` — source code of Windows automation.
- `scripts/windows/bootstrap_admin.py` — invoked via stdin **inside** Gateway container.

## Commands if you prefer PowerShell

Run in the project root (not a Bash terminal):

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\launcher.ps1 -Action start -Mode cpu
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\launcher.ps1 -Action demo
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\launcher.ps1 -Action failover
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\launcher.ps1 -Action stop
```

CPU Compose (manual):

```powershell
docker compose -f compose.yaml -f compose.windows-cpu.yaml config --quiet
docker compose -f compose.yaml -f compose.windows-cpu.yaml ps
```

The `!reset null` tag is an official Docker Compose override/merge mechanism supported by current Docker Desktop versions.

## Security

- `.env` is created from `.env.example` with a generated Grafana password. The `.env` file is never committed.
- `.local/demo-credentials.clixml` stores API secrets as `SecureString` encrypted by Windows DPAPI for the current Windows account. **Never send or upload this file.** It cannot be decrypted by a different Windows account.
- The HTML report contains real response text but **not API keys**. `DEMO-WINDOWS.cmd` uses credentials from the DPAPI file.
- Expose the Gateway only on `127.0.0.1`. Do not deploy this demo stack directly on the public Internet.

## Limits and notes for defense

- Default launch does NOT run llama.cpp or vLLM because they are separate NVIDIA-only profiles and CPU mode must be portable. The adapters and Compose profiles remain available for GPU-specific experiments; this launcher does not claim that they have been tested.
- OpenRouter cloud requires a valid `OPENROUTER_API_KEY` in `.env`, a provider account and outbound internet; the one-click mode does not silently use cloud resources.
- Original project lacks model-level access-control lists and a reproducible ShareGPT/BurstGPT dataset replay. Do not claim these features as implemented.
- Running `DEMO-WINDOWS.cmd` sends multiple real inference requests. With CPU-only inference it can run slowly. Running 20 requests on the same client in a short time will hit the existing Redis rate limit (HTTP 429); the demo sends fewer than 20.
- Do not execute `docker compose down -v`: it would delete saved SQLite keys and model weights.

## Troubleshooting

- Docker unavailable: start Docker Desktop, choose Linux containers, check `docker info`.
- `gpus: all` error in CPU mode: run `docker compose -f compose.yaml config` and confirm no `gpus:` on Ollama A/B. Do not have a default `compose.override.yaml` that adds GPU again.
- Port 8000 already in use: change `GATEWAY_PORT=8001` in `.env`, rerun START. `launcher.ps1` reads this port.
- `401`: delete `.local/demo-credentials.clixml`, rerun START so that fresh admin/client keys are created in the existing SQLite volume. Do not delete the Docker volume.
- `429`: the demo client hit Redis Sliding Window or token quota; allow the rolling window to expire or use a new client key.
- `ollama-a`/`ollama-b` failed: `docker compose -f compose.yaml -f compose.windows-cpu.yaml logs --tail 150 ollama-a ollama-b`.
- Gateway failed: `docker compose -f compose.yaml -f compose.windows-cpu.yaml logs --tail 150 gateway`.
- Monitoring: Grafana `http://127.0.0.1:3000`, Prometheus `http://127.0.0.1:9090`, Swagger `http://127.0.0.1:8000/docs` (or port set in .env).

## Test status

Files were inspected against `gateway-audit-main.zip`. Python scripts were compiled; Windows PowerShell code and Compose tag were reviewed statically. Docker Desktop execution and live Windows inference must still be validated on your notebook; passing GitHub CI does **not** substitute for this smoke test.
