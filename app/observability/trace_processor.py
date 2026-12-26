from __future__ import annotations

import logging
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.database.connection import DatabaseManager
from app.observability.trace_event import TraceEvent
from app.observability.trace_repository import TraceRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessOutcome:
    """Result of processing a single Redis Stream trace message."""

    ok: bool
    inserted: bool = False
    duplicate: bool = False
    malformed: bool = False
    transient_error: bool = False
    reason: str | None = None


class TraceProcessor:
    """Validates, normalizes, and idempotently persists TraceEvents to PostgreSQL."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        repository: TraceRepository | None = None,
    ) -> None:
        self._db_manager = db_manager
        self._repository = repository or TraceRepository()

    def parse_event(self, raw_payload: str) -> tuple[TraceEvent | None, str | None]:
        try:
            event = TraceEvent.from_stream_payload(raw_payload)
            return event, None
        except (ValidationError, ValueError) as exc:
            return None, f"Invalid trace payload: {str(exc)[:220]}"

    async def process_raw(self, raw_payload: str) -> ProcessOutcome:
        event, parse_err = self.parse_event(raw_payload)
        if event is None:
            return ProcessOutcome(
                ok=False,
                malformed=True,
                transient_error=False,
                reason=parse_err or "Malformed trace event",
            )
        return await self.process_event(event)

    async def process_event(self, event: TraceEvent) -> ProcessOutcome:
        try:
            async with self._db_manager.session_factory() as session:
                _, inserted = await self._repository.persist_event(session, event)
                await session.commit()
            return ProcessOutcome(ok=True, inserted=inserted, duplicate=not inserted)
        except OperationalError as exc:
            logger.warning("Transient DB error persisting trace %s: %s", event.event_id, exc)
            return ProcessOutcome(
                ok=False,
                transient_error=True,
                reason=f"Database unavailable: {type(exc).__name__}",
            )
        except SQLAlchemyError as exc:
            logger.warning("Database error persisting trace %s: %s", event.event_id, exc)
            return ProcessOutcome(
                ok=False,
                transient_error=True,
                reason=f"Database error: {type(exc).__name__}",
            )
        except Exception as exc:
            logger.exception("Unexpected error persisting trace %s", event.event_id)
            return ProcessOutcome(
                ok=False,
                transient_error=True,
                reason=str(exc)[:220],
            )
