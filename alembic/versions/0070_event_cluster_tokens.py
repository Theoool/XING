"""event_clusters 增加预分词列。

匹配线索读取需要按标题/摘要计算资产交集。若每次请求都对 4000+ 条 cluster
重新 jieba 分词，首屏会卡 20 秒以上。这里在聚类重建时把分词结果存下来，
读取侧只做集合交集。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0070_event_cluster_tokens"
down_revision: str | None = "0069_event_clusters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE event_clusters "
        "ADD COLUMN title_tokens jsonb NOT NULL DEFAULT '[]'::jsonb, "
        "ADD COLUMN summary_tokens jsonb NOT NULL DEFAULT '[]'::jsonb"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE event_clusters "
        "DROP COLUMN IF EXISTS summary_tokens, "
        "DROP COLUMN IF EXISTS title_tokens"
    )
