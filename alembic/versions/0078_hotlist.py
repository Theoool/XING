"""热榜（newsnow 聚合）公共层。

热榜是公共数据，没有租户维度，因此两张表都不带 ``workspace_id``，也不开
RLS —— 这是刻意的：开 RLS 反而要求每条记录挂一个 owner，而热榜没有 owner。

``hotlist_sources`` 只存平台元数据与调度状态；``hotlist_items`` 只保留
「当前榜单」，采集时先 upsert 再删掉本轮没出现的行。用户点「调研」时，
条目才会被写进该 workspace 的 ``external_events``，租户边界在那里生效。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0078_hotlist"
down_revision: str | None = "0077_templates_and_retro"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# platform, name, category, source_type, source_kind, sort_order
_SEED = (
    ("weibo", "微博", "综合", "SOCIAL", "UGC", 10),
    ("baidu", "百度热搜", "综合", "NEWS", "MEDIA", 20),
    ("toutiao", "今日头条", "综合", "NEWS", "MEDIA", 30),
    ("thepaper", "澎湃新闻", "综合", "NEWS", "MEDIA", 40),
    ("zhihu", "知乎", "社区", "SOCIAL", "UGC", 50),
    ("tieba", "贴吧", "社区", "SOCIAL", "UGC", 60),
    ("douyin", "抖音", "视频", "SOCIAL", "UGC", 70),
    ("bilibili", "B站热搜", "视频", "SOCIAL", "UGC", 80),
    ("cls", "财联社", "财经", "NEWS", "MEDIA", 90),
    ("wallstreetcn", "华尔街见闻", "财经", "NEWS", "MEDIA", 100),
    ("36kr", "36氪", "科技", "NEWS", "MEDIA", 110),
    ("v2ex", "V2EX", "科技", "SOCIAL", "UGC", 120),
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE hotlist_sources (
            platform              text PRIMARY KEY,
            name                  text NOT NULL,
            category              text NOT NULL,
            source_type           text NOT NULL DEFAULT 'NEWS',
            source_kind           text NOT NULL DEFAULT 'MEDIA',
            enabled               boolean NOT NULL DEFAULT true,
            sort_order            integer NOT NULL DEFAULT 0,
            next_run_at           timestamptz NOT NULL DEFAULT now(),
            last_run_at           timestamptz,
            last_ok_at            timestamptz,
            last_error            text,
            consecutive_failures  integer NOT NULL DEFAULT 0,
            CONSTRAINT hotlist_sources_type_check
                CHECK (source_type IN ('SOCIAL', 'NEWS')),
            CONSTRAINT hotlist_sources_kind_check
                CHECK (source_kind IN ('UGC', 'MEDIA', 'OFFICIAL', 'VESTED', 'UNKNOWN')),
            CONSTRAINT hotlist_sources_failures_check
                CHECK (consecutive_failures >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_hotlist_sources_order ON hotlist_sources (sort_order)"
    )
    op.execute(
        "CREATE INDEX idx_hotlist_sources_due ON hotlist_sources (next_run_at) "
        "WHERE enabled"
    )

    op.execute(
        """
        CREATE TABLE hotlist_items (
            id             uuid PRIMARY KEY DEFAULT uuidv7(),
            platform       text NOT NULL
                REFERENCES hotlist_sources(platform) ON DELETE CASCADE,
            item_key       text NOT NULL,
            rank           integer NOT NULL,
            prev_rank      integer,
            title          text NOT NULL,
            url            text NOT NULL,
            heat           bigint,
            heat_text      text,
            is_new         boolean NOT NULL DEFAULT true,
            published_at   timestamptz,
            first_seen_at  timestamptz NOT NULL DEFAULT now(),
            last_seen_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT hotlist_items_platform_key_key UNIQUE (platform, item_key),
            CONSTRAINT hotlist_items_rank_check CHECK (rank >= 1)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_hotlist_items_platform_rank ON hotlist_items (platform, rank)"
    )
    op.execute("CREATE INDEX idx_hotlist_items_seen ON hotlist_items (last_seen_at)")

    values = ", ".join(
        "("
        + ", ".join(
            [
                f"'{platform}'",
                f"'{name}'",
                f"'{category}'",
                f"'{source_type}'",
                f"'{source_kind}'",
                str(sort_order),
            ]
        )
        + ")"
        for platform, name, category, source_type, source_kind, sort_order in _SEED
    )
    op.execute(
        "INSERT INTO hotlist_sources "
        "(platform, name, category, source_type, source_kind, sort_order) VALUES "
        + values
        + " ON CONFLICT (platform) DO NOTHING"
    )

    # --- 权限 -------------------------------------------------------------
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_sources TO xing_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_items TO xing_app")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_sources TO xing_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_items TO xing_worker';
            END IF;
        END
        $$
        """
    )
    # 不开 RLS：公共数据没有租户维度。访问控制靠「不直接暴露表」+ 服务层接口。


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS hotlist_items")
    op.execute("DROP TABLE IF EXISTS hotlist_sources")
