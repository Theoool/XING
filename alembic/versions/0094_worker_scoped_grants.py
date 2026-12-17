"""确保 xing_worker_scoped 角色及表权限随迁移自动就绪。

0093 新增了 scoped RLS policy，但角色授权只在手工执行 worker_role.sql 后才存在。
存量开发库因此出现：handler 已 SET LOCAL ROLE xing_worker_scoped，却在写
agent_runs 时收到 permission denied，并被全局错误映射误报为 WORKSPACE_FORBIDDEN。

本迁移把角色、成员关系、schema USAGE、逐表/序列权限和 app 函数 EXECUTE
幂等补齐，避免「代码已更新但数据库脚本没重跑」造成半可用状态。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0094_worker_scoped_grants"
down_revision: str | None = "0093_p0_integrity_guards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                CREATE ROLE xing_worker_scoped
                    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOBYPASSRLS;
            ELSE
                ALTER ROLE xing_worker_scoped
                    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOBYPASSRLS;
            END IF;
        END
        $$
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT xing_worker_scoped TO xing_worker;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                    REVOKE xing_app FROM xing_worker;
                END IF;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                EXECUTE format(
                    'GRANT CONNECT ON DATABASE %I TO xing_worker_scoped',
                    current_database()
                );
            END IF;
        END
        $$
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                GRANT USAGE ON SCHEMA public, app TO xing_worker_scoped;
            END IF;
        END
        $$
        """
    )
    op.execute(
        """
        DO $$
        DECLARE
            item record;
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped')
               OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                RETURN;
            END IF;

            -- 每次从 xing_worker 的当前直接授权重建，防止角色权限继续漂移。
            EXECUTE 'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM xing_worker_scoped';
            EXECUTE 'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM xing_worker_scoped';
            FOR item IN
                SELECT table_name,
                       string_agg(DISTINCT privilege_type, ', ' ORDER BY privilege_type) AS privileges
                  FROM information_schema.role_table_grants
                 WHERE table_schema = 'public'
                   AND grantee = 'xing_worker'
                 GROUP BY table_name
            LOOP
                EXECUTE format(
                    'GRANT %s ON TABLE public.%I TO xing_worker_scoped',
                    item.privileges,
                    item.table_name
                );
            END LOOP;
        END
        $$
        """
    )
    op.execute(
        """
        DO $$
        DECLARE
            fn record;
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                RETURN;
            END IF;
            FOR fn IN
                SELECT p.oid::regprocedure AS signature
                  FROM pg_proc p
                  JOIN pg_namespace n ON n.oid = p.pronamespace
                 WHERE n.nspname = 'app'
            LOOP
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION %s TO xing_worker_scoped',
                    fn.signature
                );
            END LOOP;
        END
        $$
        """
    )


def downgrade() -> None:
    # 角色可能是集群共享对象，降级不删除角色，只收回当前库权限与成员关系。
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                EXECUTE 'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM xing_worker_scoped';
                EXECUTE 'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM xing_worker_scoped';
                REVOKE USAGE ON SCHEMA public, app FROM xing_worker_scoped;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker')
               AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                REVOKE xing_worker_scoped FROM xing_worker;
            END IF;
        END
        $$
        """
    )
