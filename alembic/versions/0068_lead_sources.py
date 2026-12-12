"""lead sources：热榜来源与事件热度字段。

- rss_sources 增加 source_platform / feed_kind，热榜源允许 10 分钟抓取；
- external_events 增加平台、热榜排名、热度值与 engagement，为后续聚类和热度评分做准备。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0068_lead_sources"
down_revision: str | None = "0067_insight_asset_limit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE rss_sources "
        "ADD COLUMN source_platform text NOT NULL DEFAULT 'RSS', "
        "ADD COLUMN feed_kind text NOT NULL DEFAULT 'ARTICLE'"
    )
    op.execute(
        "ALTER TABLE rss_sources DROP CONSTRAINT rss_sources_interval_check"
    )
    op.execute(
        "ALTER TABLE rss_sources ADD CONSTRAINT rss_sources_interval_check "
        "CHECK ("
        "  (feed_kind = 'HOT_LIST' AND fetch_interval_minutes BETWEEN 10 AND 1440) "
        "  OR (feed_kind = 'ARTICLE' AND fetch_interval_minutes BETWEEN 60 AND 1440)"
        ")"
    )
    op.execute(
        "ALTER TABLE rss_sources ADD CONSTRAINT rss_sources_feed_kind_check "
        "CHECK (feed_kind IN ('ARTICLE','HOT_LIST'))"
    )

    op.execute(
        "ALTER TABLE external_events "
        "ADD COLUMN cluster_id uuid, "
        "ADD COLUMN source_platform text, "
        "ADD COLUMN feed_kind text, "
        "ADD COLUMN heat_rank integer, "
        "ADD COLUMN heat_value numeric(14, 2), "
        "ADD COLUMN engagement jsonb NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        "CREATE INDEX idx_external_events_cluster "
        "ON external_events (cluster_id) WHERE cluster_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_external_events_cluster")
    op.execute(
        "ALTER TABLE external_events "
        "DROP COLUMN IF EXISTS engagement, "
        "DROP COLUMN IF EXISTS heat_value, "
        "DROP COLUMN IF EXISTS heat_rank, "
        "DROP COLUMN IF EXISTS feed_kind, "
        "DROP COLUMN IF EXISTS source_platform, "
        "DROP COLUMN IF EXISTS cluster_id"
    )
    op.execute(
        "ALTER TABLE rss_sources DROP CONSTRAINT rss_sources_feed_kind_check"
    )
    op.execute(
        "ALTER TABLE rss_sources DROP CONSTRAINT rss_sources_interval_check"
    )
    op.execute(
        "ALTER TABLE rss_sources ADD CONSTRAINT rss_sources_interval_check "
        "CHECK (fetch_interval_minutes BETWEEN 60 AND 1440)"
    )
    op.execute(
        "ALTER TABLE rss_sources DROP COLUMN IF EXISTS feed_kind, "
        "DROP COLUMN IF EXISTS source_platform"
    )
