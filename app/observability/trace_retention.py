from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import RequestTrace

logger = logging.getLogger(__name__)


async def cleanup_expired_traces(
    session: AsyncSession,
    *,
    retention_days: int = 30,
    batch_size: int = 500,
) -> int:
    """Delete expired observability traces in bounded batches.

    Separates observability retention from Phase 3 financial `usage_records`
    (which are NEVER deleted by this routine).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))
    total_deleted = 0

    while True:
        ids = (
            await session.execute(
                select(RequestTrace.id)
                .where(RequestTrace.created_at < cutoff)
                .order_by(RequestTrace.created_at.asc())
                .limit(batch_size)
            )
        ).scalars().all()
        if not ids:
            break
        res = await session.execute(delete(RequestTrace).where(RequestTrace.id.in_(ids)))
        await session.commit()
        total_deleted += int(res.rowcount or len(ids))
        if len(ids) < batch_size:
            break

    if total_deleted > 0:
        logger.info("Cleaned up %d expired traces (retention_days=%d)", total_deleted, retention_days)
    return total_deleted
