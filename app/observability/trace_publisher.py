from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from app.core.config import Settings
from app.core.redis import RedisManager
from app.observability.trace_event import TraceEvent

logger = logging.getLogger(__name__)


@dataclass
class PublisherMetrics:
    published_count: int = 0
    dropped_count: int = 0
    error_count: int = 0


class TracePublisher:
    """Non-blocking, best-effort Redis Streams publisher for gateway trace events.

    Guarantees:
    - Never writes to PostgreSQL inside the gateway request path.
    - Reuses the existing RedisManager connection pool.
    - Enforces a strict asyncio timeout (TRACE_PUBLISH_TIMEOUT_MS).
    - Never raises into the gateway caller if Redis is down or slow.

    Durability note: under best-effort mode, traces emitted during a Redis outage
    are dropped and counted in `dropped_count` / `error_count`.
    """

    def __init__(
        self,
        *,
        redis_manager: RedisManager | None,
        stream_name: str = "tomato:trace:events",
        enabled: bool = True,
        timeout_ms: int = 100,
    ) -> None:
        self._redis = redis_manager
        self._stream_name = stream_name
        self._enabled = enabled
        self._timeout_s = max(0.01, timeout_ms / 1000.0)
        self.metrics = PublisherMetrics()

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        redis_manager: RedisManager | None,
    ) -> "TracePublisher":
        return cls(
            redis_manager=redis_manager,
            stream_name=settings.trace_stream_name,
            enabled=settings.trace_stream_enabled,
            timeout_ms=settings.trace_publish_timeout_ms,
        )

    @property
    def stream_name(self) -> str:
        return self._stream_name

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def publish(self, event: TraceEvent) -> bool:
        if not self._enabled:
            return False
        if self._redis is None:
            self.metrics.dropped_count += 1
            return False

        try:
            client = self._redis.client
        except RuntimeError:
            self.metrics.dropped_count += 1
            return False

        try:
            payload = event.to_stream_payload()
            await asyncio.wait_for(
                client.xadd(self._stream_name, {"payload": payload}),
                timeout=self._timeout_s,
            )
            self.metrics.published_count += 1
            return True
        except asyncio.TimeoutError:
            self.metrics.dropped_count += 1
            self.metrics.error_count += 1
            logger.warning(
                "Trace publish timed out after %.0fms (event_id=%s, request_id=%s)",
                self._timeout_s * 1000.0,
                event.event_id,
                event.request_id,
            )
            return False
        except Exception as exc:
            self.metrics.dropped_count += 1
            self.metrics.error_count += 1
            logger.warning(
                "Trace publish failed (request_id=%s): %s",
                event.request_id,
                type(exc).__name__,
            )
            return False


class NoOpTracePublisher(TracePublisher):
    """Test helper that records published TraceEvents in memory without Redis."""

    def __init__(self) -> None:
        super().__init__(redis_manager=None, enabled=True, timeout_ms=100)
        self.events: list[TraceEvent] = []

    async def publish(self, event: TraceEvent) -> bool:
        self.events.append(event)
        self.metrics.published_count += 1
        return True
