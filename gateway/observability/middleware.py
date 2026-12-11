"""Pure ASGI middleware: logs once after the entire HTTP response, incl. SSE."""

import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from gateway.observability.logging import request_id_context


logger = logging.getLogger("gateway.http")
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}\Z")


class RequestIDLoggingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming_id = next(
            (value for name, value in scope.get("headers", []) if name.lower() == b"x-request-id"),
            None,
        )
        candidate: str | None = None
        if incoming_id is not None:
            try:
                candidate = incoming_id.decode("ascii")
            except UnicodeDecodeError:
                pass
        request_id = (
            candidate
            if candidate is not None and _VALID_REQUEST_ID.fullmatch(candidate)
            else uuid.uuid4().hex
        )

        scope.setdefault("state", {})["request_id"] = request_id
        token = request_id_context.set(request_id)
        started = time.perf_counter()
        status_code = 500
        response_bytes = 0
        completed = False
        error_type: str | None = None

        async def traced_send(message: Message) -> None:
            nonlocal status_code, response_bytes, completed
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                # Always return the validated/generated ID, not an arbitrary
                # value possibly emitted by an inner application layer.
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            elif message["type"] == "http.response.body":
                response_bytes += len(message.get("body", b""))
                if not message.get("more_body", False):
                    completed = True
            await send(message)

        try:
            await self.app(scope, receive, traced_send)
        except BaseException as exc:
            error_type = type(exc).__name__
            raise
        finally:
            # In contrast to BaseHTTPMiddleware dispatch(), this point is
            # reached only after StreamingResponse has ended or been cancelled.
            fields = {
                "method": scope.get("method", ""),
                "path": str(scope.get("path", ""))[:200],
                "status_code": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                "response_bytes": response_bytes,
            }
            if error_type is not None:
                fields["error_type"] = error_type
            logger.log(
                logging.INFO if completed and status_code < 500 else logging.WARNING,
                "http.request_finished" if completed else "http.request_interrupted",
                extra=fields,
            )
            request_id_context.reset(token)
