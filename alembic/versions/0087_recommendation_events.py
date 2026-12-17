"""推荐位曝光/点击埋点：recommendation_events（append-only）。"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0087_recommendation_events"
down_revision: str | None = "0086_event_embeddings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS recommendation_events (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL
                REFERENCES workspaces(id) ON DELETE CASCADE,
            kind         text NOT NULL,
            source       text NOT NULL,
            item_key     text NOT NULL,
            event_id     uuid,
            rank         smallint,
            score        numeric(6,4),
            created_at   timestamptz NOT NULL DEFAULT now(),
            dedupe_key   text NOT NULL,
            CONSTRAINT recommendation_events_kind_check
                CHECK (kind IN ('IMPRESSION','CLICK')),
            CONSTRAINT recommendation_events_source_check
                CHECK (source IN ('ASSET','MATCH','HOT')),
            CONSTRAINT recommendation_events_dedupe_key
                UNIQUE (workspace_id, dedupe_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_recommendation_events_time "
        "ON recommendation_events (workspace_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_recommendation_events_kind_time "
        "ON recommendation_events (workspace_id, kind, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_recommendation_events_item "
        "ON recommendation_events (workspace_id, item_key)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS recommendation_events")
