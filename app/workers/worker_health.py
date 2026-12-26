from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from app.core.redis import RedisManager

logger = logging.getLogger(__name__)

WORKER_KEY_PREFIX = "tomato:trace:worker:"


class WorkerHealthReporter:
    """Publishes worker heartbeat keys in Redis with short TTL for health monitoring."""

    def __init__(self, redis_manager: RedisManager, worker_id: str, ttl_seconds: int = 30) -> None:
        self._redis = redis_manager
        self._worker_id = worker_id
        self._ttl = ttl_seconds
        self.processed_count = 0
        self.failed_count = 0
        self.dlq_count = 0
        self.duplicate_count = 0

    async def beat(self, status: str = "running") -> None:
        payload = {
            "worker_id": self._worker_id,
            "status": status,
            "processed_count": self.processed_count,
            "failed_count": self.failed_count,
            "dlq_count": self.dlq_count,
            "duplicate_count": self.duplicate_count,
            "last_heartbeat": datetime.now(timezone.utc).isoformat(),
        }
        try:
            await self._redis.client.set(
                f"{WORKER_KEY_PREFIX}{self._worker_id}",
                json.dumps(payload),
                ex=self._ttl,
            )
        except Exception as exc:
            logger.warning("Worker heartbeat failed: %s", exc)

    async def clear(self) -> None:
        try:
            await self._redis.client.delete(f"{WORKER_KEY_PREFIX}{self._worker_id}")
        except Exception:
            pass


async def list_active_workers(redis_manager: RedisManager) -> list[dict[str, Any]]:
    workers: list[dict[str, Any]] = []
    try:
        keys = [k async for k in redis_manager.client.scan_iter(match=f"{WORKER_KEY_PREFIX}*")]
        for key in sorted(keys):
            raw = await redis_manager.client.get(key)
            if raw:
                workers.append(json.loads(raw))
    except Exception as exc:
        logger.warning("Failed to list trace workers: %s", exc)
    return workers


if __name__ == "__main__":
    import asyncio
    from app.core.config import get_settings

    async def _check() -> int:
        s = get_settings()
        rm = RedisManager(s)
        await rm.connect(socket_timeout=3.0)
        try:
            workers = await list_active_workers(rm)
            return 0 if workers else 1
        finally:
            await rm.close()

    raise SystemExit(asyncio.run(_check()))
