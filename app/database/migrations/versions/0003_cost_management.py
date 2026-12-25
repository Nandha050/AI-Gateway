"""Add Phase 3 cost management tables and api_keys.rpm_limit.

Revision ID: 0003_cost_management
Revises: 0002_team_routing_policy
Create Date: 2026-12-25 16:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_cost_management"
down_revision: str | None = "0002_team_routing_policy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("api_keys", sa.Column("rpm_limit", sa.Integer(), nullable=True))

    op.create_table(
        "model_pricing",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("input_price_per_1m", sa.Numeric(18, 6), nullable=False),
        sa.Column("output_price_per_1m", sa.Numeric(18, 6), nullable=False),
        sa.Column("currency", sa.String(length=10), server_default="USD", nullable=False),
        sa.Column("pricing_version", sa.String(length=64), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_model_pricing_provider_model_version",
        "model_pricing",
        ["provider", "model", "pricing_version"],
        unique=True,
    )
    op.create_index(
        "ix_model_pricing_active",
        "model_pricing",
        ["provider", "model", "is_active"],
        unique=False,
    )

    op.create_table(
        "team_budgets",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("budget_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.String(length=10), server_default="INR", nullable=False),
        sa.Column("budget_period", sa.String(length=20), server_default="monthly", nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("spent_amount", sa.Numeric(18, 6), server_default="0", nullable=False),
        sa.Column("reserved_amount", sa.Numeric(18, 6), server_default="0", nullable=False),
        sa.Column("alert_threshold", sa.String(length=64), server_default="50,80,90,100", nullable=False),
        sa.Column("hard_limit_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("budget_period IN ('daily', 'monthly', 'custom')", name="ck_team_budgets_period"),
        sa.CheckConstraint("budget_amount >= 0", name="ck_team_budgets_amount_nonneg"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_team_budgets_team_id", "team_budgets", ["team_id"], unique=False)
    op.create_index("ix_team_budgets_team_active", "team_budgets", ["team_id", "is_active"], unique=False)

    op.create_table(
        "budget_reservations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("budget_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("reserved_inr", sa.Numeric(18, 6), nullable=False),
        sa.Column("actual_inr", sa.Numeric(18, 6), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="reserved", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('reserved', 'reconciled', 'released', 'expired')", name="ck_budget_reservations_status"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["budget_id"], ["team_budgets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_budget_reservations_team_id", "budget_reservations", ["team_id"], unique=False)
    op.create_index("ix_budget_reservations_budget_id", "budget_reservations", ["budget_id"], unique=False)
    op.create_index("ix_budget_reservations_request_id", "budget_reservations", ["request_id"], unique=True)
    op.create_index("ix_budget_reservations_status_expires", "budget_reservations", ["status", "expires_at"], unique=False)

    op.create_table(
        "budget_alerts",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("budget_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("threshold_percent", sa.Integer(), nullable=False),
        sa.Column("consumed_percent", sa.Numeric(7, 2), nullable=False),
        sa.Column("spent_inr", sa.Numeric(18, 6), nullable=False),
        sa.Column("budget_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["budget_id"], ["team_budgets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_budget_alerts_team_id", "budget_alerts", ["team_id"], unique=False)
    op.create_index("ix_budget_alerts_budget_id", "budget_alerts", ["budget_id"], unique=False)
    op.create_index("ix_budget_alerts_budget_threshold", "budget_alerts", ["budget_id", "threshold_percent"], unique=True)

    op.create_table(
        "usage_records",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("api_key_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("input_cost", sa.Numeric(18, 8), nullable=False),
        sa.Column("output_cost", sa.Numeric(18, 8), nullable=False),
        sa.Column("total_cost", sa.Numeric(18, 8), nullable=False),
        sa.Column("currency", sa.String(length=10), nullable=False),
        sa.Column("cost_inr", sa.Numeric(18, 6), nullable=False),
        sa.Column("exchange_rate", sa.Numeric(18, 6), nullable=False),
        sa.Column("pricing_version", sa.String(length=64), nullable=False),
        sa.Column("usage_is_estimated", sa.Boolean(), nullable=False),
        sa.Column("cost_is_estimated", sa.Boolean(), nullable=False),
        sa.Column("request_status", sa.String(length=32), nullable=False),
        sa.Column("is_streaming", sa.Boolean(), nullable=False),
        sa.Column("provider_attempts", sa.Integer(), nullable=False),
        sa.Column("fallback_used", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["api_key_id"], ["api_keys.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_usage_records_request_id", "usage_records", ["request_id"], unique=True)
    op.create_index("ix_usage_records_team_id", "usage_records", ["team_id"], unique=False)
    op.create_index("ix_usage_records_api_key_id", "usage_records", ["api_key_id"], unique=False)
    op.create_index("ix_usage_records_provider", "usage_records", ["provider"], unique=False)
    op.create_index("ix_usage_records_model", "usage_records", ["model"], unique=False)
    op.create_index("ix_usage_records_request_status", "usage_records", ["request_status"], unique=False)
    op.create_index("ix_usage_records_created_at", "usage_records", ["created_at"], unique=False)
    op.create_index("ix_usage_records_team_created", "usage_records", ["team_id", "created_at"], unique=False)
    op.create_index("ix_usage_records_team_provider_model", "usage_records", ["team_id", "provider", "model"], unique=False)

    op.create_table(
        "provider_attempt_records",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("chaos_triggered", sa.Boolean(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_inr", sa.Numeric(18, 6), nullable=False),
        sa.Column("usage_is_estimated", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_provider_attempts_request", "provider_attempt_records", ["request_id"], unique=False)
    op.create_index("ix_provider_attempts_team_created", "provider_attempt_records", ["team_id", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_provider_attempts_team_created", table_name="provider_attempt_records")
    op.drop_index("ix_provider_attempts_request", table_name="provider_attempt_records")
    op.drop_table("provider_attempt_records")

    op.drop_index("ix_usage_records_team_provider_model", table_name="usage_records")
    op.drop_index("ix_usage_records_team_created", table_name="usage_records")
    op.drop_index("ix_usage_records_created_at", table_name="usage_records")
    op.drop_index("ix_usage_records_request_status", table_name="usage_records")
    op.drop_index("ix_usage_records_model", table_name="usage_records")
    op.drop_index("ix_usage_records_provider", table_name="usage_records")
    op.drop_index("ix_usage_records_api_key_id", table_name="usage_records")
    op.drop_index("ix_usage_records_team_id", table_name="usage_records")
    op.drop_index("ix_usage_records_request_id", table_name="usage_records")
    op.drop_table("usage_records")

    op.drop_index("ix_budget_alerts_budget_threshold", table_name="budget_alerts")
    op.drop_index("ix_budget_alerts_budget_id", table_name="budget_alerts")
    op.drop_index("ix_budget_alerts_team_id", table_name="budget_alerts")
    op.drop_table("budget_alerts")

    op.drop_index("ix_budget_reservations_status_expires", table_name="budget_reservations")
    op.drop_index("ix_budget_reservations_request_id", table_name="budget_reservations")
    op.drop_index("ix_budget_reservations_budget_id", table_name="budget_reservations")
    op.drop_index("ix_budget_reservations_team_id", table_name="budget_reservations")
    op.drop_table("budget_reservations")

    op.drop_index("ix_team_budgets_team_active", table_name="team_budgets")
    op.drop_index("ix_team_budgets_team_id", table_name="team_budgets")
    op.drop_table("team_budgets")

    op.drop_index("ix_model_pricing_active", table_name="model_pricing")
    op.drop_index("ix_model_pricing_provider_model_version", table_name="model_pricing")
    op.drop_table("model_pricing")

    op.drop_column("api_keys", "rpm_limit")
