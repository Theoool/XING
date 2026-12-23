"""作者追踪：``tracked_authors.collect_transcripts``（是否转写该账号视频的口播稿）。

P1 作者正文：抖音视频的「正文」= 口播稿（视频下载 → faster-whisper 本地转写）。
默认 false（转写烧本机 CPU，只有用户明确要为这个账号转写才开）。

纯加法（ADD COLUMN 带默认值），滚动升级安全。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0115_author_transcripts"
down_revision: str | None = "0114_author_work_body"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tracked_authors ADD COLUMN IF NOT EXISTS "
        "collect_transcripts boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE tracked_authors DROP COLUMN IF EXISTS collect_transcripts")
