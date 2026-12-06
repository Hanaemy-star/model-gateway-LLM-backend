import json
from collections.abc import AsyncIterator

import anyio

from gateway.backends.stream import StreamSession
from gateway.observability.metrics import record_tokens


class SSEUsageTracker:
    """Reads SSE usage without changing the bytes sent to the client."""

    MAX_EVENT_BYTES = 1024 * 1024

    def __init__(self) -> None:
        self.total_tokens: int | None = None
        self.completed = False
        self.buffer = bytearray()
        self._data_lines: list[bytes] = []
        self._disabled = False

    def feed(self, chunk: bytes) -> None:
        if self._disabled:
            return

        self.buffer.extend(chunk)

        while True:
            newline = self.buffer.find(b"\n")
            if newline == -1:
                break

            line = bytes(self.buffer[:newline]).removesuffix(b"\r")
            del self.buffer[: newline + 1]

            if not line:
                self._finish_event()
            elif line.startswith(b"data:"):
                value = line[5:]
                if value.startswith(b" "):
                    value = value[1:]
                self._data_lines.append(value)

            if len(self.buffer) + sum(map(len, self._data_lines)) > self.MAX_EVENT_BYTES:
                self._disable_parser()
                return

        if len(self.buffer) + sum(map(len, self._data_lines)) > self.MAX_EVENT_BYTES:
            self._disable_parser()

    def _finish_event(self) -> None:
        if not self._data_lines:
            return

        data = b"\n".join(self._data_lines)
        self._data_lines.clear()

        if data == b"[DONE]":
            self.completed = True
            return

        try:
            event = json.loads(data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return

        if not isinstance(event, dict):
            return

        usage = event.get("usage")
        if not isinstance(usage, dict):
            return

        total = usage.get("total_tokens")
        if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
            self.total_tokens = total

    def _disable_parser(self) -> None:
        # If an upstream sends an enormous malformed event, preserve the
        # byte stream but charge the conservative reserve instead of parsing.
        self._disabled = True
        self.buffer.clear()
        self._data_lines.clear()
        self.total_tokens = None


async def relay_sse_stream(
    session: StreamSession,
    quota_store,
    reservation_id: str,
    reserved_tokens: int,
    model_name: str | None = None,
) -> AsyncIterator[bytes]:
    tracker = SSEUsageTracker()
    finished_normally = False

    try:
        async for chunk in session.iterator:
            tracker.feed(chunk)
            yield chunk
        finished_normally = True
    finally:
        # A partial stream must not be billed as if complete, even if a
        # usage chunk arrived just before the connection was interrupted.
        actual_tokens = reserved_tokens
        if finished_normally and tracker.completed and tracker.total_tokens is not None:
            actual_tokens = tracker.total_tokens

        with anyio.CancelScope(shield=True):
            try:
                await session.close()
            finally:
                await quota_store.settle(
                    reservation_id=reservation_id,
                    actual_tokens=actual_tokens,
                )
                if model_name is not None:
                    record_tokens(
                        model_name,
                        actual_tokens,
                        reported=(
                            finished_normally
                            and tracker.completed
                            and tracker.total_tokens is not None
                        ),
                    )
