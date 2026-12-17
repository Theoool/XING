"""补齐事件/热榜字段，使数据库结构可由迁移链完整重建。

此前这些字段只存在于开发库与 ORM 模型里，迁移链中缺失：全新库（以及 CI/新环境）
跑完 0081 仍缺 ``external_events`` 的聚类/热榜列与 ``rss_sources`` 的平台/类型列，
导致新库上 30 个接口/链路测试报 ``UndefinedColumn``。

本迁移写成幂等的：开发库已经有这些列/约束，直接跳过；全新库则补齐。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0082_event_hot_fields"
down_revision: str | None = "0081_cleanup_dead_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE external_events
            ADD COLUMN IF NOT EXISTS cluster_id uuid,
            ADD COLUMN IF NOT EXISTS source_platform text,
            ADD COLUMN IF NOT EXISTS feed_kind text,
            ADD COLUMN IF NOT EXISTS heat_rank integer,
            ADD COLUMN IF NOT EXISTS heat_value numeric(14,2),
            ADD COLUMN IF NOT EXISTS engagement jsonb NOT NULL DEFAULT '{}'::jsonb
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_external_events_cluster "
        "ON external_events (cluster_id) WHERE cluster_id IS NOT NULL"
    )

    op.execute(
        """
        ALTER TABLE rss_sources
            ADD COLUMN IF NOT EXISTS source_platform text NOT NULL DEFAULT 'RSS',
            ADD COLUMN IF NOT EXISTS feed_kind text NOT NULL DEFAULT 'ARTICLE'
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                 WHERE conrelid = 'rss_sources'::regclass
                   AND conname = 'rss_sources_feed_kind_check'
            ) THEN
                ALTER TABLE rss_sources
                    ADD CONSTRAINT rss_sources_feed_kind_check
                    CHECK (feed_kind IN ('ARTICLE', 'HOT_LIST'));
            END IF;
        END $$;
        """
    )
    op.execute("ALTER TABLE rss_sources DROP CONSTRAINT IF EXISTS rss_sources_interval_check")
    op.execute(
        """
        ALTER TABLE rss_sources
            ADD CONSTRAINT rss_sources_interval_check CHECK (
                (feed_kind = 'HOT_LIST' AND fetch_interval_minutes BETWEEN 10 AND 1440)
                OR (feed_kind = 'ARTICLE' AND fetch_interval_minutes BETWEEN 60 AND 1440)
            )
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE rss_sources DROP CONSTRAINT IF EXISTS rss_sources_interval_check")
    op.execute(
        """
        ALTER TABLE rss_sources
            ADD CONSTRAINT rss_sources_interval_check
            CHECK (fetch_interval_minutes BETWEEN 60 AND 1440)
        """
    )
    op.execute("ALTER TABLE rss_sources DROP CONSTRAINT IF EXISTS rss_sources_feed_kind_check")
    op.execute(
        "ALTER TABLE rss_sources "
        "DROP COLUMN IF EXISTS feed_kind, DROP COLUMN IF EXISTS source_platform"
    )
    op.execute("DROP INDEX IF EXISTS idx_external_events_cluster")
    op.execute(
        "ALTER TABLE external_events "
        "DROP COLUMN IF EXISTS engagement, DROP COLUMN IF EXISTS heat_value, "
        "DROP COLUMN IF EXISTS heat_rank, DROP COLUMN IF EXISTS feed_kind, "
        "DROP COLUMN IF EXISTS source_platform, DROP COLUMN IF EXISTS cluster_id"
    )
