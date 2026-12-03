"""W5：把创作简报接到现有 DRAFT 会话。"""

from collections.abc import Sequence

from alembic import op

revision: str = "0028_creative_brief_conversation"
down_revision: str | None = "0027_creative_briefs_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE creative_briefs ADD COLUMN conversation_id uuid")
    op.execute("ALTER TABLE creative_briefs ADD COLUMN brief_message_id uuid")
    op.execute(
        """
        ALTER TABLE creative_briefs
            ADD CONSTRAINT creative_briefs_conversation_id_fkey
            FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE SET NULL
        """
    )
    op.execute(
        """
        ALTER TABLE creative_briefs
            ADD CONSTRAINT creative_briefs_brief_message_id_fkey
            FOREIGN KEY (brief_message_id) REFERENCES conversation_messages (id)
            ON DELETE SET NULL
        """
    )
    op.execute(
        "CREATE INDEX idx_creative_briefs_conversation "
        "ON creative_briefs (conversation_id)"
    )
    # writer 在初稿落库后要回填 content_id（F3-04）。只给这一列，
    # 不把整张表的 UPDATE 交给 worker：简报内容本身不该由它改。
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT UPDATE (content_id) ON creative_briefs TO xing_worker;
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
                REVOKE UPDATE (content_id) ON creative_briefs FROM xing_worker;
            END IF;
        END
        $$;
        """
    )
    op.execute("DROP INDEX IF EXISTS idx_creative_briefs_conversation")
    op.execute(
        "ALTER TABLE creative_briefs DROP CONSTRAINT IF EXISTS "
        "creative_briefs_brief_message_id_fkey"
    )
    op.execute(
        "ALTER TABLE creative_briefs DROP CONSTRAINT IF EXISTS "
        "creative_briefs_conversation_id_fkey"
    )
    op.execute("ALTER TABLE creative_briefs DROP COLUMN IF EXISTS brief_message_id")
    op.execute("ALTER TABLE creative_briefs DROP COLUMN IF EXISTS conversation_id")
