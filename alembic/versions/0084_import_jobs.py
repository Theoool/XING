"""批量导入批次与条目。

新增 ``import_jobs`` / ``import_job_items``，承载多 URL、多文件、ZIP、OPML
与 RSS 条目批量的异步导入进度与失败隔离。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0084_import_jobs"
down_revision: str | None = "0083_style_humanize"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE import_jobs (
            id                uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id      uuid NOT NULL,
            kind              text NOT NULL,
            status            text NOT NULL DEFAULT 'QUEUED',
            created_by        uuid NOT NULL,
            source_name       text,
            options           jsonb NOT NULL DEFAULT '{}'::jsonb,
            total_items       integer NOT NULL DEFAULT 0,
            succeeded_items   integer NOT NULL DEFAULT 0,
            skipped_items     integer NOT NULL DEFAULT 0,
            failed_items      integer NOT NULL DEFAULT 0,
            cancelled_items   integer NOT NULL DEFAULT 0,
            started_at        timestamptz,
            finished_at       timestamptz,
            cancelled_at      timestamptz,
            created_at        timestamptz NOT NULL DEFAULT now(),
            updated_at        timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT import_jobs_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT import_jobs_created_by_fkey
                FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT,
            CONSTRAINT import_jobs_kind_check
                CHECK (kind IN ('URL_BATCH','FILE_BATCH','ZIP','OPML','RSS_ITEMS')),
            CONSTRAINT import_jobs_status_check
                CHECK (status IN (
                    'QUEUED','RUNNING','COMPLETED','PARTIAL','FAILED','CANCELLED'
                )),
            CONSTRAINT import_jobs_counts_check
                CHECK (
                    total_items >= 0 AND succeeded_items >= 0 AND skipped_items >= 0
                    AND failed_items >= 0 AND cancelled_items >= 0
                )
        )
        """
    )
    op.execute(
        """
        CREATE TABLE import_job_items (
            id            uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id  uuid NOT NULL,
            job_id        uuid NOT NULL,
            task_id       uuid,
            source_kind   text NOT NULL,
            source_ref    text NOT NULL,
            title         text,
            status        text NOT NULL DEFAULT 'PENDING',
            content_id    uuid,
            storage_key   text,
            mime          text,
            size_bytes    bigint,
            sha256        text,
            meta          jsonb NOT NULL DEFAULT '{}'::jsonb,
            result        jsonb,
            error_code    text,
            error_message text,
            attempt       integer NOT NULL DEFAULT 0,
            created_at    timestamptz NOT NULL DEFAULT now(),
            started_at    timestamptz,
            finished_at   timestamptz,

            CONSTRAINT import_job_items_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT import_job_items_job_id_fkey
                FOREIGN KEY (job_id) REFERENCES import_jobs (id) ON DELETE CASCADE,
            CONSTRAINT import_job_items_task_id_fkey
                FOREIGN KEY (task_id) REFERENCES tasks (id) ON DELETE SET NULL,
            CONSTRAINT import_job_items_content_id_fkey
                FOREIGN KEY (content_id) REFERENCES contents (id) ON DELETE SET NULL,
            CONSTRAINT import_job_items_source_kind_check
                CHECK (source_kind IN ('URL','FILE','RSS_FEED','RSS_ITEM')),
            CONSTRAINT import_job_items_status_check
                CHECK (status IN (
                    'PENDING','RUNNING','SUCCEEDED','SKIPPED','FAILED','CANCELLED'
                )),
            CONSTRAINT import_job_items_attempt_check
                CHECK (attempt >= 0)
        )
        """
    )

    op.execute(
        "CREATE INDEX idx_import_jobs_workspace_created "
        "ON import_jobs (workspace_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_import_jobs_workspace_status "
        "ON import_jobs (workspace_id, status)"
    )
    op.execute(
        "CREATE INDEX idx_import_job_items_job "
        "ON import_job_items (job_id, created_at)"
    )
    op.execute(
        "CREATE INDEX idx_import_job_items_workspace_status "
        "ON import_job_items (workspace_id, status)"
    )
    op.execute(
        "CREATE INDEX idx_import_job_items_workspace_ref "
        "ON import_job_items (workspace_id, source_kind, source_ref)"
    )
    op.execute(
        "CREATE INDEX idx_import_job_items_workspace_sha "
        "ON import_job_items (workspace_id, sha256) WHERE sha256 IS NOT NULL"
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON import_jobs TO xing_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON import_job_items TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON import_jobs TO xing_worker;
                GRANT SELECT, INSERT, UPDATE, DELETE ON import_job_items TO xing_worker;
            END IF;
        END
        $$
        """
    )

    for table in ("import_jobs", "import_job_items"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_workspace_policy ON {table}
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
    op.execute("DROP TABLE IF EXISTS import_job_items")
    op.execute("DROP TABLE IF EXISTS import_jobs")
