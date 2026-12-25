from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.cache_key import (
    compute_generation_config,
    compute_request_fingerprint,
    extract_query_text,
)
from app.cache.cache_repository import CacheMatch, CacheRepository
from app.cache.embedding_service import BaseEmbeddingProvider, EmbeddingResult
from app.core.config import Settings
from app.database.models import CacheAnalyticsEvent, CacheTeamConfig
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EffectiveCacheConfig:
    enabled: bool
    similarity_threshold: float
    ttl_seconds: int
    embedding_provider: str
    embedding_model: str
    embedding_dimensions: int


@dataclass(frozen=True)
class CacheLookupOutcome:
    status: str  # "hit" | "miss" | "bypass" | "error"
    match: CacheMatch | None = None
    embedding: EmbeddingResult | None = None
    fingerprint: str | None = None
    config: EffectiveCacheConfig | None = None


class SemanticCacheService:
    """Coordinates eligibility checks, embeddings, vector search, TTL, and analytics."""

    def __init__(
        self,
        *,
        settings: Settings,
        embedding_provider: BaseEmbeddingProvider,
        repository: CacheRepository | None = None,
    ) -> None:
        self._settings = settings
        self._embedding_provider = embedding_provider
        self._repository = repository or CacheRepository()

    def is_eligible(
        self,
        request: ChatCompletionRequest,
        *,
        had_pii: bool = False,
        blocked: bool = False,
    ) -> bool:
        """Apply strict safety eligibility rules before consulting or populating cache."""
        if request.stream:
            return False
        if request.tools or request.tool_choice is not None:
            return False
        if any(msg.role == "tool" or msg.tool_calls for msg in request.messages):
            return False
        if had_pii or blocked:
            return False
        if not extract_query_text(request):
            return False
        return True

    async def get_effective_config(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
    ) -> EffectiveCacheConfig:
        row = (
            await session.execute(
                select(CacheTeamConfig).where(CacheTeamConfig.team_id == team_id)
            )
        ).scalar_one_or_none()
        enabled = (
            bool(row.enabled)
            if (row is not None and row.enabled is not None)
            else self._settings.semantic_cache_enabled
        )
        threshold = (
            float(row.similarity_threshold)
            if (row is not None and row.similarity_threshold is not None)
            else self._settings.semantic_cache_similarity_threshold
        )
        ttl = (
            int(row.ttl_seconds)
            if (row is not None and row.ttl_seconds is not None)
            else self._settings.semantic_cache_ttl_seconds
        )
        return EffectiveCacheConfig(
            enabled=enabled,
            similarity_threshold=threshold,
            ttl_seconds=ttl,
            embedding_provider=self._embedding_provider.provider_name,
            embedding_model=self._embedding_provider.model_name,
            embedding_dimensions=self._embedding_provider.dimensions,
        )

    async def lookup(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        request_id: str,
        request: ChatCompletionRequest,
        had_pii: bool = False,
        blocked: bool = False,
        policy_version: str = "default",
    ) -> CacheLookupOutcome:
        if not self.is_eligible(request, had_pii=had_pii, blocked=blocked):
            return CacheLookupOutcome(status="bypass")

        cfg = await self.get_effective_config(session, team_id)
        if not cfg.enabled or not self._embedding_provider.is_configured():
            return CacheLookupOutcome(status="bypass", config=cfg)

        fingerprint = compute_request_fingerprint(
            team_id=team_id,
            request=request,
            policy_version=policy_version,
        )
        query_text = extract_query_text(request)

        try:
            await self._repository.expire_stale_entries(session)
            embedding = await self._embedding_provider.embed(query_text)
            match = await self._repository.find_best_match(
                session,
                team_id=team_id,
                request_fingerprint=fingerprint,
                embedding_vector=embedding.vector,
                embedding_model=embedding.model,
                embedding_version=embedding.version,
                similarity_threshold=cfg.similarity_threshold,
            )
            if match is not None:
                await self._repository.mark_hit(session, match.entry_id)
                session.add(
                    CacheAnalyticsEvent(
                        team_id=team_id,
                        request_id=request_id,
                        cache_entry_id=match.entry_id,
                        event_type="hit",
                        provider=match.provider,
                        model=match.model,
                        similarity=Decimal(f"{match.similarity:.4f}"),
                        estimated_cost_avoided_inr=match.original_cost_inr,
                    )
                )
                await session.commit()
                return CacheLookupOutcome(
                    status="hit",
                    match=match,
                    embedding=embedding,
                    fingerprint=fingerprint,
                    config=cfg,
                )

            session.add(
                CacheAnalyticsEvent(
                    team_id=team_id,
                    request_id=request_id,
                    event_type="miss",
                    model=request.model,
                )
            )
            await session.commit()
            return CacheLookupOutcome(
                status="miss",
                embedding=embedding,
                fingerprint=fingerprint,
                config=cfg,
            )
        except Exception as exc:
            await session.rollback()
            logger.warning(
                "Semantic cache lookup failed (fail_open=%s): %s",
                self._settings.semantic_cache_fail_open,
                exc,
            )
            if not self._settings.semantic_cache_fail_open:
                raise
            return CacheLookupOutcome(status="error", config=cfg)

    async def store_response(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        request_id: str,
        request: ChatCompletionRequest,
        response: ChatCompletionResponse,
        provider: str,
        model: str,
        original_cost_inr: Decimal,
        lookup_outcome: CacheLookupOutcome,
    ) -> None:
        if (
            lookup_outcome.status != "miss"
            or lookup_outcome.embedding is None
            or lookup_outcome.fingerprint is None
            or lookup_outcome.config is None
        ):
            return
        try:
            expires_at = datetime.now(timezone.utc) + timedelta(
                seconds=lookup_outcome.config.ttl_seconds
            )
            entry = await self._repository.store(
                session,
                team_id=team_id,
                request_fingerprint=lookup_outcome.fingerprint,
                embedding_vector=lookup_outcome.embedding.vector,
                embedding_model=lookup_outcome.embedding.model,
                embedding_version=lookup_outcome.embedding.version,
                response_data=response.model_dump(exclude_none=True),
                provider=provider,
                model=model,
                generation_config=compute_generation_config(request),
                cached_prompt_tokens=response.usage.prompt_tokens,
                cached_completion_tokens=response.usage.completion_tokens,
                cached_total_tokens=response.usage.total_tokens,
                original_cost_inr=original_cost_inr,
                expires_at=expires_at,
            )
            session.add(
                CacheAnalyticsEvent(
                    team_id=team_id,
                    request_id=request_id,
                    cache_entry_id=entry.id,
                    event_type="store",
                    provider=provider,
                    model=model,
                    estimated_cost_avoided_inr=Decimal("0"),
                )
            )
            await session.commit()
        except Exception as exc:
            await session.rollback()
            logger.warning("Failed to store semantic cache entry: %s", exc)
