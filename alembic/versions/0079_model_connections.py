"""API 模型连接与工作区向量模型设置。

这张表是本轮 BYOK 功能的核心：用户把自己的厂商、Base URL、API Key 和模型名
存进来，运行时按 run 的发起人解析。密钥不在数据库里明文落盘，只存
AES-GCM 密文和 last4；密文解密所需的 master key 来自部署环境。

为什么 ``model_connections`` 同时支持 USER / WORKSPACE：

- USER：用户私有，只有本人可用；
- WORKSPACE：工作区共享，OWNER/ADMIN 创建，后台定时任务可用。

Embedding 必须按工作区统一：同一 workspace 的 chunk 向量必须来自同一模型/维度，
否则检索结果会静默错乱。所以工作区设置只允许指向 WORKSPACE 连接。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0079_model_connections"
down_revision: str | None = "0078_hotlist"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE model_connections (
            id                    uuid PRIMARY KEY DEFAULT uuidv7(),
            owner_type            text NOT NULL DEFAULT 'USER',
            owner_user_id         uuid REFERENCES users(id) ON DELETE CASCADE,
            workspace_id          uuid REFERENCES workspaces(id) ON DELETE CASCADE,
            name                  text NOT NULL,
            provider              text NOT NULL,
            base_url              text NOT NULL,
            api_key_ciphertext    text NOT NULL,
            api_key_last4         text NOT NULL,
            api_key_fingerprint   text NOT NULL,
            key_version           smallint NOT NULL DEFAULT 1,
            capabilities          text[] NOT NULL DEFAULT '{CHAT}'::text[],
            chat_model            text,
            embedding_model       text,
            fast_model            text,
            smart_model           text,
            embedding_dim         integer,
            input_price_per_1k    numeric(18,8) NOT NULL DEFAULT 0,
            output_price_per_1k   numeric(18,8) NOT NULL DEFAULT 0,
            max_output_tokens     integer NOT NULL DEFAULT 8192,
            is_default            boolean NOT NULL DEFAULT false,
            status                text NOT NULL DEFAULT 'ACTIVE',
            last_tested_at        timestamptz,
            last_test_ok          boolean,
            last_test_error       text,
            created_by            uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at            timestamptz NOT NULL DEFAULT now(),
            updated_at            timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT model_connections_owner_check CHECK (
                (owner_type = 'USER' AND owner_user_id IS NOT NULL AND workspace_id IS NULL)
                OR
                (owner_type = 'WORKSPACE' AND owner_user_id IS NULL AND workspace_id IS NOT NULL)
            ),
            CONSTRAINT model_connections_status_check
                CHECK (status IN ('ACTIVE','DISABLED','INVALID')),
            CONSTRAINT model_connections_key_version_check CHECK (key_version >= 1),
            CONSTRAINT model_connections_capabilities_check CHECK (
                cardinality(capabilities) >= 1
                AND capabilities <@ ARRAY['CHAT','EMBEDDING']::text[]
            ),
            CONSTRAINT model_connections_chat_model_check CHECK (
                NOT ('CHAT' = ANY(capabilities)) OR chat_model IS NOT NULL
            ),
            CONSTRAINT model_connections_embedding_model_check CHECK (
                NOT ('EMBEDDING' = ANY(capabilities))
                OR (embedding_model IS NOT NULL AND embedding_dim IS NOT NULL)
            ),
            CONSTRAINT model_connections_price_check CHECK (
                input_price_per_1k >= 0 AND output_price_per_1k >= 0
            ),
            CONSTRAINT model_connections_max_output_check CHECK (max_output_tokens > 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX model_connections_user_name ON model_connections "
        "(owner_user_id, lower(name)) WHERE owner_type = 'USER'"
    )
    op.execute(
        "CREATE UNIQUE INDEX model_connections_workspace_name ON model_connections "
        "(workspace_id, lower(name)) WHERE owner_type = 'WORKSPACE'"
    )
    op.execute(
        "CREATE UNIQUE INDEX model_connections_user_default ON model_connections "
        "(owner_user_id) WHERE owner_type = 'USER' AND is_default"
    )
    op.execute(
        "CREATE UNIQUE INDEX model_connections_workspace_default ON model_connections "
        "(workspace_id) WHERE owner_type = 'WORKSPACE' AND is_default"
    )
    op.execute(
        "CREATE INDEX model_connections_user ON model_connections "
        "(owner_user_id, created_at DESC) WHERE owner_type = 'USER'"
    )
    op.execute(
        "CREATE INDEX model_connections_workspace ON model_connections "
        "(workspace_id, created_at DESC) WHERE owner_type = 'WORKSPACE'"
    )
    op.execute(
        "CREATE INDEX model_connections_owner_status ON model_connections "
        "(owner_user_id, workspace_id, status)"
    )

    op.execute(
        """
        CREATE TABLE workspace_model_settings (
            workspace_id            uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
            embedding_connection_id uuid REFERENCES model_connections(id) ON DELETE SET NULL,
            embedding_model         text,
            embedding_dim           integer,
            updated_by              uuid REFERENCES users(id) ON DELETE SET NULL,
            updated_at              timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT workspace_model_settings_dim_check CHECK (
                embedding_dim IS NULL OR embedding_dim = 1024
            )
        )
        """
    )

    op.execute("ALTER TABLE model_connections ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY model_connections_owner_policy ON model_connections
        FOR ALL
        USING (
            (owner_type = 'USER' AND owner_user_id = app.current_user_id())
            OR
            (owner_type = 'WORKSPACE'
             AND workspace_id = app.current_workspace_id()
             AND app.is_workspace_member(workspace_id))
        )
        WITH CHECK (
            (owner_type = 'USER' AND owner_user_id = app.current_user_id())
            OR
            (owner_type = 'WORKSPACE'
             AND workspace_id = app.current_workspace_id()
             AND app.is_workspace_member(workspace_id))
        )
        """
    )
    op.execute("ALTER TABLE workspace_model_settings ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY workspace_model_settings_workspace_policy ON workspace_model_settings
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
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS created_by uuid "
        "REFERENCES users(id) ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS model_connection_id uuid "
        "REFERENCES model_connections(id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_runs_created_by ON agent_runs (created_by, started_at DESC) "
        "WHERE created_by IS NOT NULL"
    )

    op.execute(
        "ALTER TABLE llm_calls ADD COLUMN IF NOT EXISTS connection_id uuid "
        "REFERENCES model_connections(id) ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE llm_calls ADD COLUMN IF NOT EXISTS billing_mode text NOT NULL DEFAULT 'PLATFORM'"
    )
    op.execute(
        "ALTER TABLE llm_calls ADD CONSTRAINT llm_calls_billing_mode_check "
        "CHECK (billing_mode IN ('PLATFORM','BYOK'))"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_llm_calls_connection ON llm_calls "
        "(connection_id, started_at DESC) WHERE connection_id IS NOT NULL"
    )

    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON model_connections TO xing_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON workspace_model_settings TO xing_app")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON model_connections TO xing_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON workspace_model_settings TO xing_worker';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE llm_calls DROP CONSTRAINT IF EXISTS llm_calls_billing_mode_check")
    op.execute("DROP INDEX IF EXISTS idx_llm_calls_connection")
    op.execute("ALTER TABLE llm_calls DROP COLUMN IF EXISTS billing_mode")
    op.execute("ALTER TABLE llm_calls DROP COLUMN IF EXISTS connection_id")
    op.execute("DROP INDEX IF EXISTS idx_agent_runs_created_by")
    op.execute("ALTER TABLE agent_runs DROP COLUMN IF EXISTS model_connection_id")
    op.execute("ALTER TABLE agent_runs DROP COLUMN IF EXISTS created_by")
    op.execute("DROP TABLE IF EXISTS workspace_model_settings")
    op.execute("DROP TABLE IF EXISTS model_connections")
