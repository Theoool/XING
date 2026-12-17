"""Hot-topic ranking endpoint."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import WorkspaceDb
from xing.schemas.event import HotTopicOut
from xing.services import hot_topic_service

router = APIRouter(prefix="/workspaces/{workspace_id}/hot-topics", tags=["hot-topics"])


@router.get(
    "",
    response_model=list[HotTopicOut],
    summary="与资产匹配的热点",
    deprecated=True,
    description=(
        "已废弃（旧口径读模型）：按与资产交集排序的热点候选；"
        "线索统一从 `GET /workspaces/{workspace_id}/leads` 读取。"
    ),
)
async def list_hot_topics(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[HotTopicOut]:
    return await hot_topic_service.list_hot_topics(
        session, workspace_id=workspace_id, limit=limit
    )
