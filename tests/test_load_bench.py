"""HTTPX MockTransport tests: no Redis, Ollama or internet required."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from scripts.load_bench import (
    BenchmarkConfig,
    RequestResult,
    difference_counters,
    healthy_count,
    parse_backend_attempts,
    percentile,
    run_benchmark,
    save_report,
    summarize_results,
)
from scripts.summarize_load import markdown_summary


def settings(**overrides):
    values = {
        "api_key": "secret-client",
        "admin_key": "secret-admin",
        "requests": 2,
        "concurrency": 2,
    }
    values.update(overrides)
    return BenchmarkConfig(**values)


def backend_health(healthy: int) -> dict:
    return {
        "backends": {
            "ollama-a": {"healthy": healthy >= 1},
            "ollama-b": {"healthy": healthy >= 2},
        }
    }


def test_percentiles_are_nearest_rank_and_tolerate_empty_samples():
    assert percentile([], 95) is None
    assert percentile([30, 10, 20, 50, 40], 50) == 30
    assert percentile([30, 10, 20, 50, 40], 95) == 50


def test_prometheus_attempts_parsing_and_counter_deltas():
    before = parse_backend_attempts("""
# HELP gateway_backend_attempts_total Number of attempts
# TYPE gateway_backend_attempts_total counter
gateway_backend_attempts_total{backend="ollama-a",result="success"} 3.0
gateway_backend_attempts_total{backend="ollama-b",result="error"} 1.0
""")
    after = parse_backend_attempts("""
gateway_backend_attempts_total{result="success",backend="ollama-a"} 7
gateway_backend_attempts_total{backend="ollama-b",result="error"} 2
""")
    assert difference_counters(before, after) == {
        "ollama-a/success": 4.0,
        "ollama-b/error": 1.0,
    }


def test_real_http_shape_with_mock_transport_and_no_secrets_in_reports(tmp_path: Path):
    calls = []
    checks = {"metrics": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.headers.get("authorization")))
        if request.url.path == "/admin/backends/health":
            return httpx.Response(200, json=backend_health(2))
        if request.url.path == "/metrics":
            checks["metrics"] += 1
            return httpx.Response(
                200,
                text=f'gateway_backend_attempts_total{{backend="ollama-a",result="success"}} {checks["metrics"] * 2}\n',
            )
        if request.url.path == "/v1/chat/completions":
            assert request.headers["authorization"] == "Bearer secret-client"
            payload = json.loads(request.content)
            assert payload["stream"] is False
            return httpx.Response(
                200,
                json={
                    "model": "qwen2.5:0.5b",
                    "usage": {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12},
                    "choices": [],
                },
            )
        return httpx.Response(404)

    report = asyncio.run(
        run_benchmark(
            settings(require_healthy=2),
            transport=httpx.MockTransport(handler),
        )
    )
    assert report["summary"]["requests"] == 2
    assert report["summary"]["successful"] == 2
    assert report["summary"]["total_reported_tokens"] == 24
    assert report["backend_attempts_delta"] == {"ollama-a/success": 2.0}
    assert healthy_count(report["before_health"]) == 2
    assert sum(path == "/v1/chat/completions" for _, path, _ in calls) == 2
    assert any(path == "/admin/backends/health" for _, path, _ in calls)

    json_path, csv_path = save_report(report, tmp_path, "weighted")
    assert json_path.is_file() and csv_path.is_file()
    assert len(csv_path.read_text(encoding="utf-8").splitlines()) == 3
    assert "secret-client" not in json_path.read_text(encoding="utf-8")
    assert "secret-admin" not in json_path.read_text(encoding="utf-8")


def test_sse_response_tracks_first_content_usage_and_done():
    body = (
        'data: {"object":"chat.completion.chunk","choices":[{"delta":{"role":"assistant"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
        'data: {"usage":{"prompt_tokens":5,"completion_tokens":7,"total_tokens":12},"choices":[]}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/metrics":
            return httpx.Response(200, text="")
        if request.url.path == "/v1/chat/completions":
            assert json.loads(request.content)["stream"] is True
            return httpx.Response(
                200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(404)

    report = asyncio.run(
        run_benchmark(
            settings(stream=True, requests=1, concurrency=1, admin_key=""),
            transport=httpx.MockTransport(handler),
        )
    )
    item = report["results"][0]
    assert item["ok"] is True
    assert item["done_received"] is True
    assert item["ttft_ms"] is not None
    assert item["total_tokens"] == 12
    assert report["summary"]["p50_ttft_ms"] is not None


def test_missing_done_is_recorded_as_failed_stream():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/metrics":
            return httpx.Response(200, text="")
        return httpx.Response(200, text='data: {"choices": []}\n\n')

    report = asyncio.run(
        run_benchmark(
            settings(stream=True, requests=1, concurrency=1, admin_key=""),
            transport=httpx.MockTransport(handler),
        )
    )
    assert report["summary"]["failed"] == 1
    assert report["results"][0]["error"] == "SSE ended without [DONE]"


def test_rate_limit_is_not_mistaken_for_successful_inference():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/metrics":
            return httpx.Response(200, text="")
        return httpx.Response(429, json={"detail": "Rate limit exceeded"})

    report = asyncio.run(
        run_benchmark(
            settings(requests=1, concurrency=1, admin_key=""),
            transport=httpx.MockTransport(handler),
        )
    )
    assert report["summary"]["status_codes"] == {"429": 1}
    assert report["summary"]["successful"] == 0
    assert report["results"][0]["error"] == "HTTP 429"


def test_require_two_healthy_backends_fails_early():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/backends/health":
            return httpx.Response(200, json=backend_health(1))
        return httpx.Response(200, text="")

    with pytest.raises(RuntimeError, match="Need 2 healthy backends"):
        asyncio.run(
            run_benchmark(
                settings(require_healthy=2),
                transport=httpx.MockTransport(handler),
            )
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"requests": 0},
        {"concurrency": 0},
        {"concurrency": 3},
        {"max_tokens": 257},
        {"temperature": -1},
        {"timeout_seconds": 0},
        {"label": "../malicious"},
        {"require_healthy": 2, "admin_key": ""},
    ],
)
def test_invalid_benchmark_inputs_are_rejected(overrides):
    with pytest.raises(ValueError):
        settings(**overrides)


def test_summary_uses_measured_values_not_mock_hardcoded():
    stats = summarize_results(
        [
            RequestResult(index=0, status_code=200, ok=True, duration_ms=10, total_tokens=11),
            RequestResult(index=1, status_code=429, ok=False, duration_ms=20, error="HTTP 429"),
        ],
        wall_seconds=0.5,
    )
    assert stats["throughput_rps"] == 4
    assert stats["successful_rps"] == 2
    assert stats["p95_latency_ms"] == 10
    assert stats["total_reported_tokens"] == 11


def test_markdown_summary_is_built_from_reports():
    summary = markdown_summary(
        [
            {
                "config": {"label": "weighted", "model": "qwen-auto", "stream": False},
                "summary": {
                    "requests": 4,
                    "successful": 4,
                    "status_codes": {"200": 4},
                    "p50_latency_ms": 83.1,
                    "p95_latency_ms": 202.3,
                    "p50_ttft_ms": None,
                    "throughput_rps": 10.1,
                },
            }
        ]
    )
    assert "weighted" in summary
    assert "83.1" in summary
    assert "202.3" in summary
    assert "No synthetic numbers" in summary
