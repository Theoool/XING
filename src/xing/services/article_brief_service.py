"""Enqueue source-grounded article brief generation."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from xing.schemas.brief import ArticleBriefCreate
from xing.schemas.conversation import TaskRef
from xing.schemas.task import TaskCreate
from xing.services import task_service


async def enqueue_article_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ArticleBriefCreate,
) -> TaskRef:
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type="write_article_brief",
            priority=10,
            input={
                "user_id": str(user_id),
                "topic": payload.topic,
                "objective": payload.objective,
                "audience": payload.audience,
                "source_asset_ids": [str(item) for item in payload.source_asset_ids],
                "channel": payload.channel,
                "instruction": payload.instruction,
            },
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


__all__ = ["enqueue_article_brief"]
