"""contents.content_type 增加 DIALOGUE（对话稿）。

新增第六种体裁：两三个说话人一来一回的对话记录（连麦切片 / 访谈整理）。
只放宽 ``contents_content_type_check`` 的取值集合：无新表、无新列，
旧代码不会写入该值，滚动升级期间新旧进程都能通过约束。

down 先检查是否已有 DIALOGUE 行；有就拒绝回滚（而不是静默删数据）。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0118_dialogue_content_type"
down_revision: str | None = "0117_topic_series"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "contents"
_CONSTRAINT = "contents_content_type_check"

_OLD = (
    "content_type IN ('VIDEO_SCRIPT', 'ARTICLE', 'POST', 'AUDIO', 'OTHER')"
)
_NEW = (
    "content_type IN ('VIDEO_SCRIPT', 'ARTICLE', 'POST', 'AUDIO', "
    "'DIALOGUE', 'OTHER')"
)


def upgrade() -> None:
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_CONSTRAINT}")
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({_NEW})")


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM {_TABLE} WHERE content_type = 'DIALOGUE') THEN
                RAISE EXCEPTION
                    '仍存在 content_type=DIALOGUE 的内容，拒绝收窄约束；先归档或改类型';
            END IF;
        END
        $$
        """
    )
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_CONSTRAINT}")
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({_OLD})")
