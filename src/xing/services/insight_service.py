"""IP insight enqueue/latest services."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.insight import IpInsightSnapshot
from xing.schemas.conversation import TaskRef
from xing.schemas.insight import OpinionAnalysisOut
from xing.schemas.profile import ProfileDeriveRequest
from xing.schemas.task import TaskCreate
from xing.services import task_service

PROFILE_TASK = "derive_profile_evidence"
OPINION_TASK = "analyze_opinion_map"


async def enqueue_profile_evidence(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ProfileDeriveRequest,
) -> TaskRef:
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type=PROFILE_TASK,
            priority=10,
            input={
                "user_id": str(user_id),
                "asset_ids": (
                    [str(item) for item in payload.asset_ids]
                    if payload.asset_ids
                    else None
                ),
                "instruction": payload.instruction,
                "change_summary": payload.change_summary,
                "preserve_identity": payload.preserve_identity,
            },
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def enqueue_opinion_analysis(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ProfileDeriveRequest,
) -> TaskRef:
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type=OPINION_TASK,
            priority=10,
            input={
                "user_id": str(user_id),
                "asset_ids": (
                    [str(item) for item in payload.asset_ids]
                    if payload.asset_ids
                    else None
                ),
                "instruction": payload.instruction,
            },
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def latest_opinion_analysis(
    session: AsyncSession, *, workspace_id: UUID
) -> OpinionAnalysisOut:
    row = await session.scalar(
        select(IpInsightSnapshot)
        .where(
            IpInsightSnapshot.workspace_id == workspace_id,
            IpInsightSnapshot.kind == "OPINION_MAP",
        )
        .order_by(IpInsightSnapshot.created_at.desc())
        .limit(1)
    )
    if row is None:
        raise ApiError(404, "OPINION_ANALYSIS_NOT_FOUND", "还没有观点分析结果")
    return OpinionAnalysisOut.model_validate(row.data)


__all__ = [
    "OPINION_TASK",
    "PROFILE_TASK",
    "enqueue_opinion_analysis",
    "enqueue_profile_evidence",
    "latest_opinion_analysis",
]
