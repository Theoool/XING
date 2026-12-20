"""LangGraph 对话图的 checkpointer 表 + Agent 审批单（E2）。

两张事，互相配套：

1. **checkpointer 四张表**（``checkpoints`` / ``checkpoint_blobs`` / ``checkpoint_writes``
   / ``checkpoint_migrations``）：结构与 ``langgraph-checkpoint-postgres`` 的迁移
   完全一致，并预置 ``checkpoint_migrations`` 的版本行到 9 —— ``AsyncPostgresSaver.setup()``
   看到已是最新版本就不会再跑 DDL（运行期角色没有 DDL 权限）。
   RLS：对话图的 ``thread_id`` 就是 ``str(conversation_id)``（UUIDv7 全局唯一），
   所以策略按「thread_id 指向的会话是否属于当前工作区」限定；worker 角色
   BYPASSRLS，不受影响。
2. **``agent_approvals``**：一次被 ``interrupt()`` 挂起的写工具审批单。
   一个 run 同时只能有一张 PENDING（图恢复时节点会重放，建单必须幂等）。

三处都可空/有默认，不锁旧进程：滚动升级期间旧代码不会碰这两组表。
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0108_agent_checkpointer"
down_revision: str | None = "0107_langgraph_ledger_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECKPOINT_TABLES: tuple[str, ...] = (
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
)


def _grant(table: str, *, privileges: str = "SELECT, INSERT, UPDATE, DELETE") -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT {privileges} ON {table} TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT {privileges} ON {table} TO xing_worker;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                GRANT {privileges} ON {table} TO xing_worker_scoped;
            END IF;
        END
        $$;
        """
    )


def _enable_checkpoint_rls(table: str) -> None:
    """按「thread_id → conversations.workspace_id」限定可见范围。"""
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_workspace_policy
            ON {table}
            FOR ALL
            USING (
                thread_id ~ '^[0-9a-fA-F-]{{36}}$'
                AND thread_id::uuid IN (
                    SELECT id FROM conversations WHERE workspace_id = app.current_workspace_id()
                )
            )
            WITH CHECK (
                thread_id ~ '^[0-9a-fA-F-]{{36}}$'
                AND thread_id::uuid IN (
                    SELECT id FROM conversations WHERE workspace_id = app.current_workspace_id()
                )
            )
        """
    )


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


def upgrade() -> None:
    # ------------------------------------------------------ checkpointer
    op.execute(
        """
        CREATE TABLE checkpoint_migrations (
            v INTEGER PRIMARY KEY
        )
        """
    )
    op.execute(
        """
        CREATE TABLE checkpoints (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            checkpoint_id TEXT NOT NULL,
            parent_checkpoint_id TEXT,
            type TEXT,
            checkpoint JSONB NOT NULL,
            metadata JSONB NOT NULL DEFAULT '{}',
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE checkpoint_blobs (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            channel TEXT NOT NULL,
            version TEXT NOT NULL,
            type TEXT NOT NULL,
            blob BYTEA,
            PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE checkpoint_writes (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            checkpoint_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            idx INTEGER NOT NULL,
            channel TEXT NOT NULL,
            type TEXT,
            blob BYTEA NOT NULL,
            task_path TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
        )
        """
    )
    op.execute("CREATE INDEX checkpoints_thread_id_idx ON checkpoints(thread_id)")
    op.execute("CREATE INDEX checkpoint_blobs_thread_id_idx ON checkpoint_blobs(thread_id)")
    op.execute("CREATE INDEX checkpoint_writes_thread_id_idx ON checkpoint_writes(thread_id)")
    # 预置迁移版本：AsyncPostgresSaver.setup() 看到 9 就不跑任何 DDL。
    op.execute("INSERT INTO checkpoint_migrations (v) VALUES (0), (1), (2), (3), (4), (5), (6), (7), (8), (9)")
    for table in _CHECKPOINT_TABLES:
        _enable_checkpoint_rls(table)
        _grant(table)
    _grant("checkpoint_migrations")

    # -------------------------------------------------- agent_approvals
    op.execute(
        """
        CREATE TABLE agent_approvals (
            id            uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id  uuid NOT NULL
                CONSTRAINT agent_approvals_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            run_id        uuid NOT NULL
                CONSTRAINT agent_approvals_run_id_fkey
                    REFERENCES agent_runs (id) ON DELETE CASCADE,
            thread_id     text NOT NULL,
            payload       jsonb NOT NULL,
            status        text NOT NULL DEFAULT 'PENDING',
            decided_by    uuid
                CONSTRAINT agent_approvals_decided_by_fkey
                    REFERENCES users (id) ON DELETE SET NULL,
            decided_at    timestamptz,
            created_at    timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT agent_approvals_status_check
                CHECK (status IN ('PENDING','APPROVED','REJECTED','CANCELLED'))
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX agent_approvals_one_pending_per_run
            ON agent_approvals (run_id) WHERE status = 'PENDING'
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_approvals_workspace_status ON agent_approvals (workspace_id, status)"
    )
    op.execute(
        "COMMENT ON TABLE agent_approvals IS "
        "'Human approval for an interrupted write-tool call in a graph run.'"
    )
    _enable_workspace_rls("agent_approvals")
    _grant("agent_approvals", privileges="SELECT, INSERT, UPDATE")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_approvals")
    for table in reversed(_CHECKPOINT_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP TABLE IF EXISTS checkpoint_migrations")
