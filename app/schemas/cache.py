from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class CacheStatsResponse(BaseModel):
    total_lookups: int
    cache_hits: int
    cache_misses: int
    hit_rate_percent: Decimal
    estimated_cost_avoided_inr: Decimal
    active_entries: int
    expired_entries: int
    storage_bytes: int
    hits_by_model: dict[str, int]


class CacheConfigResponse(BaseModel):
    enabled: bool
    similarity_threshold: float
    ttl_seconds: int
    embedding_provider: str
    embedding_model: str
    embedding_dimensions: int


class CacheConfigUpdate(BaseModel):
    enabled: bool | None = None
    similarity_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    ttl_seconds: int | None = Field(default=None, ge=1, le=2_592_000)


class CacheEntryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    team_id: uuid.UUID
    provider: str
    model: str
    embedding_model: str
    embedding_version: str
    cached_prompt_tokens: int
    cached_completion_tokens: int
    cached_total_tokens: int
    original_cost_inr: Decimal
    cache_status: str
    hit_count: int
    created_at: datetime
    expires_at: datetime
    last_accessed_at: datetime | None = None


class CacheEntriesResponse(BaseModel):
    items: list[CacheEntryItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class CacheInvalidationResponse(BaseModel):
    invalidated_count: int
