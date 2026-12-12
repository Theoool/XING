"""把洞察 Skill 与 content.evidence_multi 的资产上限统一为 20 篇。

``content.evidence_multi`` 之前只允许 10 篇，而 IP 画像 / 观点地图的产品
口径是 1–20 篇。这里同步放宽 Tool 输入和两个 Skill 的 input_schema。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0067_insight_asset_limit"
down_revision: str | None = "0066_fix_insight_tool_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_skill_limit(limit: int) -> None:
    op.execute(
        f"""
        UPDATE skill_versions sv
        SET input_schema = jsonb_set(
            sv.input_schema,
            '{{properties,asset_ids,maxItems}}',
            '{limit}'::jsonb,
            false
        )
        FROM skills s
        WHERE sv.skill_id = s.id
          AND s.key IN ('ip.profile', 'ip.opinion_map')
          AND sv.version = s.current_version
        """
    )


def _set_tool_limit(limit: int) -> None:
    op.execute(
        f"""
        UPDATE tool_versions tv
        SET input_schema = jsonb_set(
            tv.input_schema,
            '{{properties,asset_ids,maxItems}}',
            '{limit}'::jsonb,
            false
        )
        FROM tools t
        WHERE tv.tool_id = t.id
          AND t.key = 'content.evidence_multi'
          AND tv.version = t.current_version
        """
    )


def upgrade() -> None:
    _set_skill_limit(20)
    _set_tool_limit(20)


def downgrade() -> None:
    # 旧限制随部署不同（10 或更早的 10），不猜测；保留当前 schema。
    pass
