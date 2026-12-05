"""S3.1: variant group and detach markers on contents.

The parent pointer records lineage. The group pointer records the shared
factual basis. Detaching a variant clears only the group pointer; lineage
remains available for audit.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0033_variant_group"
down_revision: str | None = "0032_voice_profile_skill"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE contents ADD COLUMN variant_group_id uuid")
    op.execute("ALTER TABLE contents ADD COLUMN detached_at timestamptz")
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_variant_group_id_fkey
            FOREIGN KEY (variant_group_id) REFERENCES contents(id) ON DELETE SET NULL
        """
    )
    op.execute(
        "CREATE INDEX idx_contents_variant_group ON contents (variant_group_id) "
        "WHERE variant_group_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_contents_variant_group")
    op.execute(
        "ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_variant_group_id_fkey"
    )
    op.execute("ALTER TABLE contents DROP COLUMN IF EXISTS detached_at")
    op.execute("ALTER TABLE contents DROP COLUMN IF EXISTS variant_group_id")
