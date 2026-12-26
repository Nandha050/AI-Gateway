from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.core.redis import RedisManager

logger = logging.getLogger(__name__)


class DeadLetterWriter:
    """Writes malformed or retry-exhausted trace events to a Redis dead-letter stream."""

    def __init__(self, redis_manager: RedisManager, dlq_stream_name: str) -> None:
        self._redis = redis_manager
        self._dlq_stream = dlq_stream_name

    async def write(
        self,
        *,
        source_message_id: str,
        raw_payload: str,
        reason: str,
        retry_count: int,
    ) -> str | None:
        try:
            client = self._redis.client
            msg_id = await client.xadd(
                self._dlq_stream,
                {
                    "source_message_id": source_message_id,
                    "reason": reason[:300],
                    "retry_count": str(retry_count),
                    "failed_at": datetime.now(timezone.utc).isoformat(),
                    "payload": raw_payload[:16_000],
                },
            )
            return str(msg_id)
        except Exception as exc:
            logger.error("Failed to write trace message %s to DLQ: %s", source_message_id, exc)
            return None

    async def length(self) -> int:
        try:
            return int(await self._redis.client.xlen(self._dlq_stream))
        except Exception:
            return 0
