from __future__ import annotations

import logging
from typing import Any

from redis.exceptions import ResponseError, TimeoutError as RedisTimeoutError

from app.core.redis import RedisManager

logger = logging.getLogger(__name__)


class TraceStreamConsumer:
    """Redis Streams consumer-group adapter with pending recovery and retry tracking."""

    def __init__(
        self,
        *,
        redis_manager: RedisManager,
        stream_name: str,
        consumer_group: str,
        consumer_name: str,
        batch_size: int = 100,
        block_ms: int = 5000,
        claim_idle_ms: int = 30_000,
    ) -> None:
        self._redis = redis_manager
        self._stream = stream_name
        self._group = consumer_group
        self._consumer = consumer_name
        self._batch_size = batch_size
        self._block_ms = block_ms
        self._claim_idle_ms = claim_idle_ms
        self._retry_hash = f"{stream_name}:retries"

    async def ensure_consumer_group(self) -> None:
        """Create the stream and consumer group safely (idempotent across workers)."""
        try:
            await self._redis.client.xgroup_create(
                name=self._stream,
                groupname=self._group,
                id="0",
                mkstream=True,
            )
            logger.info(
                "Created Redis consumer group '%s' on stream '%s'",
                self._group,
                self._stream,
            )
        except ResponseError as exc:
            if "BUSYGROUP" in str(exc):
                return
            raise

    async def read_batch(self) -> list[tuple[str, dict[str, str]]]:
        """Read new unacknowledged messages for this consumer group."""
        try:
            resp = await self._redis.client.xreadgroup(
                groupname=self._group,
                consumername=self._consumer,
                streams={self._stream: ">"},
                count=self._batch_size,
                block=self._block_ms,
            )
        except RedisTimeoutError:
            return []
        items: list[tuple[str, dict[str, str]]] = []
        for _stream, entries in resp or []:
            for msg_id, fields in entries:
                items.append((str(msg_id), dict(fields)))
        return items

    async def claim_stale_pending(self) -> list[tuple[str, dict[str, str]]]:
        """Recover idle unacknowledged messages left by crashed/restarted workers."""
        try:
            pending = await self._redis.client.xpending_range(
                name=self._stream,
                groupname=self._group,
                min="-",
                max="+",
                count=self._batch_size,
            )
        except ResponseError:
            return []

        stale_ids = [
            str(entry["message_id"])
            for entry in (pending or [])
            if int(entry.get("time_since_delivered", 0)) >= self._claim_idle_ms
        ]
        if not stale_ids:
            return []

        claimed = await self._redis.client.xclaim(
            name=self._stream,
            groupname=self._group,
            consumername=self._consumer,
            min_idle_time=self._claim_idle_ms,
            message_ids=stale_ids,
        )
        return [(str(msg_id), dict(fields)) for msg_id, fields in (claimed or []) if fields]

    async def ack(self, message_id: str) -> None:
        """Acknowledge message ONLY after DB transaction commits (or DLQ write succeeds)."""
        await self._redis.client.xack(self._stream, self._group, message_id)
        await self._redis.client.hdel(self._retry_hash, message_id)

    async def increment_retry(self, message_id: str) -> int:
        count = int(await self._redis.client.hincrby(self._retry_hash, message_id, 1))
        await self._redis.client.expire(self._retry_hash, 86_400)
        return count

    async def stream_info(self) -> dict[str, Any]:
        """Return live stream length, pending count, oldest pending age, and group lag."""
        client = self._redis.client
        stream_len = 0
        pending_count = 0
        oldest_pending_age_ms: int | None = None
        consumer_count = 0
        lag: int | None = None

        try:
            stream_len = int(await client.xlen(self._stream))
        except Exception:
            stream_len = 0

        try:
            groups = await client.xinfo_groups(self._stream)
            for grp in groups or []:
                if grp.get("name") == self._group:
                    pending_count = int(grp.get("pending", 0))
                    consumer_count = int(grp.get("consumers", 0))
                    if grp.get("lag") is not None:
                        lag = int(grp["lag"])
                    break
        except Exception:
            pass

        if pending_count > 0:
            try:
                p_items = await client.xpending_range(
                    name=self._stream,
                    groupname=self._group,
                    min="-",
                    max="+",
                    count=1,
                )
                if p_items:
                    oldest_pending_age_ms = int(p_items[0].get("time_since_delivered", 0))
            except Exception:
                pass

        return {
            "stream_name": self._stream,
            "consumer_group": self._group,
            "stream_length": stream_len,
            "pending_messages": pending_count,
            "oldest_pending_age_ms": oldest_pending_age_ms,
            "registered_consumers": consumer_count,
            "consumer_lag": lag,
        }
