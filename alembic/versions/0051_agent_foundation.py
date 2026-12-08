"""Agent foundation: sessions, tool-call ownership, task provenance.

This is the only migration in the memory/agent series that touches existing
tables. It deliberately adds columns instead of new audit tables:

* ``conversations.kind`` gains ``AGENT`` — one session/message model, not two.
* ``tool_calls.skill_run_id`` becomes nullable — agents call tools directly.
* ``agent_runs.conversation_id`` links an execution back to its chat.
* ``tasks`` gains the actor and the agent run that requested the action.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0051_agent_foundation"
down_revision: str | None = "0050_rss_item_import_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE conversations DROP CONSTRAINT conversations_kind_check")
    op.execute(
        """
        ALTER TABLE conversations
        ADD CONSTRAINT conversations_kind_check
        CHECK (kind IN ('DRAFT', 'REVISE', 'ASK', 'AGENT'))
        """
    )

    op.execute("ALTER TABLE tool_calls ALTER COLUMN skill_run_id DROP NOT NULL")

    op.execute(
        """
        ALTER TABLE agent_runs
        ADD COLUMN conversation_id uuid
        REFERENCES conversations(id) ON DELETE SET NULL
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_runs_conversation "
        "ON agent_runs (conversation_id, started_at DESC) "
        "WHERE conversation_id IS NOT NULL"
    )

    op.execute(
        """
        ALTER TABLE tasks
        ADD COLUMN created_by uuid REFERENCES users(id) ON DELETE SET NULL,
        ADD COLUMN agent_run_id uuid REFERENCES agent_runs(id) ON DELETE SET NULL,
        ADD COLUMN action_kind text
        """
    )
    op.execute(
        "CREATE INDEX idx_tasks_agent_run ON tasks (agent_run_id) "
        "WHERE agent_run_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_tasks_agent_run")
    op.execute(
        "ALTER TABLE tasks "
        "DROP COLUMN IF EXISTS action_kind, "
        "DROP COLUMN IF EXISTS agent_run_id, "
        "DROP COLUMN IF EXISTS created_by"
    )

    op.execute("DROP INDEX IF EXISTS idx_agent_runs_conversation")
    op.execute("ALTER TABLE agent_runs DROP COLUMN IF EXISTS conversation_id")

    # Restore NOT NULL only when no agent-only rows exist; agent tool calls are
    # expected to be deleted before a downgrade.
    op.execute("DELETE FROM tool_calls WHERE skill_run_id IS NULL")
    op.execute("ALTER TABLE tool_calls ALTER COLUMN skill_run_id SET NOT NULL")

    op.execute("ALTER TABLE conversations DROP CONSTRAINT conversations_kind_check")
    op.execute(
        """
        ALTER TABLE conversations
        ADD CONSTRAINT conversations_kind_check
        CHECK (kind IN ('DRAFT', 'REVISE', 'ASK'))
        """
    )