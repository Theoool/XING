"""外部事件语义向量：external_events.embedding（1024 维）+ HNSW。"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0086_event_embeddings"
down_revision: str | None = "0085_hotlist_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        "ALTER TABLE external_events ADD COLUMN IF NOT EXISTS embedding vector(1024)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_external_events_embedding "
        "ON external_events USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_external_events_embedding")
    op.execute("ALTER TABLE external_events DROP COLUMN IF EXISTS embedding")
