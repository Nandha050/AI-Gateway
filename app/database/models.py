from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.types import UserDefinedType
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base
from app.utils.ids import new_uuid


class TeamStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class ApiKeyStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class Team(Base):
    """Represents a tenant organization/team using the AI gateway."""

    __tablename__ = "teams"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'inactive')",
            name="ck_teams_status",
        ),
        CheckConstraint(
            "routing_policy IS NULL OR routing_policy IN ('cheapest', 'fastest', 'best_quality')",
            name="ck_teams_routing_policy",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=TeamStatus.ACTIVE.value,
        server_default=TeamStatus.ACTIVE.value,
    )
    routing_policy: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        default=None,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    api_keys: Mapped[list["ApiKey"]] = relationship(
        back_populates="team",
        cascade="all, delete-orphan",
    )


class ApiKey(Base):
    """Hashed API key belonging to a team. Raw keys are never persisted."""

    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'revoked')",
            name="ck_api_keys_status",
        ),
        Index("ix_api_keys_team_status", "team_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    key_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
    )
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ApiKeyStatus.ACTIVE.value,
        server_default=ApiKeyStatus.ACTIVE.value,
    )
    rpm_limit: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        default=None,
    )
    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="admin",
        server_default="admin",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    team: Mapped[Team] = relationship(back_populates="api_keys")


class BudgetPeriod(StrEnum):
    DAILY = "daily"
    MONTHLY = "monthly"
    CUSTOM = "custom"


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    RECONCILED = "reconciled"
    RELEASED = "released"
    EXPIRED = "expired"


class ModelPricing(Base):
    """Centralized versioned pricing table preserving historical rates."""

    __tablename__ = "model_pricing"
    __table_args__ = (
        Index(
            "ix_model_pricing_provider_model_version",
            "provider",
            "model",
            "pricing_version",
            unique=True,
        ),
        Index("ix_model_pricing_active", "provider", "model", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    input_price_per_1m: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    output_price_per_1m: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="USD",
        server_default="USD",
    )
    pricing_version: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )


class TeamBudget(Base):
    """Independent per-team budget with atomic spend & reservation tracking."""

    __tablename__ = "team_budgets"
    __table_args__ = (
        CheckConstraint(
            "budget_period IN ('daily', 'monthly', 'custom')",
            name="ck_team_budgets_period",
        ),
        CheckConstraint("budget_amount >= 0", name="ck_team_budgets_amount_nonneg"),
        Index("ix_team_budgets_team_active", "team_id", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    budget_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="INR",
        server_default="INR",
    )
    budget_period: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=BudgetPeriod.MONTHLY.value,
        server_default=BudgetPeriod.MONTHLY.value,
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    spent_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 6),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    reserved_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 6),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    alert_threshold: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="50,80,90,100",
        server_default="50,80,90,100",
    )
    hard_limit_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class BudgetReservation(Base):
    """Tracks in-flight estimated cost reservations for idempotent reconciliation and recovery."""

    __tablename__ = "budget_reservations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('reserved', 'reconciled', 'released', 'expired')",
            name="ck_budget_reservations_status",
        ),
        Index("ix_budget_reservations_status_expires", "status", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    budget_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("team_budgets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    request_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    reserved_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    actual_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ReservationStatus.RESERVED.value,
        server_default=ReservationStatus.RESERVED.value,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class BudgetAlert(Base):
    """Stores triggered budget threshold alerts (50%, 80%, 90%, 100%)."""

    __tablename__ = "budget_alerts"
    __table_args__ = (
        Index(
            "ix_budget_alerts_budget_threshold",
            "budget_id",
            "threshold_percent",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    budget_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("team_budgets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    threshold_percent: Mapped[int] = mapped_column(Integer, nullable=False)
    consumed_percent: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    spent_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    budget_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class UsageRecord(Base):
    """Logical per-client-request usage & cost record (one row per request)."""

    __tablename__ = "usage_records"
    __table_args__ = (
        Index("ix_usage_records_team_created", "team_id", "created_at"),
        Index("ix_usage_records_team_provider_model", "team_id", "provider", "model"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    request_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("api_keys.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_cost: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False, default=Decimal("0"))
    output_cost: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False, default=Decimal("0"))
    total_cost: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False, default=Decimal("0"))
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="USD")
    cost_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("1"))
    pricing_version: Mapped[str] = mapped_column(String(64), nullable=False, default="unpriced")
    usage_is_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cost_is_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    request_status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    is_streaming: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provider_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    usage_source: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="production",
        server_default="production",
        index=True,
    )
    evaluation_run_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        default=None,
        index=True,
    )
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        default=None,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )


class ProviderAttemptRecord(Base):
    """Separate accounting log for each internal provider attempt (retries/fallbacks)."""

    __tablename__ = "provider_attempt_records"
    __table_args__ = (
        Index("ix_provider_attempts_request", "request_id"),
        Index("ix_provider_attempts_team_created", "team_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=new_uuid,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chaos_triggered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    usage_is_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class PgVectorType(UserDefinedType):
    """Native pgvector column type used on PostgreSQL (falls back to Text on SQLite)."""

    cache_ok = True

    def __init__(self, dimensions: int = 768) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **_kw) -> str:
        return f"vector({self.dimensions})"


class SemanticCacheEntry(Base):
    """Team-isolated semantic cache entry storing vector embedding and response."""

    __tablename__ = "semantic_cache_entries"
    __table_args__ = (
        CheckConstraint(
            "cache_status IN ('active', 'invalidated', 'expired')",
            name="ck_semantic_cache_status",
        ),
        Index(
            "ix_semantic_cache_lookup",
            "team_id",
            "request_fingerprint",
            "cache_status",
            "expires_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    request_embedding: Mapped[str] = mapped_column(
        Text().with_variant(PgVectorType(768), "postgresql"),
        nullable=False,
    )
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    embedding_version: Mapped[str] = mapped_column(String(64), nullable=False, default="v1")
    response_data: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    generation_configuration: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    cached_prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached_completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached_total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    original_cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(18, 6),
        nullable=False,
        default=Decimal("0"),
    )
    cache_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="active",
        server_default="active",
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    last_accessed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class CacheTeamConfig(Base):
    """Per-team semantic cache configuration overrides."""

    __tablename__ = "cache_team_configs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    similarity_threshold: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4),
        nullable=True,
        default=None,
    )
    ttl_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class CacheAnalyticsEvent(Base):
    """Tracks every cache lookup outcome and estimated provider cost avoided."""

    __tablename__ = "cache_analytics_events"
    __table_args__ = (
        Index("ix_cache_events_team_created", "team_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    cache_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("semantic_cache_entries.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    similarity: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    estimated_cost_avoided_inr: Mapped[Decimal] = mapped_column(
        Numeric(18, 6),
        nullable=False,
        default=Decimal("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )


class GuardrailPolicy(Base):
    """Team-scoped AI guardrail configuration."""

    __tablename__ = "guardrail_policies"
    __table_args__ = (
        CheckConstraint("pii_action IN ('redact', 'block')", name="ck_guardrail_pii_action"),
        CheckConstraint(
            "topic_filter_action IN ('block', 'log_only')",
            name="ck_guardrail_topic_action",
        ),
        CheckConstraint(
            "max_repair_attempts >= 0 AND max_repair_attempts <= 1",
            name="ck_guardrail_max_repair",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    pii_detection_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    pii_action: Mapped[str] = mapped_column(
        String(20), nullable=False, default="redact", server_default="redact"
    )
    blocked_topics: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    topic_filter_action: Mapped[str] = mapped_column(
        String(20), nullable=False, default="block", server_default="block"
    )
    input_validation_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    output_validation_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    json_repair_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    max_repair_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class GuardrailAuditLog(Base):
    """Audit event log for guardrails — never stores raw PII or prompt content."""

    __tablename__ = "guardrail_audit_logs"
    __table_args__ = (
        Index("ix_guardrail_audit_team_created", "team_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    guardrail_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    rule_identifier: Mapped[str] = mapped_column(String(128), nullable=False)
    detection_result: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )


# ---------------------------------------------------------------------------
# Phase 5: Prompt Registry (M6) & Evaluation Engine
# ---------------------------------------------------------------------------


class PromptVersionStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class EvaluationRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Prompt(Base):
    """Team-owned reusable prompt definition with immutable version pointer."""

    __tablename__ = "prompts"
    __table_args__ = (
        UniqueConstraint("team_id", "slug", name="uq_prompts_team_slug"),
        Index("ix_prompts_team_category", "team_id", "category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="custom", server_default="custom"
    )
    tags: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "prompt_versions.id",
            name="fk_prompts_active_version_id",
            ondelete="SET NULL",
            use_alter=True,
        ),
        nullable=True,
        default=None,
    )
    created_by: Mapped[str] = mapped_column(
        String(128), nullable=False, default="system", server_default="system"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class PromptVersion(Base):
    """Sequential prompt version; published versions are strictly immutable."""

    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint("prompt_id", "version_number", name="uq_prompt_versions_prompt_num"),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_prompt_versions_status",
        ),
        Index("ix_prompt_versions_prompt_status", "prompt_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    prompt_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("prompts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=PromptVersionStatus.DRAFT.value,
        server_default=PromptVersionStatus.DRAFT.value,
    )
    messages: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    variable_schema: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    model_preferences: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default="{}"
    )
    generation_config: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default="{}"
    )
    response_format: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    change_notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_by: Mapped[str] = mapped_column(
        String(128), nullable=False, default="system", server_default="system"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )


class PromptAuditLog(Base):
    """Immutable audit trail for prompt creation, edits, publishes, and rollbacks."""

    __tablename__ = "prompt_audit_logs"
    __table_args__ = (
        Index("ix_prompt_audit_team_created", "team_id", "created_at"),
        Index("ix_prompt_audit_prompt_created", "prompt_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    prompt_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("prompts.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("prompt_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    details: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class EvaluationDataset(Base):
    """Team-isolated versioned dataset containing repeatable evaluation cases."""

    __tablename__ = "evaluation_datasets"
    __table_args__ = (Index("ix_eval_datasets_team_created", "team_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    dataset_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_by: Mapped[str] = mapped_column(
        String(128), nullable=False, default="system", server_default="system"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class EvaluationCase(Base):
    """Single repeatable test case inside an evaluation dataset."""

    __tablename__ = "evaluation_cases"
    __table_args__ = (
        UniqueConstraint("dataset_id", "case_number", name="uq_eval_cases_dataset_num"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    case_number: Mapped[int] = mapped_column(Integer, nullable=False)
    input_data: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    expected_output: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    evaluation_config: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default="{}"
    )
    metadata_json: Mapped[str] = mapped_column(
        "metadata", Text, nullable=False, default="{}", server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EvaluationRun(Base):
    """Tracks an asynchronous evaluation job executing through the central gateway."""

    __tablename__ = "evaluation_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_eval_runs_status",
        ),
        Index("ix_eval_runs_team_created", "team_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_datasets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    dataset_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    dataset_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    run_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=EvaluationRunStatus.QUEUED.value,
        server_default=EvaluationRunStatus.QUEUED.value,
        index=True,
    )
    configuration: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    spending_limit_inr: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 6), nullable=True, default=None
    )
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_percentage: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    total_cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(18, 6), nullable=False, default=Decimal("0"), server_default="0"
    )
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    metrics_summary: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default="{}"
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(
        String(128), nullable=False, default="system", server_default="system"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EvaluationResult(Base):
    """Per-(case, prompt_version, model) result measured via real gateway execution."""

    __tablename__ = "evaluation_results"
    __table_args__ = (
        CheckConstraint(
            "status IN ('success', 'failed', 'cancelled', 'budget_exceeded')",
            name="ck_eval_results_status",
        ),
        Index("ix_eval_results_run_id", "run_id"),
        Index("ix_eval_results_prompt_version", "prompt_id", "prompt_version_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_cases.id", ondelete="SET NULL"),
        nullable=True,
    )
    case_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    prompt_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    prompt_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requested_model: Mapped[str] = mapped_column(String(128), nullable=False)
    actual_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actual_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    generated_output: Mapped[str] = mapped_column(Text, nullable=False, default="")
    scores: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_cost_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="success")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EvaluationComparison(Base):
    """Saved comparison snapshot across evaluation runs/prompt versions/models."""

    __tablename__ = "evaluation_comparisons"
    __table_args__ = (Index("ix_eval_comparisons_team_created", "team_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    run_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    weights: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_by: Mapped[str] = mapped_column(
        String(128), nullable=False, default="system", server_default="system"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# ---------------------------------------------------------------------------
# Phase 6: Observability & Distributed Tracing
# ---------------------------------------------------------------------------


class RequestTrace(Base):
    """Persistent request-level trace ingested asynchronously from Redis Streams.

    Never stores raw API keys, auth tokens, original PII, or prompt contents.
    """

    __tablename__ = "request_traces"
    __table_args__ = (
        CheckConstraint(
            "status IN ('success', 'error', 'blocked', 'rate_limited', 'budget_exceeded', 'timeout', 'cancelled')",
            name="ck_request_traces_status",
        ),
        Index("ix_request_traces_team_created", "team_id", "created_at"),
        Index("ix_request_traces_provider_created", "actual_provider", "created_at"),
        Index("ix_request_traces_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("api_keys.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    request_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="chat_completion", server_default="chat_completion"
    )
    requested_model: Mapped[str] = mapped_column(String(128), nullable=False)
    actual_provider: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    actual_model: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    routing_strategy: Mapped[str | None] = mapped_column(String(32), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    usage_is_estimated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    time_to_first_token_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    cache_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="BYPASS", server_default="BYPASS"
    )
    cache_hit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    cache_similarity: Mapped[float | None] = mapped_column(Float, nullable=True)
    fallback: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    retry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    provider_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    guardrail_actions: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    http_status_code: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    evaluation_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )


class TraceProviderAttempt(Base):
    """Per-attempt observability timeline row associated with a RequestTrace."""

    __tablename__ = "trace_provider_attempts"
    __table_args__ = (
        UniqueConstraint("trace_row_id", "attempt_number", name="uq_trace_attempt_row_num"),
        Index("ix_trace_provider_attempts_req", "request_id"),
        Index("ix_trace_provider_attempts_provider", "provider", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    trace_row_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("request_traces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    routing_strategy: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="success")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fallback_triggered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    retry_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    chaos_triggered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# ---------------------------------------------------------------------------
# Phase 7: Refund Resolution Agent (M8) Mock Orders Database
# ---------------------------------------------------------------------------


class OrderStatus(StrEnum):
    PENDING = "pending"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class RefundStatus(StrEnum):
    NONE = "none"
    PROCESSING = "processing"
    REFUNDED = "refunded"
    REJECTED = "rejected"


class Order(Base):
    """Mock e-commerce order used by the Phase 7 Refund Resolution Agent."""

    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'shipped', 'delivered', 'cancelled')",
            name="ck_orders_status",
        ),
        CheckConstraint(
            "refund_status IN ('none', 'processing', 'refunded', 'rejected')",
            name="ck_orders_refund_status",
        ),
        CheckConstraint("amount >= 0", name="ck_orders_amount_nonneg"),
        CheckConstraint(
            "refund_amount IS NULL OR refund_amount >= 0",
            name="ck_orders_refund_amount_nonneg",
        ),
        Index("ix_orders_status_refund", "status", "refund_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=new_uuid
    )
    order_id: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, index=True
    )
    customer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    customer_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(10), nullable=False, default="INR", server_default="INR"
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=OrderStatus.PENDING.value,
        server_default=OrderStatus.PENDING.value,
    )
    return_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    purchase_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    delivery_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    refund_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=RefundStatus.NONE.value,
        server_default=RefundStatus.NONE.value,
    )
    refund_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ABExperiment(Base):
    """Per-team A/B routing experiment comparing two provider/model variants online."""

    __tablename__ = "ab_experiments"
    __table_args__ = (
        CheckConstraint(
            "traffic_split_percent >= 0 AND traffic_split_percent <= 100",
            name="ck_ab_split_range",
        ),
        CheckConstraint(
            "status IN ('active', 'paused', 'completed')",
            name="ck_ab_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    variant_a_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    variant_a_model: Mapped[str] = mapped_column(String(128), nullable=False)
    variant_b_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    variant_b_model: Mapped[str] = mapped_column(String(128), nullable=False)
    traffic_split_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active", index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ABExperimentResult(Base):
    """Per-request online metric observation recorded for an A/B experiment variant."""

    __tablename__ = "ab_experiment_results"
    __table_args__ = (
        CheckConstraint("variant IN ('A', 'B')", name="ck_ab_result_variant"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ab_experiments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    variant: Mapped[str] = mapped_column(String(1), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    latency_ms: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0.0)
    ttft_ms: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
