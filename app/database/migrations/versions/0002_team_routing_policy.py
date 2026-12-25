"""Add nullable routing_policy column to teams table.

Revision ID: 0002_team_routing_policy
Revises: 0001_initial_schema
Create Date: 2026-12-25 14:20:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_team_routing_policy"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "teams",
        sa.Column("routing_policy", sa.String(length=32), nullable=True),
    )
    op.create_check_constraint(
        "ck_teams_routing_policy",
        "teams",
        "routing_policy IS NULL OR routing_policy IN ('cheapest', 'fastest', 'best_quality')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_teams_routing_policy", "teams", type_="check")
    op.drop_column("teams", "routing_policy")
