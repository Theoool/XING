"""external_events 增加全文与抓取状态。

以前只存 536 字摘要，于是「引文准确」只保证它出现在一段摘要里 ——
截断处被模型补全的上下文读起来通顺、机检通过、事实错误。全文是
「这句话到底有没有出处」唯一能回答的依据，但它必须按需抓取（不是所有
搜索结果都值得抓），抓不到时显式标记，而不是假装有。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0062_event_full_text"
down_revision: str | None = "0061_editorial_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE external_events ADD COLUMN full_text text")
    op.execute("ALTER TABLE external_events ADD COLUMN content_hash text")
    op.execute("ALTER TABLE external_events ADD COLUMN fetched_at timestamptz")
    op.execute(
        "ALTER TABLE external_events ADD COLUMN fetch_status text NOT NULL "
        "DEFAULT 'SUMMARY_ONLY'"
    )
    op.execute(
        "ALTER TABLE external_events ADD CONSTRAINT external_events_fetch_status_check "
        "CHECK (fetch_status IN "
        "('SUMMARY_ONLY','FULL','BLOCKED','PAYWALL','TOO_LARGE','NO_TEXT','ERROR'))"
    )
    op.execute(
        "CREATE INDEX idx_external_events_hash ON external_events "
        "(workspace_id, content_hash) WHERE content_hash IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_external_events_hash")
    op.execute(
        "ALTER TABLE external_events DROP CONSTRAINT IF EXISTS "
        "external_events_fetch_status_check"
    )
    op.execute("ALTER TABLE external_events DROP COLUMN IF EXISTS fetch_status")
    op.execute("ALTER TABLE external_events DROP COLUMN IF EXISTS fetched_at")
    op.execute("ALTER TABLE external_events DROP COLUMN IF EXISTS content_hash")
    op.execute("ALTER TABLE external_events DROP COLUMN IF EXISTS full_text")
