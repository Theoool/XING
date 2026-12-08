"""RSS 源管理、采集运行记录与新闻源监控。

设计约束：

1. 调度不引入 APScheduler。到期判断落在 ``rss_sources.next_run_at``，
   worker 的维护协程用 ``FOR UPDATE SKIP LOCKED`` 入队，多进程也只会入队一次。
2. 采集结果仍写 ``external_events``；这里只加 ``rss_source_id`` 反查列，
   不复制源名/URL，热点排序与事件搜索继续复用既有实现。
3. ``rss_fetch_runs`` 是观测表：应用侧只读，worker 才能写，保证「源状态」
   不会被请求线程随手改掉。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0042_rss_collector"
down_revision: str | None = "0041_creative_brief_updated_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE rss_sources (
            id                        uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id              uuid NOT NULL
                                      REFERENCES workspaces(id) ON DELETE CASCADE,
            name                      text NOT NULL,
            url                       text NOT NULL,
            site_url                  text,
            feed_title                text,
            category                  text,
            status                    text NOT NULL DEFAULT 'ACTIVE',
            fetch_interval_minutes    integer NOT NULL DEFAULT 60,
            include_keywords          jsonb NOT NULL DEFAULT '[]'::jsonb,
            exclude_keywords          jsonb NOT NULL DEFAULT '[]'::jsonb,
            next_run_at               timestamptz NOT NULL DEFAULT now(),
            last_run_at               timestamptz,
            last_success_at           timestamptz,
            last_item_at              timestamptz,
            last_http_status          integer,
            last_error                text,
            consecutive_failures      integer NOT NULL DEFAULT 0,
            auto_paused               boolean NOT NULL DEFAULT false,
            etag                      text,
            last_modified             text,
            created_by                uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            created_at                timestamptz NOT NULL DEFAULT now(),
            updated_at                timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT rss_sources_workspace_url_key UNIQUE (workspace_id, url),
            CONSTRAINT rss_sources_status_check CHECK (status IN ('ACTIVE', 'PAUSED')),
            CONSTRAINT rss_sources_interval_check
                CHECK (fetch_interval_minutes BETWEEN 60 AND 1440),
            CONSTRAINT rss_sources_failures_check CHECK (consecutive_failures >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_rss_sources_workspace "
        "ON rss_sources (workspace_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_rss_sources_due ON rss_sources (next_run_at) "
        "WHERE status = 'ACTIVE'"
    )
    op.execute(
        """
        CREATE TRIGGER trg_rss_sources_updated_at
        BEFORE UPDATE ON rss_sources
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )
    op.execute("ALTER TABLE rss_sources ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY rss_sources_workspace_policy
        ON rss_sources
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
        CREATE TABLE rss_fetch_runs (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL
                            REFERENCES workspaces(id) ON DELETE CASCADE,
            source_id       uuid NOT NULL
                            REFERENCES rss_sources(id) ON DELETE CASCADE,
            task_id         uuid REFERENCES tasks(id) ON DELETE SET NULL,
            trigger_type    text NOT NULL,
            status          text NOT NULL,
            started_at      timestamptz NOT NULL DEFAULT now(),
            finished_at     timestamptz,
            duration_ms     integer,
            http_status     integer,
            item_count      integer NOT NULL DEFAULT 0,
            inserted_count  integer NOT NULL DEFAULT 0,
            updated_count   integer NOT NULL DEFAULT 0,
            skipped_count   integer NOT NULL DEFAULT 0,
            error_code      text,
            error_message   text,
            detail          jsonb,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT rss_fetch_runs_trigger_check
                CHECK (trigger_type IN ('SCHEDULE', 'MANUAL', 'API')),
            CONSTRAINT rss_fetch_runs_status_check
                CHECK (status IN ('RUNNING', 'SUCCEEDED', 'FAILED', 'SKIPPED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_rss_fetch_runs_workspace_started "
        "ON rss_fetch_runs (workspace_id, started_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_rss_fetch_runs_source_started "
        "ON rss_fetch_runs (source_id, started_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_rss_fetch_runs_status_started "
        "ON rss_fetch_runs (workspace_id, status, started_at DESC)"
    )
    op.execute("ALTER TABLE rss_fetch_runs ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY rss_fetch_runs_workspace_policy
        ON rss_fetch_runs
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
        ALTER TABLE external_events
        ADD COLUMN rss_source_id uuid
            REFERENCES rss_sources(id) ON DELETE SET NULL,
        ADD CONSTRAINT external_events_rss_source_check
            CHECK (rss_source_id IS NULL OR source_type = 'RSS')
        """
    )
    op.execute(
        "CREATE INDEX idx_external_events_rss_source "
        "ON external_events (workspace_id, rss_source_id, discovered_at DESC) "
        "WHERE rss_source_id IS NOT NULL"
    )

    # 应用角色：源可管理；运行记录只读（由 worker 写）。
    # 先用默认权限兜底，再把运行记录的写权限收回，避免 app_role.sql 的
    # ALTER DEFAULT PRIVILEGES 把「只读」悄悄覆盖掉。
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON rss_sources TO xing_app;
                GRANT SELECT ON rss_fetch_runs TO xing_app;
                REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON rss_fetch_runs FROM xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE ON rss_sources TO xing_worker;
                GRANT SELECT, INSERT, UPDATE ON rss_fetch_runs TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_external_events_rss_source")
    op.execute(
        "ALTER TABLE external_events "
        "DROP CONSTRAINT IF EXISTS external_events_rss_source_check"
    )
    op.execute("ALTER TABLE external_events DROP COLUMN IF EXISTS rss_source_id")
    op.execute("DROP TABLE IF EXISTS rss_fetch_runs")
    op.execute("DROP TABLE IF EXISTS rss_sources")
