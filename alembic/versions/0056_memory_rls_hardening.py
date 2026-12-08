"""Harden memory/digest write checks to the current user."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0056_memory_rls_hardening"
down_revision: str | None = "0055_agent_tool_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP POLICY IF EXISTS memory_items_scope_policy ON memory_items")
    op.execute(
        """
        CREATE POLICY memory_items_scope_policy
        ON memory_items
        FOR ALL
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
            AND (scope = 'WORKSPACE' OR user_id = app.current_user_id())
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
            AND (scope = 'WORKSPACE' OR user_id = app.current_user_id())
        )
        """
    )

    op.execute("DROP POLICY IF EXISTS daily_digests_workspace_policy ON daily_digests")
    op.execute(
        """
        CREATE POLICY daily_digests_workspace_policy
        ON daily_digests
        FOR ALL
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
            AND (
                user_id = app.current_user_id()
                OR EXISTS (
                    SELECT 1 FROM workspace_members wm
                    WHERE wm.workspace_id = daily_digests.workspace_id
                      AND wm.user_id = app.current_user_id()
                      AND wm.role IN ('OWNER','ADMIN')
                )
            )
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
            AND user_id = app.current_user_id()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS daily_digests_workspace_policy ON daily_digests")
    op.execute(
        """
        CREATE POLICY daily_digests_workspace_policy
        ON daily_digests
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
    op.execute("DROP POLICY IF EXISTS memory_items_scope_policy ON memory_items")
    op.execute(
        """
        CREATE POLICY memory_items_scope_policy
        ON memory_items
        FOR ALL
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
            AND (scope = 'WORKSPACE' OR user_id = app.current_user_id())
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        """
    )
