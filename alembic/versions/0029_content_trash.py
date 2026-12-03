"""W6：内容回收站。软删除字段 + 活动/回收站索引。"""

from collections.abc import Sequence

from alembic import op

revision: str = "0029_content_trash"
down_revision: str | None = "0028_creative_brief_conversation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE contents ADD COLUMN deleted_at timestamptz")
    op.execute("ALTER TABLE contents ADD COLUMN deleted_by uuid")
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_deleted_by_fkey
            FOREIGN KEY (deleted_by) REFERENCES users (id) ON DELETE SET NULL
        """
    )
    op.execute(
        "COMMENT ON COLUMN contents.deleted_at IS "
        "'Soft-delete timestamp. NULL means active; non-null is in the 30-day trash.'"
    )
    op.execute(
        "COMMENT ON COLUMN contents.deleted_by IS 'Who moved this asset to trash.'"
    )
    op.execute(
        "CREATE INDEX idx_contents_active "
        "ON contents (workspace_id, updated_at DESC) "
        "WHERE deleted_at IS NULL"
    )
    op.execute(
        "CREATE INDEX idx_contents_trash "
        "ON contents (workspace_id, deleted_at DESC) "
        "WHERE deleted_at IS NOT NULL"
    )
    # 30 天后的物理清理由 worker 维护循环执行。只给 DELETE：
    # 软删除的 UPDATE 权限 worker 本来就有，这里补的是“最终清掉”这一步。
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT DELETE ON contents TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                REVOKE DELETE ON contents FROM xing_worker;
            END IF;
        END
        $$;
        """
    )
    op.execute("DROP INDEX IF EXISTS idx_contents_trash")
    op.execute("DROP INDEX IF EXISTS idx_contents_active")
    op.execute(
        "ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_deleted_by_fkey"
    )
    op.execute("ALTER TABLE contents DROP COLUMN IF EXISTS deleted_by")
    op.execute("ALTER TABLE contents DROP COLUMN IF EXISTS deleted_at")
