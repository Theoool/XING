"""原子提取的排产入口。

只做「把任务放进队列」：抽取本身在 ``knowledge/extractor.py`` 的 worker 里。
放两处不是分层洁癖 —— 请求侧要校验内容与版本、算幂等键；worker 侧要调模型、
写库。把这两件事塞进同一个函数，就必然有人在请求里等待模型。
"""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content, ContentVersion
from xing.schemas.conversation import TaskRef
from xing.schemas.task import TaskCreate
from xing.services import task_service

#: 用户点了按钮才跑，且要等结果，所以插队到内容流水线之前。
#: 口径与知识库解析一致（``knowledge_service._PARSE_PRIORITY``）。
_PRIORITY = 10

TASK_TYPE = "extract_atoms"


async def enqueue_extraction(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID, force: bool = False
) -> TaskRef:
    """为当前版本排一次提取。

    幂等键钉在「内容 + 版本」上：同一版重复点只返回既有任务；改稿后版本号变化，
    自然就是新的一次提取。失败或取消后再点会换一个键（``retry_aware_key``），
    否则失败的那条会把后来的请求永久吃掉。

    ``force`` 是唯一的逃生口：同版本已经抽过但结果不能用（模型抽歪了）时，
    不强制改稿就没法再抽。它给键加一个随机后缀，代价是可能立刻再花一次钱，
    所以只由用户显式请求触发。
    """
    content = (
        await session.execute(
            select(Content).where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")

    version = content.current_version_number
    has_body = await session.scalar(
        select(ContentVersion.id).where(
            ContentVersion.content_id == content_id,
            ContentVersion.workspace_id == workspace_id,
            ContentVersion.version_number == version,
        )
    )
    if has_body is None:
        # 只有标题、没有正文的内容，排了也只会 FAILED(CONTENT_EMPTY)。
        # 在请求侧就拦下来，用户能立刻知道该做什么。
        raise ApiError(409, "CONTENT_HAS_NO_BODY", "这篇内容还没有正文，先写点什么再提取")

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type=TASK_TYPE,
            priority=_PRIORITY,
            input={"content_id": str(content_id), "version": version},
            dedup_key=await task_service.retry_aware_key(
                session,
                workspace_id=workspace_id,
                base=f"atoms:{content_id}:v{version}"
                + (f":f{uuid4().hex[:8]}" if force else ""),
            ),
            assigned_agent="atom_extractor",
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)
