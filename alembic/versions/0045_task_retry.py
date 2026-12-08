"""Manual retry: audit table plus legal terminal -> pending/ready transitions."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0045_task_retry"
down_revision: str | None = "0044_resource_acl"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE task_retries (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            task_id         uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            attempt         smallint NOT NULL,
            previous_status text NOT NULL,
            previous_error  jsonb,
            requested_by    uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT task_retries_attempt_check CHECK (attempt > 0),
            CONSTRAINT task_retries_status_check
                CHECK (previous_status IN ('FAILED','CANCELLED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_task_retries_task ON task_retries (task_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_task_retries_workspace ON task_retries "
        "(workspace_id, created_at DESC)"
    )
    op.execute("ALTER TABLE task_retries ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY task_retries_workspace_policy
        ON task_retries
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

    # Re-create the guard with two additional manual-retry edges. The old
    # process edges are copied verbatim; there is still no SUCCEEDED -> READY.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.guard_task_status_transition()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF OLD.status = NEW.status THEN
                RETURN NEW;
            END IF;

            IF NOT EXISTS (
                SELECT 1 FROM (VALUES
                    ('PENDING',  'READY'),
                    ('PENDING',  'CANCELLED'),
                    ('READY',    'RUNNING'),
                    ('READY',    'CANCELLED'),
                    ('RUNNING',  'SUCCEEDED'),
                    ('RUNNING',  'FAILED'),
                    ('RUNNING',  'WAITING'),
                    ('RUNNING',  'RETRYING'),
                    ('RUNNING',  'CANCELLED'),
                    ('WAITING',  'RUNNING'),
                    ('WAITING',  'FAILED'),
                    ('WAITING',  'CANCELLED'),
                    ('RETRYING', 'READY'),
                    ('RETRYING', 'FAILED'),
                    ('RETRYING', 'CANCELLED'),
                    ('FAILED',   'READY'),
                    ('FAILED',   'PENDING'),
                    ('CANCELLED','READY'),
                    ('CANCELLED','PENDING')
                ) AS v(from_status, to_status)
                WHERE v.from_status = OLD.status
                  AND v.to_status   = NEW.status
            ) THEN
                RAISE EXCEPTION
                    'tasks.status 非法迁移: % -> % (task_id=%)',
                    OLD.status, NEW.status, NEW.id
                    USING ERRCODE = 'check_violation',
                          HINT = '合法迁移见 docs/AGENT_DESIGN.md §3.1';
            END IF;

            RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT ON task_retries TO xing_app;
                REVOKE UPDATE, DELETE, TRUNCATE ON task_retries FROM xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT ON task_retries TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.guard_task_status_transition()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF OLD.status = NEW.status THEN
                RETURN NEW;
            END IF;

            IF NOT EXISTS (
                SELECT 1 FROM (VALUES
                    ('PENDING',  'READY'),
                    ('PENDING',  'CANCELLED'),
                    ('READY',    'RUNNING'),
                    ('READY',    'CANCELLED'),
                    ('RUNNING',  'SUCCEEDED'),
                    ('RUNNING',  'FAILED'),
                    ('RUNNING',  'WAITING'),
                    ('RUNNING',  'RETRYING'),
                    ('RUNNING',  'CANCELLED'),
                    ('WAITING',  'RUNNING'),
                    ('WAITING',  'FAILED'),
                    ('WAITING',  'CANCELLED'),
                    ('RETRYING', 'READY'),
                    ('RETRYING', 'FAILED'),
                    ('RETRYING', 'CANCELLED')
                ) AS v(from_status, to_status)
                WHERE v.from_status = OLD.status
                  AND v.to_status   = NEW.status
            ) THEN
                RAISE EXCEPTION
                    'tasks.status 非法迁移: % -> % (task_id=%)',
                    OLD.status, NEW.status, NEW.id
                    USING ERRCODE = 'check_violation',
                          HINT = '合法迁移见 docs/AGENT_DESIGN.md §3.1';
            END IF;

            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute("DROP TABLE IF EXISTS task_retries")
