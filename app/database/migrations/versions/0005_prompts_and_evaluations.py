"""Add Phase 5 Prompt Registry (M6) and Evaluation Engine tables.

Revision ID: 0005_prompts_and_evaluations
Revises: 0004_cache_and_guardrails
Create Date: 2026-12-26 10:50:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_prompts_and_evaluations"
down_revision: str | None = "0004_cache_and_guardrails"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    # Optional role column on api_keys for publish/rollback/delete authorization.
    op.add_column(
        "api_keys",
        sa.Column("role", sa.String(length=20), server_default="admin", nullable=False),
    )

    # Tagging columns on usage_records to isolate evaluation & prompt usage from production.
    op.add_column(
        "usage_records",
        sa.Column("usage_source", sa.String(length=32), server_default="production", nullable=False),
    )
    op.add_column(
        "usage_records",
        sa.Column("evaluation_run_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "usage_records",
        sa.Column("prompt_version_id", sa.Uuid(as_uuid=True), nullable=True),
    )
    op.create_index("ix_usage_records_usage_source", "usage_records", ["usage_source"])
    op.create_index("ix_usage_records_evaluation_run_id", "usage_records", ["evaluation_run_id"])

    # Prompts
    op.create_table(
        "prompts",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("category", sa.String(length=64), server_default="custom", nullable=False),
        sa.Column("tags", sa.Text(), server_default="[]", nullable=False),
        sa.Column("active_version_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_by", sa.String(length=128), server_default="system", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("team_id", "slug", name="uq_prompts_team_slug"),
    )
    op.create_index("ix_prompts_team_id", "prompts", ["team_id"])
    op.create_index("ix_prompts_slug", "prompts", ["slug"])
    op.create_index("ix_prompts_team_category", "prompts", ["team_id", "category"])

    # Prompt versions
    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("prompt_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("messages", sa.Text(), nullable=False),
        sa.Column("variable_schema", sa.Text(), server_default="[]", nullable=False),
        sa.Column("model_preferences", sa.Text(), server_default="{}", nullable=False),
        sa.Column("generation_config", sa.Text(), server_default="{}", nullable=False),
        sa.Column("response_format", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("change_notes", sa.Text(), server_default="", nullable=False),
        sa.Column("created_by", sa.String(length=128), server_default="system", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_prompt_versions_status",
        ),
        sa.ForeignKeyConstraint(["prompt_id"], ["prompts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("prompt_id", "version_number", name="uq_prompt_versions_prompt_num"),
    )
    op.create_index("ix_prompt_versions_prompt_id", "prompt_versions", ["prompt_id"])
    op.create_index("ix_prompt_versions_prompt_status", "prompt_versions", ["prompt_id", "status"])

    if is_postgres:
        op.create_foreign_key(
            "fk_prompts_active_version_id",
            "prompts",
            "prompt_versions",
            ["active_version_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Prompt audit logs
    op.create_table(
        "prompt_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("prompt_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("version_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("details", sa.Text(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["prompt_id"], ["prompts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["prompt_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_prompt_audit_logs_team_id", "prompt_audit_logs", ["team_id"])
    op.create_index("ix_prompt_audit_logs_action", "prompt_audit_logs", ["action"])
    op.create_index("ix_prompt_audit_logs_created_at", "prompt_audit_logs", ["created_at"])
    op.create_index("ix_prompt_audit_team_created", "prompt_audit_logs", ["team_id", "created_at"])
    op.create_index("ix_prompt_audit_prompt_created", "prompt_audit_logs", ["prompt_id", "created_at"])

    # Evaluation datasets
    op.create_table(
        "evaluation_datasets",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("dataset_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_by", sa.String(length=128), server_default="system", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evaluation_datasets_team_id", "evaluation_datasets", ["team_id"])
    op.create_index("ix_eval_datasets_team_created", "evaluation_datasets", ["team_id", "created_at"])

    # Evaluation cases
    op.create_table(
        "evaluation_cases",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dataset_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("case_number", sa.Integer(), nullable=False),
        sa.Column("input_data", sa.Text(), nullable=False),
        sa.Column("expected_output", sa.Text(), nullable=True),
        sa.Column("evaluation_config", sa.Text(), server_default="{}", nullable=False),
        sa.Column("metadata", sa.Text(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["evaluation_datasets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id", "case_number", name="uq_eval_cases_dataset_num"),
    )
    op.create_index("ix_evaluation_cases_dataset_id", "evaluation_cases", ["dataset_id"])

    # Evaluation runs
    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dataset_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("dataset_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("dataset_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("run_name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="queued", nullable=False),
        sa.Column("configuration", sa.Text(), nullable=False),
        sa.Column("spending_limit_inr", sa.Numeric(18, 6), nullable=True),
        sa.Column("total_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("completed_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("progress_percentage", sa.Numeric(5, 2), server_default="0.00", nullable=False),
        sa.Column("total_cost_inr", sa.Numeric(18, 6), server_default="0", nullable=False),
        sa.Column("total_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("metrics_summary", sa.Text(), server_default="{}", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=128), server_default="system", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_eval_runs_status",
        ),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dataset_id"], ["evaluation_datasets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evaluation_runs_team_id", "evaluation_runs", ["team_id"])
    op.create_index("ix_evaluation_runs_dataset_id", "evaluation_runs", ["dataset_id"])
    op.create_index("ix_evaluation_runs_status", "evaluation_runs", ["status"])
    op.create_index("ix_eval_runs_team_created", "evaluation_runs", ["team_id", "created_at"])

    # Evaluation results
    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("case_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("case_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("prompt_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("prompt_version_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("prompt_version_number", sa.Integer(), nullable=True),
        sa.Column("requested_model", sa.String(length=128), nullable=False),
        sa.Column("actual_provider", sa.String(length=64), nullable=True),
        sa.Column("actual_model", sa.String(length=128), nullable=True),
        sa.Column("generated_output", sa.Text(), server_default="", nullable=False),
        sa.Column("scores", sa.Text(), server_default="{}", nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("actual_cost_inr", sa.Numeric(18, 6), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="success", nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('success', 'failed', 'cancelled', 'budget_exceeded')",
            name="ck_eval_results_status",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["evaluation_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["case_id"], ["evaluation_cases.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_results_run_id", "evaluation_results", ["run_id"])
    op.create_index("ix_eval_results_prompt_version", "evaluation_results", ["prompt_id", "prompt_version_id"])

    # Evaluation comparisons
    op.create_table(
        "evaluation_comparisons",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("team_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("run_ids", sa.Text(), nullable=False),
        sa.Column("weights", sa.Text(), server_default="{}", nullable=False),
        sa.Column("summary", sa.Text(), server_default="{}", nullable=False),
        sa.Column("created_by", sa.String(length=128), server_default="system", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evaluation_comparisons_team_id", "evaluation_comparisons", ["team_id"])
    op.create_index("ix_eval_comparisons_team_created", "evaluation_comparisons", ["team_id", "created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    op.drop_index("ix_eval_comparisons_team_created", table_name="evaluation_comparisons")
    op.drop_index("ix_evaluation_comparisons_team_id", table_name="evaluation_comparisons")
    op.drop_table("evaluation_comparisons")

    op.drop_index("ix_eval_results_prompt_version", table_name="evaluation_results")
    op.drop_index("ix_eval_results_run_id", table_name="evaluation_results")
    op.drop_table("evaluation_results")

    op.drop_index("ix_eval_runs_team_created", table_name="evaluation_runs")
    op.drop_index("ix_evaluation_runs_status", table_name="evaluation_runs")
    op.drop_index("ix_evaluation_runs_dataset_id", table_name="evaluation_runs")
    op.drop_index("ix_evaluation_runs_team_id", table_name="evaluation_runs")
    op.drop_table("evaluation_runs")

    op.drop_index("ix_evaluation_cases_dataset_id", table_name="evaluation_cases")
    op.drop_table("evaluation_cases")

    op.drop_index("ix_eval_datasets_team_created", table_name="evaluation_datasets")
    op.drop_index("ix_evaluation_datasets_team_id", table_name="evaluation_datasets")
    op.drop_table("evaluation_datasets")

    op.drop_index("ix_prompt_audit_prompt_created", table_name="prompt_audit_logs")
    op.drop_index("ix_prompt_audit_team_created", table_name="prompt_audit_logs")
    op.drop_index("ix_prompt_audit_logs_created_at", table_name="prompt_audit_logs")
    op.drop_index("ix_prompt_audit_logs_action", table_name="prompt_audit_logs")
    op.drop_index("ix_prompt_audit_logs_team_id", table_name="prompt_audit_logs")
    op.drop_table("prompt_audit_logs")

    if is_postgres:
        op.drop_constraint("fk_prompts_active_version_id", "prompts", type_="foreignkey")

    op.drop_index("ix_prompt_versions_prompt_status", table_name="prompt_versions")
    op.drop_index("ix_prompt_versions_prompt_id", table_name="prompt_versions")
    op.drop_table("prompt_versions")

    op.drop_index("ix_prompts_team_category", table_name="prompts")
    op.drop_index("ix_prompts_slug", table_name="prompts")
    op.drop_index("ix_prompts_team_id", table_name="prompts")
    op.drop_table("prompts")

    op.drop_index("ix_usage_records_evaluation_run_id", table_name="usage_records")
    op.drop_index("ix_usage_records_usage_source", table_name="usage_records")
    op.drop_column("usage_records", "prompt_version_id")
    op.drop_column("usage_records", "evaluation_run_id")
    op.drop_column("usage_records", "usage_source")
    op.drop_column("api_keys", "role")
