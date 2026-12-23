"""作者作品正文（P0）：``author_works`` 加正文列。

* ``body_text``      正文纯文本（公众号文章正文 / 抖音口播稿 / 图文 desc）
* ``body_kind``      ARTICLE（公众号正文）/ TRANSCRIPT（抖音口播稿）/ CAPTION（图文 desc）
* ``body_source``    WECHAT_HTML / WHISPER / DESC
* ``body_chars``     正文字数（列表/统计用）
* ``body_fetched_at`` 抓到的时间
* ``body_error``     最近一次失败原因（FETCH_FAILED:xxx / TOO_SHORT …）

需求见 docs/AUTHOR_CONTENT_ACQUISITION.md。纯加法（ADD COLUMN 无默认值 + CHECK），
滚动升级安全。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0114_author_work_body"
down_revision: str | None = "0113_author_own_account"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS: tuple[tuple[str, str], ...] = (
    ("body_text", "text"),
    ("body_kind", "text"),
    ("body_source", "text"),
    ("body_chars", "integer"),
    ("body_fetched_at", "timestamptz"),
    ("body_error", "text"),
)


def upgrade() -> None:
    for name, sql_type in _COLUMNS:
        op.execute(f"ALTER TABLE author_works ADD COLUMN IF NOT EXISTS {name} {sql_type}")
    op.execute(
        """
        ALTER TABLE author_works
            ADD CONSTRAINT author_works_body_kind_check
            CHECK (body_kind IS NULL OR body_kind IN ('ARTICLE', 'TRANSCRIPT', 'CAPTION'))
        """
    )
    op.execute(
        """
        ALTER TABLE author_works
            ADD CONSTRAINT author_works_body_source_check
            CHECK (body_source IS NULL OR body_source IN ('WECHAT_HTML', 'WHISPER', 'DESC'))
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE author_works DROP CONSTRAINT IF EXISTS author_works_body_source_check"
    )
    op.execute(
        "ALTER TABLE author_works DROP CONSTRAINT IF EXISTS author_works_body_kind_check"
    )
    for name, _ in _COLUMNS:
        op.execute(f"ALTER TABLE author_works DROP COLUMN IF EXISTS {name}")
