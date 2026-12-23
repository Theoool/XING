"""作者追踪：``tracked_authors.is_own_account``（自己的号 vs 对标号）。

给评论区抽出的受众问题打 ``owner``：自己的号 = 读者直接问我（``self``）；
对标号 = 他们的读者在问什么（``competitor``，更像「内容缺口」）。

纯加法（ADD COLUMN 带默认值），滚动升级安全。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0113_author_own_account"
down_revision: str | None = "0112_work_comments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tracked_authors ADD COLUMN IF NOT EXISTS "
        "is_own_account boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE tracked_authors DROP COLUMN IF EXISTS is_own_account")
