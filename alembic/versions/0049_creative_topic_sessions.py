"""Allow creative sessions to start from a researched topic without assets."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049_creative_topic_sessions"
down_revision: str | None = "0048_acl_insert_returning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("creative_sessions", sa.Column("topic_id", sa.Uuid(), nullable=True))
    op.add_column(
        "creative_sessions",
        sa.Column("research_mode", sa.Text(), nullable=False, server_default=sa.text("'ASSET'")),
    )
    op.create_foreign_key(
        "creative_sessions_topic_id_fkey",
        "creative_sessions",
        "topics",
        ["topic_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        "ALTER TABLE creative_sessions ADD CONSTRAINT creative_sessions_research_mode_check "
        "CHECK (research_mode IN ('ASSET','TOPIC','HYBRID'))"
    )
    op.execute("ALTER TABLE creative_sessions DROP CONSTRAINT creative_sessions_scope_mode_check")
    op.execute(
        "ALTER TABLE creative_sessions ADD CONSTRAINT creative_sessions_scope_mode_check "
        "CHECK (source_scope ? 'mode' AND source_scope->>'mode' IN "
        "('ALL','COLLECTION','TAG','ASSET','TOPIC'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE creative_sessions DROP CONSTRAINT creative_sessions_scope_mode_check")
    op.execute(
        "ALTER TABLE creative_sessions ADD CONSTRAINT creative_sessions_scope_mode_check "
        "CHECK (source_scope ? 'mode' AND source_scope->>'mode' IN "
        "('ALL','COLLECTION','TAG','ASSET'))"
    )
    op.execute("ALTER TABLE creative_sessions DROP CONSTRAINT creative_sessions_research_mode_check")
    op.drop_constraint("creative_sessions_topic_id_fkey", "creative_sessions", type_="foreignkey")
    op.drop_column("creative_sessions", "research_mode")
    op.drop_column("creative_sessions", "topic_id")
