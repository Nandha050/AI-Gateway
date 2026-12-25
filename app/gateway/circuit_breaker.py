from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.core.config import Settings
from app.core.errors import ProviderError
from app.core.redis import RedisManager

logger = logging.getLogger(__name__)


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True)
class CircuitSnapshot:
    """Point-in-time health snapshot of a provider's circuit breaker."""

    provider: str
    state: CircuitState
    consecutive_failures: int
    opened_at: float | None
    half_open_inflight: int
    recovery_remaining_seconds: float


class CircuitBreakerBackend(Protocol):
    """Backend protocol supporting Redis (shared) and in-memory (unit test) stores."""

    async def allow_request(
        self,
        provider: str,
        *,
        recovery_timeout: float,
        half_open_requests: int,
    ) -> tuple[bool, bool]:
        """Return (allowed, is_half_open_probe)."""

    async def record_success(self, provider: str) -> None: ...

    async def record_failure(
        self,
        provider: str,
        *,
        failure_threshold: int,
    ) -> CircuitState: ...

    async def get_status(
        self,
        provider: str,
        *,
        recovery_timeout: float,
    ) -> CircuitSnapshot: ...

    async def release_half_open_probe(self, provider: str) -> None: ...


_REDIS_ALLOW_SCRIPT = """
local key_state = KEYS[1]
local key_failures = KEYS[2]
local key_opened_at = KEYS[3]
local key_inflight = KEYS[4]

local now = tonumber(ARGV[1])
local recovery_timeout = tonumber(ARGV[2])
local max_probes = tonumber(ARGV[3])

local state = redis.call('GET', key_state)
if not state or state == 'closed' then
    return {1, 0}
end

if state == 'open' then
    local opened_at = tonumber(redis.call('GET', key_opened_at) or '0')
    if (now - opened_at) >= recovery_timeout then
        redis.call('SET', key_state, 'half_open')
        redis.call('SET', key_inflight, '1')
        return {1, 1}
    end
    return {0, 0}
end

if state == 'half_open' then
    local inflight = tonumber(redis.call('GET', key_inflight) or '0')
    if inflight < max_probes then
        redis.call('INCR', key_inflight)
        return {1, 1}
    end
    return {0, 0}
end

return {1, 0}
"""

_REDIS_FAILURE_SCRIPT = """
local key_state = KEYS[1]
local key_failures = KEYS[2]
local key_opened_at = KEYS[3]
local key_inflight = KEYS[4]

local threshold = tonumber(ARGV[1])
local now = tonumber(ARGV[2])

local state = redis.call('GET', key_state) or 'closed'
if state == 'half_open' then
    redis.call('SET', key_state, 'open')
    redis.call('SET', key_opened_at, tostring(now))
    redis.call('SET', key_inflight, '0')
    return 'open'
end

local failures = redis.call('INCR', key_failures)
if failures >= threshold then
    redis.call('SET', key_state, 'open')
    redis.call('SET', key_opened_at, tostring(now))
    redis.call('SET', key_inflight, '0')
    return 'open'
end
if state ~= 'open' then
    redis.call('SET', key_state, 'closed')
end
return 'closed'
"""


class InMemoryCircuitBreakerBackend:
    """Thread/task-safe in-memory store for isolated tests and single-node fallback."""

    def __init__(self, *, time_fn=time.time) -> None:
        self._time_fn = time_fn
        self._lock = asyncio.Lock()
        self._states: dict[str, dict[str, float | int | str | None]] = {}

    def _entry(self, provider: str) -> dict[str, float | int | str | None]:
        return self._states.setdefault(
            provider,
            {
                "state": CircuitState.CLOSED.value,
                "failures": 0,
                "opened_at": None,
                "inflight": 0,
            },
        )

    async def allow_request(
        self,
        provider: str,
        *,
        recovery_timeout: float,
        half_open_requests: int,
    ) -> tuple[bool, bool]:
        async with self._lock:
            entry = self._entry(provider)
            state = CircuitState(str(entry["state"]))
            now = self._time_fn()

            if state == CircuitState.CLOSED:
                return True, False

            if state == CircuitState.OPEN:
                opened_at = float(entry["opened_at"] or 0.0)
                if (now - opened_at) >= recovery_timeout:
                    entry["state"] = CircuitState.HALF_OPEN.value
                    entry["inflight"] = 1
                    return True, True
                return False, False

            inflight = int(entry["inflight"] or 0)
            if inflight < half_open_requests:
                entry["inflight"] = inflight + 1
                return True, True
            return False, False

    async def record_success(self, provider: str) -> None:
        async with self._lock:
            entry = self._entry(provider)
            entry["state"] = CircuitState.CLOSED.value
            entry["failures"] = 0
            entry["opened_at"] = None
            entry["inflight"] = 0

    async def record_failure(
        self,
        provider: str,
        *,
        failure_threshold: int,
    ) -> CircuitState:
        async with self._lock:
            entry = self._entry(provider)
            state = CircuitState(str(entry["state"]))
            now = self._time_fn()

            if state == CircuitState.HALF_OPEN:
                entry["state"] = CircuitState.OPEN.value
                entry["opened_at"] = now
                entry["inflight"] = 0
                return CircuitState.OPEN

            failures = int(entry["failures"] or 0) + 1
            entry["failures"] = failures
            if failures >= failure_threshold:
                entry["state"] = CircuitState.OPEN.value
                entry["opened_at"] = now
                entry["inflight"] = 0
                return CircuitState.OPEN
            return CircuitState.CLOSED

    async def release_half_open_probe(self, provider: str) -> None:
        async with self._lock:
            entry = self._entry(provider)
            inflight = int(entry["inflight"] or 0)
            if inflight > 0:
                entry["inflight"] = inflight - 1

    async def get_status(
        self,
        provider: str,
        *,
        recovery_timeout: float,
    ) -> CircuitSnapshot:
        async with self._lock:
            entry = self._entry(provider)
            state = CircuitState(str(entry["state"]))
            opened_at = float(entry["opened_at"]) if entry["opened_at"] is not None else None
            remaining = 0.0
            if state == CircuitState.OPEN and opened_at is not None:
                remaining = max(0.0, recovery_timeout - (self._time_fn() - opened_at))
            return CircuitSnapshot(
                provider=provider,
                state=state,
                consecutive_failures=int(entry["failures"] or 0),
                opened_at=opened_at,
                half_open_inflight=int(entry["inflight"] or 0),
                recovery_remaining_seconds=round(remaining, 2),
            )


class RedisCircuitBreakerBackend:
    """Shared atomic Redis-backed circuit breaker store."""

    def __init__(self, redis_manager: RedisManager, *, prefix: str = "tomato:cb") -> None:
        self._redis_manager = redis_manager
        self._prefix = prefix

    def _keys(self, provider: str) -> tuple[str, str, str, str]:
        base = f"{self._prefix}:{provider.lower()}"
        return (
            f"{base}:state",
            f"{base}:failures",
            f"{base}:opened_at",
            f"{base}:half_open_inflight",
        )

    async def allow_request(
        self,
        provider: str,
        *,
        recovery_timeout: float,
        half_open_requests: int,
    ) -> tuple[bool, bool]:
        client = self._redis_manager.client
        keys = self._keys(provider)
        result = await client.eval(
            _REDIS_ALLOW_SCRIPT,
            len(keys),
            *keys,
            time.time(),
            recovery_timeout,
            half_open_requests,
        )
        return bool(int(result[0])), bool(int(result[1]))

    async def record_success(self, provider: str) -> None:
        client = self._redis_manager.client
        key_state, key_failures, key_opened_at, key_inflight = self._keys(provider)
        pipe = client.pipeline(transaction=True)
        pipe.set(key_state, CircuitState.CLOSED.value)
        pipe.set(key_failures, 0)
        pipe.delete(key_opened_at)
        pipe.set(key_inflight, 0)
        await pipe.execute()

    async def record_failure(
        self,
        provider: str,
        *,
        failure_threshold: int,
    ) -> CircuitState:
        client = self._redis_manager.client
        keys = self._keys(provider)
        new_state = await client.eval(
            _REDIS_FAILURE_SCRIPT,
            len(keys),
            *keys,
            failure_threshold,
            time.time(),
        )
        return CircuitState(str(new_state))

    async def release_half_open_probe(self, provider: str) -> None:
        client = self._redis_manager.client
        _, _, _, key_inflight = self._keys(provider)
        val = await client.decr(key_inflight)
        if val < 0:
            await client.set(key_inflight, 0)

    async def get_status(
        self,
        provider: str,
        *,
        recovery_timeout: float,
    ) -> CircuitSnapshot:
        client = self._redis_manager.client
        key_state, key_failures, key_opened_at, key_inflight = self._keys(provider)
        raw_state, raw_failures, raw_opened_at, raw_inflight = await client.mget(
            key_state, key_failures, key_opened_at, key_inflight
        )
        state = CircuitState(raw_state) if raw_state else CircuitState.CLOSED
        failures = int(raw_failures) if raw_failures is not None else 0
        opened_at = float(raw_opened_at) if raw_opened_at is not None else None
        inflight = int(raw_inflight) if raw_inflight is not None else 0
        remaining = 0.0
        if state == CircuitState.OPEN and opened_at is not None:
            remaining = max(0.0, recovery_timeout - (time.time() - opened_at))
        return CircuitSnapshot(
            provider=provider,
            state=state,
            consecutive_failures=failures,
            opened_at=opened_at,
            half_open_inflight=inflight,
            recovery_remaining_seconds=round(remaining, 2),
        )


def should_count_failure(exc: Exception) -> bool:
    """Exclude chaos simulations and client-side validation errors from circuit health."""
    if isinstance(exc, ProviderError):
        if exc.is_chaos:
            return False
        if exc.code in {
            "provider_not_configured",
            "circuit_open",
            "invalid_request_error",
            "invalid_tool_arguments",
        }:
            return False
        if exc.status_code in (400, 404, 422):
            return False
        return True
    return False


class CircuitBreaker:
    """Provider-level circuit breaker with Redis backend and safe fail-open handling."""

    def __init__(
        self,
        backend: CircuitBreakerBackend,
        *,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        half_open_requests: int = 1,
    ) -> None:
        self._backend = backend
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._half_open_requests = half_open_requests

    @classmethod
    def from_redis(
        cls,
        redis_manager: RedisManager,
        settings: Settings,
    ) -> "CircuitBreaker":
        return cls(
            backend=RedisCircuitBreakerBackend(redis_manager),
            failure_threshold=settings.circuit_breaker_failure_threshold,
            recovery_timeout=settings.circuit_breaker_recovery_timeout,
            half_open_requests=settings.circuit_breaker_half_open_requests,
        )

    async def allow_request(self, provider: str) -> tuple[bool, bool]:
        try:
            return await self._backend.allow_request(
                provider,
                recovery_timeout=self._recovery_timeout,
                half_open_requests=self._half_open_requests,
            )
        except Exception as exc:
            logger.warning(
                "Circuit breaker check failed for provider=%s (failing open): %s",
                provider,
                exc,
            )
            return True, False

    async def is_available(self, provider: str) -> bool:
        """Non-mutating availability check used by routing/status endpoints."""
        try:
            snap = await self._backend.get_status(
                provider,
                recovery_timeout=self._recovery_timeout,
            )
        except Exception:
            return True
        if snap.state == CircuitState.OPEN:
            return snap.recovery_remaining_seconds <= 0.0
        if snap.state == CircuitState.HALF_OPEN:
            return snap.half_open_inflight < self._half_open_requests
        return True

    async def record_success(self, provider: str) -> None:
        try:
            await self._backend.record_success(provider)
        except Exception as exc:
            logger.warning(
                "Failed to record circuit success for provider=%s: %s", provider, exc
            )

    async def record_failure(self, provider: str, exc: Exception) -> CircuitState | None:
        if not should_count_failure(exc):
            return None
        try:
            state = await self._backend.record_failure(
                provider,
                failure_threshold=self._failure_threshold,
            )
            if state == CircuitState.OPEN:
                logger.warning("Circuit breaker OPENED for provider=%s", provider)
            return state
        except Exception as cb_exc:
            logger.warning(
                "Failed to record circuit failure for provider=%s: %s", provider, cb_exc
            )
            return None

    async def release_half_open_probe(self, provider: str) -> None:
        try:
            await self._backend.release_half_open_probe(provider)
        except Exception as exc:
            logger.warning(
                "Failed to release half-open probe for provider=%s: %s", provider, exc
            )

    async def get_status(self, provider: str) -> CircuitSnapshot:
        try:
            return await self._backend.get_status(
                provider,
                recovery_timeout=self._recovery_timeout,
            )
        except Exception:
            return CircuitSnapshot(
                provider=provider,
                state=CircuitState.CLOSED,
                consecutive_failures=0,
                opened_at=None,
                half_open_inflight=0,
                recovery_remaining_seconds=0.0,
            )
