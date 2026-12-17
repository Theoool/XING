"""热榜快照时序：每轮采集追加一行，保留历史用于势头计算与回测。

只建表与索引，不改 ``hotlist_items`` 的语义（它仍然是「当前榜单」视图）。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0085_hotlist_snapshots"
down_revision: str | None = "0084_import_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS hotlist_snapshots (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            platform     text NOT NULL
                REFERENCES hotlist_sources(platform) ON DELETE CASCADE,
            item_key     text NOT NULL,
            captured_at  timestamptz NOT NULL,
            rank         integer NOT NULL,
            heat         bigint,
            title        text NOT NULL,
            CONSTRAINT hotlist_snapshots_rank_check CHECK (rank >= 1),
            CONSTRAINT hotlist_snapshots_platform_item_captured_key
                UNIQUE (platform, item_key, captured_at)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_hotlist_snapshots_series "
        "ON hotlist_snapshots (platform, item_key, captured_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_hotlist_snapshots_captured "
        "ON hotlist_snapshots (platform, captured_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS hotlist_snapshots")
