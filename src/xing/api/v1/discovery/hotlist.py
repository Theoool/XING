"""热榜：公共数据的只读浏览 + 单条推进调研。

读接口不挂 workspace：热榜对所有租户相同。写接口只有「调研」，它把条目
提升进当前 workspace 的 ``external_events`` 并创建 ``expand_topics`` 任务 ——
这是热榜与私有管线之间唯一的、必须由人触发的连接点。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import CurrentUserId, PublicDb, TopicWrite, WorkspaceDb
from xing.hotlist import service
from xing.schemas.hotlist import (
    HotlistBoardOut,
    HotlistPlatformOut,
    HotlistResearchOut,
)

router = APIRouter(tags=["hotlist"])


@router.get("/hotlist/platforms", response_model=list[HotlistPlatformOut], summary="热榜平台列表")
async def list_platforms(session: PublicDb, _: CurrentUserId) -> list[HotlistPlatformOut]:
    return await service.list_platforms(session)


@router.get("/hotlist/items", response_model=HotlistBoardOut, summary="某个平台的当前榜单")
async def list_items(
    session: PublicDb,
    _: CurrentUserId,
    platform: Annotated[str, Query(min_length=1, max_length=50)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> HotlistBoardOut:
    return await service.get_board(session, platform=platform, limit=limit)


@router.post(
    "/workspaces/{workspace_id}/hotlist/{item_id}/research",
    response_model=HotlistResearchOut,
    summary="把热榜条目推进调研",
    description=(
        "幂等：同一条目重复点击会复用同一条外部事件与同一个调研任务。"
        "热榜条目会作为公共候选参与发现页线索计算；这个动作会把它写入当前 "
        "workspace 的 external_events。"
    ),
)
async def research_item(
    workspace_id: UUID,
    item_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> HotlistResearchOut:
    return await service.research_item(
        session, workspace_id=workspace_id, item_id=item_id, user_id=user_id
    )
