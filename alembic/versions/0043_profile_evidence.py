"""Profile field evidence and opinion-analysis snapshots."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0043_profile_evidence"
down_revision: str | None = "0042_rss_collector"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE ip_profiles "
        "ADD COLUMN evidence jsonb NOT NULL DEFAULT '{}'::jsonb, "
        "ADD COLUMN evidence_gaps jsonb NOT NULL DEFAULT '[]'::jsonb"
    )
    op.execute(
        "ALTER TABLE ip_profile_versions "
        "ADD COLUMN evidence jsonb NOT NULL DEFAULT '{}'::jsonb, "
        "ADD COLUMN evidence_gaps jsonb NOT NULL DEFAULT '[]'::jsonb"
    )
    op.execute(
        """
        CREATE TABLE ip_insight_snapshots (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL
                         REFERENCES workspaces(id) ON DELETE CASCADE,
            kind         text NOT NULL,
            data         jsonb NOT NULL,
            skill_run_id uuid REFERENCES skill_runs(id) ON DELETE SET NULL,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ip_insight_snapshots_kind_check
                CHECK (kind IN ('OPINION_MAP'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_ip_insight_snapshots_workspace "
        "ON ip_insight_snapshots (workspace_id, kind, created_at DESC)"
    )
    op.execute("ALTER TABLE ip_insight_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY ip_insight_snapshots_workspace_policy
        ON ip_insight_snapshots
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
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT ON ip_insight_snapshots TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT ON ip_insight_snapshots TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ip_insight_snapshots")
    op.execute(
        "ALTER TABLE ip_profile_versions "
        "DROP COLUMN IF EXISTS evidence, DROP COLUMN IF EXISTS evidence_gaps"
    )
    op.execute(
        "ALTER TABLE ip_profiles "
        "DROP COLUMN IF EXISTS evidence, DROP COLUMN IF EXISTS evidence_gaps"
    )
