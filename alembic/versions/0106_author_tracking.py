"""作者追踪（author tracking）· T0.1 契约：四张表 + viral_reports 回链。

- ``tracked_authors``：一个 workspace 关注的一位作者（抖音 sec_uid / 公众号 biz），
  带同步节奏（``sync_interval_seconds`` / ``next_sync_at``）与状态机
  （``ACTIVE`` / ``AUTH_REQUIRED`` / ``ERROR`` / ``PAUSED``）；
- ``author_works``：作品（封面、文案、发布时间、指标、媒体链接），
  ``UNIQUE(author_id, platform_work_id)`` 是同步时的 upsert 键；
- ``author_work_snapshots``：每次同步的指标快照，键统一成通用指标名
  （likes / comments / shares / saves / views），平台差异由 adapter 消化；
- ``author_sync_jobs``：browser-worker 领取的同步任务（lease + fencing，照
  ``browser_collection_jobs``），**同一作者同时只允许一个未完成任务**；
- ``viral_reports.author_work_id``：从作品「追爆款」时的回链（SET NULL）。

RLS 三条通道（照既有约定）：
- ``*_workspace_policy``：workspace 成员（``xing_app`` 用户会话）；
- ``*_worker_scoped_access``：``xing_worker_scoped`` 的租户事务；
- ``*_agent_policy``：已配对 device 的 browser-agent 会话
  （``xing_app`` + ``app.browser_agent='on'`` + 当前 workspace；
  ``author_sync_jobs`` 另校验 ``app.browser_device_id``）。
``activity_events`` 追加 ``activity_events_agent_policy``：新作品事件由浏览器
agent 会话（completed 请求的事务）写入。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0106_author_tracking"
down_revision: str | None = "0105_viral_video"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES: tuple[str, ...] = (
    "tracked_authors",
    "author_works",
    "author_work_snapshots",
    "author_sync_jobs",
)

#: 浏览器 agent 会话需要读写的、没有 device_id 列的表（按 workspace 限定）。
_AGENT_SCOPED_TABLES: tuple[str, ...] = (
    "tracked_authors",
    "author_works",
    "author_work_snapshots",
)


def _enable_workspace_rls(table: str) -> None:
    """workspace 成员 + xing_worker_scoped 两条标准策略。"""
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_workspace_policy
            ON {table}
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
        f"""
        CREATE POLICY {table}_worker_scoped_access
            ON {table}
            FOR ALL
            USING (
                current_user = 'xing_worker_scoped'
                AND workspace_id = app.current_workspace_id()
            )
            WITH CHECK (
                current_user = 'xing_worker_scoped'
                AND workspace_id = app.current_workspace_id()
            )
        """
    )


def _create_agent_policy(table: str) -> None:
    """browser-agent 会话的通道（无 device_id 列，只按 workspace 限定）。"""
    op.execute(
        f"""
        CREATE POLICY {table}_agent_policy
            ON {table}
            FOR ALL
            USING (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
            )
            WITH CHECK (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
            )
        """
    )


def _grant(table: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO xing_worker;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO xing_worker_scoped;
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    # ------------------------------------------------------------------
    # tracked_authors
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE tracked_authors (
            id                     uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id           uuid NOT NULL
                CONSTRAINT tracked_authors_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            platform               text NOT NULL DEFAULT 'douyin',
            platform_author_id     text NOT NULL,
            url                    text,
            nickname               text,
            avatar_url             text,
            signature              text,
            follower_count         integer,
            following_count        integer,
            total_likes            bigint,
            work_count             integer,
            status                 text NOT NULL DEFAULT 'ACTIVE',
            sync_interval_seconds  integer NOT NULL DEFAULT 21600,
            next_sync_at           timestamptz,
            last_sync_at           timestamptz,
            last_success_at        timestamptz,
            consecutive_failures   integer NOT NULL DEFAULT 0,
            last_error             jsonb,
            auto_chase             boolean NOT NULL DEFAULT false,
            created_by             uuid
                CONSTRAINT tracked_authors_created_by_fkey
                    REFERENCES users (id) ON DELETE SET NULL,
            created_at             timestamptz NOT NULL DEFAULT now(),
            updated_at             timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT tracked_authors_workspace_platform_author_key
                UNIQUE (workspace_id, platform, platform_author_id),
            CONSTRAINT tracked_authors_platform_check
                CHECK (platform IN ('douyin', 'wechat_mp')),
            CONSTRAINT tracked_authors_status_check
                CHECK (status IN ('ACTIVE', 'AUTH_REQUIRED', 'ERROR', 'PAUSED')),
            CONSTRAINT tracked_authors_interval_check
                CHECK (sync_interval_seconds BETWEEN 900 AND 604800),
            CONSTRAINT tracked_authors_failures_check
                CHECK (consecutive_failures >= 0),
            CONSTRAINT tracked_authors_author_id_check
                CHECK (char_length(platform_author_id) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_tracked_authors_due "
        "ON tracked_authors (next_sync_at) WHERE status = 'ACTIVE'"
    )
    op.execute(
        "CREATE INDEX idx_tracked_authors_workspace "
        "ON tracked_authors (workspace_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_tracked_authors_updated_at
        BEFORE UPDATE ON tracked_authors
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    # ------------------------------------------------------------------
    # author_works
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE author_works (
            id                uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id      uuid NOT NULL
                CONSTRAINT author_works_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            author_id         uuid NOT NULL
                CONSTRAINT author_works_author_id_fkey
                    REFERENCES tracked_authors (id) ON DELETE CASCADE,
            platform          text NOT NULL DEFAULT 'douyin',
            platform_work_id  text NOT NULL,
            url               text NOT NULL,
            title             text NOT NULL DEFAULT '',
            description       text NOT NULL DEFAULT '',
            cover_key         text,
            duration_ms       integer,
            published_at      timestamptz,
            media_kind        text NOT NULL DEFAULT 'video',
            is_pinned         boolean NOT NULL DEFAULT false,
            tags              jsonb NOT NULL DEFAULT '[]'::jsonb,
            media_urls        jsonb NOT NULL DEFAULT '{}'::jsonb,
            is_available      boolean NOT NULL DEFAULT true,
            first_seen_at     timestamptz NOT NULL DEFAULT now(),
            last_seen_at      timestamptz NOT NULL DEFAULT now(),
            created_at        timestamptz NOT NULL DEFAULT now(),
            updated_at        timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT author_works_author_work_key
                UNIQUE (author_id, platform_work_id),
            CONSTRAINT author_works_platform_check
                CHECK (platform IN ('douyin', 'wechat_mp')),
            CONSTRAINT author_works_media_kind_check
                CHECK (media_kind IN ('video', 'images', 'article')),
            CONSTRAINT author_works_duration_check
                CHECK (duration_ms IS NULL OR duration_ms >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_author_works_author_published "
        "ON author_works (author_id, published_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_author_works_workspace_created "
        "ON author_works (workspace_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_author_works_updated_at
        BEFORE UPDATE ON author_works
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    # ------------------------------------------------------------------
    # author_work_snapshots
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE author_work_snapshots (
            id            uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id  uuid NOT NULL
                CONSTRAINT author_work_snapshots_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            work_id       uuid NOT NULL
                CONSTRAINT author_work_snapshots_work_id_fkey
                    REFERENCES author_works (id) ON DELETE CASCADE,
            captured_at   timestamptz NOT NULL DEFAULT now(),
            stats         jsonb NOT NULL DEFAULT '{}'::jsonb,
            source        text NOT NULL DEFAULT 'SYNC',

            CONSTRAINT author_work_snapshots_source_check
                CHECK (source IN ('SYNC', 'MANUAL'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_author_work_snapshots_work_captured "
        "ON author_work_snapshots (work_id, captured_at DESC)"
    )

    # ------------------------------------------------------------------
    # author_sync_jobs
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE author_sync_jobs (
            id                   uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id         uuid NOT NULL
                CONSTRAINT author_sync_jobs_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            author_id            uuid NOT NULL
                CONSTRAINT author_sync_jobs_author_id_fkey
                    REFERENCES tracked_authors (id) ON DELETE CASCADE,
            platform_account_id  uuid NOT NULL
                CONSTRAINT author_sync_jobs_platform_account_id_fkey
                    REFERENCES platform_accounts (id) ON DELETE RESTRICT,
            device_id            uuid NOT NULL
                CONSTRAINT author_sync_jobs_device_id_fkey
                    REFERENCES browser_devices (id) ON DELETE RESTRICT,
            state                text NOT NULL DEFAULT 'SCHEDULED',
            reason               text NOT NULL DEFAULT 'SCHEDULE',
            page_limit           integer NOT NULL DEFAULT 1,
            cursor               text,
            lease_id             uuid,
            fencing_token        bigint NOT NULL DEFAULT 0,
            lease_expires_at     timestamptz,
            heartbeat_at         timestamptz,
            attempt_count        integer NOT NULL DEFAULT 0,
            result_summary       jsonb NOT NULL DEFAULT '{}'::jsonb,
            error_code           text,
            error_message        text,
            completed_at         timestamptz,
            created_at           timestamptz NOT NULL DEFAULT now(),
            updated_at           timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT author_sync_jobs_state_check
                CHECK (state IN (
                    'SCHEDULED', 'COLLECTING', 'SUCCEEDED', 'FAILED', 'CANCELLED'
                )),
            CONSTRAINT author_sync_jobs_reason_check
                CHECK (reason IN ('MANUAL', 'SCHEDULE', 'BACKFILL')),
            CONSTRAINT author_sync_jobs_page_limit_check
                CHECK (page_limit BETWEEN 1 AND 20),
            CONSTRAINT author_sync_jobs_attempt_check CHECK (attempt_count >= 0),
            CONSTRAINT author_sync_jobs_fencing_check CHECK (fencing_token >= 0)
        )
        """
    )
    # 同一作者同时只允许一个未完成任务：partial unique。
    op.execute(
        "CREATE UNIQUE INDEX author_sync_jobs_one_open_per_author "
        "ON author_sync_jobs (author_id) "
        "WHERE state IN ('SCHEDULED', 'COLLECTING')"
    )
    op.execute(
        "CREATE INDEX idx_author_sync_jobs_claim "
        "ON author_sync_jobs (device_id, created_at) "
        "WHERE state = 'SCHEDULED'"
    )
    op.execute(
        "CREATE INDEX idx_author_sync_jobs_workspace "
        "ON author_sync_jobs (workspace_id, state)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_author_sync_jobs_updated_at
        BEFORE UPDATE ON author_sync_jobs
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    # ------------------------------------------------------------------
    # viral_reports 回链：从作品「追爆款」
    # ------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE viral_reports
            ADD COLUMN author_work_id uuid
                CONSTRAINT viral_reports_author_work_id_fkey
                    REFERENCES author_works (id) ON DELETE SET NULL
        """
    )
    op.execute(
        "CREATE INDEX idx_viral_reports_author_work "
        "ON viral_reports (author_work_id) "
        "WHERE author_work_id IS NOT NULL"
    )

    # ------------------------------------------------------------------
    # RLS / 授权
    # ------------------------------------------------------------------
    for table in _TABLES:
        _enable_workspace_rls(table)
    for table in _AGENT_SCOPED_TABLES:
        _create_agent_policy(table)
    # author_sync_jobs 的 agent 策略带 device 校验（照 browser_collection_jobs）。
    op.execute(
        """
        CREATE POLICY author_sync_jobs_agent_policy
            ON author_sync_jobs
            FOR ALL
            USING (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
                AND device_id = nullif(
                    current_setting('app.browser_device_id', true), ''
                )::uuid
            )
            WITH CHECK (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
                AND device_id = nullif(
                    current_setting('app.browser_device_id', true), ''
                )::uuid
            )
        """
    )
    # 新作品事件由 browser-agent 会话（complete 请求的事务）写入。
    op.execute(
        """
        CREATE POLICY activity_events_agent_policy
            ON activity_events
            FOR ALL
            USING (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
            )
            WITH CHECK (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
            )
        """
    )
    for table in _TABLES:
        _grant(table)

    op.execute(
        "COMMENT ON TABLE tracked_authors IS "
        "'Authors a workspace tracks: sync cadence, status and profile snapshot.'"
    )
    op.execute(
        "COMMENT ON TABLE author_works IS "
        "'Works collected from a tracked author (cover, copy, metrics, media urls).'"
    )
    op.execute(
        "COMMENT ON TABLE author_work_snapshots IS "
        "'Metric snapshots per work, normalized keys: likes/comments/shares/saves/views.'"
    )
    op.execute(
        "COMMENT ON TABLE author_sync_jobs IS "
        "'Author sync jobs claimed by local browser workers (lease + fencing).'"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS activity_events_agent_policy ON activity_events")
    op.execute("DROP INDEX IF EXISTS idx_viral_reports_author_work")
    op.execute("ALTER TABLE viral_reports DROP COLUMN IF EXISTS author_work_id")
    op.execute("DROP TABLE IF EXISTS author_sync_jobs")
    op.execute("DROP TABLE IF EXISTS author_work_snapshots")
    op.execute("DROP TABLE IF EXISTS author_works")
    op.execute("DROP TABLE IF EXISTS tracked_authors")