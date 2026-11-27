"""Token-bucket rate limiting with an in-memory or Redis backend."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

from nexus.config import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    remaining: float
    retry_after_s: float
    capacity: int


class RateLimiter(Protocol):
    capacity: int

    def hit(self, key: str, cost: float = 1.0) -> Decision: ...


class MemoryRateLimiter:
    """Per-process token bucket. Correct for a single API process."""

    def __init__(self, capacity: int, refill_per_s: float, *, max_keys: int = 100_000) -> None:
        self.capacity = capacity
        self.refill = refill_per_s
        self.max_keys = max_keys
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, cost: float = 1.0) -> Decision:
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(key, (float(self.capacity), now))
            tokens = min(float(self.capacity), tokens + (now - last) * self.refill)
            if tokens >= cost:
                tokens -= cost
                allowed, retry = True, 0.0
            else:
                allowed, retry = False, (cost - tokens) / self.refill
            if len(self._buckets) >= self.max_keys and key not in self._buckets:
                self._buckets.clear()  # bounded memory; resets limits under key flooding
            self._buckets[key] = (tokens, now)
            return Decision(allowed, tokens, retry, self.capacity)


_BUCKET_SCRIPT_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local now = tonumber(ARGV[4])
local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then tokens = capacity; ts = now end
tokens = math.min(capacity, tokens + (now - ts) * refill)
local allowed = 0
local retry = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry = (cost - tokens) / refill
end
redis.call('HSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, math.ceil(capacity / refill) + 60)
return {allowed, tostring(tokens), tostring(retry)}
"""


class RedisRateLimiter:
    """Atomic token bucket shared by all API processes (Lua script in Redis)."""

    def __init__(self, url: str, capacity: int, refill_per_s: float) -> None:
        import redis

        self.capacity = capacity
        self.refill = refill_per_s
        self._redis: Any = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)
        self._script = self._redis.register_script(_BUCKET_SCRIPT_LUA)
        self._fallback = MemoryRateLimiter(capacity, refill_per_s)

    def hit(self, key: str, cost: float = 1.0) -> Decision:
        try:
            allowed, tokens, retry = self._script(
                keys=[f"nexus:rl:{key}"], args=[self.capacity, self.refill, cost, time.time()]
            )
            return Decision(bool(int(allowed)), float(tokens), float(retry), self.capacity)
        except Exception:
            log.warning("redis rate limiter unavailable; using in-memory fallback", exc_info=True)
            return self._fallback.hit(key, cost)

    def ping(self) -> bool:
        try:
            return bool(self._redis.ping())
        except Exception:
            return False


def build_rate_limiter(settings: Settings) -> RateLimiter:
    if settings.redis_url:
        return RedisRateLimiter(
            settings.redis_url, settings.rate_limit_capacity, settings.rate_limit_refill_per_s
        )
    return MemoryRateLimiter(settings.rate_limit_capacity, settings.rate_limit_refill_per_s)
