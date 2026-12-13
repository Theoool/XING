"""给配图槽位加 ``search_brief``。

``visual_brief`` 是理想画面，给 AI 生图用；``search_brief`` 是一个主主体，
给 Pexels/素材库搜索和视觉复核用。两者分开，避免「铸铁锅+热气+暖光+无文字」
这种复合要求把网络图全部判死。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0073_slot_search_brief"
down_revision: str | None = "0072_media_vision"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE illustration_slots ADD COLUMN search_brief text NOT NULL DEFAULT ''"
    )
    # 旧槽位没有搜图 brief：先用 visual_brief 的前 120 字兜底，之后重跑会更新。
    op.execute(
        "UPDATE illustration_slots SET search_brief = left(visual_brief, 120) "
        "WHERE search_brief = ''"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE illustration_slots DROP COLUMN IF EXISTS search_brief")
