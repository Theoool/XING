"""清理回退残留的聚类表/列与冗余索引。

- ``event_clusters``：lead 聚类功能回退后已无 ORM 模型、无外键引用、代码不再读写，
  但表与 4 个索引仍占约 119MB；``alembic check`` 也把它报为 remove_table。
- ``rss_sources.authority``：0072 引入、随功能回退后模型里已没有这一列，且全表无
  非空值，属于模型外残留列。
- ``idx_external_events_search``：GIN 全文索引从未被命中（``idx_scan = 0``，76MB）。
- ``idx_skill_versions_skill`` / ``idx_tool_versions_tool`` /
  ``idx_content_collection_items_collection``：与同列唯一约束索引完全重复。
- 对齐 ``decisions`` 表注释（模型已更新文案，库里还是旧文案）。

Revision ID: 0081_cleanup_dead_schema
Revises: 0080_decision_strategy_nullable
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0081_cleanup_dead_schema"
down_revision: str | None = "0080_decision_strategy_nullable"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS event_clusters CASCADE")
    op.execute("ALTER TABLE rss_sources DROP COLUMN IF EXISTS authority")
    op.execute("DROP INDEX IF EXISTS idx_external_events_search")
    op.execute("DROP INDEX IF EXISTS idx_skill_versions_skill")
    op.execute("DROP INDEX IF EXISTS idx_tool_versions_tool")
    op.execute("DROP INDEX IF EXISTS idx_content_collection_items_collection")
    op.execute(
        "COMMENT ON TABLE decisions IS "
        "'Business decisions made by human or AI; bound to a strategy version when one applies.'"
    )


def downgrade() -> None:
    """结构可回滚；被删的聚类数据只存在于迁移前的备份里。"""
    op.execute("ALTER TABLE rss_sources ADD COLUMN IF NOT EXISTS authority numeric(3,2)")

    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_skill_versions_skill "
        "ON skill_versions (skill_id, version)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_versions_tool "
        "ON tool_versions (tool_id, version)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_content_collection_items_collection "
        "ON content_collection_items (collection_id, content_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_external_events_search "
        "ON external_events USING gin (search_vector)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS event_clusters (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            representative_event_id uuid REFERENCES external_events(id) ON DELETE SET NULL,
            cluster_key text NOT NULL,
            title text NOT NULL,
            summary text,
            first_seen_at timestamp with time zone NOT NULL,
            last_seen_at timestamp with time zone NOT NULL,
            event_count integer NOT NULL DEFAULT 0,
            source_count integer NOT NULL DEFAULT 0,
            platform_count integer NOT NULL DEFAULT 0,
            source_names jsonb NOT NULL DEFAULT '[]'::jsonb,
            platforms jsonb NOT NULL DEFAULT '[]'::jsonb,
            heat_ranks jsonb NOT NULL DEFAULT '{}'::jsonb,
            coverage_score numeric(6,4) NOT NULL DEFAULT 0,
            social_score numeric(6,4) NOT NULL DEFAULT 0,
            velocity_score numeric(6,4) NOT NULL DEFAULT 0,
            asset_match_score numeric(6,4) NOT NULL DEFAULT 0,
            hot_score numeric(6,4) NOT NULL DEFAULT 0,
            status text NOT NULL DEFAULT 'ACTIVE',
            cluster_version integer NOT NULL DEFAULT 1,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now(),
            title_tokens jsonb NOT NULL DEFAULT '[]'::jsonb,
            summary_tokens jsonb NOT NULL DEFAULT '[]'::jsonb,
            strategy_match_score numeric(6,4) NOT NULL DEFAULT 0,
            profile_match_score numeric(6,4) NOT NULL DEFAULT 0,
            relevance_score numeric(6,4) NOT NULL DEFAULT 0,
            rank_score numeric(6,4) NOT NULL DEFAULT 0,
            CONSTRAINT event_clusters_status_check
                CHECK (status IN ('ACTIVE', 'COOLING', 'ARCHIVED')),
            CONSTRAINT event_clusters_workspace_key UNIQUE (workspace_id, cluster_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_event_clusters_hot "
        "ON event_clusters (workspace_id, status, hot_score DESC, last_seen_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_event_clusters_rank "
        "ON event_clusters (workspace_id, status, rank_score DESC, hot_score DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_event_clusters_relevance "
        "ON event_clusters (workspace_id, relevance_score DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_event_clusters_time "
        "ON event_clusters (workspace_id, first_seen_at DESC)"
    )
    op.execute("ALTER TABLE event_clusters ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY event_clusters_workspace_policy ON event_clusters
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        """
    )
