"""run 级工作记忆：``agent_run_notes``。

``scratch`` 是进程内的 ``list[dict]``，run 一结束就没了。这会让两件事退化：

- 长跑后段看不见前文，只记得最近 6 条观测；
- 人中途插的一句话（``INSTRUCTION``）在下一轮就丢失，等于「随时介入」只能
  做成「随时重来」。

这张薄表把五类底稿落库：``FACT`` / ``DECISION`` / ``REJECTED`` / ``GAP`` /
``INSTRUCTION``。它不是对话历史，也不是 ``memory_items`` 那种长期记忆；
``run_id`` 删除时它跟着删除，因为一次执行结束后的工作底稿没有独立价值。

``run_id`` 与 ``workspace_id`` 用复合外键指向 ``agent_runs(id, workspace_id)``：
worker 是 BYPASSRLS，普通外键挡不住「把 A 租户的笔记挂到 B 租户的 run 上」。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0076_agent_run_notes"
down_revision: str | None = "0075_topic_knowledge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE agent_run_notes (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL
                REFERENCES workspaces(id) ON DELETE CASCADE,
            run_id       uuid NOT NULL,
            kind         text NOT NULL,
            content      text NOT NULL,
            ref_id       uuid,
            pinned       boolean NOT NULL DEFAULT false,
            created_by   uuid,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT agent_run_notes_run_workspace_fkey
                FOREIGN KEY (run_id, workspace_id)
                REFERENCES agent_runs(id, workspace_id) ON DELETE CASCADE,
            CONSTRAINT agent_run_notes_kind_check
                CHECK (kind IN ('FACT','DECISION','REJECTED','GAP','INSTRUCTION'))
        )
        """
    )
    # 回喂按 run 取最近 / 钉住的笔记；按租户 + kind 查用于「被否掉的角度」。
    op.execute(
        "CREATE INDEX idx_agent_run_notes_run "
        "ON agent_run_notes (run_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_agent_run_notes_workspace_kind "
        "ON agent_run_notes (workspace_id, kind)"
    )
    op.execute(
        "COMMENT ON TABLE agent_run_notes IS "
        "'Per-run working memory: facts, decisions, rejected angles, gaps and "
        "human instructions. Not conversation history, not long-term memory.'"
    )

    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON agent_run_notes TO xing_app")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON agent_run_notes '
                        'TO xing_worker';
            END IF;
        END
        $$;
        """
    )
    op.execute("ALTER TABLE agent_run_notes ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY agent_run_notes_workspace_policy ON agent_run_notes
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
    op.execute("DROP TABLE IF EXISTS agent_run_notes")
