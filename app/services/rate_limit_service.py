from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings
from app.core.errors import RateLimitExceededError
from app.core.redis import RedisManager

logger = logging.getLogger(__name__)

_WINDOW_MS = 60_000


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    current: int
    remaining: int
    reset_timestamp: int
    retry_after: int

    def to_headers(self) -> dict[str, str]:
        return {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_timestamp),
        }


class RateLimitBackend(Protocol):
    async def check_and_record(
        self,
        key_id: str,
        *,
        limit: int,
        window_ms: int = _WINDOW_MS,
    ) -> RateLimitResult: ...

    async def peek(
        self,
        key_id: str,
        *,
        limit: int,
        window_ms: int = _WINDOW_MS,
    ) -> RateLimitResult: ...


_REDIS_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)

if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local reset_ms = now_ms + window_ms
    if oldest and #oldest >= 2 then
        reset_ms = tonumber(oldest[2]) + window_ms
    end
    local retry_after = math.max(1, math.ceil((reset_ms - now_ms) / 1000))
    return {0, count, 0, math.ceil(reset_ms / 1000), retry_after}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms + 5000)

local new_count = count + 1
local remaining = math.max(0, limit - new_count)
local reset_s = math.ceil((now_ms + window_ms) / 1000)
return {1, new_count, remaining, reset_s, 0}
"""


class InMemoryRateLimitBackend:
    """Thread/task-safe sliding-window store for isolated unit tests."""

    def __init__(self, *, time_fn=time.time) -> None:
        self._time_fn = time_fn
        self._lock = asyncio.Lock()
        self._windows: dict[str, deque[float]] = {}

    def _prune(self, key_id: str, now_ms: float, window_ms: int) -> deque[float]:
        dq = self._windows.setdefault(key_id, deque())
        cutoff = now_ms - window_ms
        while dq and dq[0] <= cutoff:
            dq.popleft()
        return dq

    async def check_and_record(
        self,
        key_id: str,
        *,
        limit: int,
        window_ms: int = _WINDOW_MS,
    ) -> RateLimitResult:
        async with self._lock:
            now_ms = self._time_fn() * 1000.0
            dq = self._prune(key_id, now_ms, window_ms)
            count = len(dq)
            if count >= limit:
                reset_ms = (dq[0] + window_ms) if dq else (now_ms + window_ms)
                retry_after = max(1, math.ceil((reset_ms - now_ms) / 1000.0))
                return RateLimitResult(
                    allowed=False,
                    limit=limit,
                    current=count,
                    remaining=0,
                    reset_timestamp=math.ceil(reset_ms / 1000.0),
                    retry_after=retry_after,
                )
            dq.append(now_ms)
            new_count = len(dq)
            return RateLimitResult(
                allowed=True,
                limit=limit,
                current=new_count,
                remaining=max(0, limit - new_count),
                reset_timestamp=math.ceil((now_ms + window_ms) / 1000.0),
                retry_after=0,
            )

    async def peek(
        self,
        key_id: str,
        *,
        limit: int,
        window_ms: int = _WINDOW_MS,
    ) -> RateLimitResult:
        async with self._lock:
            now_ms = self._time_fn() * 1000.0
            dq = self._prune(key_id, now_ms, window_ms)
            count = len(dq)
            reset_ms = (dq[0] + window_ms) if dq else (now_ms + window_ms)
            return RateLimitResult(
                allowed=count < limit,
                limit=limit,
                current=count,
                remaining=max(0, limit - count),
                reset_timestamp=math.ceil(reset_ms / 1000.0),
                retry_after=0,
            )


class RedisRateLimitBackend:
    """Atomic distributed sliding-window rate limiter backed by Redis Lua."""

    def __init__(self, redis_manager: RedisManager, *, prefix: str = "tomato:rl:key") -> None:
        self._redis_manager = redis_manager
        self._prefix = prefix

    def _key(self, key_id: str) -> str:
        return f"{self._prefix}:{key_id}"

    async def check_and_record(
        self,
        key_id: str,
        *,
        limit: int,
        window_ms: int = _WINDOW_MS,
    ) -> RateLimitResult:
        client = self._redis_manager.client
        now_ms = int(time.time() * 1000)
        member = f"{now_ms}-{uuid.uuid4().hex[:12]}"
        res = await client.eval(
            _REDIS_SLIDING_WINDOW_LUA,
            1,
            self._key(key_id),
            now_ms,
            window_ms,
            limit,
            member,
        )
        return RateLimitResult(
            allowed=bool(int(res[0])),
            limit=limit,
            current=int(res[1]),
            remaining=int(res[2]),
            reset_timestamp=int(res[3]),
            retry_after=int(res[4]),
        )

    async def peek(
        self,
        key_id: str,
        *,
        limit: int,
        window_ms: int = _WINDOW_MS,
    ) -> RateLimitResult:
        client = self._redis_manager.client
        redis_key = self._key(key_id)
        now_ms = int(time.time() * 1000)
        cutoff = now_ms - window_ms
        await client.zremrangebyscore(redis_key, "-inf", cutoff)
        count = int(await client.zcard(redis_key))
        oldest = await client.zrange(redis_key, 0, 0, withscores=True)
        reset_ms = int(oldest[0][1]) + window_ms if oldest else (now_ms + window_ms)
        return RateLimitResult(
            allowed=count < limit,
            limit=limit,
            current=count,
            remaining=max(0, limit - count),
            reset_timestamp=math.ceil(reset_ms / 1000.0),
            retry_after=0,
        )


class RateLimitService:
    """Enforces independent per-API-key RPM limits with safe Redis failure handling."""

    def __init__(
        self,
        backend: RateLimitBackend,
        *,
        default_rpm_limit: int = 60,
        fail_open: bool = True,
    ) -> None:
        self._backend = backend
        self._default_rpm_limit = default_rpm_limit
        self._fail_open = fail_open

    @classmethod
    def from_redis(
        cls,
        redis_manager: RedisManager,
        settings: Settings,
    ) -> "RateLimitService":
        return cls(
            backend=RedisRateLimitBackend(redis_manager),
            default_rpm_limit=settings.default_api_key_rpm_limit,
            fail_open=settings.rate_limit_fail_open,
        )

    @property
    def default_rpm_limit(self) -> int:
        return self._default_rpm_limit

    def effective_limit(self, key_override: int | None) -> int:
        return key_override if key_override is not None else self._default_rpm_limit

    async def enforce(self, api_key_id: str, *, key_override: int | None) -> RateLimitResult:
        limit = self.effective_limit(key_override)
        try:
            result = await self._backend.check_and_record(api_key_id, limit=limit)
        except Exception as exc:
            logger.warning(
                "Rate limiter backend error for key=%s (fail_open=%s): %s",
                api_key_id,
                self._fail_open,
                exc,
            )
            if self._fail_open:
                now_s = int(time.time())
                return RateLimitResult(
                    allowed=True,
                    limit=limit,
                    current=0,
                    remaining=limit,
                    reset_timestamp=now_s + 60,
                    retry_after=0,
                )
            raise RateLimitExceededError(
                limit=limit,
                retry_after=5,
                reset_timestamp=int(time.time()) + 5,
            ) from exc

        if not result.allowed:
            raise RateLimitExceededError(
                limit=result.limit,
                retry_after=result.retry_after,
                reset_timestamp=result.reset_timestamp,
            )
        return result

    async def peek(self, api_key_id: str, *, key_override: int | None) -> RateLimitResult:
        limit = self.effective_limit(key_override)
        try:
            return await self._backend.peek(api_key_id, limit=limit)
        except Exception:
            return RateLimitResult(
                allowed=True,
                limit=limit,
                current=0,
                remaining=limit,
                reset_timestamp=int(time.time()) + 60,
                retry_after=0,
            )
