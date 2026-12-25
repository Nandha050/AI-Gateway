from __future__ import annotations

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import SemanticCacheEntry


async def invalidate_entry(
    session: AsyncSession,
    *,
    team_id: uuid.UUID,
    entry_id: uuid.UUID,
) -> bool:
    """Safely invalidate a single cache entry owned by team_id."""
    res = await session.execute(
        update(SemanticCacheEntry)
        .where(
            SemanticCacheEntry.id == entry_id,
            SemanticCacheEntry.team_id == team_id,
            SemanticCacheEntry.cache_status == "active",
        )
        .values(cache_status="invalidated")
    )
    await session.commit()
    return int(res.rowcount or 0) == 1


async def invalidate_team_cache(
    session: AsyncSession,
    *,
    team_id: uuid.UUID,
) -> int:
    """Invalidate all active semantic cache entries belonging to team_id."""
    res = await session.execute(
        update(SemanticCacheEntry)
        .where(
            SemanticCacheEntry.team_id == team_id,
            SemanticCacheEntry.cache_status == "active",
        )
        .values(cache_status="invalidated")
    )
    await session.commit()
    return int(res.rowcount or 0)
