"""浏览器发布 Worker：设备配对、平台账号、发布任务和租约尝试。

四张表把「谁在本机执行」「绑定哪个平台 Profile」「要发布什么」「当前租约归谁」
分开。``publications`` 仍然只记录已确认的发布事实，本迁移不会向它写入草稿任务。

设备认证使用独立 token 与 RLS GUC，不复用用户会话：

* ``app.browser_pairing_code_hash`` 只允许兑换一个待配对设备；
* ``app.browser_device_token_hash`` 只允许按 token 哈希读到自己的设备行；
* 认证成功后由服务端绑定 ``app.browser_agent='on'``、``app.browser_device_id`` 和
  ``app.current_workspace_id()``，RLS 将该设备限制在自己的工作区与 device_id 内。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0098_browser_publishing"
down_revision: str | None = "0097_canonical_rss_feeds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE browser_devices (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id        uuid NOT NULL
                                REFERENCES workspaces(id) ON DELETE CASCADE,
            name                text NOT NULL,
            status              text NOT NULL DEFAULT 'PENDING',
            pairing_code_hash   text,
            pairing_expires_at  timestamptz,
            token_hash          text,
            token_prefix        text,
            agent_version       text,
            os                  text,
            capabilities        jsonb NOT NULL DEFAULT '{}'::jsonb,
            last_seen_at        timestamptz,
            paired_at           timestamptz,
            revoked_at          timestamptz,
            created_by          uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT browser_devices_status_check
                CHECK (status IN ('PENDING','ACTIVE','REVOKED')),
            CONSTRAINT browser_devices_credential_check CHECK (
                (status = 'PENDING'
                 AND pairing_code_hash IS NOT NULL
                 AND pairing_expires_at IS NOT NULL)
                OR
                (status IN ('ACTIVE','REVOKED') AND token_hash IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX browser_devices_pairing_code_unique "
        "ON browser_devices (pairing_code_hash) "
        "WHERE pairing_code_hash IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX browser_devices_token_hash_unique "
        "ON browser_devices (token_hash) "
        "WHERE token_hash IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX idx_browser_devices_workspace_status "
        "ON browser_devices (workspace_id, status)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_browser_devices_updated_at
        BEFORE UPDATE ON browser_devices
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    op.execute(
        """
        CREATE TABLE platform_accounts (
            id               uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id     uuid NOT NULL
                             REFERENCES workspaces(id) ON DELETE CASCADE,
            device_id        uuid NOT NULL
                             REFERENCES browser_devices(id) ON DELETE CASCADE,
            platform         text NOT NULL,
            profile_key      text NOT NULL,
            display_name     text NOT NULL,
            status           text NOT NULL DEFAULT 'UNKNOWN',
            last_checked_at  timestamptz,
            metadata         jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT platform_accounts_device_profile_key
                UNIQUE (device_id, platform, profile_key),
            CONSTRAINT platform_accounts_platform_check
                CHECK (platform IN ('WECHAT','ZHIHU','XIAOHONGSHU','BILIBILI','DOUYIN')),
            CONSTRAINT platform_accounts_status_check
                CHECK (status IN ('UNKNOWN','READY','AUTH_REQUIRED','LAYOUT_CHANGED','DISABLED')),
            CONSTRAINT platform_accounts_profile_key_check
                CHECK (profile_key ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_platform_accounts_workspace_platform "
        "ON platform_accounts (workspace_id, platform)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_platform_accounts_updated_at
        BEFORE UPDATE ON platform_accounts
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    op.execute(
        """
        CREATE TABLE publish_jobs (
            id                     uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id           uuid NOT NULL
                                   REFERENCES workspaces(id) ON DELETE CASCADE,
            content_id             uuid NOT NULL
                                   REFERENCES contents(id) ON DELETE RESTRICT,
            content_version_number integer NOT NULL,
            production_id          uuid REFERENCES productions(id) ON DELETE SET NULL,
            platform_account_id    uuid NOT NULL
                                   REFERENCES platform_accounts(id) ON DELETE RESTRICT,
            device_id              uuid NOT NULL
                                   REFERENCES browser_devices(id) ON DELETE RESTRICT,
            platform               text NOT NULL,
            job_kind               text NOT NULL,
            state                  text NOT NULL DEFAULT 'DRAFT',
            payload                jsonb NOT NULL,
            payload_hash           text NOT NULL,
            idempotency_key        text NOT NULL,
            submit_policy          text NOT NULL DEFAULT 'MANUAL_FINAL',
            scheduled_at           timestamptz,
            error_code             text,
            error_message          text,
            created_by             uuid REFERENCES users(id) ON DELETE SET NULL,
            enqueued_at            timestamptz,
            prepared_at            timestamptz,
            finished_at            timestamptz,
            created_at             timestamptz NOT NULL DEFAULT now(),
            updated_at             timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT publish_jobs_idempotency_key
                UNIQUE (workspace_id, idempotency_key),
            CONSTRAINT publish_jobs_state_check CHECK (
                state IN ('DRAFT','QUEUED','PREPARING','AWAITING_FINAL_CLICK',
                          'FAILED','AUTH_REQUIRED','LAYOUT_CHANGED','NEEDS_REVIEW','CANCELLED')
            ),
            CONSTRAINT publish_jobs_kind_check CHECK (job_kind IN ('WECHAT_DRAFT')),
            CONSTRAINT publish_jobs_submit_policy_check
                CHECK (submit_policy IN ('MANUAL_FINAL'))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_publish_jobs_active_account "
        "ON publish_jobs (platform_account_id) "
        "WHERE state IN ('QUEUED','PREPARING','AWAITING_FINAL_CLICK')"
    )
    op.execute(
        "CREATE INDEX idx_publish_jobs_claim "
        "ON publish_jobs (device_id, created_at) WHERE state = 'QUEUED'"
    )
    op.execute(
        "CREATE INDEX idx_publish_jobs_workspace_state "
        "ON publish_jobs (workspace_id, state, created_at)"
    )
    op.execute("CREATE INDEX idx_publish_jobs_content ON publish_jobs (content_id)")
    op.execute(
        """
        CREATE TRIGGER trg_publish_jobs_updated_at
        BEFORE UPDATE ON publish_jobs
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    op.execute(
        """
        CREATE TABLE publish_attempts (
            id               uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id     uuid NOT NULL
                             REFERENCES workspaces(id) ON DELETE CASCADE,
            job_id           uuid NOT NULL
                             REFERENCES publish_jobs(id) ON DELETE CASCADE,
            device_id        uuid NOT NULL
                             REFERENCES browser_devices(id) ON DELETE RESTRICT,
            attempt_number   integer NOT NULL,
            status           text NOT NULL DEFAULT 'LEASED',
            lease_id         uuid NOT NULL,
            fencing_token    bigint NOT NULL,
            adapter_version  text,
            phase            text,
            message          text,
            heartbeat_at     timestamptz NOT NULL DEFAULT now(),
            lease_expires_at timestamptz NOT NULL,
            outcome          text,
            result           jsonb NOT NULL DEFAULT '{}'::jsonb,
            error            jsonb,
            started_at       timestamptz NOT NULL DEFAULT now(),
            finished_at      timestamptz,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT publish_attempts_job_attempt_key UNIQUE (job_id, attempt_number),
            CONSTRAINT publish_attempts_lease_id_key UNIQUE (lease_id),
            CONSTRAINT publish_attempts_number_check CHECK (attempt_number >= 1),
            CONSTRAINT publish_attempts_fencing_check CHECK (fencing_token >= 1),
            CONSTRAINT publish_attempts_status_check
                CHECK (status IN ('LEASED','RUNNING','SUCCEEDED','FAILED','EXPIRED')),
            CONSTRAINT publish_attempts_outcome_check CHECK (
                outcome IS NULL OR outcome IN
                    ('PREPARED','AUTH_REQUIRED','LAYOUT_CHANGED','FAILED','NEEDS_REVIEW')
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_publish_attempts_active_job "
        "ON publish_attempts (job_id) WHERE status IN ('LEASED','RUNNING')"
    )
    op.execute(
        "CREATE INDEX idx_publish_attempts_job_created "
        "ON publish_attempts (job_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_publish_attempts_device_active "
        "ON publish_attempts (device_id, status, lease_expires_at)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_publish_attempts_updated_at
        BEFORE UPDATE ON publish_attempts
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )

    # 普通用户：沿用工作区 + 成员策略；写入权限由 API 的 CONTENT_PUBLISH 守卫负责。
    for table in ("browser_devices", "platform_accounts", "publish_jobs", "publish_attempts"):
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

    # 未登录设备的两条窄通道：只能按请求上下文里的哈希看到对应行。
    op.execute(
        """
        CREATE POLICY browser_devices_pairing_lookup_policy
            ON browser_devices
            FOR SELECT
            USING (
                current_user = 'xing_app'
                AND app.current_user_id() IS NULL
                AND status = 'PENDING'
                AND pairing_code_hash = nullif(
                    current_setting('app.browser_pairing_code_hash', true), ''
                )
            )
        """
    )
    op.execute(
        """
        CREATE POLICY browser_devices_pairing_consume_policy
            ON browser_devices
            FOR UPDATE
            USING (
                current_user = 'xing_app'
                AND app.current_user_id() IS NULL
                AND status = 'PENDING'
                AND pairing_code_hash = nullif(
                    current_setting('app.browser_pairing_code_hash', true), ''
                )
            )
            WITH CHECK (
                current_user = 'xing_app'
                AND app.current_user_id() IS NULL
                AND status = 'ACTIVE'
                AND token_hash IS NOT NULL
                AND pairing_code_hash IS NULL
            )
        """
    )
    op.execute(
        """
        CREATE POLICY browser_devices_token_lookup_policy
            ON browser_devices
            FOR SELECT
            USING (
                current_user = 'xing_app'
                AND app.current_user_id() IS NULL
                AND status = 'ACTIVE'
                AND token_hash = nullif(
                    current_setting('app.browser_device_token_hash', true), ''
                )
            )
        """
    )

    # 已认证 Worker：只能在服务端绑定的 workspace + device_id 内读写。
    op.execute(
        """
        CREATE POLICY browser_devices_agent_policy
            ON browser_devices
            FOR ALL
            USING (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
                AND id = nullif(current_setting('app.browser_device_id', true), '')::uuid
            )
            WITH CHECK (
                current_user = 'xing_app'
                AND current_setting('app.browser_agent', true) = 'on'
                AND workspace_id = app.current_workspace_id()
                AND id = nullif(current_setting('app.browser_device_id', true), '')::uuid
            )
        """
    )
    for table in ("platform_accounts", "publish_jobs", "publish_attempts"):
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

    op.execute(
        "COMMENT ON TABLE browser_devices IS "
        "'Paired local browser workers; tokens and cookies never leave the device.'"
    )
    op.execute(
        "COMMENT ON TABLE platform_accounts IS "
        "'Platform accounts bound to a local browser profile.'"
    )
    op.execute(
        "COMMENT ON TABLE publish_jobs IS "
        "'Durable publication preparations executed by paired local browser workers.'"
    )
    op.execute(
        "COMMENT ON TABLE publish_attempts IS "
        "'Append-only execution attempts with lease/fencing state.'"
    )
    # 顺带修复 0087 建表时遗漏的表注释，使 ORM 与数据库重新完全一致。
    op.execute(
        "COMMENT ON TABLE recommendation_events IS "
        "'Append-only recommendation impressions and clicks for funnel metrics.'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS publish_attempts")
    op.execute("DROP TABLE IF EXISTS publish_jobs")
    op.execute("DROP TABLE IF EXISTS platform_accounts")
    op.execute("DROP TABLE IF EXISTS browser_devices")