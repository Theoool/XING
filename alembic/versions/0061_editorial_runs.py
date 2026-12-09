"""editorial_runs：一篇作品的流程状态。

执行仍走 tasks；这张表只记录「走到哪一步、下一句建议是什么」。
``stage`` 由服务层推导后写回，handler 不直接改。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0061_editorial_runs"
down_revision: str | None = "0060_asset_source_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE editorial_runs (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            topic_id     uuid REFERENCES topics(id) ON DELETE SET NULL,
            content_id   uuid REFERENCES contents(id) ON DELETE SET NULL,
            origin       text NOT NULL,
            stage        text NOT NULL,
            status       text NOT NULL DEFAULT 'RUNNING',
            attempt      smallint NOT NULL DEFAULT 0,
            max_rounds   smallint NOT NULL DEFAULT 2,
            state        jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_by   uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT editorial_runs_origin_check
                CHECK (origin IN ('TOPIC','CONTENT')),
            CONSTRAINT editorial_runs_stage_check
                CHECK (stage IN ('research','draft','review','revise','human','done')),
            CONSTRAINT editorial_runs_status_check
                CHECK (status IN ('RUNNING','WAITING_HUMAN','PASSED','FAILED')),
            CONSTRAINT editorial_runs_attempt_check
                CHECK (attempt >= 0 AND attempt <= max_rounds)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_editorial_runs_active ON editorial_runs "
        "(workspace_id, updated_at DESC) "
        "WHERE status IN ('RUNNING','WAITING_HUMAN')"
    )
    op.execute(
        "CREATE INDEX idx_editorial_runs_topic ON editorial_runs (workspace_id, topic_id) "
        "WHERE topic_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX idx_editorial_runs_content ON editorial_runs (workspace_id, content_id) "
        "WHERE content_id IS NOT NULL"
    )
    op.execute(
        "COMMENT ON TABLE editorial_runs IS "
        "'Per-workflow state: which stage a piece is in and what to do next.'"
    )


    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON editorial_runs TO xing_worker';
            END IF;
        END
        $$;
        """
    )
    op.execute("ALTER TABLE editorial_runs ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY editorial_runs_workspace_policy
        ON editorial_runs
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
    op.execute("DROP TABLE IF EXISTS editorial_runs")
