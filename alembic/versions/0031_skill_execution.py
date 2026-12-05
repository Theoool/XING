"""S3.0: Skill execution and Tool call audit tables.

These are append-style execution ledgers. A SkillRun belongs to one AgentRun;
a ToolCall belongs to one SkillRun. The application role reads them for the
audit endpoint, while only the worker writes them.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0031_skill_execution"
down_revision: str | None = "0030_capability_registry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE skill_runs (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            run_id          uuid NOT NULL REFERENCES agent_runs(id) ON DELETE RESTRICT,
            task_id         uuid NULL REFERENCES tasks(id) ON DELETE SET NULL,
            skill_id        uuid NOT NULL REFERENCES skills(id) ON DELETE RESTRICT,
            skill_version   integer NOT NULL,
            status          text NOT NULL DEFAULT 'RUNNING',
            input           jsonb NOT NULL,
            output          jsonb NULL,
            error           jsonb NULL,
            step_count      integer NOT NULL DEFAULT 0,
            cost            numeric(18,8) NOT NULL DEFAULT 0,
            started_at      timestamptz NOT NULL DEFAULT now(),
            completed_at    timestamptz NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT skill_runs_status_check
                CHECK (status IN ('RUNNING','SUCCEEDED','FAILED','SKIPPED')),
            CONSTRAINT skill_runs_version_check CHECK (skill_version > 0),
            CONSTRAINT skill_runs_step_count_check CHECK (step_count >= 0),
            CONSTRAINT skill_runs_cost_check CHECK (cost >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_skill_runs_workspace_created "
        "ON skill_runs (workspace_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_skill_runs_skill "
        "ON skill_runs (skill_id, skill_version, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_skill_runs_status "
        "ON skill_runs (workspace_id, status, created_at DESC)"
    )

    op.execute(
        """
        CREATE TABLE tool_calls (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            run_id          uuid NOT NULL REFERENCES agent_runs(id) ON DELETE RESTRICT,
            skill_run_id    uuid NOT NULL REFERENCES skill_runs(id) ON DELETE CASCADE,
            tool_id         uuid NOT NULL REFERENCES tools(id) ON DELETE RESTRICT,
            tool_version    integer NOT NULL,
            status          text NOT NULL DEFAULT 'RUNNING',
            input           jsonb NOT NULL,
            output          jsonb NULL,
            error           jsonb NULL,
            latency_ms      integer NOT NULL DEFAULT 0,
            cost            numeric(18,8) NOT NULL DEFAULT 0,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT tool_calls_status_check
                CHECK (status IN ('RUNNING','SUCCEEDED','FAILED')),
            CONSTRAINT tool_calls_version_check CHECK (tool_version > 0),
            CONSTRAINT tool_calls_latency_check CHECK (latency_ms >= 0),
            CONSTRAINT tool_calls_cost_check CHECK (cost >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_tool_calls_skill_run "
        "ON tool_calls (skill_run_id, created_at ASC)"
    )
    op.execute(
        "CREATE INDEX idx_tool_calls_run "
        "ON tool_calls (run_id, created_at ASC)"
    )

    for table, policy in (
        ("skill_runs", "skill_runs_workspace_policy"),
        ("tool_calls", "tool_calls_workspace_policy"),
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {policy} ON {table}
            FOR SELECT
            USING (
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
                GRANT SELECT ON skill_runs, tool_calls TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE ON skill_runs, tool_calls TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tool_calls")
    op.execute("DROP TABLE IF EXISTS skill_runs")
