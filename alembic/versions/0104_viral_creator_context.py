"""0104: chase_viral angle/draft v2 接入作者声音与战略上下文。

新版本只做两件事：

1. input_schema 增加可选 ``voice`` / ``strategy``，handler 从当前生效战略与
   creator_voices 读取后传入；
2. prompt_fragments 指向 ``xing.prompts.recipes.viral_*``，旧 v1 原样保留。
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0104_viral_creator_context"
down_revision: str | None = "0103_chase_viral"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KEYS: tuple[str, ...] = ("viral.angle", "viral.draft")

_COPY_NEW_VERSION = sa.text(
    """
    INSERT INTO recipe_versions
        (recipe_id, version, definition, input_schema, output_schema,
         prompt_fragments, tool_allowlist, model_policy, budget)
    SELECT
        rv.recipe_id,
        2,
        jsonb_set(rv.definition, '{version}', to_jsonb(2), true),
        jsonb_set(
            jsonb_set(
                rv.input_schema,
                '{properties,voice}',
                CAST(:voice_schema AS jsonb),
                true
            ),
            '{properties,strategy}',
            CAST(:strategy_schema AS jsonb),
            true
        ),
        rv.output_schema,
        jsonb_build_object('builder', CAST(:key AS text)),
        rv.tool_allowlist,
        rv.model_policy,
        rv.budget
      FROM recipe_versions rv
      JOIN recipes r ON r.id = rv.recipe_id
     WHERE r.workspace_id IS NULL
       AND r.key = :key
       AND rv.version = 1
    ON CONFLICT (recipe_id, version) DO NOTHING
    """
)

_POINT_CURRENT = sa.text(
    """
    UPDATE recipes r
       SET current_version = 2, updated_at = now()
     WHERE r.workspace_id IS NULL
       AND r.key = :key
       AND EXISTS (
           SELECT 1 FROM recipe_versions rv
            WHERE rv.recipe_id = r.id AND rv.version = 2
       )
    """
)


def upgrade() -> None:
    bind = op.get_bind()
    schemas = {
        "voice_schema": json.dumps({"type": "string", "maxLength": 6000}),
        "strategy_schema": json.dumps({"type": "string", "maxLength": 3000}),
    }
    for key in _KEYS:
        bind.execute(_COPY_NEW_VERSION, {"key": key, **schemas})
        bind.execute(_POINT_CURRENT, {"key": key})


def downgrade() -> None:
    bind = op.get_bind()
    for key in _KEYS:
        bind.execute(
            sa.text(
                """
                DELETE FROM recipe_versions rv
                 USING recipes r
                 WHERE rv.recipe_id = r.id
                   AND r.workspace_id IS NULL
                   AND r.key = :key
                   AND rv.version = 2
                """
            ),
            {"key": key},
        )
        bind.execute(
            sa.text(
                """
                UPDATE recipes
                   SET current_version = 1, updated_at = now()
                 WHERE workspace_id IS NULL AND key = :key
                """
            ),
            {"key": key},
        )
