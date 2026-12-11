"""Structured JSON logs and a request-scoped correlation ID.

Do not record Authorization headers, message bodies, query strings or API keys.
"""

import json
import logging
import os
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any


request_id_context: ContextVar[str | None] = ContextVar(
    "gateway_request_id",
    default=None,
)


class JSONFormatter(logging.Formatter):
    EXTRA_FIELDS = (
        "method",
        "path",
        "status_code",
        "duration_ms",
        "response_bytes",
        "backend",
        "error_type",
    )

    def format(self, record: logging.LogRecord) -> str:
        event: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created,
                tz=timezone.utc,
            ).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_context.get(),
        }
        for field in self.EXTRA_FIELDS:
            if hasattr(record, field):
                event[field] = getattr(record, field)
        return json.dumps(event, ensure_ascii=False)


def configure_logging() -> None:
    """Configure only application loggers, without changing global pytest logs."""
    logger = logging.getLogger("gateway")
    level = os.getenv("GATEWAY_LOG_LEVEL", "INFO").upper()
    logger.setLevel(getattr(logging, level, logging.INFO))

    if not any(getattr(h, "_gateway_json", False) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JSONFormatter())
        setattr(handler, "_gateway_json", True)
        logger.addHandler(handler)

    logger.propagate = False
