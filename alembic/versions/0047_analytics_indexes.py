"""Indexes for workspace quality/cost dashboards."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0047_analytics_indexes"
down_revision: str | None = "0046_insight_skills"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX idx_asset_events_workspace_type_created "
        "ON asset_events (workspace_id, event_type, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_creative_feedback_workspace_action_created "
        "ON creative_feedback (workspace_id, action, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_query_records_workspace_outcome_created "
        "ON query_records (workspace_id, outcome, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_contents_workspace_status_updated "
        "ON contents (workspace_id, status, updated_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_contents_workspace_status_updated")
    op.execute("DROP INDEX IF EXISTS idx_query_records_workspace_outcome_created")
    op.execute("DROP INDEX IF EXISTS idx_creative_feedback_workspace_action_created")
    op.execute("DROP INDEX IF EXISTS idx_asset_events_workspace_type_created")
