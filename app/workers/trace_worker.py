from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid

from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.observability.dead_letter import DeadLetterWriter
from app.observability.trace_consumer import TraceStreamConsumer
from app.observability.trace_processor import TraceProcessor
from app.workers.worker_health import WorkerHealthReporter

logger = logging.getLogger(__name__)


class TraceWorker:
    """Independent Redis Streams trace worker with recovery, retries, DLQ, and idempotent commits."""

    def __init__(
        self,
        *,
        settings: Settings,
        db_manager: DatabaseManager,
        redis_manager: RedisManager,
        worker_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._db_manager = db_manager
        self._redis_manager = redis_manager
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._consumer = TraceStreamConsumer(
            redis_manager=redis_manager,
            stream_name=settings.trace_stream_name,
            consumer_group=settings.trace_consumer_group,
            consumer_name=self.worker_id,
            batch_size=settings.trace_worker_batch_size,
            block_ms=settings.trace_worker_block_ms,
            claim_idle_ms=settings.trace_worker_claim_idle_ms,
        )
        self._processor = TraceProcessor(db_manager)
        self._dlq = DeadLetterWriter(redis_manager, settings.trace_dlq_stream_name)
        self._health = WorkerHealthReporter(redis_manager, self.worker_id)
        self._stop_event = asyncio.Event()

    def request_stop(self) -> None:
        self._stop_event.set()

    async def process_message(self, message_id: str, fields: dict[str, str]) -> str:
        """Process one stream entry safely.

        Returns one of: 'acked', 'duplicate', 'dlq', 'retry'.
        Never acknowledges before PostgreSQL commit (or DLQ write) succeeds.
        """
        raw_payload = fields.get("payload", "")
        if not raw_payload:
            await self._dlq.write(
                source_message_id=message_id,
                raw_payload=str(fields),
                reason="Missing 'payload' field",
                retry_count=0,
            )
            await self._consumer.ack(message_id)
            self._health.dlq_count += 1
            return "dlq"

        outcome = await self._processor.process_raw(raw_payload)
        if outcome.ok:
            await self._consumer.ack(message_id)
            if outcome.duplicate:
                self._health.duplicate_count += 1
                return "duplicate"
            self._health.processed_count += 1
            return "acked"

        if outcome.malformed:
            await self._dlq.write(
                source_message_id=message_id,
                raw_payload=raw_payload,
                reason=outcome.reason or "Malformed trace event",
                retry_count=0,
            )
            await self._consumer.ack(message_id)
            self._health.dlq_count += 1
            return "dlq"

        # Transient error: increment retry counter; do NOT ack until DLQ or later success!
        retries = await self._consumer.increment_retry(message_id)
        self._health.failed_count += 1
        if retries >= self._settings.trace_worker_max_retries:
            await self._dlq.write(
                source_message_id=message_id,
                raw_payload=raw_payload,
                reason=outcome.reason or "Retry limit exhausted",
                retry_count=retries,
            )
            await self._consumer.ack(message_id)
            self._health.dlq_count += 1
            logger.warning("Moved trace message %s to DLQ after %d retries", message_id, retries)
            return "dlq"

        logger.warning(
            "Leaving trace message %s pending for retry %d/%d: %s",
            message_id,
            retries,
            self._settings.trace_worker_max_retries,
            outcome.reason,
        )
        return "retry"

    async def run_once(self, *, recover_pending: bool = True) -> int:
        """Execute a single recovery + read_batch cycle (also useful for tests)."""
        await self._consumer.ensure_consumer_group()
        total = 0

        if recover_pending:
            stale = await self._consumer.claim_stale_pending()
            for msg_id, fields in stale:
                await self.process_message(msg_id, fields)
                total += 1

        batch = await self._consumer.read_batch()
        for msg_id, fields in batch:
            await self.process_message(msg_id, fields)
            total += 1

        await self._health.beat("running")
        return total

    async def run_forever(self) -> None:
        logger.info(
            "Starting trace worker '%s' (stream=%s, group=%s, batch=%d)",
            self.worker_id,
            self._settings.trace_stream_name,
            self._settings.trace_consumer_group,
            self._settings.trace_worker_batch_size,
        )
        await self._consumer.ensure_consumer_group()
        await self._health.beat("starting")
        cycle = 0

        try:
            while not self._stop_event.is_set():
                try:
                    recover = (cycle % 3) == 0
                    await self.run_once(recover_pending=recover)
                    cycle += 1
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Trace worker cycle error: %s", exc)
                    await asyncio.sleep(1.0)
        finally:
            try:
                await self._health.clear()
            except Exception as exc:
                logger.warning("Trace worker '%s' failed to clear health key: %s", self.worker_id, exc)
            logger.info("Trace worker '%s' stopped cleanly.", self.worker_id)
