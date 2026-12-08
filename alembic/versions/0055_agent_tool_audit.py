"""Allow agent-internal tool calls in the shared audit table."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0055_agent_tool_audit"
down_revision: str | None = "0054_memory_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE tool_calls ALTER COLUMN tool_id DROP NOT NULL")
    op.execute("ALTER TABLE tool_calls ADD COLUMN tool_key text")
    op.execute(
        "CREATE INDEX idx_tool_calls_key ON tool_calls (run_id, tool_key, created_at) "
        "WHERE tool_key IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DELETE FROM tool_calls WHERE tool_key IS NOT NULL")
    op.execute("DROP INDEX IF EXISTS idx_tool_calls_key")
    op.execute("ALTER TABLE tool_calls DROP COLUMN IF EXISTS tool_key")
    op.execute("ALTER TABLE tool_calls ALTER COLUMN tool_id SET NOT NULL")
