"""Read models for the capability registry and skill-run audit."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.capability import Skill, SkillRun, SkillVersion, Tool, ToolCall, ToolVersion
from xing.schemas.conversation import TaskRef
from xing.schemas.skill import (
    SkillOut,
    SkillRunCreate,
    SkillRunOut,
    SkillVersionOut,
    ToolCallOut,
    ToolOut,
    ToolVersionOut,
)
from xing.schemas.task import TaskCreate
from xing.services import task_service


def _skill_out(skill: Skill, version: SkillVersion) -> SkillOut:
    return SkillOut(
        key=skill.key,
        name=skill.name,
        description=skill.description,
        status=skill.status,
        current_version=skill.current_version,
        workspace_id=skill.workspace_id,
        version=SkillVersionOut.model_validate(version, from_attributes=True),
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


async def list_skills(session: AsyncSession, *, workspace_id: UUID) -> list[SkillOut]:
    rows = (
        await session.execute(
            select(Skill, SkillVersion)
            .join(SkillVersion, SkillVersion.version == Skill.current_version)
            .where(
                Skill.status == "ACTIVE",
                or_(Skill.workspace_id.is_(None), Skill.workspace_id == workspace_id),
                SkillVersion.skill_id == Skill.id,
            )
            .order_by(Skill.key.asc())
        )
    ).all()
    return [_skill_out(skill, version) for skill, version in rows]


async def get_skill(session: AsyncSession, *, workspace_id: UUID, key: str) -> SkillOut:
    row = (
        await session.execute(
            select(Skill, SkillVersion)
            .join(SkillVersion, SkillVersion.version == Skill.current_version)
            .where(
                Skill.key == key,
                Skill.status == "ACTIVE",
                or_(Skill.workspace_id.is_(None), Skill.workspace_id == workspace_id),
                SkillVersion.skill_id == Skill.id,
            )
            # Workspace-specific overrides are preferred over the built-in.
            .order_by(Skill.workspace_id.is_(None).asc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "SKILL_NOT_FOUND", "Skill 不存在或不可用")
    return _skill_out(*row)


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


async def get_skill_run(
    session: AsyncSession, *, workspace_id: UUID, skill_run_id: UUID
) -> SkillRunOut:
    row = (
        await session.execute(
            select(SkillRun, Skill.key, Skill.name)
            .join(Skill, Skill.id == SkillRun.skill_id)
            .where(SkillRun.id == skill_run_id, SkillRun.workspace_id == workspace_id)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "SKILL_RUN_NOT_FOUND", "Skill 执行记录不存在")

    skill_run, skill_key, skill_name = row
    calls = (
        await session.execute(
            select(ToolCall, Tool.key)
            .join(Tool, Tool.id == ToolCall.tool_id)
            .where(
                ToolCall.skill_run_id == skill_run.id,
                ToolCall.workspace_id == workspace_id,
            )
            .order_by(ToolCall.created_at.asc())
        )
    ).all()

    return SkillRunOut(
        id=skill_run.id,
        workspace_id=skill_run.workspace_id,
        run_id=skill_run.run_id,
        task_id=skill_run.task_id,
        skill_id=skill_run.skill_id,
        skill_key=skill_key,
        skill_name=skill_name,
        skill_version=skill_run.skill_version,
        status=skill_run.status,
        input=skill_run.input,
        output=skill_run.output,
        error=skill_run.error,
        step_count=skill_run.step_count,
        cost=skill_run.cost,
        started_at=skill_run.started_at,
        completed_at=skill_run.completed_at,
        created_at=skill_run.created_at,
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


__all__ = ["get_skill", "get_skill_run", "list_skills", "list_tools"]


async def enqueue_skill_run(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    key: str,
    payload: SkillRunCreate,
) -> TaskRef:
    """Validate that the Skill is visible, then enqueue its worker run."""
    await get_skill(session, workspace_id=workspace_id, key=key)
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        payload=TaskCreate(
            task_type="run_skill",
            priority=10,
            input={
                "skill_key": key,
                "input": payload.input,
                "version": payload.version,
                "goal": payload.goal,
            },
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)
