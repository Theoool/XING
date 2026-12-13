"""视觉复核字段。

- media_assets：缓存最近一次视觉描述/安全判断。
- illustration_candidates：保存该槽位这次复核的匹配分与理由。

图本身仍然只在 MinIO；这里只存结构化结果。视觉模型不可用时这些列保持 NULL，
前端会显示「未做视觉复核」。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0072_media_vision"
down_revision: str | None = "0071_media_illustrations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE media_assets ADD COLUMN vision_checked_at timestamptz")
    op.execute("ALTER TABLE media_assets ADD COLUMN vision_model text")
    op.execute("ALTER TABLE media_assets ADD COLUMN vision jsonb")
    op.execute(
        "ALTER TABLE illustration_candidates ADD COLUMN vision_score numeric(5,4)"
    )
    op.execute("ALTER TABLE illustration_candidates ADD COLUMN vision_reason text")
    op.execute(
        "ALTER TABLE illustration_candidates ADD COLUMN vision_checked_at timestamptz"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE illustration_candidates DROP COLUMN IF EXISTS vision_checked_at")
    op.execute("ALTER TABLE illustration_candidates DROP COLUMN IF EXISTS vision_reason")
    op.execute("ALTER TABLE illustration_candidates DROP COLUMN IF EXISTS vision_score")
    op.execute("ALTER TABLE media_assets DROP COLUMN IF EXISTS vision")
    op.execute("ALTER TABLE media_assets DROP COLUMN IF EXISTS vision_model")
    op.execute("ALTER TABLE media_assets DROP COLUMN IF EXISTS vision_checked_at")
