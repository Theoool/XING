"""Read models for the capability registry and recipe-run audit."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.capability import Recipe, RecipeRun, RecipeVersion, Tool, ToolCall, ToolVersion
from xing.schemas.conversation import TaskRef
from xing.schemas.recipe import (
    RecipeOut,
    RecipeRunCreate,
    RecipeRunOut,
    RecipeVersionOut,
    ToolCallOut,
    ToolOut,
    ToolVersionOut,
)
from xing.schemas.task import TaskCreate
from xing.services import task_service


def _recipe_out(recipe: Recipe, version: RecipeVersion) -> RecipeOut:
    return RecipeOut(
        key=recipe.key,
        name=recipe.name,
        description=recipe.description,
        status=recipe.status,
        current_version=recipe.current_version,
        workspace_id=recipe.workspace_id,
        version=RecipeVersionOut.model_validate(version, from_attributes=True),
    )


def _tool_out(tool: Tool, version: ToolVersion) -> ToolOut:
    return ToolOut(
        key=tool.key,
        name=tool.name,
        description=tool.description,
        kind=tool.kind,
        side_effect=tool.side_effect,
        status=tool.status,
        current_version=tool.current_version,
        workspace_id=tool.workspace_id,
        version=ToolVersionOut.model_validate(version, from_attributes=True),
    )


async def list_recipes(session: AsyncSession, *, workspace_id: UUID) -> list[RecipeOut]:
    rows = (
        await session.execute(
            select(Recipe, RecipeVersion)
            .join(RecipeVersion, RecipeVersion.version == Recipe.current_version)
            .where(
                Recipe.status == "ACTIVE",
                or_(Recipe.workspace_id.is_(None), Recipe.workspace_id == workspace_id),
                RecipeVersion.recipe_id == Recipe.id,
            )
            .order_by(Recipe.key.asc())
        )
    ).all()
    return [_recipe_out(recipe, version) for recipe, version in rows]


async def get_recipe(session: AsyncSession, *, workspace_id: UUID, key: str) -> RecipeOut:
    row = (
        await session.execute(
            select(Recipe, RecipeVersion)
            .join(RecipeVersion, RecipeVersion.version == Recipe.current_version)
            .where(
                Recipe.key == key,
                Recipe.status == "ACTIVE",
                or_(Recipe.workspace_id.is_(None), Recipe.workspace_id == workspace_id),
                RecipeVersion.recipe_id == Recipe.id,
            )
            # Workspace-specific overrides are preferred over the built-in.
            .order_by(Recipe.workspace_id.is_(None).asc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "RECIPE_NOT_FOUND", "配方不存在或不可用")
    return _recipe_out(*row)


async def list_tools(session: AsyncSession, *, workspace_id: UUID) -> list[ToolOut]:
    rows = (
        await session.execute(
            select(Tool, ToolVersion)
            .join(ToolVersion, ToolVersion.version == Tool.current_version)
            .where(
                Tool.status == "ACTIVE",
                or_(Tool.workspace_id.is_(None), Tool.workspace_id == workspace_id),
                ToolVersion.tool_id == Tool.id,
            )
            .order_by(Tool.key.asc())
        )
    ).all()
    return [_tool_out(tool, version) for tool, version in rows]


async def get_recipe_run(
    session: AsyncSession, *, workspace_id: UUID, recipe_run_id: UUID
) -> RecipeRunOut:
    row = (
        await session.execute(
            select(RecipeRun, Recipe.key, Recipe.name)
            .join(Recipe, Recipe.id == RecipeRun.recipe_id)
            .where(RecipeRun.id == recipe_run_id, RecipeRun.workspace_id == workspace_id)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "RECIPE_RUN_NOT_FOUND", "配方执行记录不存在")

    recipe_run, recipe_key, recipe_name = row
    calls = (
        await session.execute(
            select(ToolCall, Tool.key)
            .join(Tool, Tool.id == ToolCall.tool_id)
            .where(
                ToolCall.recipe_run_id == recipe_run.id,
                ToolCall.workspace_id == workspace_id,
            )
            .order_by(ToolCall.created_at.asc())
        )
    ).all()

    return RecipeRunOut(
        id=recipe_run.id,
        workspace_id=recipe_run.workspace_id,
        run_id=recipe_run.run_id,
        task_id=recipe_run.task_id,
        recipe_id=recipe_run.recipe_id,
        recipe_key=recipe_key,
        recipe_name=recipe_name,
        recipe_version=recipe_run.recipe_version,
        status=recipe_run.status,
        input=recipe_run.input,
        output=recipe_run.output,
        error=recipe_run.error,
        step_count=recipe_run.step_count,
        cost=recipe_run.cost,
        started_at=recipe_run.started_at,
        completed_at=recipe_run.completed_at,
        created_at=recipe_run.created_at,
        tool_calls=[
            ToolCallOut(
                id=call.id,
                tool_id=call.tool_id,
                tool_key=tool_key,
                tool_version=call.tool_version,
                status=call.status,
                input=call.input,
                output=call.output,
                error=call.error,
                latency_ms=call.latency_ms,
                cost=call.cost,
                created_at=call.created_at,
            )
            for call, tool_key in calls
        ],
    )


__all__ = ["get_recipe", "get_recipe_run", "list_recipes", "list_tools"]


async def enqueue_recipe_run(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    key: str,
    payload: RecipeRunCreate,
) -> TaskRef:
    """Validate that the Recipe is visible, then enqueue its worker run."""
    await get_recipe(session, workspace_id=workspace_id, key=key)
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        payload=TaskCreate(
            task_type="run_recipe",
            priority=10,
            input={
                "recipe_key": key,
                "input": payload.input,
                "version": payload.version,
                "goal": payload.goal,
            },
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)
