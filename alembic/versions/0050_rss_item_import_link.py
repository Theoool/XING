"""Track which RSS item has already become an asset.

导入是幂等的：同一条 RSS 条目被点两次「导入」不应该产生两篇资产。用一列
反向指针而不是在 ``contents.source_ref`` 上做 URL 匹配 —— feed 里的 URL 会带
追踪参数、大小写和尾斜杠差异，字符串比对迟早会把「同一篇」判成两篇。

不设外键约束的原因：资产被彻底删除时这一列应当自然失效（指向一个不存在的
id），而不是把 RSS 条目一起删掉 —— 条目是采集记录，不该跟着资产走。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050_rss_item_import_link"
down_revision: str | None = "0049_creative_topic_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "external_events", sa.Column("imported_content_id", sa.Uuid(), nullable=True)
    )
    op.create_index(
        "idx_external_events_rss_feed",
        "external_events",
        ["workspace_id", "rss_source_id", "discovered_at"],
        postgresql_where=sa.text("rss_source_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_external_events_rss_feed", table_name="external_events")
    op.drop_column("external_events", "imported_content_id")
