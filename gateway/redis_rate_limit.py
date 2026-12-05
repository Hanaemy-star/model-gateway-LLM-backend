import math
import uuid
from redis.asyncio import Redis

RATE_LIMIT_LUA = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local request_id = tostring(ARGV[3])

local time = redis.call('TIME')
local now_ms = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)

redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)

local count = redis.call('ZCARD', key)

if count < limit then
    redis.call('ZADD', key, now_ms, request_id)
    redis.call('PEXPIRE', key, math.floor(window_ms))
    return 1
else
    return 0
end
"""


class RedisSlidingWindow:
    def __init__(
        self,
        redis: Redis,
        limit: int = 20,
        window_seconds: int | float = 60,
        key_prefix: str = "gateway:rate:",
    ):
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        if (
            isinstance(window_seconds, bool)
            or not isinstance(window_seconds, (int, float))
            or not math.isfinite(window_seconds)
            or window_seconds <= 0
        ):
            raise ValueError("window_seconds must be a positive finite number")
        self.redis = redis
        self.limit = limit
        self.window_seconds = window_seconds
        self.key_prefix = key_prefix

    async def allow_request(
        self,
        identity: str,
    ) -> bool:
        key = self.key_prefix + identity
        window_ms = int(round(self.window_seconds * 1000))
        request_id = str(uuid.uuid4())
        result = await self.redis.eval(
            RATE_LIMIT_LUA,
            1,
            key,
            self.limit,
            window_ms,
            request_id,
        )
        return result == 1
