from __future__ import annotations

import math
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_cache_analytics_service,
    get_db_session,
    get_semantic_cache_service,
)
from app.cache.cache_invalidation import invalidate_entry, invalidate_team_cache
from app.cache.semantic_cache import SemanticCacheService
from app.core.errors import NotFoundError
from app.database.models import CacheTeamConfig, SemanticCacheEntry
from app.schemas.cache import (
    CacheConfigResponse,
    CacheConfigUpdate,
    CacheEntriesResponse,
    CacheEntryItem,
    CacheInvalidationResponse,
    CacheStatsResponse,
)
from app.services.cache_analytics_service import CacheAnalyticsService

router = APIRouter(prefix="/api/cache", tags=["Semantic Cache"])


@router.get("/stats", response_model=CacheStatsResponse)
async def get_global_cache_stats(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[CacheAnalyticsService, Depends(get_cache_analytics_service)],
) -> CacheStatsResponse:
    """Return cache analytics scoped to the authenticated team."""
    stats = await analytics.get_stats(session, team_id=auth.team.id)
    return CacheStatsResponse(**stats)  # type: ignore[arg-type]


@router.get("/stats/team", response_model=CacheStatsResponse)
async def get_team_cache_stats(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[CacheAnalyticsService, Depends(get_cache_analytics_service)],
) -> CacheStatsResponse:
    """Return semantic cache analytics for the authenticated team."""
    stats = await analytics.get_stats(session, team_id=auth.team.id)
    return CacheStatsResponse(**stats)  # type: ignore[arg-type]


@router.get("/config", response_model=CacheConfigResponse)
async def get_cache_config(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    cache_service: Annotated[SemanticCacheService, Depends(get_semantic_cache_service)],
) -> CacheConfigResponse:
    cfg = await cache_service.get_effective_config(session, auth.team.id)
    return CacheConfigResponse(
        enabled=cfg.enabled,
        similarity_threshold=cfg.similarity_threshold,
        ttl_seconds=cfg.ttl_seconds,
        embedding_provider=cfg.embedding_provider,
        embedding_model=cfg.embedding_model,
        embedding_dimensions=cfg.embedding_dimensions,
    )


@router.put("/config", response_model=CacheConfigResponse)
async def update_cache_config(
    payload: CacheConfigUpdate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    cache_service: Annotated[SemanticCacheService, Depends(get_semantic_cache_service)],
) -> CacheConfigResponse:
    row = (
        await session.execute(
            select(CacheTeamConfig).where(CacheTeamConfig.team_id == auth.team.id)
        )
    ).scalar_one_or_none()
    if row is None:
        row = CacheTeamConfig(
            team_id=auth.team.id,
            enabled=payload.enabled,
            similarity_threshold=(
                Decimal(str(payload.similarity_threshold))
                if payload.similarity_threshold is not None
                else None
            ),
            ttl_seconds=payload.ttl_seconds,
        )
        session.add(row)
    else:
        row.enabled = payload.enabled
        row.similarity_threshold = (
            Decimal(str(payload.similarity_threshold))
            if payload.similarity_threshold is not None
            else None
        )
        row.ttl_seconds = payload.ttl_seconds
    await session.commit()
    cfg = await cache_service.get_effective_config(session, auth.team.id)
    return CacheConfigResponse(
        enabled=cfg.enabled,
        similarity_threshold=cfg.similarity_threshold,
        ttl_seconds=cfg.ttl_seconds,
        embedding_provider=cfg.embedding_provider,
        embedding_model=cfg.embedding_model,
        embedding_dimensions=cfg.embedding_dimensions,
    )


@router.get("/entries", response_model=CacheEntriesResponse)
async def list_cache_entries(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CacheEntriesResponse:
    """List team-owned cache metadata without exposing raw embeddings or responses."""
    filters = [SemanticCacheEntry.team_id == auth.team.id]
    total = int(
        (
            await session.execute(select(func.count(SemanticCacheEntry.id)).where(*filters))
        ).scalar_one()
        or 0
    )
    rows = (
        await session.execute(
            select(SemanticCacheEntry)
            .where(*filters)
            .order_by(SemanticCacheEntry.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return CacheEntriesResponse(
        items=[CacheEntryItem.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.delete("/entries/{entry_id}", response_model=CacheInvalidationResponse)
async def delete_cache_entry(
    entry_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CacheInvalidationResponse:
    ok = await invalidate_entry(session, team_id=auth.team.id, entry_id=entry_id)
    if not ok:
        raise NotFoundError(
            f"Active cache entry '{entry_id}' not found for this team.",
            code="cache_entry_not_found",
        )
    return CacheInvalidationResponse(invalidated_count=1)


@router.delete("/team", response_model=CacheInvalidationResponse)
async def clear_team_cache(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CacheInvalidationResponse:
    count = await invalidate_team_cache(session, team_id=auth.team.id)
    return CacheInvalidationResponse(invalidated_count=count)
