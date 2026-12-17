"""Enqueue one-asset incremental reindexing."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from xing.schemas.conversation import TaskRef
from xing.schemas.task import TaskCreate
from xing.services import acl_service, asset_service, task_service


async def enqueue_reindex(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    version: int | None = None,
    check_acl: bool = True,
) -> TaskRef:
    await asset_service.get_asset(session, workspace_id=workspace_id, content_id=content_id)
    if check_acl:
        acl_service.require(
            await acl_service.can_write_content(session, content_id),
            action="重索引",
            resource="资产",
        )
    dedup_key = None
    if version is not None:
        # 自动重索引按「资产 + 版本」幂等；失败的版本再次触发时用 retry-aware key
        # 换一个后缀，避免 create_task 的 dedup 撞到一条已经 FAILED 的任务。
        base = f"reindex_content:{content_id}:v{version}"
        dedup_key = await task_service.retry_aware_key(
            session, workspace_id=workspace_id, base=base
        )
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type="reindex_content",
            priority=5,
            input={"content_id": str(content_id)},
            # 手动重索引不传 version，每次都新建；自动重索引按版本幂等。
            dedup_key=dedup_key,
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


__all__ = ["enqueue_reindex"]
