"""Read-only capability registry endpoints and recipe-run audit."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.conversation import TaskRef
from xing.schemas.recipe import RecipeOut, RecipeRunCreate, RecipeRunOut, ToolOut
from xing.services import recipe_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["capabilities"])


@router.get("/recipes", response_model=list[RecipeOut], summary="可用配方列表")
async def list_recipes(workspace_id: UUID, session: WorkspaceDb) -> list[RecipeOut]:
    return await recipe_service.list_recipes(session, workspace_id=workspace_id)


@router.get("/recipes/{key}", response_model=RecipeOut, summary="配方详情")
async def get_recipe(workspace_id: UUID, key: str, session: WorkspaceDb) -> RecipeOut:
    return await recipe_service.get_recipe(session, workspace_id=workspace_id, key=key)


@router.post(
    "/recipes/{key}/runs",
    response_model=TaskRef,
    status_code=202,
    summary="执行配方",
)
async def run_recipe(
    workspace_id: UUID,
    key: str,
    payload: RecipeRunCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await recipe_service.enqueue_recipe_run(
        session, workspace_id=workspace_id, user_id=user_id, key=key, payload=payload
    )


@router.get("/tools", response_model=list[ToolOut], summary="可用 Tool 列表")
async def list_tools(workspace_id: UUID, session: WorkspaceDb) -> list[ToolOut]:
    return await recipe_service.list_tools(session, workspace_id=workspace_id)


@router.get(
    "/recipe-runs/{recipe_run_id}",
    response_model=RecipeRunOut,
    summary="配方执行详情",
)
async def get_recipe_run(
    workspace_id: UUID, recipe_run_id: UUID, session: WorkspaceDb
) -> RecipeRunOut:
    return await recipe_service.get_recipe_run(
        session, workspace_id=workspace_id, recipe_run_id=recipe_run_id
    )
