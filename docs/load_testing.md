# Reproducible load experiments (LLM Gateway)

## What the benchmark measures

`scripts/load_bench.py` sends actual OpenAI-compatible requests to the running Gateway.
It records per-request HTTP status, end-to-end latency, optional Streaming TTFT,
usage reported by Ollama, completed SSE markers, and counter changes from `/metrics`.
Raw results are **not** prefilled; they are generated only on your machine.

The Gateway **enforces 20 requests per 60 seconds per API key**. Do not run
large bursts with one key and present the resulting `429` responses as a routing benchmark.
The script warns if you request more than 20 requests in one invocation, but
**does not bypass rate limiting or token quotas**. The limit also includes
requests sent just before a benchmark. Cache is bypassed with `temperature=0.7`.

Before comparing strategies, check that **both** Ollama servers are healthy.
An `ollama-a=0`, `ollama-b=1` health snapshot means the Gateway has only one
available backend: Weighted and Least Busy cannot be compared fairly.

## Prerequisites

1. Start Ollama backends from your existing setup and verify both expose `GET /v1/models`.
2. Start Redis and your Gateway (`uv run python -m gateway serve`).
3. Set `GATEWAY_KEY` to a valid normal client key with enough quota (do not print it).
4. Set `ADMIN_KEY` to an administrator key so the benchmark can inspect health state.
5. Prefer a new client key for benchmarks, as 20/60s applies to previous requests too.

Check health without showing secrets:

```bash
curl -sS -H "Authorization: Bearer $ADMIN_KEY" \
    http://127.0.0.1:8000/admin/backends/health
```

## Run real experiments

All commands below run the project code **as-is**, without mocks. Run from repo root.
Each experiment writes `reports/load/<label>.json` and `.csv`.

**Weighted routing** (6 requests, concurrency 2):

```bash
uv run python scripts/load_bench.py \
    --model qwen-auto --label weighted --requests 6 --concurrency 2 --require-healthy 2
```

**Least busy routing** with exactly the same request parameters:

```bash
uv run python scripts/load_bench.py \
    --model qwen-least-busy --label least_busy --requests 6 --concurrency 2 --require-healthy 2
```

These two runs total 12 requests. Avoid more than 8 additional requests in the
same 60-second interval with this client key. To compare more data points,
use **different client API keys** with independently configured quotas or
space out runs by more than 60 seconds. Ensure the b/w experiments are under
similar model load and health conditions; a small sample is only a smoke benchmark.

**Streaming** (first-token latency):

```bash
uv run python scripts/load_bench.py \
    --model qwen-auto --label streaming --stream \
    --requests 4 --concurrency 2 --require-healthy 2
```

**Prompt-length routing:** the configured threshold is 256 characters.
Use two user-provided prompt files of different lengths, and note the expected
physical backend from the YAML. For comparison, make them different lengths
but keep generation `max_tokens` and concurrency constant:

```bash
printf 'What is backpropagation?\n' > /tmp/gateway-short.txt
python - <<'PY'
from pathlib import Path
Path('/tmp/gateway-long.txt').write_text(
    'Explain in detail why gradient checkpointing exchanges compute for memory. '
    * 8,
    encoding='utf-8',
)
PY
uv run python scripts/load_bench.py --model qwen-by-length \
    --prompt-file /tmp/gateway-short.txt --label short_prompt \
    --requests 2 --concurrency 1
uv run python scripts/load_bench.py --model qwen-by-length \
    --prompt-file /tmp/gateway-long.txt --label long_prompt \
    --requests 2 --concurrency 1
```

If these requests exceed the active rate window, wait until the rolling
60-second window clears or use another legitimately issued API key.

## Controlled failure and recovery demonstration

**Only after confirming both backends healthy:**

1. Run a small baseline, e.g. `--label before_failure --requests 3`.
2. Stop **one** of the two Ollama servers using its normal process/service control
   (do not indiscriminately `pkill ollama` if that would kill both).
3. Allow at least 3 health-check failures: default interval is 5 seconds;
   poll `/admin/backends/health` until one server shows `healthy: false`.
4. Run `--label one_backend_down --requests 3 --concurrency 1 --require-healthy 1`.
   If the remaining Ollama server is healthy, requests should succeed through it.
5. Restart the stopped server. Poll health until its state becomes healthy
   after 2 consecutive successful checks. Run `--label after_recovery --requests 3`.
6. Compare success/error rates, p95 latencies, and backend attempt counter deltas.

Note: if all backends are down, errors (typically HTTP 503) are expected,
not proof of a functioning fallback. If any requests return 429 due to Redis
quota/rate limits, report them separately and rerun after the window clears.

## Make an evidence-based summary

```bash
uv run python scripts/summarize_load.py \
  reports/load/weighted.json \
  reports/load/least_busy.json \
  reports/load/streaming.json \
  --output reports/load/SUMMARY.md
```

Place the measured `SUMMARY.md` table into the final project README.
**Do not claim numeric performance gains** if the two routing modes did not
run with two healthy backends under comparable load. Your Ollama A/B may
run the same Qwen 0.5B model, so differences reflect scheduling and system
conditions, not small-vs-large model performance.

Interpretation:

- **Latency**: from client send to complete response, milliseconds.
- **TTFT**: first nonempty SSE content delta; blank if nonstreaming.
- **Throughput (RPS)**: requests divided by observed wall-clock time, not tokens/s.
- **p95**: nearest-rank empirical estimate, unreliable with tiny samples.
- **Backend attempts**: deltas in `gateway_backend_attempts_total` counters.
- **Reported token usage**: may be missing in incomplete or aborted SSE requests.
- **HTTP 429**: either rate limit or token quota; not a successful LLM response.

The CSV file contains per-request statistics; the JSON includes the benchmark
configuration (including prompt text), but neither file contains API keys. Avoid putting private
prompts in benchmark arguments or committing sensitive generated reports.

## Original datasets from the project brief

- **ShareGPT Vicuna unfiltered:** https://huggingface.co/datasets/anon8231489123/ShareGPT_Vicuna_unfiltered . Real example prompt text can be selected locally and supplied via `--prompt-file`, without hardcoding it into the script. Avoid publishing sensitive conversation text in benchmark reports.
- **BurstGPT:** https://github.com/HPMLL/BurstGPT . This is a request **trace** with arrival timestamps and input/output token counts, *not* full prompt text. A trace-replay workload would require generating synthetic prompt contents and respecting the original arrival schedule. **This packet does not implement full trace replay.**

The commands above are small reproducible smoke/load experiments, not a
faithful BurstGPT trace replay. State that limitation clearly in the report.
