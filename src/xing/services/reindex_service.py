"""Enqueue one-asset incremental reindexing."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from xing.schemas.conversation import TaskRef
from xing.schemas.task import TaskCreate
from xing.services import asset_service, task_service


async def enqueue_reindex(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> TaskRef:
    await asset_service.get_asset(session, workspace_id=workspace_id, content_id=content_id)
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type="reindex_content",
            priority=5,
            input={"content_id": str(content_id)},
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


__all__ = ["enqueue_reindex"]
