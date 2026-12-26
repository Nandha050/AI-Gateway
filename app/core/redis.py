from __future__ import annotations

import logging

from redis.asyncio import Redis, from_url

from app.core.config import Settings

logger = logging.getLogger(__name__)


class RedisManager:
    """Modular async Redis connection manager.

    Phase 1 uses Redis for startup verification and readiness checks.
    Future phases (rate limiting, caching, circuit breakers) can reuse `client`.
    """

    def __init__(self, settings: Settings) -> None:
        self._url = settings.redis_url
        self._client: Redis | None = None

    @property
    def client(self) -> Redis:
        if self._client is None:
            raise RuntimeError("Redis client has not been initialized.")
        return self._client

    async def connect(self, *, socket_timeout: float | None = 5.0) -> None:
        """Initialize the async Redis client and verify connectivity."""
        self._client = from_url(
            self._url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=socket_timeout,
        )
        ok, err = await self.check_connectivity()
        if not ok:
            logger.warning("Redis startup check failed: %s", err)
        else:
            logger.info("Connected to Redis successfully.")

    async def check_connectivity(self) -> tuple[bool, str | None]:
        """Ping Redis to verify readiness."""
        if self._client is None:
            return False, "Redis client not initialized"
        try:
            pong = await self._client.ping()
            return (True, None) if pong else (False, "Redis ping returned false")
        except Exception as exc:
            logger.error("Redis connectivity check failed: %s", exc)
            return False, "Redis connection failed"

    async def close(self) -> None:
        """Close the async Redis connection pool cleanly."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
