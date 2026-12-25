from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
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
