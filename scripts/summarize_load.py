"""Build a Markdown table from actual measured JSON benchmark reports."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def fmt(value: Any) -> str:
    if value is None:
        return "—"
    return str(value)


def markdown_summary(reports: list[dict[str, Any]]) -> str:
    lines = [
        "# LLM Gateway — measured load experiments",
        "",
        "Generated from actual reports in `reports/load/`. No synthetic numbers.",
        "",
        "| Scenario | Model | Stream | Requests | Successful | HTTP codes | p50 latency, ms | p95 latency, ms | p50 TTFT, ms | RPS |",
        "|---|---|---|---:|---:|---|---:|---:|---:|---:|",
    ]
    for report in reports:
        cfg = report["config"]
        stats = report["summary"]
        lines.append(
            "| "
            + " | ".join(
                [
                    fmt(cfg.get("label")),
                    fmt(cfg.get("model")),
                    fmt(cfg.get("stream")),
                    fmt(stats.get("requests")),
                    fmt(stats.get("successful")),
                    fmt(stats.get("status_codes")),
                    fmt(stats.get("p50_latency_ms")),
                    fmt(stats.get("p95_latency_ms")),
                    fmt(stats.get("p50_ttft_ms")),
                    fmt(stats.get("throughput_rps")),
                ]
            )
            + " |"
        )
    lines += [
        "",
        "**Interpretation:** observed HTTP throughput includes Redis Rate Limiting and SQLite Quotas.",
        "Only compare Weighted and Least Busy if both physical backends were healthy,",
        "the same model and prompt were used, and the request count stayed below rate limits.",
        "SSE TTFT is measured at the first nonempty content delta.",
        "p95 uses the nearest-rank method and is unreliable for very small samples.",
        "The response `model` is not a physical-backend identifier: examine backend attempt",
        "counter deltas (`gateway_backend_attempts_total`) for per-backend distribution.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize measured Gateway benchmark runs")
    parser.add_argument("paths", nargs="+", type=Path, help="JSON reports from load_bench.py")
    parser.add_argument("--output", type=Path, default=Path("reports/load/SUMMARY.md"))
    args = parser.parse_args()

    reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.paths]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(markdown_summary(reports), encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
