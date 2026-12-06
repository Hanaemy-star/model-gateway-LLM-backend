"""LLM token consumption is exposed in the existing /metrics endpoint."""

from prometheus_client import Counter


LLM_TOKENS = Counter(
    "gateway_llm_tokens_total",
    "LLM tokens charged to a client quota after a model call",
    ["model", "source"],
)


def record_tokens(model: str, tokens: int, reported: bool) -> None:
    if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0:
        LLM_TOKENS.labels(
            model=model,
            source="reported" if reported else "estimated",
        ).inc(tokens)
