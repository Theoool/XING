"""Read-only capability registry endpoints and skill-run audit."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.conversation import TaskRef
from xing.schemas.skill import SkillOut, SkillRunCreate, SkillRunOut, ToolOut
from xing.services import skill_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["capabilities"])


@router.get("/skills", response_model=list[SkillOut], summary="可用 Skill 列表")
async def list_skills(workspace_id: UUID, session: WorkspaceDb) -> list[SkillOut]:
    return await skill_service.list_skills(session, workspace_id=workspace_id)


@router.get("/skills/{key}", response_model=SkillOut, summary="Skill 详情")
async def get_skill(workspace_id: UUID, key: str, session: WorkspaceDb) -> SkillOut:
    return await skill_service.get_skill(session, workspace_id=workspace_id, key=key)


@router.post(
    "/skills/{key}/runs",
    response_model=TaskRef,
    status_code=202,
    summary="执行 Skill",
)
async def run_skill(
    workspace_id: UUID,
    key: str,
    payload: SkillRunCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await skill_service.enqueue_skill_run(
        session, workspace_id=workspace_id, user_id=user_id, key=key, payload=payload
    )


@router.get("/tools", response_model=list[ToolOut], summary="可用 Tool 列表")
async def list_tools(workspace_id: UUID, session: WorkspaceDb) -> list[ToolOut]:
    return await skill_service.list_tools(session, workspace_id=workspace_id)


@router.get(
    "/skill-runs/{skill_run_id}",
    response_model=SkillRunOut,
    summary="Skill 执行详情",
)
async def get_skill_run(
    workspace_id: UUID, skill_run_id: UUID, session: WorkspaceDb
) -> SkillRunOut:
    return await skill_service.get_skill_run(
        session, workspace_id=workspace_id, skill_run_id=skill_run_id
    )
