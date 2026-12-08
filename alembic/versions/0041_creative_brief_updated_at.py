"""Add updated_at to creative_briefs so brief edits are visible as edits."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0041_creative_brief_updated_at"
down_revision: str | None = "0040_content_collection_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 存量行填 created_at 而不是 now()：这些简报确实自生成以来没被改过，
    # 用 now() 会让每一行都显示「刚刚改过」，把真实的人工改动淹掉。
    op.execute(
        "ALTER TABLE creative_briefs "
        "ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now()"
    )
    op.execute("UPDATE creative_briefs SET updated_at = created_at")


def downgrade() -> None:
    op.execute("ALTER TABLE creative_briefs DROP COLUMN IF EXISTS updated_at")
