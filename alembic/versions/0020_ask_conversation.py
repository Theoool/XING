"""ASK 会话：conversations 增加 kind=ASK 与 scope。

scope 只有两种：
- WORKSPACE：问全部内容资产（scope_id 为空）
- ASSET：只问一篇内容资产（scope_id = content id）

不建外键：ASSET scope 指向 contents，但删除资产时不应级联删掉对话历史；
服务层在创建时校验归属，删除后对话仍可保留（只是检索为空）。
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020_ask_conversation"
down_revision: str | None = "0019_asset_workspace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_kind_check")
    op.execute(
        """
        ALTER TABLE conversations
            ADD CONSTRAINT conversations_kind_check
            CHECK (kind IN ('DRAFT', 'REVISE', 'ASK'))
        """
    )
    op.execute("ALTER TABLE conversations ADD COLUMN scope_type text")
    op.execute("ALTER TABLE conversations ADD COLUMN scope_id uuid")
    op.execute(
        """
        ALTER TABLE conversations
            ADD CONSTRAINT conversations_scope_type_check
            CHECK (scope_type IS NULL OR scope_type IN ('WORKSPACE', 'ASSET'))
        """
    )
    op.execute(
        """
        ALTER TABLE conversations
            ADD CONSTRAINT conversations_scope_check
            CHECK (
                (scope_type IS NULL AND scope_id IS NULL)
                OR (scope_type = 'WORKSPACE' AND scope_id IS NULL)
                OR (scope_type = 'ASSET' AND scope_id IS NOT NULL)
            )
        """
    )
    op.execute(
        "CREATE INDEX idx_conversations_workspace_kind_updated "
        "ON conversations (workspace_id, kind, updated_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_conversations_workspace_kind_updated")
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_scope_check")
    op.execute(
        "ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_scope_type_check"
    )
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS scope_id")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS scope_type")
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_kind_check")
    op.execute(
        """
        ALTER TABLE conversations
            ADD CONSTRAINT conversations_kind_check
            CHECK (kind IN ('DRAFT', 'REVISE'))
        """
    )
