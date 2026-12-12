"""线索聚合接口：发现页读的是 cluster，不是逐条事件。"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import ContentWrite, EventWrite, WorkspaceDb
from xing.core.errors import ApiError
from xing.schemas.lead import LeadClusterDetail, LeadClusterOut
from xing.schemas.task import TaskCreate, TaskOut
from xing.services import lead_cluster_service, task_service

router = APIRouter(
    prefix="/workspaces/{workspace_id}/lead-clusters",
    tags=["lead-clusters"],
)


@router.get("", response_model=list[LeadClusterOut], summary="热点 / 匹配线索")
async def list_clusters(
    workspace_id: UUID,
    session: WorkspaceDb,
    kind: Annotated[Literal["hot", "match"], Query()] = "hot",
    #: None = 按 kind 取默认值：热点不筛（hot 是「外面在发生什么」），
    #: 匹配只给 STRONG。显式传 strong 才把热点里的 NONE 去掉。
    tier: Annotated[Literal["strong", "all"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[LeadClusterOut]:
    resolved = tier or ("all" if kind == "hot" else "strong")
    return await lead_cluster_service.list_clusters(
        session, workspace_id=workspace_id, limit=limit, kind=kind, tier=resolved
    )


@router.get("/{cluster_id}", response_model=LeadClusterDetail, summary="线索详情")
async def get_cluster(
    workspace_id: UUID, cluster_id: UUID, session: WorkspaceDb
) -> LeadClusterDetail:
    return await lead_cluster_service.get_cluster(
        session, workspace_id=workspace_id, cluster_id=cluster_id
    )


@router.post(
    "/{cluster_id}/research",
    response_model=TaskOut,
    status_code=201,
    summary="从线索发起调研",
)
async def research_cluster(
    workspace_id: UUID,
    cluster_id: UUID,
    session: WorkspaceDb,
    _event: EventWrite,
    _content: ContentWrite,
) -> TaskOut:
    detail = await lead_cluster_service.get_cluster(
        session, workspace_id=workspace_id, cluster_id=cluster_id
    )
    if detail.already_researched and detail.topic_id is not None:
        raise ApiError(409, "LEAD_ALREADY_RESEARCHED", "这条线索已经调研过")
    if detail.representative_event_id is None:
        raise ApiError(409, "LEAD_NO_EVENT", "这条线索缺少可调研的代表事件")
    payload = TaskCreate(
        task_type="expand_topics",
        priority=10,
        input={"seed_type": "event", "event_id": str(detail.representative_event_id)},
        assigned_agent="expander",
    )
    return await task_service.create_task(session, workspace_id=workspace_id, payload=payload)
