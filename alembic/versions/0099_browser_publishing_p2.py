"""P2：审批、失败分类、多平台草稿与发布后采样。

对已有表只做兼容性扩展（新增可空列或带默认值列），并重建 CHECK/部分唯一索引；
新表 ``browser_collection_jobs`` 保存发布后 1H/24H/72H/7D 的采样计划与设备租约。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0099_browser_publishing_p2"
down_revision: str | None = "0098_browser_publishing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE publish_jobs
            ADD COLUMN approved_at timestamptz,
            ADD COLUMN approved_by uuid,
            ADD COLUMN failure_category text,
            ADD COLUMN max_attempts integer NOT NULL DEFAULT 3,
            ADD COLUMN retryable boolean NOT NULL DEFAULT false,
            ADD COLUMN publication_id uuid
        """
    )
    op.execute(
        "ALTER TABLE publish_jobs "
        "ADD CONSTRAINT publish_jobs_approved_by_fkey "
        "FOREIGN KEY (approved_by) REFERENCES users(id) ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE publish_jobs "
        "ADD CONSTRAINT publish_jobs_publication_id_fkey "
        "FOREIGN KEY (publication_id) REFERENCES publications(id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT publish_jobs_state_check")
    op.execute(
        """
        ALTER TABLE publish_jobs
            ADD CONSTRAINT publish_jobs_state_check CHECK (
                state IN ('DRAFT','APPROVED','QUEUED','PREPARING','AWAITING_FINAL_CLICK',
                          'PUBLISHED','FAILED','AUTH_REQUIRED','LAYOUT_CHANGED',
                          'NEEDS_REVIEW','CANCELLED')
            )
        """
    )
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT publish_jobs_kind_check")
    op.execute(
        """
        ALTER TABLE publish_jobs
            ADD CONSTRAINT publish_jobs_kind_check
            CHECK (job_kind IN ('WECHAT_DRAFT','ZHIHU_DRAFT','XIAOHONGSHU_DRAFT'))
        """
    )
    op.execute(
        """
        ALTER TABLE publish_jobs
            ADD CONSTRAINT publish_jobs_max_attempts_check
            CHECK (max_attempts BETWEEN 1 AND 10),
            ADD CONSTRAINT publish_jobs_failure_category_check
            CHECK (
                failure_category IS NULL OR failure_category IN
                    ('AUTH','CONTENT','PLATFORM_LAYOUT','TRANSIENT','AMBIGUOUS','DEVICE','CONFIG')
            )
        """
    )
    op.execute("DROP INDEX IF EXISTS uq_publish_jobs_active_account")
    op.execute(
        "CREATE UNIQUE INDEX uq_publish_jobs_active_account "
        "ON publish_jobs (platform_account_id) "
        "WHERE state IN ('APPROVED','QUEUED','PREPARING','AWAITING_FINAL_CLICK')"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_publish_jobs_active_payload "
        "ON publish_jobs (platform_account_id, payload_hash) "
        "WHERE state IN ('APPROVED','QUEUED','PREPARING','AWAITING_FINAL_CLICK')"
    )

    op.execute(
        """
        ALTER TABLE publish_attempts
            ADD COLUMN failure_category text,
            ADD COLUMN mutation_started boolean NOT NULL DEFAULT false,
            ADD COLUMN retryable boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT publish_attempts_failure_category_check
            CHECK (
                failure_category IS NULL OR failure_category IN
                    ('AUTH','CONTENT','PLATFORM_LAYOUT','TRANSIENT','AMBIGUOUS','DEVICE','CONFIG')
            )
        """
    )

    op.execute("ALTER TABLE performance_snapshots DROP CONSTRAINT performance_snapshots_age_bucket_check")
    op.execute(
        """
        ALTER TABLE performance_snapshots
            ADD CONSTRAINT performance_snapshots_age_bucket_check
            CHECK (age_bucket IN ('1H','6H','24H','72H','7D','30D'))
        """
    )

    op.execute(
        """
        CREATE TABLE browser_collection_jobs (
            id                    uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id          uuid NOT NULL
                                  REFERENCES workspaces(id) ON DELETE CASCADE,
            publication_id        uuid NOT NULL
                                  REFERENCES publications(id) ON DELETE CASCADE,
            publish_job_id        uuid
                                  REFERENCES publish_jobs(id) ON DELETE SET NULL,
            platform_account_id   uuid NOT NULL
                                  REFERENCES platform_accounts(id) ON DELETE RESTRICT,
            device_id             uuid NOT NULL
                                  REFERENCES browser_devices(id) ON DELETE RESTRICT,
            platform              text NOT NULL,
            collection_kind       text NOT NULL,
            age_bucket            text NOT NULL,
            due_at                timestamptz NOT NULL,
            state                 text NOT NULL DEFAULT 'SCHEDULED',
            lease_id              uuid,
            fencing_token         bigint NOT NULL DEFAULT 0,
            lease_expires_at      timestamptz,
            heartbeat_at          timestamptz,
            attempt_count         integer NOT NULL DEFAULT 0,
            result_summary        jsonb NOT NULL DEFAULT '{}'::jsonb,
            error_code            text,
            error_message         text,
            completed_at          timestamptz,
            created_at            timestamptz NOT NULL DEFAULT now(),
            updated_at            timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT browser_collection_jobs_publication_bucket_key
                UNIQUE (publication_id, collection_kind, age_bucket),
            CONSTRAINT browser_collection_jobs_platform_check CHECK (platform = 'WECHAT'),
            CONSTRAINT browser_collection_jobs_kind_check
                CHECK (collection_kind IN ('WECHAT_POST_METRICS')),
            CONSTRAINT browser_collection_jobs_age_check
                CHECK (age_bucket IN ('1H','6H','24H','72H','7D','30D')),
            CONSTRAINT browser_collection_jobs_state_check
                CHECK (state IN ('SCHEDULED','COLLECTING','SUCCEEDED','FAILED','CANCELLED')),
            CONSTRAINT browser_collection_jobs_attempt_check CHECK (attempt_count >= 0),
            CONSTRAINT browser_collection_jobs_fencing_check CHECK (fencing_token >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_browser_collection_jobs_claim "
        "ON browser_collection_jobs (device_id, due_at) "
        "WHERE state = 'SCHEDULED'"
    )
    op.execute(
        "CREATE INDEX idx_browser_collection_jobs_workspace "
        "ON browser_collection_jobs (workspace_id, state, due_at)"
    )
    op.execute(
        "CREATE INDEX idx_browser_collection_jobs_publication "
        "ON browser_collection_jobs (publication_id, due_at)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_browser_collection_jobs_updated_at
        BEFORE UPDATE ON browser_collection_jobs
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    op.execute("ALTER TABLE browser_collection_jobs ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY browser_collection_jobs_workspace_policy
            ON browser_collection_jobs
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
        CREATE POLICY browser_collection_jobs_agent_policy
            ON browser_collection_jobs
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

    # 采样 Worker 需要读取目标 Publication，并把标准化指标 UPSERT 到快照表。
    # agent 会话已由服务端绑定到 workspace+device，这里只按 workspace 限定，不信任客户端传参。
    op.execute(
        """
        CREATE POLICY publications_agent_metrics_policy
            ON publications
            FOR SELECT
            USING (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
            )
        """
    )
    op.execute(
        """
        CREATE POLICY performance_snapshots_agent_metrics_policy
            ON performance_snapshots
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

    op.execute(
        "COMMENT ON TABLE browser_collection_jobs IS "
        "'Scheduled post-publication metric collections executed by local browser workers.'"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON browser_collection_jobs TO xing_app;
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS performance_snapshots_agent_metrics_policy ON performance_snapshots")
    op.execute("DROP POLICY IF EXISTS publications_agent_metrics_policy ON publications")
    op.execute("DROP TABLE IF EXISTS browser_collection_jobs")
    op.execute(
        "ALTER TABLE performance_snapshots "
        "DROP CONSTRAINT IF EXISTS performance_snapshots_age_bucket_check"
    )
    op.execute(
        "ALTER TABLE performance_snapshots "
        "ADD CONSTRAINT performance_snapshots_age_bucket_check "
        "CHECK (age_bucket IN ('1H','6H','24H','7D','30D'))"
    )
    op.execute("ALTER TABLE publish_attempts DROP CONSTRAINT IF EXISTS publish_attempts_failure_category_check")
    op.execute(
        "ALTER TABLE publish_attempts "
        "DROP COLUMN IF EXISTS failure_category, "
        "DROP COLUMN IF EXISTS mutation_started, "
        "DROP COLUMN IF EXISTS retryable"
    )
    op.execute("DROP INDEX IF EXISTS uq_publish_jobs_active_payload")
    op.execute("DROP INDEX IF EXISTS uq_publish_jobs_active_account")
    op.execute(
        "CREATE UNIQUE INDEX uq_publish_jobs_active_account "
        "ON publish_jobs (platform_account_id) "
        "WHERE state IN ('QUEUED','PREPARING','AWAITING_FINAL_CLICK')"
    )
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT IF EXISTS publish_jobs_failure_category_check")
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT IF EXISTS publish_jobs_max_attempts_check")
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT IF EXISTS publish_jobs_publication_id_fkey")
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT IF EXISTS publish_jobs_approved_by_fkey")
    op.execute(
        "ALTER TABLE publish_jobs "
        "DROP COLUMN IF EXISTS approved_at, "
        "DROP COLUMN IF EXISTS approved_by, "
        "DROP COLUMN IF EXISTS failure_category, "
        "DROP COLUMN IF EXISTS max_attempts, "
        "DROP COLUMN IF EXISTS retryable, "
        "DROP COLUMN IF EXISTS publication_id"
    )
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT IF EXISTS publish_jobs_state_check")
    op.execute(
        """
        ALTER TABLE publish_jobs
            ADD CONSTRAINT publish_jobs_state_check CHECK (
                state IN ('DRAFT','QUEUED','PREPARING','AWAITING_FINAL_CLICK','FAILED',
                          'AUTH_REQUIRED','LAYOUT_CHANGED','NEEDS_REVIEW','CANCELLED')
            )
        """
    )
    op.execute("ALTER TABLE publish_jobs DROP CONSTRAINT IF EXISTS publish_jobs_kind_check")
    op.execute(
        "ALTER TABLE publish_jobs ADD CONSTRAINT publish_jobs_kind_check "
        "CHECK (job_kind IN ('WECHAT_DRAFT'))"
    )