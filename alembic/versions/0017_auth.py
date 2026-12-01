"""认证：凭据、会话、一次性令牌、第三方账号、工作区邀请。

## 为什么会话在 PG 而不是 Redis

Redis 重启丢会话只是次要原因。真正的理由是**要能查**：设备列表、最后活跃时间、
登录方式。这些在 Redis 里要么另存一份、要么查不了。

只存 ``sha256(token)``。库泄露时攻击者拿到的哈希不能当凭据用 —— 与密码必须哈希
是同一个道理。``token_hash`` 是唯一索引，校验走索引等值查找，不做全表扫。

## 为什么这几张表不开 RLS

``user_sessions`` / ``auth_tokens`` / ``user_oauth_accounts`` 是**用户级**对象，
跨工作区存在。RLS 的维度是 ``workspace_id``，表达不了「这条会话属于哪个租户」。
应用层严格按 ``user_id`` 过滤，与 ``workspaces`` 的处理一致。

``workspace_invites`` 有 ``workspace_id``，所以开 RLS —— 但它同时是「给还不是成员
的人用的」。接受邀请必须走**不绑 RLS 的会话**按 token 查，token 本身就是凭据。

## 为什么 users.password_hash 允许 NULL

- GitHub 注册的账号本来就没有密码。
- 存量用户（含开发库里的几千个测试账号）没有密码，NULL 表示「未设置」，
  登录时明确提示走「忘记密码」，而不是拿空串去和哈希比对。

## app.can_write 为什么现在建、却不挂到 policy 上

函数先就位（阶段 C 直接加到 policy 的 ``WITH CHECK``），但一次性改 27 张表的
policy 会把这次迁移的失败面放得太大。角色执行先进应用层，库层随后补。

函数在 ``app.current_user_id() IS NULL`` 时返回 true 是刻意的：worker 用
``xing_worker``（BYPASSRLS）不走这条路径；而 ``xing_app`` 在无用户上下文时
``is_workspace_member`` 本来就是 false，读都读不到，不存在「靠这个洞写入」。
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0017_auth"
down_revision: str | None = "0016_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ==============================================================
    # 1. users 补凭据列
    # ==============================================================
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash text")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified_at timestamptz")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at timestamptz")
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'ACTIVE'"
    )
    # 命名显式给出，避免依赖 Base.metadata 的 convention 推导（那条路径会让
    # alembic check 报一堆无关 diff）。
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'users_status_check'
            ) THEN
                ALTER TABLE users
                    ADD CONSTRAINT users_status_check
                    CHECK (status IN ('ACTIVE', 'SUSPENDED', 'DELETED'));
            END IF;
        END
        $$;
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_users_status ON users (status) WHERE status <> 'ACTIVE'"
    )
    op.execute(
        "COMMENT ON COLUMN users.password_hash IS "
        "'Argon2id PHC string. NULL = no password set (OAuth-only or legacy account).'"
    )
    op.execute(
        "COMMENT ON COLUMN users.status IS "
        "'ACTIVE = usable; SUSPENDED = login refused; DELETED = tombstone, address not reusable.'"
    )

    # ==============================================================
    # 2. 会话
    # ==============================================================
    op.execute(
        """
        CREATE TABLE user_sessions (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            user_id         uuid NOT NULL
                            REFERENCES users(id) ON DELETE CASCADE,
            token_hash      text NOT NULL,
            auth_method     text NOT NULL DEFAULT 'password'
                            CHECK (auth_method IN ('password', 'github')),
            user_agent      text,
            ip              text,
            created_at      timestamptz NOT NULL DEFAULT now(),
            last_seen_at    timestamptz NOT NULL DEFAULT now(),
            expires_at      timestamptz NOT NULL,
            revoked_at      timestamptz,
            CONSTRAINT user_sessions_token_hash_unique UNIQUE (token_hash)
        )
        """
    )
    # 设备列表按 user 查、最近使用在前。
    op.execute(
        "CREATE INDEX idx_user_sessions_user "
        "ON user_sessions (user_id, last_seen_at DESC)"
    )
    # 过期清理任务只扫活的会话，部分索引让清理不随历史会话膨胀。
    op.execute(
        "CREATE INDEX idx_user_sessions_expiry "
        "ON user_sessions (expires_at) WHERE revoked_at IS NULL"
    )
    op.execute(
        "COMMENT ON TABLE user_sessions IS "
        "'Opaque bearer session. Only sha256(token) is stored; plaintext never touches the DB.'"
    )

    # ==============================================================
    # 3. 一次性令牌（邮箱验证 / 重置密码）
    # ==============================================================
    op.execute(
        """
        CREATE TABLE auth_tokens (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            user_id         uuid NOT NULL
                            REFERENCES users(id) ON DELETE CASCADE,
            purpose         text NOT NULL
                            CHECK (purpose IN ('VERIFY_EMAIL', 'RESET_PASSWORD')),
            token_hash      text NOT NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            expires_at      timestamptz NOT NULL,
            used_at         timestamptz,
            CONSTRAINT auth_tokens_token_hash_unique UNIQUE (token_hash)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_auth_tokens_user "
        "ON auth_tokens (user_id, purpose, created_at DESC)"
    )
    op.execute(
        "COMMENT ON TABLE auth_tokens IS "
        "'Single-use email tokens. Consuming one sets used_at; rows are kept so a "
        "replayed link is distinguishable from an expired one.'"
    )

    # ==============================================================
    # 4. 第三方账号
    # ==============================================================
    op.execute(
        """
        CREATE TABLE user_oauth_accounts (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            user_id             uuid NOT NULL
                                REFERENCES users(id) ON DELETE CASCADE,
            provider            text NOT NULL CHECK (provider IN ('github')),
            provider_user_id    text NOT NULL,
            provider_login      text,
            email               text,
            created_at          timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT user_oauth_provider_user_unique
                UNIQUE (provider, provider_user_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_user_oauth_user ON user_oauth_accounts (user_id)"
    )
    # 同一个 user 同一 provider 只能绑一个账号，否则「用哪个 GitHub 登录」没有答案。
    op.execute(
        "CREATE UNIQUE INDEX user_oauth_user_provider_unique "
        "ON user_oauth_accounts (user_id, provider)"
    )

    # ==============================================================
    # 5. 工作区邀请
    # ==============================================================
    op.execute(
        """
        CREATE TABLE workspace_invites (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL
                            REFERENCES workspaces(id) ON DELETE CASCADE,
            email           text NOT NULL,
            role            text NOT NULL
                            CHECK (role IN ('ADMIN', 'EDITOR', 'VIEWER')),
            token_hash      text NOT NULL,
            invited_by      uuid NOT NULL
                            REFERENCES users(id) ON DELETE RESTRICT,
            created_at      timestamptz NOT NULL DEFAULT now(),
            expires_at      timestamptz NOT NULL,
            accepted_at     timestamptz,
            accepted_by     uuid REFERENCES users(id) ON DELETE SET NULL,
            revoked_at      timestamptz,
            CONSTRAINT workspace_invites_token_hash_unique UNIQUE (token_hash)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_workspace_invites_workspace "
        "ON workspace_invites (workspace_id, created_at DESC)"
    )
    # 同一工作区对同一邮箱只能有一张「还没被处理」的邀请。
    # 用 lower(email)：大小写不同不应产生两张邀请。
    op.execute(
        "CREATE UNIQUE INDEX workspace_invites_pending_unique "
        "ON workspace_invites (workspace_id, lower(email)) "
        "WHERE accepted_at IS NULL AND revoked_at IS NULL"
    )

    op.execute("ALTER TABLE workspace_invites ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY workspace_invites_workspace_policy
        ON workspace_invites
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

    # ==============================================================
    # 6. 角色写入判定（阶段 C 挂到 policy）
    # ==============================================================
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_write(target_workspace_id uuid)
        RETURNS boolean
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1
                FROM public.workspace_members wm
                WHERE wm.workspace_id = target_workspace_id
                  AND wm.user_id = app.current_user_id()
                  AND wm.role IN ('OWNER', 'ADMIN', 'EDITOR')
            );
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.can_write(uuid) FROM PUBLIC")

    # ==============================================================
    # 7. 授权
    # ==============================================================
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON user_sessions TO xing_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON auth_tokens TO xing_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON user_oauth_accounts TO xing_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON workspace_invites TO xing_app;
                EXECUTE 'GRANT EXECUTE ON FUNCTION app.can_write(uuid) TO xing_app';
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                -- worker 不碰认证表；invites 需要读（邀请被接受后可能触发任务）。
                GRANT SELECT ON workspace_invites TO xing_worker;
                EXECUTE 'GRANT EXECUTE ON FUNCTION app.can_write(uuid) TO xing_worker';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS workspace_invites_workspace_policy ON workspace_invites")
    op.execute("ALTER TABLE workspace_invites DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE IF EXISTS workspace_invites CASCADE")
    op.execute("DROP TABLE IF EXISTS user_oauth_accounts CASCADE")
    op.execute("DROP TABLE IF EXISTS auth_tokens CASCADE")
    op.execute("DROP TABLE IF EXISTS user_sessions CASCADE")
    op.execute("DROP FUNCTION IF EXISTS app.can_write(uuid)")
    op.execute("DROP INDEX IF EXISTS idx_users_status")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_status_check")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS status")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS last_login_at")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS email_verified_at")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS password_hash")
