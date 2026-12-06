"""Reproducible, quota-aware HTTP load benchmark for the LLM gateway.

Examples:
    uv run python scripts/load_bench.py --model qwen-auto --label weighted
    uv run python scripts/load_bench.py --model qwen-least-busy --label least_busy
    uv run python scripts/load_bench.py --model qwen-auto --stream --label sse

API keys are read from environment variables, never from CLI arguments.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import os
import re
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any

import httpx

DEFAULT_URL = "http://127.0.0.1:8000"
ATTEMPTS_LINE = re.compile(r"^gateway_backend_attempts_total\{([^}]*)\}\s+([0-9.eE+-]+)\s*$")
LABEL_FIELD = re.compile(r'(\w+)="((?:\\.|[^"])*)"')


@dataclass(frozen=True)
class BenchmarkConfig:
    base_url: str = DEFAULT_URL
    model: str = "qwen-auto"
    label: str = "weighted"
    requests: int = 6
    concurrency: int = 2
    max_tokens: int = 32
    temperature: float = 0.7
    timeout_seconds: float = 90.0
    stream: bool = False
    prompt: str = "Explain gradient descent in one sentence."
    api_key: str = ""
    admin_key: str = ""
    require_healthy: int = 0

    def __post_init__(self) -> None:
        if self.requests < 1 or self.concurrency < 1:
            raise ValueError("requests and concurrency must be positive")
        if self.concurrency > self.requests:
            raise ValueError("concurrency cannot exceed requests")
        if not 1 <= self.max_tokens <= 256:
            raise ValueError("max_tokens must be in [1, 256]")
        if not 0 <= self.temperature <= 2:
            raise ValueError("temperature must be between 0 and 2")
        if self.timeout_seconds <= 0 or self.require_healthy < 0:
            raise ValueError("timeout must be positive and require_healthy nonnegative")
        if not self.api_key:
            raise ValueError("API key is required")
        if not self.label or any(x in self.label for x in "/\\\x00"):
            raise ValueError("label must be a nonempty filename-safe name")
        if not self.prompt.strip():
            raise ValueError("prompt must not be empty")
        if self.require_healthy and not self.admin_key:
            raise ValueError("require_healthy needs an admin key for the health endpoint")


@dataclass
class RequestResult:
    index: int
    status_code: int
    ok: bool
    duration_ms: float
    ttft_ms: float | None = None
    response_model: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    done_received: bool | None = None
    error: str = ""


def percentile(values: list[float], percentile_value: float) -> float | None:
    """Nearest-rank percentile. p95 with 5 observations equals their maximum."""
    if not values:
        return None
    ordered = sorted(values)
    position = max(0, math.ceil(percentile_value / 100 * len(ordered)) - 1)
    return round(ordered[position], 3)


def parse_backend_attempts(metrics_text: str) -> dict[str, float]:
    """Read attempt counters only; never infer physical backend from model name."""
    counters: dict[str, float] = {}
    for line in metrics_text.splitlines():
        match = ATTEMPTS_LINE.fullmatch(line.strip())
        if match is None:
            continue
        labels = dict(LABEL_FIELD.findall(match.group(1)))
        backend = labels.get("backend")
        result = labels.get("result")
        if backend and result:
            counters[f"{backend}/{result}"] = float(match.group(2))
    return counters


def difference_counters(before: dict[str, float], after: dict[str, float]) -> dict[str, float]:
    # Missing series may mean it was not initialized before the experiment.
    return {
        key: round(after.get(key, 0) - before.get(key, 0), 3)
        for key in sorted(set(before) | set(after))
        if after.get(key, 0) - before.get(key, 0) != 0
    }


def valid_tokens(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def extract_usage(body: dict[str, Any]) -> tuple[int | None, int | None, int | None]:
    usage = body.get("usage")
    if not isinstance(usage, dict):
        return None, None, None
    return (
        valid_tokens(usage.get("prompt_tokens")),
        valid_tokens(usage.get("completion_tokens")),
        valid_tokens(usage.get("total_tokens")),
    )


async def get_metrics(client: httpx.AsyncClient, base_url: str) -> dict[str, float] | None:
    try:
        response = await client.get(f"{base_url}/metrics")
        response.raise_for_status()
        return parse_backend_attempts(response.text)
    except (httpx.HTTPError, ValueError):
        return None


async def get_health(client: httpx.AsyncClient, config: BenchmarkConfig) -> dict[str, Any] | None:
    if not config.admin_key:
        return None
    try:
        response = await client.get(
            f"{config.base_url}/admin/backends/health",
            headers={"Authorization": f"Bearer {config.admin_key}"},
        )
        response.raise_for_status()
        body = response.json()
        return body if isinstance(body, dict) else None
    except (httpx.HTTPError, ValueError):
        return None


def healthy_count(health: dict[str, Any] | None) -> int | None:
    if health is None:
        return None
    backends = health.get("backends")
    if not isinstance(backends, dict):
        return None
    return sum(
        state.get("healthy") is True for state in backends.values() if isinstance(state, dict)
    )


async def send_one(client: httpx.AsyncClient, config: BenchmarkConfig, index: int) -> RequestResult:
    """Measure client-observed end-to-end time; SSE TTFT is first content delta."""
    payload = {
        "model": config.model,
        "messages": [{"role": "user", "content": config.prompt}],
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "stream": config.stream,
    }
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
    }
    started = time.perf_counter()
    status_code = 0
    result = RequestResult(index=index, status_code=0, ok=False, duration_ms=0)

    try:
        if config.stream:
            async with client.stream(
                "POST",
                f"{config.base_url}/v1/chat/completions",
                json=payload,
                headers=headers,
            ) as response:
                status_code = response.status_code
                result.status_code = status_code
                if status_code != 200:
                    # Do not log full response or request, which may contain sensitive data.
                    result.error = f"HTTP {status_code}"
                else:
                    # `aiter_lines` handles transport chunk boundaries, including split UTF-8.
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            result.done_received = True
                            break
                        try:
                            event = json.loads(data)
                        except json.JSONDecodeError:
                            result.error = "invalid SSE JSON"
                            break
                        if not isinstance(event, dict):
                            result.error = "invalid SSE event"
                            break
                        if isinstance(event.get("model"), str):
                            result.response_model = event["model"]
                        pt, ct, total = extract_usage(event)
                        if total is not None:
                            result.prompt_tokens = pt
                            result.completion_tokens = ct
                            result.total_tokens = total
                        choices = event.get("choices", [])
                        if isinstance(choices, list):
                            for choice in choices:
                                if not isinstance(choice, dict):
                                    continue
                                delta = choice.get("delta", {})
                                if (
                                    isinstance(delta, dict)
                                    and isinstance(delta.get("content"), str)
                                    and delta["content"]
                                    and result.ttft_ms is None
                                ):
                                    result.ttft_ms = round(
                                        (time.perf_counter() - started) * 1000, 3
                                    )
                    if not result.done_received and not result.error:
                        result.error = "SSE ended without [DONE]"
                    result.ok = result.done_received is True and not result.error
        else:
            response = await client.post(
                f"{config.base_url}/v1/chat/completions",
                json=payload,
                headers=headers,
            )
            status_code = response.status_code
            result.status_code = status_code
            if status_code == 200:
                body = response.json()
                if not isinstance(body, dict):
                    result.error = "invalid response JSON"
                else:
                    result.response_model = body.get("model")
                    pt, ct, total = extract_usage(body)
                    result.prompt_tokens = pt
                    result.completion_tokens = ct
                    result.total_tokens = total
                    result.ok = True
            else:
                result.error = f"HTTP {status_code}"
    except (httpx.RequestError, json.JSONDecodeError, ValueError) as exc:
        # Never include Authorization or full prompt in reports.
        result.error = type(exc).__name__
    finally:
        result.duration_ms = round((time.perf_counter() - started) * 1000, 3)

    return result


def summarize_results(results: list[RequestResult], wall_seconds: float) -> dict[str, Any]:
    durations = [item.duration_ms for item in results if item.ok]
    ttft = [item.ttft_ms for item in results if item.ok and item.ttft_ms is not None]
    codes = Counter(str(item.status_code) for item in results)
    return {
        "requests": len(results),
        "successful": sum(item.ok for item in results),
        "failed": sum(not item.ok for item in results),
        "status_codes": dict(sorted(codes.items())),
        "wall_seconds": round(wall_seconds, 3),
        "throughput_rps": round(len(results) / wall_seconds, 3) if wall_seconds > 0 else None,
        "successful_rps": round(len(durations) / wall_seconds, 3) if wall_seconds > 0 else None,
        "avg_latency_ms": round(mean(durations), 3) if durations else None,
        "p50_latency_ms": percentile(durations, 50),
        "p95_latency_ms": percentile(durations, 95),
        "p50_ttft_ms": percentile(ttft, 50),
        "p95_ttft_ms": percentile(ttft, 95),
        "reported_usage_responses": sum(
            item.ok and item.total_tokens is not None for item in results
        ),
        "total_reported_tokens": sum(item.total_tokens or 0 for item in results if item.ok),
        "errors": dict(sorted(Counter(item.error for item in results if item.error).items())),
    }


async def run_benchmark(
    config: BenchmarkConfig,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    timeout = httpx.Timeout(config.timeout_seconds)
    limits = httpx.Limits(max_connections=max(config.concurrency + 2, 4))
    async with httpx.AsyncClient(
        timeout=timeout, limits=limits, transport=transport, trust_env=False
    ) as client:
        before_metrics = await get_metrics(client, config.base_url)
        before_health = await get_health(client, config)
        available = healthy_count(before_health)
        if config.require_healthy and (available is None or available < config.require_healthy):
            raise RuntimeError(
                f"Need {config.require_healthy} healthy backends, found {available}. "
                "Bring back the missing Ollama server before comparing strategies."
            )

        semaphore = asyncio.Semaphore(config.concurrency)

        async def limited(index: int) -> RequestResult:
            async with semaphore:
                return await send_one(client, config, index)

        started = time.perf_counter()
        results = await asyncio.gather(*(limited(index) for index in range(config.requests)))
        wall_seconds = time.perf_counter() - started
        after_metrics = await get_metrics(client, config.base_url)
        after_health = await get_health(client, config)

    summary = summarize_results(results, wall_seconds)
    metrics_delta = (
        difference_counters(before_metrics, after_metrics)
        if before_metrics is not None and after_metrics is not None
        else None
    )
    return {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "config": {
            key: value
            for key, value in asdict(config).items()
            if key not in {"api_key", "admin_key"}
        },
        "summary": summary,
        "before_health": before_health,
        "after_health": after_health,
        "backend_attempts_delta": metrics_delta,
        "results": [asdict(item) for item in results],
    }


def save_report(report: dict[str, Any], out_dir: Path, label: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{label}.json"
    csv_path = out_dir / f"{label}.csv"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(RequestResult.__dataclass_fields__))
        writer.writeheader()
        for item in report["results"]:
            writer.writerow(item)
    return json_path, csv_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="End-to-end load test of the OpenAI-compatible Gateway"
    )
    parser.add_argument("--url", default=DEFAULT_URL, help="Gateway base URL")
    parser.add_argument("--model", default="qwen-auto")
    parser.add_argument("--label", default="weighted")
    parser.add_argument("--requests", type=int, default=6)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--max-tokens", type=int, default=32)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--stream", action="store_true", help="Measure TTFT and SSE completion")
    parser.add_argument("--prompt", default="Explain gradient descent in one sentence.")
    parser.add_argument("--prompt-file", type=Path, help="UTF-8 prompt file, overrides --prompt")
    parser.add_argument(
        "--key-env", default="GATEWAY_KEY", help="Name of env var with client API key"
    )
    parser.add_argument(
        "--admin-key-env", default="ADMIN_KEY", help="Name of env var with admin key"
    )
    parser.add_argument("--require-healthy", type=int, default=0, help="Require N healthy backends")
    parser.add_argument("--out", type=Path, default=Path("reports/load"))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    key = os.environ.get(args.key_env, "")
    admin_key = os.environ.get(args.admin_key_env, "")
    try:
        prompt = args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else args.prompt
        config = BenchmarkConfig(
            base_url=args.url.rstrip("/"),
            model=args.model,
            label=args.label,
            requests=args.requests,
            concurrency=args.concurrency,
            max_tokens=args.max_tokens,
            temperature=args.temperature,
            timeout_seconds=args.timeout,
            stream=args.stream,
            prompt=prompt,
            api_key=key,
            admin_key=admin_key,
            require_healthy=args.require_healthy,
        )
        if config.requests > 20:
            print(
                "WARNING: Redis allows at most 20 requests per 60 seconds per key. "
                "More than 20 will produce HTTP 429; this is not routing throughput.",
                file=sys.stderr,
            )
        report = asyncio.run(run_benchmark(config))
        json_path, csv_path = save_report(report, args.out, args.label)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Benchmark error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"Backend attempt deltas: {report['backend_attempts_delta']}")
    print(f"Saved: {json_path} and {csv_path}")
    health = healthy_count(report["before_health"])
    if health is not None and health < 2:
        print("WARNING: fewer than 2 healthy backends; do not claim a fair strategy comparison.")
    if report["summary"]["failed"]:
        print("Some requests failed: inspect status_codes and errors above.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
