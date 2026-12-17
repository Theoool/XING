"""Canonical RSS feed 抓取层。

同一 URL 可能被多个工作区同时订阅。原实现每个工作区各自抓取、各自持有
ETag/失败计数，导致重复 HTTP、重复解析与重复 embedding。这里新增：

- ``rss_feeds``：URL 级抓取状态（条件 GET 指纹、失败退避、单飞租约）；
- ``rss_feed_items``：解析后的条目缓存，按 ``(feed_id, external_id)`` 去重；
- ``rss_sources.feed_id``：订阅指向 canonical feed；
- ``rss_sources.feed_synced_at``：每个订阅自己的增量分发水位。

全局表不含租户数据，不启用 RLS；租户数据与事件归属仍在
``rss_sources`` / ``external_events``，由既有 RLS 策略守卫。
"""

from __future__ import annotations

from collections.abc import Sequence
from urllib.parse import urlsplit, urlunsplit

import sqlalchemy as sa
from alembic import op

revision: str = "0097_canonical_rss_feeds"
down_revision: str | None = "0096_rss_fetch_run_task_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _normalize_feed_url(url: str) -> str:
    raw = url.strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    if not parts.scheme or not parts.hostname:
        return raw
    scheme = parts.scheme.lower()
    host = parts.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        host = f"{host}:{port}"
    path = parts.path or "/"
    return urlunsplit((scheme, host, path, parts.query, ""))


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE rss_feeds (
            id                     uuid PRIMARY KEY DEFAULT uuidv7(),
            url                    text NOT NULL,
            feed_title             text,
            site_url               text,
            etag                   text,
            last_modified          text,
            last_fetched_at        timestamptz,
            last_success_at        timestamptz,
            last_changed_at        timestamptz,
            last_item_at           timestamptz,
            last_http_status       integer,
            last_error             text,
            last_error_code        text,
            consecutive_failures   integer NOT NULL DEFAULT 0,
            retry_after            timestamptz,
            fetch_lease_until      timestamptz,
            fetch_lease_owner      text,
            created_at             timestamptz NOT NULL DEFAULT now(),
            updated_at             timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT rss_feeds_url_key UNIQUE (url),
            CONSTRAINT rss_feeds_failures_check CHECK (consecutive_failures >= 0)
        )
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_rss_feeds_updated_at
        BEFORE UPDATE ON rss_feeds
        FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()
        """
    )
    op.execute(
        """
        CREATE TABLE rss_feed_items (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            feed_id         uuid NOT NULL
                            REFERENCES rss_feeds(id) ON DELETE CASCADE,
            external_id     text NOT NULL,
            title           text NOT NULL,
            summary         text,
            url             text,
            author          text,
            categories      jsonb NOT NULL DEFAULT '[]'::jsonb,
            published_at    timestamptz,
            position        integer NOT NULL DEFAULT 0,
            content_hash    text NOT NULL,
            first_seen_at   timestamptz NOT NULL DEFAULT now(),
            last_seen_at    timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT rss_feed_items_feed_external_key UNIQUE (feed_id, external_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_rss_feed_items_feed_updated "
        "ON rss_feed_items (feed_id, updated_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_rss_feed_items_feed_published "
        "ON rss_feed_items (feed_id, published_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_rss_feed_items_last_seen ON rss_feed_items (last_seen_at)"
    )

    op.execute(
        """
        ALTER TABLE rss_sources
            ADD COLUMN feed_id uuid
                REFERENCES rss_feeds(id) ON DELETE RESTRICT,
            ADD COLUMN feed_synced_at timestamptz
        """
    )

    # 先按规范化 URL 建 canonical feed，再回填订阅。故意不复制旧行的
    # etag / last_modified：缓存还没有条目，直接 304 会让新缓存永远空着。
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, url FROM rss_sources ORDER BY id")).all()
    for source_id, raw_url in rows:
        normalized = _normalize_feed_url(raw_url)
        feed_id = conn.execute(
            sa.text(
                """
                INSERT INTO rss_feeds (url) VALUES (:url)
                ON CONFLICT (url) DO UPDATE SET url = EXCLUDED.url
                RETURNING id
                """
            ),
            {"url": normalized},
        ).scalar_one()
        conn.execute(
            sa.text("UPDATE rss_sources SET feed_id = :feed_id WHERE id = :source_id"),
            {"feed_id": feed_id, "source_id": source_id},
        )

    op.execute("ALTER TABLE rss_sources ALTER COLUMN feed_id SET NOT NULL")
    op.execute("CREATE INDEX idx_rss_sources_feed ON rss_sources (feed_id)")

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                -- 建源/改地址时需要确保 canonical feed 行存在，但应用角色
                -- 不负责抓取，也不拥有缓存表的删除权限。
                GRANT SELECT, INSERT, UPDATE ON rss_feeds TO xing_app;
                REVOKE DELETE, TRUNCATE ON rss_feeds FROM xing_app;
                REVOKE ALL PRIVILEGES ON rss_feed_items FROM xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON rss_feeds TO xing_worker;
                GRANT SELECT, INSERT, UPDATE, DELETE ON rss_feed_items TO xing_worker;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                GRANT SELECT, INSERT, UPDATE ON rss_feeds TO xing_worker_scoped;
                GRANT SELECT, INSERT, UPDATE ON rss_feed_items TO xing_worker_scoped;
                REVOKE DELETE, TRUNCATE ON rss_feeds FROM xing_worker_scoped;
                REVOKE DELETE, TRUNCATE ON rss_feed_items FROM xing_worker_scoped;
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_rss_sources_feed")
    op.execute("ALTER TABLE rss_sources DROP COLUMN IF EXISTS feed_synced_at")
    op.execute("ALTER TABLE rss_sources DROP COLUMN IF EXISTS feed_id")
    op.execute("DROP TABLE IF EXISTS rss_feed_items")
    op.execute("DROP TABLE IF EXISTS rss_feeds")
