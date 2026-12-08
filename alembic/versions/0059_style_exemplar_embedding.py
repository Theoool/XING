"""Add embeddings to style exemplars.

范文向量只用于去重与聚类，不参与「像不像作者」的解释。列可空：没有向量时
档案照常可用，向量化失败不能挡住一次重算。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0059_style_exemplar_embedding"
down_revision: str | None = "0058_creator_voice"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("ALTER TABLE style_exemplars ADD COLUMN embedding vector(1024)")
    op.execute(
        "CREATE INDEX style_exemplars_vec ON style_exemplars "
        "USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64) "
        "WHERE embedding IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS style_exemplars_vec")
    op.execute("ALTER TABLE style_exemplars DROP COLUMN IF EXISTS embedding")
