"""Append-only activity ledger."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0052_activity_events"
down_revision: str | None = "0051_agent_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE activity_events (
            id            uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            actor_id      uuid REFERENCES users(id) ON DELETE SET NULL,
            source        text NOT NULL,
            event_type    text NOT NULL,
            importance    smallint NOT NULL,
            occurred_at   timestamptz NOT NULL DEFAULT now(),
            entity_type   text,
            entity_id     uuid,
            task_id       uuid,
            agent_run_id  uuid,
            payload       jsonb NOT NULL DEFAULT '{}'::jsonb,
            dedupe_key    text NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT activity_events_importance_check
                CHECK (importance BETWEEN 1 AND 5),
            CONSTRAINT activity_events_dedupe_key
                UNIQUE (workspace_id, dedupe_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX activity_events_timeline "
        "ON activity_events (workspace_id, occurred_at DESC)"
    )
    op.execute(
        "CREATE INDEX activity_events_user_timeline "
        "ON activity_events (workspace_id, actor_id, occurred_at DESC)"
    )
    op.execute(
        "CREATE INDEX activity_events_source_timeline "
        "ON activity_events (workspace_id, source, occurred_at DESC)"
    )

    op.execute(
        "COMMENT ON TABLE activity_events IS "
        "'Append-only ledger of user-visible actions and task outcomes.'"
    )

    op.execute("ALTER TABLE activity_events ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY activity_events_workspace_policy
        ON activity_events
        FOR ALL
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS activity_events")
