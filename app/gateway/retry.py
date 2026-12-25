from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.core.config import Settings
from app.core.errors import ProviderError

logger = logging.getLogger(__name__)

T = TypeVar("T")

RETRYABLE_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})
RETRYABLE_ERROR_CODES = frozenset(
    {
        "provider_rate_limit",
        "provider_timeout",
        "provider_unreachable",
        "provider_stream_interrupted",
        "chaos_forced_failure",
    }
)
PERMANENT_ERROR_CODES = frozenset(
    {
        "provider_auth_failed",
        "provider_not_configured",
        "invalid_request_error",
        "invalid_tool_arguments",
        "model_not_found",
        "circuit_open",
    }
)


def is_retryable_error(exc: Exception) -> bool:
    """Return True only for transient provider failures eligible for retry."""
    if not isinstance(exc, ProviderError):
        return False
    if exc.code in PERMANENT_ERROR_CODES:
        return False
    if exc.status_code in (400, 401, 403, 404, 422):
        return False
    if exc.code in RETRYABLE_ERROR_CODES:
        return True
    if exc.status_code in RETRYABLE_HTTP_STATUSES:
        return True
    return False


class RetryPolicy:
    """Exponential backoff with jitter and Retry-After support."""

    def __init__(
        self,
        *,
        max_retries: int = 2,
        base_delay: float = 0.5,
        max_delay: float = 5.0,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._max_retries = max(0, max_retries)
        self._base_delay = max(0.0, base_delay)
        self._max_delay = max(self._base_delay, max_delay)
        self._sleep = sleep_fn
        self._jitter = jitter_fn

    @classmethod
    def from_settings(cls, settings: Settings) -> "RetryPolicy":
        return cls(
            max_retries=settings.gateway_max_retries,
            base_delay=settings.gateway_retry_base_delay,
            max_delay=settings.gateway_retry_max_delay,
        )

    def compute_delay(self, attempt_index: int, exc: ProviderError | None = None) -> float:
        """Compute retry delay (seconds) honoring Retry-After when available."""
        if exc is not None and exc.retry_after is not None:
            return min(max(0.0, exc.retry_after), self._max_delay)
        raw = min(self._base_delay * (2 ** attempt_index), self._max_delay)
        if raw <= 0.0:
            return 0.0
        jitter = self._jitter(0.0, raw * 0.25)
        return min(raw + jitter, self._max_delay)

    async def execute(
        self,
        operation: Callable[[], Awaitable[T]],
        *,
        provider_name: str,
        model: str,
    ) -> tuple[T, int]:
        """Run operation with transient retries. Returns (result, attempts_used)."""
        total_attempts = 1 + self._max_retries
        last_error: Exception | None = None

        for attempt in range(total_attempts):
            try:
                result = await operation()
                return result, attempt + 1
            except Exception as exc:
                last_error = exc
                should_retry = attempt < self._max_retries and is_retryable_error(exc)
                if not should_retry:
                    raise
                delay = self.compute_delay(
                    attempt,
                    exc if isinstance(exc, ProviderError) else None,
                )
                logger.warning(
                    "Retrying provider request",
                    extra={
                        "provider": provider_name,
                        "model": model,
                        "attempt": attempt + 1,
                        "max_retries": self._max_retries,
                        "delay_s": round(delay, 3),
                        "code": getattr(exc, "code", None),
                    },
                )
                if delay > 0.0:
                    await self._sleep(delay)

        assert last_error is not None
        raise last_error
