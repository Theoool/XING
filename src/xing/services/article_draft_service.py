"""Enqueue article draft generation from a BRIEF asset."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from xing.schemas.brief import ArticleDraftCreate
from xing.schemas.conversation import TaskRef
from xing.schemas.task import TaskCreate
from xing.services import task_service


async def enqueue_article_draft(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ArticleDraftCreate,
) -> TaskRef:
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type="write_article_draft",
            priority=10,
            input={
                "user_id": str(user_id),
                "brief_asset_id": str(payload.brief_asset_id),
                "instruction": payload.instruction,
                "target_chars": payload.target_chars,
            },
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


__all__ = ["enqueue_article_draft"]
