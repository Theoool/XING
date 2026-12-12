"""修正 IP 洞察 Skill 引用的 Tool 键名。

0046 把 ``ip.profile`` / ``ip.opinion_map`` 的 allowlist 和步骤写成了
``content.evidence_many``，但实际注册的工具是 ``content.evidence_multi``。
这会让反推请求在 Tool 网关报 ``TOOL_NOT_FOUND``。

本迁移同时修正两处历史数据：skill_versions.tool_allowlist 与 definition.steps。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0066_fix_insight_tool_key"
down_revision: str | None = "0065_editorial_cancelled"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = "content.evidence_many"
_NEW = "content.evidence_multi"


def _replace(old: str, new: str) -> None:
    op.execute(
        f"""
        UPDATE skill_versions
        SET definition = replace(definition::text, '{old}', '{new}')::jsonb,
            tool_allowlist = array_replace(tool_allowlist, '{old}', '{new}')
        WHERE tool_allowlist IS NOT NULL
          AND '{old}' = ANY(tool_allowlist)
        """
    )


def upgrade() -> None:
    _replace(_OLD, _NEW)


def downgrade() -> None:
    _replace(_NEW, _OLD)
