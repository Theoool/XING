# migration-safety: contract — 全局改名无法兼容旧表名，按维护窗口一次性执行。
"""把 skills 这一层改名为 recipes（配方）。

## 为什么改

这一层不是 Anthropic Agent Skills 那种「模型可发现、按需加载」的 skill，
而是「输入 schema → 输出 schema 的可调用单元」：固定 steps（tool / model）、
提示词、工具白名单、预算与审计都挂在 version 行上。继续叫 skill 会和业界
语义冲突，所以全局改名 recipe（工具层 tools 不动）。

## 改了什么

- 表：skills → recipes；skill_versions → recipe_versions；skill_runs → recipe_runs
- 列：skill_id → recipe_id；skill_version → recipe_version；skill_run_id → recipe_run_id
- 约束 / 索引 / RLS policy 全部跟着改名，便于 `alembic check` 与 ORM 对得上
- 示例 key：skill.echo → recipe.echo

历史迁移（0030..0091）保持原样：它们记录的是当时的事实。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0092_rename_skills_to_recipes"
down_revision: str | None = "0091_style_humanize_v2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (table, old_constraint, new_constraint)
_CONSTRAINTS: tuple[tuple[str, str, str], ...] = (
    # recipes
    ("recipes", "skills_pkey", "recipes_pkey"),
    ("recipes", "skills_workspace_id_fkey", "recipes_workspace_id_fkey"),
    ("recipes", "skills_status_check", "recipes_status_check"),
    ("recipes", "skills_current_version_check", "recipes_current_version_check"),
    # recipe_versions
    ("recipe_versions", "skill_versions_pkey", "recipe_versions_pkey"),
    ("recipe_versions", "skill_versions_skill_id_fkey", "recipe_versions_recipe_id_fkey"),
    ("recipe_versions", "skill_versions_created_by_fkey", "recipe_versions_created_by_fkey"),
    ("recipe_versions", "skill_versions_version_check", "recipe_versions_version_check"),
    (
        "recipe_versions",
        "uq_skill_versions_skill_version",
        "uq_recipe_versions_recipe_version",
    ),
    # recipe_runs
    ("recipe_runs", "skill_runs_pkey", "recipe_runs_pkey"),
    ("recipe_runs", "skill_runs_run_id_fkey", "recipe_runs_run_id_fkey"),
    ("recipe_runs", "skill_runs_task_id_fkey", "recipe_runs_task_id_fkey"),
    ("recipe_runs", "skill_runs_workspace_id_fkey", "recipe_runs_workspace_id_fkey"),
    ("recipe_runs", "skill_runs_skill_id_fkey", "recipe_runs_recipe_id_fkey"),
    ("recipe_runs", "skill_runs_status_check", "recipe_runs_status_check"),
    ("recipe_runs", "skill_runs_step_count_check", "recipe_runs_step_count_check"),
    ("recipe_runs", "skill_runs_cost_check", "recipe_runs_cost_check"),
    ("recipe_runs", "skill_runs_version_check", "recipe_runs_version_check"),
    # tool_calls / ip_insight_snapshots（列改名后 fk 名也统一）
    ("tool_calls", "tool_calls_skill_run_id_fkey", "tool_calls_recipe_run_id_fkey"),
    (
        "ip_insight_snapshots",
        "ip_insight_snapshots_skill_run_id_fkey",
        "ip_insight_snapshots_recipe_run_id_fkey",
    ),
)

#: (old_index, new_index) —— 普通索引（非约束底层索引）
_INDEXES: tuple[tuple[str, str], ...] = (
    ("uq_skills_global_key", "uq_recipes_global_key"),
    ("uq_skills_workspace_key", "uq_recipes_workspace_key"),
    ("idx_skills_status", "idx_recipes_status"),
    ("idx_skill_runs_workspace_created", "idx_recipe_runs_workspace_created"),
    ("idx_skill_runs_skill", "idx_recipe_runs_recipe"),
    ("idx_skill_runs_status", "idx_recipe_runs_status"),
    ("idx_tool_calls_skill_run", "idx_tool_calls_recipe_run"),
)


def upgrade() -> None:
    # 1) 表改名
    op.execute("ALTER TABLE skills RENAME TO recipes")
    op.execute("ALTER TABLE skill_versions RENAME TO recipe_versions")
    op.execute("ALTER TABLE skill_runs RENAME TO recipe_runs")

    # 2) 列改名（外键引用与 RLS 表达式按列标识跟随更新）
    op.execute("ALTER TABLE recipe_versions RENAME COLUMN skill_id TO recipe_id")
    op.execute("ALTER TABLE recipe_runs RENAME COLUMN skill_id TO recipe_id")
    op.execute("ALTER TABLE recipe_runs RENAME COLUMN skill_version TO recipe_version")
    op.execute("ALTER TABLE tool_calls RENAME COLUMN skill_run_id TO recipe_run_id")
    op.execute(
        "ALTER TABLE ip_insight_snapshots RENAME COLUMN skill_run_id TO recipe_run_id"
    )

    # 3) 约束改名（unique 约束底下的索引会跟着约束一起改名）
    for table, old, new in _CONSTRAINTS:
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {old} TO {new}")

    # 4) 普通索引改名
    for old, new in _INDEXES:
        op.execute(f"ALTER INDEX {old} RENAME TO {new}")

    # 5) RLS policy 改名（表达式仍有效，名字与表名保持一致）
    op.execute("ALTER POLICY skills_workspace_policy ON recipes RENAME TO recipes_workspace_policy")
    op.execute(
        "ALTER POLICY skill_versions_workspace_policy ON recipe_versions "
        "RENAME TO recipe_versions_workspace_policy"
    )
    op.execute(
        "ALTER POLICY skill_runs_workspace_policy ON recipe_runs "
        "RENAME TO recipe_runs_workspace_policy"
    )

    # 6) 示例 recipe 的 key 跟着改（迁移 0030 插入的是 skill.echo）
    op.execute("UPDATE recipes SET key = 'recipe.echo' WHERE key = 'skill.echo'")

    # 7) ORM 注释里提到 recipe_runs 的列注释同步（alembic check 会比对这个）
    op.execute(
        "COMMENT ON COLUMN knowledge_items.extraction_run_id IS "
        "'Groups atoms from one extraction run. Plain uuid until recipe_runs exists.'"
    )


def downgrade() -> None:
    op.execute("UPDATE recipes SET key = 'skill.echo' WHERE key = 'recipe.echo'")

    op.execute(
        "ALTER POLICY recipe_runs_workspace_policy ON recipe_runs "
        "RENAME TO skill_runs_workspace_policy"
    )
    op.execute(
        "ALTER POLICY recipe_versions_workspace_policy ON recipe_versions "
        "RENAME TO skill_versions_workspace_policy"
    )
    op.execute(
        "ALTER POLICY recipes_workspace_policy ON recipes RENAME TO skills_workspace_policy"
    )

    for old, new in _INDEXES:
        op.execute(f"ALTER INDEX {new} RENAME TO {old}")

    for table, old, new in _CONSTRAINTS:
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {new} TO {old}")

    op.execute(
        "ALTER TABLE ip_insight_snapshots RENAME COLUMN recipe_run_id TO skill_run_id"
    )
    op.execute("ALTER TABLE tool_calls RENAME COLUMN recipe_run_id TO skill_run_id")
    op.execute("ALTER TABLE recipe_runs RENAME COLUMN recipe_version TO skill_version")
    op.execute("ALTER TABLE recipe_runs RENAME COLUMN recipe_id TO skill_id")
    op.execute("ALTER TABLE recipe_versions RENAME COLUMN recipe_id TO skill_id")

    op.execute("ALTER TABLE recipe_runs RENAME TO skill_runs")
    op.execute("ALTER TABLE recipe_versions RENAME TO skill_versions")
    op.execute("ALTER TABLE recipes RENAME TO skills")
