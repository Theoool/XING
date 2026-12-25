"""RSS 源管理与新闻源监控接口。

写操作需要 ``event:write``；读操作对所有 workspace 成员开放 —— 监控面板
不该因为角色是 VIEWER 就看不见「源挂了」。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from xing.api.deps import CurrentUserId, EventWrite, WorkspaceDb
from xing.rss import hot_sources
from xing.schemas.asset import AssetImportOut
from xing.schemas.common import Page
from xing.schemas.rss import (
    HotSourceHealthOut,
    HotSourcePresetOut,
    HotSourceProvisionOut,
    RssBatchIn,
    RssBatchOut,
    RssCollectDueOut,
    RssItemOut,
    RssItemPage,
    RssRunOut,
    RssSourceCreate,
    RssSourceOut,
    RssSourceUpdate,
    RssStatsOut,
)
from xing.schemas.task import TaskOut
from xing.services import rss_service

router = APIRouter(prefix="/workspaces/{workspace_id}/rss", tags=["rss"])


@router.get("/sources", response_model=list[RssSourceOut], summary="RSS 源列表")
async def list_sources(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    status: Annotated[str | None, Query(pattern="^(ACTIVE|PAUSED)$")] = None,
    state: Annotated[str | None, Query(pattern="^(ACTIVE|PAUSED|FAILING|INVALID)$")] = None,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> list[RssSourceOut]:
    return await rss_service.list_sources(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        status=status,
        state=state,
        query=q,
        limit=limit,
    )


@router.post(
    "/sources",
    response_model=RssSourceOut,
    status_code=201,
    summary="添加 RSS 源",
)
async def create_source(
    workspace_id: UUID,
    payload: RssSourceCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: EventWrite,
) -> RssSourceOut:
    return await rss_service.create_source(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.post(
    "/sources/batch",
    response_model=RssBatchOut,
    summary="批量处理 RSS 源",
)
async def batch_sources(
    workspace_id: UUID,
    payload: RssBatchIn,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: EventWrite,
) -> RssBatchOut:
    """批量暂停 / 恢复 / 删除 / 刷新。失效（自动暂停）源同样适用。"""
    return await rss_service.batch_sources(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get("/sources/{source_id}", response_model=RssSourceOut, summary="RSS 源详情")
async def get_source(workspace_id: UUID, source_id: UUID, session: WorkspaceDb) -> RssSourceOut:
    source = await rss_service.get_source(session, workspace_id=workspace_id, source_id=source_id)
    return RssSourceOut.model_validate(source, from_attributes=True)


@router.patch("/sources/{source_id}", response_model=RssSourceOut, summary="更新 RSS 源")
async def update_source(
    workspace_id: UUID,
    source_id: UUID,
    payload: RssSourceUpdate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: EventWrite,
) -> RssSourceOut:
    return await rss_service.update_source(
        session,
        workspace_id=workspace_id,
        source_id=source_id,
        user_id=user_id,
        payload=payload,
    )


@router.delete("/sources/{source_id}", status_code=204, summary="删除 RSS 源")
async def delete_source(
    workspace_id: UUID,
    source_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: EventWrite,
) -> Response:
    await rss_service.delete_source(
        session, workspace_id=workspace_id, source_id=source_id, user_id=user_id
    )
    return Response(status_code=204)


@router.post(
    "/sources/{source_id}/collect",
    response_model=TaskOut,
    status_code=202,
    summary="立即采集一个源（入队）",
)
async def collect_source(
    workspace_id: UUID,
    source_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: EventWrite,
) -> TaskOut:
    return await rss_service.enqueue_source(
        session,
        workspace_id=workspace_id,
        source_id=source_id,
        trigger="MANUAL",
        created_by=user_id,
    )


@router.post(
    "/collect-due",
    response_model=RssCollectDueOut,
    summary="把到期的源排入采集队列（外部 cron 也可调用）",
)
async def collect_due(
    workspace_id: UUID, session: WorkspaceDb, _perm: EventWrite
) -> RssCollectDueOut:
    return await rss_service.enqueue_due(
        session, workspace_id=workspace_id, limit=50, trigger_type="API"
    )


@router.get("/items", response_model=RssItemPage, summary="已采集的内容")
async def list_items(
    workspace_id: UUID,
    session: WorkspaceDb,
    source_id: UUID | None = None,
    q: str | None = None,
    only_unimported: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RssItemPage:
    """看采集到了什么。

    「订阅」若只能看到源列表和抓取成败，用户就没法判断这个源值不值得留。
    这个接口是订阅功能的阅读侧：按源筛选、按时间倒序、可只看未导入的。
    """
    rows, total = await rss_service.list_items(
        session,
        workspace_id=workspace_id,
        source_id=source_id,
        query=q,
        only_unimported=only_unimported,
        limit=limit,
        offset=offset,
    )
    return RssItemPage(items=[RssItemOut(**row) for row in rows], total=total)


@router.post(
    "/items/{item_id}/import",
    response_model=AssetImportOut,
    summary="把采集内容导入资产库",
)
async def import_item(
    workspace_id: UUID,
    item_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: EventWrite,
) -> AssetImportOut:
    return await rss_service.import_item(
        session, workspace_id=workspace_id, user_id=user_id, event_id=item_id
    )


@router.get("/runs", response_model=Page[RssRunOut], summary="采集运行记录")
async def list_runs(
    workspace_id: UUID,
    session: WorkspaceDb,
    source_id: UUID | None = None,
    status: Annotated[str | None, Query(pattern="^(RUNNING|SUCCEEDED|FAILED|SKIPPED)$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> Page[RssRunOut]:
    items, next_cursor = await rss_service.list_runs(
        session,
        workspace_id=workspace_id,
        source_id=source_id,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    return Page[RssRunOut](items=items, next_cursor=next_cursor)


@router.get(
    "/sources/{source_id}/runs",
    response_model=Page[RssRunOut],
    summary="单个源的采集运行记录",
)
async def list_source_runs(
    workspace_id: UUID,
    source_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> Page[RssRunOut]:
    await rss_service.get_source(session, workspace_id=workspace_id, source_id=source_id)
    items, next_cursor = await rss_service.list_runs(
        session,
        workspace_id=workspace_id,
        source_id=source_id,
        limit=limit,
        cursor=cursor,
    )
    return Page[RssRunOut](items=items, next_cursor=next_cursor)


@router.get("/stats", response_model=RssStatsOut, summary="新闻源监控摘要")
async def stats(workspace_id: UUID, session: WorkspaceDb) -> RssStatsOut:
    return await rss_service.stats(session, workspace_id=workspace_id)


@router.get(
    "/hot-sources",
    response_model=HotSourceHealthOut,
    summary="知乎 / 微博热榜源健康检查",
)
async def hot_source_health(workspace_id: UUID) -> HotSourceHealthOut:
    base = hot_sources.rsshub_base()
    presets = await hot_sources.hot_source_health()
    return HotSourceHealthOut(
        configured=bool(base),
        base=base,
        presets=[HotSourcePresetOut.model_validate(item) for item in presets],
    )


@router.post(
    "/hot-sources/provision",
    response_model=HotSourceProvisionOut,
    status_code=201,
    summary="一键创建知乎 / 微博热榜源",
)
async def provision_hot_sources(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: EventWrite,
) -> HotSourceProvisionOut:
    result = await hot_sources.provision_hot_sources(
        session, workspace_id=workspace_id, user_id=user_id
    )
    return HotSourceProvisionOut(**result)
