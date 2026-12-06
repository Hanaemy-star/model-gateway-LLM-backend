from dataclasses import dataclass
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
)


@dataclass
class StreamSession:
    iterator: AsyncIterator[bytes]
    close: Callable[[], Awaitable[None]]
