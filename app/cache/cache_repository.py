from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.embedding_service import cosine_similarity, format_pgvector
from app.database.models import SemanticCacheEntry


@dataclass(frozen=True)
class CacheMatch:
    entry_id: uuid.UUID
    response_data: dict[str, object]
    provider: str
    model: str
    similarity: float
    original_cost_inr: Decimal
    cached_prompt_tokens: int
    cached_completion_tokens: int
    cached_total_tokens: int


class CacheRepository:
    """Team-isolated vector similarity repository (pgvector on PG, exact cosine on SQLite)."""

    async def find_best_match(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        request_fingerprint: str,
        embedding_vector: list[float],
        embedding_model: str,
        embedding_version: str,
        similarity_threshold: float,
    ) -> CacheMatch | None:
        now = datetime.now(timezone.utc)
        dialect_name = session.get_bind().dialect.name

        if dialect_name == "postgresql":
            vec_literal = format_pgvector(embedding_vector)
            sql = text(
                """
                SELECT
                    id,
                    response_data,
                    provider,
                    model,
                    original_cost_inr,
                    cached_prompt_tokens,
                    cached_completion_tokens,
                    cached_total_tokens,
                    (1 - (request_embedding <=> CAST(:vec AS vector))) AS similarity
                FROM semantic_cache_entries
                WHERE team_id = :team_id
                  AND request_fingerprint = :fp
                  AND embedding_model = :emb_model
                  AND embedding_version = :emb_ver
                  AND cache_status = 'active'
                  AND expires_at > :now
                ORDER BY request_embedding <=> CAST(:vec AS vector) ASC
                LIMIT 1
                """
            )
            row = (
                await session.execute(
                    sql,
                    {
                        "vec": vec_literal,
                        "team_id": team_id,
                        "fp": request_fingerprint,
                        "emb_model": embedding_model,
                        "emb_ver": embedding_version,
                        "now": now,
                    },
                )
            ).mappings().first()
            if row is None:
                return None
            sim = float(row["similarity"] or 0.0)
            if sim < similarity_threshold:
                return None
            return CacheMatch(
                entry_id=row["id"],
                response_data=json.loads(row["response_data"]),
                provider=str(row["provider"]),
                model=str(row["model"]),
                similarity=sim,
                original_cost_inr=Decimal(str(row["original_cost_inr"])),
                cached_prompt_tokens=int(row["cached_prompt_tokens"]),
                cached_completion_tokens=int(row["cached_completion_tokens"]),
                cached_total_tokens=int(row["cached_total_tokens"]),
            )

        # SQLite fallback for isolated unit tests
        candidates = (
            await session.execute(
                select(SemanticCacheEntry).where(
                    SemanticCacheEntry.team_id == team_id,
                    SemanticCacheEntry.request_fingerprint == request_fingerprint,
                    SemanticCacheEntry.embedding_model == embedding_model,
                    SemanticCacheEntry.embedding_version == embedding_version,
                    SemanticCacheEntry.cache_status == "active",
                    SemanticCacheEntry.expires_at > now,
                )
            )
        ).scalars().all()

        best_entry: SemanticCacheEntry | None = None
        best_sim = -1.0
        for entry in candidates:
            stored_vec = json.loads(entry.request_embedding)
            sim = cosine_similarity(embedding_vector, stored_vec)
            if sim > best_sim:
                best_sim = sim
                best_entry = entry

        if best_entry is None or best_sim < similarity_threshold:
            return None

        return CacheMatch(
            entry_id=best_entry.id,
            response_data=json.loads(best_entry.response_data),
            provider=best_entry.provider,
            model=best_entry.model,
            similarity=best_sim,
            original_cost_inr=Decimal(str(best_entry.original_cost_inr)),
            cached_prompt_tokens=best_entry.cached_prompt_tokens,
            cached_completion_tokens=best_entry.cached_completion_tokens,
            cached_total_tokens=best_entry.cached_total_tokens,
        )

    async def mark_hit(self, session: AsyncSession, entry_id: uuid.UUID) -> None:
        await session.execute(
            update(SemanticCacheEntry)
            .where(SemanticCacheEntry.id == entry_id)
            .values(
                hit_count=SemanticCacheEntry.hit_count + 1,
                last_accessed_at=datetime.now(timezone.utc),
            )
        )

    async def store(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        request_fingerprint: str,
        embedding_vector: list[float],
        embedding_model: str,
        embedding_version: str,
        response_data: dict[str, object],
        provider: str,
        model: str,
        generation_config: dict[str, object],
        cached_prompt_tokens: int,
        cached_completion_tokens: int,
        cached_total_tokens: int,
        original_cost_inr: Decimal,
        expires_at: datetime,
    ) -> SemanticCacheEntry:
        dialect_name = session.get_bind().dialect.name
        serialized_vec = (
            format_pgvector(embedding_vector)
            if dialect_name == "postgresql"
            else json.dumps(embedding_vector)
        )
        entry = SemanticCacheEntry(
            team_id=team_id,
            request_fingerprint=request_fingerprint,
            request_embedding=serialized_vec,
            embedding_model=embedding_model,
            embedding_version=embedding_version,
            response_data=json.dumps(response_data),
            provider=provider,
            model=model,
            generation_configuration=json.dumps(generation_config),
            cached_prompt_tokens=cached_prompt_tokens,
            cached_completion_tokens=cached_completion_tokens,
            cached_total_tokens=cached_total_tokens,
            original_cost_inr=original_cost_inr,
            cache_status="active",
            hit_count=0,
            expires_at=expires_at,
        )
        session.add(entry)
        await session.flush()
        return entry

    async def expire_stale_entries(self, session: AsyncSession) -> int:
        now = datetime.now(timezone.utc)
        res = await session.execute(
            update(SemanticCacheEntry)
            .where(
                SemanticCacheEntry.cache_status == "active",
                SemanticCacheEntry.expires_at <= now,
            )
            .values(cache_status="expired")
        )
        return int(res.rowcount or 0)
