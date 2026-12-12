"""event_clusters 增加战略/画像相关性列。

热点列表必须按“战略 + 画像 + 热度”排序。若每次请求都扫 4000+ 条 cluster
再算相关性，接口会超时。这里在聚类重建时把战略/画像命中分存下来，
读取侧直接按 rank_score 取候选，只对候选做资产匹配。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0071_event_cluster_relevance"
down_revision: str | None = "0070_event_cluster_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE event_clusters "
        "ADD COLUMN strategy_match_score numeric(6,4) NOT NULL DEFAULT 0, "
        "ADD COLUMN profile_match_score numeric(6,4) NOT NULL DEFAULT 0, "
        "ADD COLUMN relevance_score numeric(6,4) NOT NULL DEFAULT 0, "
        "ADD COLUMN rank_score numeric(6,4) NOT NULL DEFAULT 0"
    )
    op.execute(
        "CREATE INDEX idx_event_clusters_rank "
        "ON event_clusters (workspace_id, status, rank_score DESC, hot_score DESC)"
    )
    op.execute(
        "CREATE INDEX idx_event_clusters_relevance "
        "ON event_clusters (workspace_id, relevance_score DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_event_clusters_relevance")
    op.execute("DROP INDEX IF EXISTS idx_event_clusters_rank")
    op.execute(
        "ALTER TABLE event_clusters "
        "DROP COLUMN IF EXISTS rank_score, "
        "DROP COLUMN IF EXISTS relevance_score, "
        "DROP COLUMN IF EXISTS profile_match_score, "
        "DROP COLUMN IF EXISTS strategy_match_score"
    )
