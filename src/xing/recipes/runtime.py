"""Recipe Runtime: resolve a versioned Recipe, execute its steps, validate output.

The runtime is intentionally smaller than a general Agent framework. A Recipe
has a fixed list of steps; the model may generate JSON, but it cannot invent a
new tool, change its allowlist, or bypass the output schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select, update

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.models.capability import Recipe, RecipeRun, RecipeRunStatus, RecipeVersion
from xing.models.runtime import AgentRun
from xing.recipes.schema import SchemaError, validate


class RecipeError(NonRetryableError):
    code = "RECIPE_ERROR"


class RecipeNotFound(RecipeError):
    code = "RECIPE_NOT_FOUND"


class RecipeInputInvalid(RecipeError):
    code = "RECIPE_INPUT_INVALID"


class RecipeOutputInvalid(RecipeError):
    code = "RECIPE_OUTPUT_INVALID"


@dataclass(frozen=True, slots=True)
class ResolvedRecipe:
    id: UUID
    key: str
    version: int
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    prompt_fragments: dict[str, Any]
    tool_allowlist: list[str]
    model_policy: dict[str, Any]
    budget: dict[str, Any]
    definition: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RecipeRunResult:
    id: UUID
    run_id: UUID
    output: dict[str, Any]
    cost: Decimal
    step_count: int


async def resolve_recipe(
    *, workspace_id: UUID, key: str, version: int | None = None
) -> ResolvedRecipe:
    with bind_worker_tenant(workspace_id=workspace_id):
        async with WorkerSession() as session:
            recipe = (
                await session.execute(
                    select(Recipe)
                    .where(
                        Recipe.key == key,
                        Recipe.status == "ACTIVE",
                        or_(Recipe.workspace_id.is_(None), Recipe.workspace_id == workspace_id),
                    )
                    # Workspace-specific definitions override the global built-in.
                    .order_by(Recipe.workspace_id.is_(None).asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if recipe is None:
                raise RecipeNotFound(f"配方不存在或不可用: {key}")

            recipe_version = await session.scalar(
                select(RecipeVersion).where(
                    RecipeVersion.recipe_id == recipe.id,
                    RecipeVersion.version == (version or recipe.current_version),
                )
            )
            if recipe_version is None:
                raise RecipeNotFound(f"配方版本不存在: {key} v{version or recipe.current_version}")

            fragments = dict(recipe_version.prompt_fragments or {})
            builder = fragments.get("builder")
            if builder:
                # 提示词正文在 xing.prompts.recipes 里随代码评审；版本行只存指针
                # {"builder": "variant.post"}。按版本号取正文，老版本仍然可复现。
                from xing.prompts.recipes import render_prompt

                fragments["generate"] = render_prompt(str(builder), version=recipe_version.version)

            return ResolvedRecipe(
                id=recipe.id,
                key=recipe.key,
                version=recipe_version.version,
                input_schema=recipe_version.input_schema,
                output_schema=recipe_version.output_schema,
                prompt_fragments=fragments,
                tool_allowlist=list(recipe_version.tool_allowlist or []),
                model_policy=recipe_version.model_policy or {},
                budget=recipe_version.budget or {},
                definition=recipe_version.definition or {},
            )


async def run_recipe(
    *,
    workspace_id: UUID,
    recipe_key: str,
    input_data: dict[str, Any],
    task_id: UUID | None = None,
    version: int | None = None,
    goal: str | None = None,
    attempt: int = 1,
    task_type: str | None = None,
    created_by: UUID | None = None,
) -> RecipeRunResult:
    """跑一个版本化配方（统一走 ``graphs/recipe.py``）。

    ``task_type`` 只为兼容既有调用方保留。图路由是唯一执行路径：解析定义 →
    ``step`` 循环（模型步走 ``structured``，工具步走白名单网关）→ 校验收尾。
    返回类型保持 :class:`RecipeRunResult`，旧调用方无需改动。
    """
    recipe = await resolve_recipe(workspace_id=workspace_id, key=recipe_key, version=version)
    try:
        validate(input_data, recipe.input_schema)
    except SchemaError as exc:
        raise RecipeInputInvalid(str(exc)) from exc

    budget = recipe.budget
    # 延迟 import：``worker.graph_recipe`` 反过来依赖本模块的解析/落库 helper。
    from xing.worker.graph_recipe import run_recipe_via_graph

    return await run_recipe_via_graph(
        workspace_id=workspace_id,
        recipe_key=recipe.key,
        input_data=input_data,
        task_id=task_id,
        version=recipe.version,
        goal=goal,
        attempt=attempt,
        task_type=task_type or "run_recipe",
        created_by=created_by,
        max_steps=int(budget.get("max_steps", 6)),
        max_tokens=int(budget.get("max_tokens", 100_000)),
        max_cost=_decimal(budget.get("max_cost", "1.0")),
    )


def _resolve_refs(value: Any, input_data: dict[str, Any]) -> Any:
    """Resolve the tiny ``$input.foo`` reference used by Recipe step inputs."""
    if isinstance(value, str) and value.startswith("$input."):
        current: Any = input_data
        for part in value[len("$input.") :].split("."):
            if not isinstance(current, dict) or part not in current:
                raise RecipeInputInvalid(f"Step input 引用不存在: {value}")
            current = current[part]
        return current
    if isinstance(value, dict):
        return {key: _resolve_refs(item, input_data) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_refs(item, input_data) for item in value]
    return value


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise RecipeError(f"配方 budget.max_cost 不是合法数字: {value!r}") from exc


async def _start_recipe_run(
    *,
    workspace_id: UUID,
    run_id: UUID,
    task_id: UUID | None,
    recipe: ResolvedRecipe,
    input_data: dict[str, Any],
) -> UUID:
    with bind_worker_tenant(workspace_id=workspace_id):
        async with WorkerSession() as session:
            row = RecipeRun(
                workspace_id=workspace_id,
                run_id=run_id,
                task_id=task_id,
                recipe_id=recipe.id,
                recipe_version=recipe.version,
                status=RecipeRunStatus.RUNNING,
                input=input_data,
            )
            session.add(row)
            await session.flush()
            recipe_run_id = row.id
            await session.flush()
    return recipe_run_id


async def _finish_recipe_run(
    recipe_run_id: UUID,
    *,
    status: str,
    output: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
    step_count: int,
    cost: Decimal,
) -> None:
    async with WorkerSession() as session:
        await session.execute(
            update(RecipeRun)
            .where(RecipeRun.id == recipe_run_id)
            .values(
                status=status,
                output=output,
                error=error,
                step_count=step_count,
                cost=cost,
                completed_at=datetime.now(UTC),
            )
        )
        await session.flush()


async def _run_cost(run_id: UUID) -> Decimal:
    async with WorkerSession() as session:
        value = await session.scalar(select(AgentRun.total_cost).where(AgentRun.id == run_id))
        return value or Decimal(0)


__all__ = [
    "ResolvedRecipe",
    "RecipeError",
    "RecipeInputInvalid",
    "RecipeNotFound",
    "RecipeOutputInvalid",
    "RecipeRunResult",
    "resolve_recipe",
    "run_recipe",
]
