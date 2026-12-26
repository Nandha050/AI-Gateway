"""Add Phase 6 observability request_traces and trace_provider_attempts tables.

Revision ID: 0006_observability_traces
Revises: 0005_prompts_and_evaluations
Create Date: 2026-12-26 21:25:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_observability_traces"
down_revision: str | None = "0005_prompts_and_evaluations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "request_traces",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("api_key_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("request_type", sa.String(length=32), server_default="chat_completion", nullable=False),
        sa.Column("requested_model", sa.String(length=128), nullable=False),
        sa.Column("actual_provider", sa.String(length=64), nullable=True),
        sa.Column("actual_model", sa.String(length=128), nullable=True),
        sa.Column("routing_strategy", sa.String(length=32), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_inr", sa.Numeric(18, 6), nullable=True),
        sa.Column("usage_is_estimated", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("time_to_first_token_ms", sa.Float(), nullable=True),
        sa.Column("cache_status", sa.String(length=16), server_default="BYPASS", nullable=False),
        sa.Column("cache_hit", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("cache_similarity", sa.Float(), nullable=True),
        sa.Column("fallback", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("provider_attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("guardrail_actions", sa.Text(), server_default="[]", nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("http_status_code", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column("prompt_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("prompt_version_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("evaluation_run_id", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('success', 'error', 'blocked', 'rate_limited', 'budget_exceeded', 'timeout', 'cancelled')",
            name="ck_request_traces_status",
        ),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["api_key_id"], ["api_keys.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_request_traces_event_id"),
    )
    op.create_index("ix_request_traces_event_id", "request_traces", ["event_id"], unique=True)
    op.create_index("ix_request_traces_request_id", "request_traces", ["request_id"])
    op.create_index("ix_request_traces_trace_id", "request_traces", ["trace_id"])
    op.create_index("ix_request_traces_team_id", "request_traces", ["team_id"])
    op.create_index("ix_request_traces_api_key_id", "request_traces", ["api_key_id"])
    op.create_index("ix_request_traces_actual_provider", "request_traces", ["actual_provider"])
    op.create_index("ix_request_traces_actual_model", "request_traces", ["actual_model"])
    op.create_index("ix_request_traces_status", "request_traces", ["status"])
    op.create_index("ix_request_traces_evaluation_run_id", "request_traces", ["evaluation_run_id"])
    op.create_index("ix_request_traces_created_at", "request_traces", ["created_at"])
    op.create_index("ix_request_traces_team_created", "request_traces", ["team_id", "created_at"])
    op.create_index("ix_request_traces_provider_created", "request_traces", ["actual_provider", "created_at"])
    op.create_index("ix_request_traces_status_created", "request_traces", ["status", "created_at"])

    op.create_table(
        "trace_provider_attempts",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("trace_row_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("attempt_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("routing_strategy", sa.String(length=32), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_inr", sa.Numeric(18, 6), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="success", nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("fallback_triggered", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("retry_number", sa.Integer(), server_default="0", nullable=False),
        sa.Column("chaos_triggered", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["trace_row_id"], ["request_traces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("trace_row_id", "attempt_number", name="uq_trace_attempt_row_num"),
    )
    op.create_index("ix_trace_provider_attempts_trace_row_id", "trace_provider_attempts", ["trace_row_id"])
    op.create_index("ix_trace_provider_attempts_req", "trace_provider_attempts", ["request_id"])
    op.create_index("ix_trace_provider_attempts_provider", "trace_provider_attempts", ["provider", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_trace_provider_attempts_provider", table_name="trace_provider_attempts")
    op.drop_index("ix_trace_provider_attempts_req", table_name="trace_provider_attempts")
    op.drop_index("ix_trace_provider_attempts_trace_row_id", table_name="trace_provider_attempts")
    op.drop_table("trace_provider_attempts")

    op.drop_index("ix_request_traces_status_created", table_name="request_traces")
    op.drop_index("ix_request_traces_provider_created", table_name="request_traces")
    op.drop_index("ix_request_traces_team_created", table_name="request_traces")
    op.drop_index("ix_request_traces_created_at", table_name="request_traces")
    op.drop_index("ix_request_traces_evaluation_run_id", table_name="request_traces")
    op.drop_index("ix_request_traces_status", table_name="request_traces")
    op.drop_index("ix_request_traces_actual_model", table_name="request_traces")
    op.drop_index("ix_request_traces_actual_provider", table_name="request_traces")
    op.drop_index("ix_request_traces_api_key_id", table_name="request_traces")
    op.drop_index("ix_request_traces_team_id", table_name="request_traces")
    op.drop_index("ix_request_traces_trace_id", table_name="request_traces")
    op.drop_index("ix_request_traces_request_id", table_name="request_traces")
    op.drop_index("ix_request_traces_event_id", table_name="request_traces")
    op.drop_table("request_traces")
