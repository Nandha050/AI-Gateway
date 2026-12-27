"""Add A/B routing experiments and online metrics tables.

Revision ID: 0008_ab_routing
Revises: 0007_orders_table
Create Date: 2026-12-27 18:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_ab_routing"
down_revision: str | None = "0007_orders_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ab_experiments",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("variant_a_provider", sa.String(length=64), nullable=False),
        sa.Column("variant_a_model", sa.String(length=128), nullable=False),
        sa.Column("variant_b_provider", sa.String(length=64), nullable=False),
        sa.Column("variant_b_model", sa.String(length=128), nullable=False),
        sa.Column("traffic_split_percent", sa.Integer(), server_default="50", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "traffic_split_percent >= 0 AND traffic_split_percent <= 100",
            name="ck_ab_split_range",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'paused', 'completed')",
            name="ck_ab_status",
        ),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ab_experiments_team_id", "ab_experiments", ["team_id"])
    op.create_index("ix_ab_experiments_status", "ab_experiments", ["status"])

    op.create_table(
        "ab_experiment_results",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("experiment_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("variant", sa.String(length=1), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("latency_ms", sa.Numeric(12, 2), server_default="0", nullable=False),
        sa.Column("ttft_ms", sa.Numeric(12, 2), nullable=True),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cost_inr", sa.Numeric(18, 6), server_default="0", nullable=False),
        sa.Column("succeeded", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("variant IN ('A', 'B')", name="ck_ab_result_variant"),
        sa.ForeignKeyConstraint(["experiment_id"], ["ab_experiments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ab_experiment_results_experiment_id", "ab_experiment_results", ["experiment_id"])
    op.create_index("ix_ab_experiment_results_request_id", "ab_experiment_results", ["request_id"])
    op.create_index("ix_ab_experiment_results_variant", "ab_experiment_results", ["variant"])


def downgrade() -> None:
    op.drop_index("ix_ab_experiment_results_variant", table_name="ab_experiment_results")
    op.drop_index("ix_ab_experiment_results_request_id", table_name="ab_experiment_results")
    op.drop_index("ix_ab_experiment_results_experiment_id", table_name="ab_experiment_results")
    op.drop_table("ab_experiment_results")
    op.drop_index("ix_ab_experiments_status", table_name="ab_experiments")
    op.drop_index("ix_ab_experiments_team_id", table_name="ab_experiments")
    op.drop_table("ab_experiments")
