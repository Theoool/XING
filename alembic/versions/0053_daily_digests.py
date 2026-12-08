"""Per-user daily digests."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0053_daily_digests"
down_revision: str | None = "0052_activity_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE daily_digests (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            digest_date     date NOT NULL,
            timezone        text NOT NULL DEFAULT 'Asia/Shanghai',
            summary_md      text NOT NULL,
            highlights      jsonb NOT NULL DEFAULT '[]'::jsonb,
            open_loops      jsonb NOT NULL DEFAULT '[]'::jsonb,
            event_count     integer NOT NULL DEFAULT 0,
            first_event_id  uuid,
            last_event_id   uuid,
            model           text,
            cost            numeric(18,8) NOT NULL DEFAULT 0,
            status          text NOT NULL DEFAULT 'READY',
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT daily_digests_day_key UNIQUE (workspace_id, user_id, digest_date),
            CONSTRAINT daily_digests_status_check
                CHECK (status IN ('BUILDING','READY','FAILED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX daily_digests_user_timeline "
        "ON daily_digests (workspace_id, user_id, digest_date DESC)"
    )
    op.execute(
        "COMMENT ON TABLE daily_digests IS "
        "'Per-user daily digest derived from activity_events.'"
    )
    op.execute("ALTER TABLE daily_digests ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY daily_digests_workspace_policy
        ON daily_digests
        FOR ALL
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
            AND (
                user_id = app.current_user_id()
                OR EXISTS (
                    SELECT 1 FROM workspace_members wm
                    WHERE wm.workspace_id = daily_digests.workspace_id
                      AND wm.user_id = app.current_user_id()
                      AND wm.role IN ('OWNER','ADMIN')
                )
            )
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS daily_digests")
