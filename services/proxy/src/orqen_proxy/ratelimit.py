"""Redis token-bucket rate limiter for external LLM provider calls."""

from redis.asyncio import Redis

from orqen_core import keys

_TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local rate = capacity / 60.0
local ttl = tonumber(ARGV[2])

local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000.0

local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then
    tokens = capacity
    ts = now
else
    local elapsed = math.max(0.0, now - ts)
    tokens = math.min(capacity, tokens + elapsed * rate)
    ts = now
end

if tokens < 1.0 then
    redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(ts))
    redis.call('EXPIRE', key, ttl)
    return 0
end

tokens = tokens - 1.0
redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(ts))
redis.call('EXPIRE', key, ttl)
return 1
"""


class ProviderRateLimiter:
    """Limits total requests per minute to one provider across all proxy instances."""

    def __init__(self, redis: Redis, provider: str, rpm: int, ttl_s: int = 120) -> None:
        self._redis = redis
        self._key = keys.rate_limit_provider(provider)
        self._rpm = rpm
        self._ttl_s = ttl_s

    async def allow(self) -> bool:
        if self._rpm <= 0:
            return True
        res = await self._redis.eval(
            _TOKEN_BUCKET_LUA, 1, self._key, str(self._rpm), str(self._ttl_s)
        )
        return bool(int(res))
