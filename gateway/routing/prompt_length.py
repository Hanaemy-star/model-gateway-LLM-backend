"""Prefer a short- or long-prompt backend while retaining priority and fallback."""

from gateway.backends.base import BaseBackend
from gateway.config import BackendRef
from gateway.health import BackendHealthRegistry
from gateway.routing.priority_weighted import PriorityWeightedRouter


def prompt_length(payload: dict) -> int:
    """Count characters in all text messages, not just the first message.

    This is a lightweight heuristic, not model-specific tokenization.
    """
    total = 0
    for message in payload.get("messages", []):
        content = message.get("content", "") if isinstance(message, dict) else ""
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    text = part.get("text", "")
                    if isinstance(text, str):
                        total += len(text)
    return total


class PromptLengthRouter(PriorityWeightedRouter):
    def __init__(
        self,
        candidates: list[BackendRef],
        backends: dict[str, BaseBackend],
        short_backend: str,
        long_backend: str,
        threshold_chars: int = 512,
        health_registry: BackendHealthRegistry | None = None,
    ):
        super().__init__(candidates, backends, health_registry=health_registry)
        if threshold_chars <= 0:
            raise ValueError("threshold_chars must be positive")
        names = {candidate.name for candidate in candidates}
        if short_backend not in names or long_backend not in names:
            raise ValueError("Prompt length backends must be listed as candidates")
        self.short_backend = short_backend
        self.long_backend = long_backend
        self.threshold_chars = threshold_chars
        self.priorities = {candidate.name: candidate.priority for candidate in candidates}

    def get_request_order(self, payload: dict) -> list[BaseBackend]:
        order = self.get_attempt_order()
        preferred_name = (
            self.long_backend
            if prompt_length(payload) > self.threshold_chars
            else self.short_backend
        )
        preferred = self.backends[preferred_name]
        if preferred not in order:
            return order  # Health Checker excluded this server: retain fallback.

        # Preserve priority tiers: preference operates within its own tier.
        tier = self.priorities[preferred_name]
        tier_backends = {
            self.backends[name] for name, priority in self.priorities.items()
            if priority == tier
        }
        start = next(index for index, item in enumerate(order) if item in tier_backends)
        order.remove(preferred)
        order.insert(start, preferred)
        return order
