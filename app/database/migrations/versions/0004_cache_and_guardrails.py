"""Add Phase 4 semantic cache (pgvector) and AI guardrails tables.

Revision ID: 0004_cache_and_guardrails
Revises: 0003_cost_management
Create Date: 2026-12-25 19:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database.models import PgVectorType

revision: str = "0004_cache_and_guardrails"
down_revision: str | None = "0003_cost_management"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"
    if is_postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    embedding_col_type = PgVectorType(768) if is_postgres else sa.Text()

    op.create_table(
        "semantic_cache_entries",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("request_embedding", embedding_col_type, nullable=False),
        sa.Column("embedding_model", sa.String(length=128), nullable=False),
        sa.Column("embedding_version", sa.String(length=64), nullable=False),
        sa.Column("response_data", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("generation_configuration", sa.Text(), nullable=False),
        sa.Column("cached_prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("cached_completion_tokens", sa.Integer(), nullable=False),
        sa.Column("cached_total_tokens", sa.Integer(), nullable=False),
        sa.Column("original_cost_inr", sa.Numeric(18, 6), nullable=False),
        sa.Column("cache_status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("hit_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "cache_status IN ('active', 'invalidated', 'expired')",
            name="ck_semantic_cache_status",
        ),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_semantic_cache_entries_team_id", "semantic_cache_entries", ["team_id"])
    op.create_index("ix_semantic_cache_entries_request_fingerprint", "semantic_cache_entries", ["request_fingerprint"])
    op.create_index("ix_semantic_cache_entries_model", "semantic_cache_entries", ["model"])
    op.create_index("ix_semantic_cache_entries_expires_at", "semantic_cache_entries", ["expires_at"])
    op.create_index(
        "ix_semantic_cache_lookup",
        "semantic_cache_entries",
        ["team_id", "request_fingerprint", "cache_status", "expires_at"],
    )

    op.create_table(
        "cache_team_configs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("similarity_threshold", sa.Numeric(5, 4), nullable=True),
        sa.Column("ttl_seconds", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cache_team_configs_team_id", "cache_team_configs", ["team_id"], unique=True)

    op.create_table(
        "cache_analytics_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("cache_entry_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("event_type", sa.String(length=20), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("similarity", sa.Numeric(6, 4), nullable=True),
        sa.Column("estimated_cost_avoided_inr", sa.Numeric(18, 6), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["cache_entry_id"], ["semantic_cache_entries.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cache_analytics_events_team_id", "cache_analytics_events", ["team_id"])
    op.create_index("ix_cache_analytics_events_request_id", "cache_analytics_events", ["request_id"])
    op.create_index("ix_cache_analytics_events_event_type", "cache_analytics_events", ["event_type"])
    op.create_index("ix_cache_analytics_events_created_at", "cache_analytics_events", ["created_at"])
    op.create_index("ix_cache_events_team_created", "cache_analytics_events", ["team_id", "created_at"])

    op.create_table(
        "guardrail_policies",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("pii_detection_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("pii_action", sa.String(length=20), server_default="redact", nullable=False),
        sa.Column("blocked_topics", sa.Text(), server_default="[]", nullable=False),
        sa.Column("topic_filter_action", sa.String(length=20), server_default="block", nullable=False),
        sa.Column("input_validation_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("output_validation_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("json_repair_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("max_repair_attempts", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("pii_action IN ('redact', 'block')", name="ck_guardrail_pii_action"),
        sa.CheckConstraint("topic_filter_action IN ('block', 'log_only')", name="ck_guardrail_topic_action"),
        sa.CheckConstraint("max_repair_attempts >= 0 AND max_repair_attempts <= 1", name="ck_guardrail_max_repair"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_guardrail_policies_team_id", "guardrail_policies", ["team_id"], unique=True)

    op.create_table(
        "guardrail_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("guardrail_type", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("rule_identifier", sa.String(length=128), nullable=False),
        sa.Column("detection_result", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_guardrail_audit_logs_request_id", "guardrail_audit_logs", ["request_id"])
    op.create_index("ix_guardrail_audit_logs_team_id", "guardrail_audit_logs", ["team_id"])
    op.create_index("ix_guardrail_audit_logs_guardrail_type", "guardrail_audit_logs", ["guardrail_type"])
    op.create_index("ix_guardrail_audit_logs_action", "guardrail_audit_logs", ["action"])
    op.create_index("ix_guardrail_audit_logs_created_at", "guardrail_audit_logs", ["created_at"])
    op.create_index("ix_guardrail_audit_team_created", "guardrail_audit_logs", ["team_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_guardrail_audit_team_created", table_name="guardrail_audit_logs")
    op.drop_index("ix_guardrail_audit_logs_created_at", table_name="guardrail_audit_logs")
    op.drop_index("ix_guardrail_audit_logs_action", table_name="guardrail_audit_logs")
    op.drop_index("ix_guardrail_audit_logs_guardrail_type", table_name="guardrail_audit_logs")
    op.drop_index("ix_guardrail_audit_logs_team_id", table_name="guardrail_audit_logs")
    op.drop_index("ix_guardrail_audit_logs_request_id", table_name="guardrail_audit_logs")
    op.drop_table("guardrail_audit_logs")

    op.drop_index("ix_guardrail_policies_team_id", table_name="guardrail_policies")
    op.drop_table("guardrail_policies")

    op.drop_index("ix_cache_events_team_created", table_name="cache_analytics_events")
    op.drop_index("ix_cache_analytics_events_created_at", table_name="cache_analytics_events")
    op.drop_index("ix_cache_analytics_events_event_type", table_name="cache_analytics_events")
    op.drop_index("ix_cache_analytics_events_request_id", table_name="cache_analytics_events")
    op.drop_index("ix_cache_analytics_events_team_id", table_name="cache_analytics_events")
    op.drop_table("cache_analytics_events")

    op.drop_index("ix_cache_team_configs_team_id", table_name="cache_team_configs")
    op.drop_table("cache_team_configs")

    op.drop_index("ix_semantic_cache_lookup", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_expires_at", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_model", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_request_fingerprint", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_team_id", table_name="semantic_cache_entries")
    op.drop_table("semantic_cache_entries")
