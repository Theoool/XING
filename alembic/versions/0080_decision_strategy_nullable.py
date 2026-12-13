"""Allow topic rejection decisions without an active strategy.

Revision ID: 0080_decision_strategy_nullable
Revises: 0079_model_connections
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0080_decision_strategy_nullable"
down_revision: str | None = "0079_model_connections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "decisions",
        "strategy_version_id",
        existing_type=sa.Uuid(),
        nullable=True,
        existing_nullable=False,
    )
    op.execute(
        "COMMENT ON COLUMN decisions.strategy_version_id IS "
        "'Strategy version this decision is based on; null when rejecting without an active strategy.'"
    )


def downgrade() -> None:
    op.alter_column(
        "decisions",
        "strategy_version_id",
        existing_type=sa.Uuid(),
        nullable=False,
        existing_nullable=True,
    )
    op.execute(
        "COMMENT ON COLUMN decisions.strategy_version_id IS "
        "'Exact strategy version this decision was made against.'"
    )
