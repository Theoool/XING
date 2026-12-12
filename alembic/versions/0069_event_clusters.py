"""event_clusters：同题聚合结果。

同时回填 0068 引入的 source_platform / feed_kind：
- 现有 RSS 源按 URL / 名称识别知乎、微博、微信；
- 现有 external_events 按 rss_source 继承平台与源类型。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0069_event_clusters"
down_revision: str | None = "0068_lead_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- 回填现有 RSS 源平台 ---
    op.execute(
        """
        UPDATE rss_sources
        SET source_platform = CASE
            WHEN lower(name || ' ' || url) LIKE '%zhihu%' THEN 'ZHIHU'
            WHEN lower(name || ' ' || url) LIKE '%weibo%' THEN 'WEIBO'
            WHEN lower(name || ' ' || url) LIKE '%wechat%' THEN 'WECHAT'
            WHEN lower(name || ' ' || url) LIKE '%anyfeeder.com/weixin%' THEN 'WECHAT'
            ELSE source_platform
        END
        WHERE source_platform = 'RSS'
        """
    )
    op.execute(
        """
        UPDATE rss_sources
        SET feed_kind = 'HOT_LIST'
        WHERE feed_kind = 'ARTICLE'
          AND (
            lower(url) LIKE '%/zhihu/hotlist%'
            OR lower(url) LIKE '%/weibo/search/hot%'
          )
        """
    )

    # --- 回填 external_events 的平台 / 源类型 ---
    op.execute(
        """
        UPDATE external_events e
        SET source_platform = COALESCE(s.source_platform, 'RSS'),
            feed_kind = COALESCE(s.feed_kind, 'ARTICLE')
        FROM rss_sources s
        WHERE e.rss_source_id = s.id
          AND e.source_platform IS NULL
        """
    )
    op.execute(
        "UPDATE external_events SET source_platform = 'RSS' "
        "WHERE source_type = 'RSS' AND source_platform IS NULL"
    )

    # --- 聚类结果表 ---
    op.execute(
        """
        CREATE TABLE event_clusters (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            representative_event_id uuid REFERENCES external_events(id) ON DELETE SET NULL,
            cluster_key text NOT NULL,
            title text NOT NULL,
            summary text,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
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
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT event_clusters_workspace_key UNIQUE (workspace_id, cluster_key),
            CONSTRAINT event_clusters_status_check CHECK (status IN ('ACTIVE','COOLING','ARCHIVED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_event_clusters_hot "
        "ON event_clusters (workspace_id, status, hot_score DESC, last_seen_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_event_clusters_time "
        "ON event_clusters (workspace_id, first_seen_at DESC)"
    )

    op.execute(
        "COMMENT ON TABLE event_clusters IS "
        "'Clustered external events: one row per story, many reports.'"
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON event_clusters TO xing_worker';
            END IF;
        END
        $$;
        """
    )
    op.execute("ALTER TABLE event_clusters ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY event_clusters_workspace_policy ON event_clusters
        FOR ALL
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


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS event_clusters")
