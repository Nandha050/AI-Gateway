from __future__ import annotations

import uuid
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import CacheAnalyticsEvent, SemanticCacheEntry

_PCT_QUANT = Decimal("0.01")


class CacheAnalyticsService:
    """Computes cache hit rates, storage counts, and estimated cost avoided."""

    async def get_stats(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID | None = None,
    ) -> dict[str, object]:
        event_filter = (
            [CacheAnalyticsEvent.team_id == team_id] if team_id is not None else []
        )
        entry_filter = (
            [SemanticCacheEntry.team_id == team_id] if team_id is not None else []
        )

        hits = int(
            (
                await session.execute(
                    select(func.count(CacheAnalyticsEvent.id)).where(
                        *event_filter,
                        CacheAnalyticsEvent.event_type == "hit",
                    )
                )
            ).scalar_one()
            or 0
        )
        misses = int(
            (
                await session.execute(
                    select(func.count(CacheAnalyticsEvent.id)).where(
                        *event_filter,
                        CacheAnalyticsEvent.event_type == "miss",
                    )
                )
            ).scalar_one()
            or 0
        )
        total_lookups = hits + misses
        hit_rate = (
            ((Decimal(hits) / Decimal(total_lookups)) * Decimal("100")).quantize(
                _PCT_QUANT, rounding=ROUND_HALF_UP
            )
            if total_lookups > 0
            else Decimal("0.00")
        )

        avoided_inr = Decimal(
            str(
                (
                    await session.execute(
                        select(
                            func.coalesce(
                                func.sum(CacheAnalyticsEvent.estimated_cost_avoided_inr), 0
                            )
                        ).where(
                            *event_filter,
                            CacheAnalyticsEvent.event_type == "hit",
                        )
                    )
                ).scalar_one()
                or 0
            )
        )

        active_entries = int(
            (
                await session.execute(
                    select(func.count(SemanticCacheEntry.id)).where(
                        *entry_filter,
                        SemanticCacheEntry.cache_status == "active",
                    )
                )
            ).scalar_one()
            or 0
        )
        expired_entries = int(
            (
                await session.execute(
                    select(func.count(SemanticCacheEntry.id)).where(
                        *entry_filter,
                        SemanticCacheEntry.cache_status == "expired",
                    )
                )
            ).scalar_one()
            or 0
        )
        storage_bytes = int(
            (
                await session.execute(
                    select(
                        func.coalesce(
                            func.sum(func.length(SemanticCacheEntry.response_data)), 0
                        )
                    ).where(*entry_filter, SemanticCacheEntry.cache_status == "active")
                )
            ).scalar_one()
            or 0
        )

        by_model_rows = (
            await session.execute(
                select(
                    CacheAnalyticsEvent.model,
                    func.count(CacheAnalyticsEvent.id),
                )
                .where(*event_filter, CacheAnalyticsEvent.event_type == "hit")
                .group_by(CacheAnalyticsEvent.model)
            )
        ).all()

        return {
            "total_lookups": total_lookups,
            "cache_hits": hits,
            "cache_misses": misses,
            "hit_rate_percent": hit_rate,
            "estimated_cost_avoided_inr": avoided_inr,
            "active_entries": active_entries,
            "expired_entries": expired_entries,
            "storage_bytes": storage_bytes,
            "hits_by_model": {
                str(model or "unknown"): int(cnt) for model, cnt in by_model_rows
            },
        }
