"""同一用户的多个工作区互通 RSS 订阅。

需求是「同个用户的多个工作区共享 RSS 订阅」。实现不改变 RSS 采集的内容归属：
每个工作区仍然有自己的 rss_sources 行、采集运行记录与 external_events，
因此既有 worker、权限和导入链路都不用跨租户改写。

互通分三层：

1. share_group_id 把同一份订阅在各工作区的副本连成一组；
2. 创建、修改、删除时只同步订阅配置，不清空或复制各工作区自己的运行状态与内容；
3. 新增 permissive RLS 策略，允许用户操作 **自己创建且自己仍是成员** 的工作区里的
   rss_sources。真正写入仍受 0088 的 RESTRICTIVE 写守卫限制：只有
   OWNER/ADMIN/EDITOR 才能写，VIEWER 仍然只会读。

这样跨工作区的 SQL 不需要 SECURITY DEFINER 或绕过 RLS；别的用户即使在同一工作区，
也不能借这条策略改到其他租户的源。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0090_rss_workspace_sharing"
down_revision: str | None = "0089_worker_hotlist_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE rss_sources ADD COLUMN share_group_id uuid")
    op.execute("UPDATE rss_sources SET share_group_id = id WHERE share_group_id IS NULL")
    op.execute("ALTER TABLE rss_sources ALTER COLUMN share_group_id SET NOT NULL")
    op.execute("ALTER TABLE rss_sources ALTER COLUMN share_group_id SET DEFAULT uuidv7()")
    op.execute(
        """
        ALTER TABLE rss_sources
        ADD CONSTRAINT rss_sources_share_group_workspace_key
        UNIQUE (share_group_id, workspace_id)
        """
    )
    op.execute(
        "CREATE INDEX idx_rss_sources_share_group ON rss_sources (share_group_id)"
    )
    op.execute(
        """
        CREATE POLICY rss_sources_user_shared_policy
        ON rss_sources
        FOR ALL
        USING (
            created_by = app.current_user_id()
            AND app.is_workspace_member(workspace_id)
        )
        WITH CHECK (
            created_by = app.current_user_id()
            AND app.is_workspace_member(workspace_id)
            AND app.can_write(workspace_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS rss_sources_user_shared_policy ON rss_sources")
    op.execute("DROP INDEX IF EXISTS idx_rss_sources_share_group")
    op.execute(
        "ALTER TABLE rss_sources "
        "DROP CONSTRAINT IF EXISTS rss_sources_share_group_workspace_key"
    )
    op.execute("ALTER TABLE rss_sources DROP COLUMN IF EXISTS share_group_id")
