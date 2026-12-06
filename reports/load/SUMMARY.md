# LLM Gateway — measured load experiments

Generated from actual reports in `reports/load/`. No synthetic numbers.

| Scenario | Model | Stream | Requests | Successful | HTTP codes | p50 latency, ms | p95 latency, ms | p50 TTFT, ms | RPS |
|---|---|---|---:|---:|---|---:|---:|---:|---:|
| weighted | qwen-auto | False | 6 | 6 | {'200': 6} | 347.878 | 1920.466 | — | 1.674 |
| least_busy | qwen-least-busy | False | 6 | 6 | {'200': 6} | 301.992 | 414.737 | — | 5.87 |
| streaming | qwen-auto | True | 4 | 4 | {'200': 4} | 227.864 | 335.834 | 127.642 | 7.09 |

**Interpretation:** observed HTTP throughput includes Redis Rate Limiting and SQLite Quotas.
Only compare Weighted and Least Busy if both physical backends were healthy,
the same model and prompt were used, and the request count stayed below rate limits.
SSE TTFT is measured at the first nonempty content delta.
p95 uses the nearest-rank method and is unreliable for very small samples.
The response `model` is not a physical-backend identifier: examine backend attempt
counter deltas (`gateway_backend_attempts_total`) for per-backend distribution.
