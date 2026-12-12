"""rss_sources 增加 authority（来源权威度）。

设计文档 §6.2 定的覆盖度是 ``coverage = min(1, Σ source_weight / 5)``，
权重分五档（权威 1.0 / 行业 0.9 / 社区 0.75 / 个人博客 0.5 / 未知 0.4）。
实现一直退化成 ``source_count / 5``，于是个人博客转发和权威媒体独立报道
等权——这是「转载通稿霸占热榜」的机制之一。

这一列是可选覆盖：为空时由 cluster_service._source_weight 按域名与分类
推断，用户/管理员可以直接填值改写推断结果。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0072_rss_source_authority"
down_revision: str | None = "0071_event_cluster_relevance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE rss_sources ADD COLUMN authority numeric(3,2)")
    op.execute(
        "ALTER TABLE rss_sources ADD CONSTRAINT ck_rss_sources_authority "
        "CHECK (authority IS NULL OR (authority >= 0 AND authority <= 1))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE rss_sources DROP CONSTRAINT IF EXISTS ck_rss_sources_authority")
    op.execute("ALTER TABLE rss_sources DROP COLUMN IF EXISTS authority")
