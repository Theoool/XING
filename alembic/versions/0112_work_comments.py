"""评论采集：``work_comments`` / ``comment_sync_jobs`` + ``tracked_authors.collect_comments``。

* ``tracked_authors.collect_comments`` —— 用户明确要采评论的账号（默认 false：
  评论是第三方 UGC，不默认采）。
* ``work_comments`` —— 作品下的评论正文（``text`` + 匿名 ``author_key``；不落昵称/
  头像/主页）。``workspace_id + platform + platform_comment_id`` 唯一，重采只更新。
* ``comment_sync_jobs`` —— browser-agent 领取的评论采集任务，照 ``author_sync_jobs``
  的 lease + fencing 协议；同一作品同时只允许一个未完成任务。

RLS 四条通道（照 0111 的约定）：workspace_policy / worker_scoped_access /
write_guard（RESTRICTIVE）/ delete_guard（RESTRICTIVE FOR DELETE）。

纯加法迁移（ADD COLUMN 带默认值 + CREATE TABLE），滚动升级安全。设计见
``docs/COMMENT_COLLECTION.md``。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0112_work_comments"
down_revision: str | None = "0111_topic_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES: tuple[str, ...] = ("work_comments", "comment_sync_jobs")


def _enable_workspace_rls(table: str) -> None:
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
    op.execute(
        f"""
        CREATE POLICY {table}_write_guard
            ON {table}
            AS RESTRICTIVE
            FOR ALL
            USING (true)
            WITH CHECK (
                app.current_user_id() IS NULL
                OR app.can_write(workspace_id)
            )
        """
    )
    op.execute(
        f"""
        CREATE POLICY {table}_delete_guard
            ON {table}
            AS RESTRICTIVE
            FOR DELETE
            USING (
                app.current_user_id() IS NULL
                OR app.can_write(workspace_id)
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


def _create_device_agent_policy(table: str) -> None:
    """browser-agent 会话的通道 + 设备校验（照 author_sync_jobs_agent_policy）。"""
    op.execute(
        f"""
        CREATE POLICY {table}_agent_policy
            ON {table}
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
        $$
        """
    )


def upgrade() -> None:
    # 账号级开关：用户明确要采评论的账号（默认不采）。
    op.execute(
        "ALTER TABLE tracked_authors ADD COLUMN IF NOT EXISTS "
        "collect_comments boolean NOT NULL DEFAULT false"
    )

    # ------------------------------------------------------------------ work_comments
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS work_comments (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id        uuid NOT NULL
                CONSTRAINT work_comments_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            work_id             uuid NOT NULL
                CONSTRAINT work_comments_work_id_fkey
                    REFERENCES author_works (id) ON DELETE CASCADE,
            author_id           uuid NOT NULL
                CONSTRAINT work_comments_author_id_fkey
                    REFERENCES tracked_authors (id) ON DELETE CASCADE,
            platform            text NOT NULL DEFAULT 'douyin',
            platform_comment_id text NOT NULL,
            parent_comment_id   text,
            text                text NOT NULL,
            like_count          integer,
            reply_count         integer,
            published_at        timestamptz,
            author_key          text,
            collected_at        timestamptz NOT NULL DEFAULT now(),
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT work_comments_platform_key
                UNIQUE (workspace_id, platform, platform_comment_id),
            CONSTRAINT work_comments_text_check
                CHECK (char_length(text) BETWEEN 1 AND 2000),
            CONSTRAINT work_comments_counts_check CHECK (
                (like_count IS NULL OR like_count >= 0)
                AND (reply_count IS NULL OR reply_count >= 0)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_comments_work "
        "ON work_comments (work_id, like_count DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_comments_workspace "
        "ON work_comments (workspace_id, work_id, created_at DESC)"
    )
    op.execute(
        "COMMENT ON TABLE work_comments IS "
        "'Comments collected from tracked author works (text + anonymous author_key).'"
    )

    # ------------------------------------------------------------------ comment_sync_jobs
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS comment_sync_jobs (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id        uuid NOT NULL
                CONSTRAINT comment_sync_jobs_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            work_id             uuid NOT NULL
                CONSTRAINT comment_sync_jobs_work_id_fkey
                    REFERENCES author_works (id) ON DELETE CASCADE,
            author_id           uuid NOT NULL
                CONSTRAINT comment_sync_jobs_author_id_fkey
                    REFERENCES tracked_authors (id) ON DELETE CASCADE,
            platform_account_id uuid NOT NULL
                CONSTRAINT comment_sync_jobs_platform_account_id_fkey
                    REFERENCES platform_accounts (id) ON DELETE RESTRICT,
            device_id           uuid NOT NULL
                CONSTRAINT comment_sync_jobs_device_id_fkey
                    REFERENCES browser_devices (id) ON DELETE RESTRICT,
            platform            text NOT NULL DEFAULT 'douyin',
            state               text NOT NULL DEFAULT 'SCHEDULED',
            reason              text NOT NULL DEFAULT 'MANUAL',
            page_limit          integer NOT NULL DEFAULT 1,
            cursor              text,
            lease_id            uuid,
            fencing_token       bigint NOT NULL DEFAULT 0,
            lease_expires_at    timestamptz,
            heartbeat_at        timestamptz,
            attempt_count       integer NOT NULL DEFAULT 0,
            result_summary      jsonb NOT NULL DEFAULT '{}'::jsonb,
            error_code          text,
            error_message       text,
            completed_at        timestamptz,
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT comment_sync_jobs_state_check
                CHECK (state IN ('SCHEDULED','COLLECTING','SUCCEEDED','FAILED','CANCELLED')),
            CONSTRAINT comment_sync_jobs_reason_check
                CHECK (reason IN ('MANUAL','SCHEDULE','BACKFILL')),
            CONSTRAINT comment_sync_jobs_page_limit_check
                CHECK (page_limit BETWEEN 1 AND 20),
            CONSTRAINT comment_sync_jobs_attempt_check CHECK (attempt_count >= 0),
            CONSTRAINT comment_sync_jobs_fencing_check CHECK (fencing_token >= 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS comment_sync_jobs_one_open_per_work "
        "ON comment_sync_jobs (work_id) WHERE state IN ('SCHEDULED', 'COLLECTING')"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_comment_sync_jobs_claim "
        "ON comment_sync_jobs (device_id, created_at) WHERE state = 'SCHEDULED'"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_comment_sync_jobs_workspace "
        "ON comment_sync_jobs (workspace_id, state)"
    )
    op.execute(
        "COMMENT ON TABLE comment_sync_jobs IS "
        "'Comment sync jobs claimed by local browser workers (lease + fencing).'"
    )

    for table in _TABLES:
        _enable_workspace_rls(table)
        _grant(table)

    # browser-agent 会话（xing_app + app.browser_agent='on'）的通道：claim/complete
    # 要在 device token 的会话里读任务、读 author_works、写评论。work_comments 不带
    # device_id（只按 workspace 限定）；comment_sync_jobs 另校验 app.browser_device_id。
    _create_agent_policy("work_comments")
    _create_device_agent_policy("comment_sync_jobs")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS comment_sync_jobs")
    op.execute("DROP TABLE IF EXISTS work_comments")
    op.execute("ALTER TABLE tracked_authors DROP COLUMN IF EXISTS collect_comments")
