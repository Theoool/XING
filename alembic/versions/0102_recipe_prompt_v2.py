"""0102: 配方提示词 v2 —— 代码化 builder、差异契约、作者声音。

## 改了什么

提示词正文搬进 ``src/xing/prompts/recipes/*``：``recipe_versions.prompt_fragments``
只存指针 ``{"builder": "variant.post"}``，运行时 ``resolve_recipe`` 按版本号调
``xing.prompts.recipes.render_prompt``。迁移里不再抄整段中文提示词（以前
改一句提示词就得往 migrations 里加一个文件）。

新增版本（旧版本原样保留，历史 RecipeRun 仍可追溯）：

- ``variant.post`` v4 / ``variant.note`` v2 / ``variant.script`` v2 /
  ``variant.summary`` v2
- ``style.humanize`` v3

它们共同的变化：

1. 加「与母文的差异契约」：首屏、证据顺序、结构、结尾都要变，不许整句照搬 ——
   上一版 ``variant.*`` 只说了「用 evidence、别编、控字数」，模型于是把母文
   缩写成短帖。
2. ``input_schema`` 多一个可选 ``voice``（作者声音档案，≤6000 字），handler 从
   ``voice_service.style_section`` 取来传进去，和正文写作读同一份档案。
3. ``variant.*`` 温度 0.4 → 0.7：低温下模型更倾向照抄母文原句。
4. ``style.humanize`` v3 从「按扫描分去 AI 味」改成「按作者声音重写」，
   slop_scan 只做质检。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0102_recipe_prompt_v2"
down_revision: str | None = "0101_device_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (recipe key, 旧版本, 新版本)
_UPGRADES: tuple[tuple[str, int, int], ...] = (
    ("variant.post", 3, 4),
    ("variant.note", 1, 2),
    ("variant.script", 1, 2),
    ("variant.summary", 1, 2),
    ("style.humanize", 2, 3),
)

_COPY_NEW_VERSION = sa.text(
    """
    INSERT INTO recipe_versions
        (recipe_id, version, definition, input_schema, output_schema,
         prompt_fragments, tool_allowlist, model_policy, budget)
    SELECT
        rv.recipe_id,
        :new_version,
        jsonb_set(rv.definition, '{version}', to_jsonb(CAST(:new_version AS integer)), true),
        jsonb_set(
            rv.input_schema,
            '{properties,voice}',
            '{"type": "string", "maxLength": 6000}'::jsonb,
            true
        ),
        rv.output_schema,
        jsonb_build_object('builder', CAST(:key AS text)),
        rv.tool_allowlist,
        rv.model_policy || '{"temperature": 0.7}'::jsonb,
        rv.budget
      FROM recipe_versions rv
      JOIN recipes r ON r.id = rv.recipe_id
     WHERE r.workspace_id IS NULL
       AND r.key = :key
       AND rv.version = :old_version
    ON CONFLICT (recipe_id, version) DO NOTHING
    """
)

_POINT_CURRENT = sa.text(
    """
    UPDATE recipes r
       SET current_version = :new_version, updated_at = now()
     WHERE r.workspace_id IS NULL
       AND r.key = :key
       AND EXISTS (
           SELECT 1 FROM recipe_versions rv
            WHERE rv.recipe_id = r.id AND rv.version = :new_version
       )
    """
)


def upgrade() -> None:
    bind = op.get_bind()
    for key, old_version, new_version in _UPGRADES:
        bind.execute(
            _COPY_NEW_VERSION,
            {"key": key, "old_version": old_version, "new_version": new_version},
        )
        bind.execute(
            _POINT_CURRENT,
            {"key": key, "new_version": new_version},
        )


def downgrade() -> None:
    bind = op.get_bind()
    for key, old_version, new_version in _UPGRADES:
        bind.execute(
            sa.text(
                """
                DELETE FROM recipe_versions rv
                 USING recipes r
                 WHERE rv.recipe_id = r.id
                   AND r.workspace_id IS NULL
                   AND r.key = :key
                   AND rv.version = :new_version
                """
            ),
            {"key": key, "new_version": new_version},
        )
        bind.execute(
            sa.text(
                """
                UPDATE recipes
                   SET current_version = :old_version, updated_at = now()
                 WHERE workspace_id IS NULL AND key = :key
                """
            ),
            {"key": key, "old_version": old_version},
        )
