"""浏览器设备、平台账号和发布任务接口。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query, Response

from xing.api.deps import ContentApprove, ContentPublish, WorkspaceDb
from xing.models.browser import PublishJob
from xing.schemas.browser_publishing import (
    BrowserDeviceOut,
    CollectionJobCreateIn,
    CollectionJobOut,
    CollectionJobUpdateIn,
    PairingCodeCreateIn,
    PairingCodeOut,
    PlatformAccountCreateIn,
    PlatformAccountOut,
    PublishAttemptOut,
    PublishJobCreateIn,
    PublishJobDetailOut,
    PublishJobMarkPublishedIn,
    PublishJobMarkPublishedOut,
    PublishJobOut,
    PublishJobUpdateIn,
)
from xing.services import browser_device_service, publish_collection_service, publish_job_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["publishing"])


def _publish_job_out(job: PublishJob, *, omit_html: bool = False) -> PublishJobOut:
    out = PublishJobOut.model_validate(job)
    if not omit_html or "html" not in out.payload:
        return out
    return out.model_copy(
        update={"payload": {key: value for key, value in out.payload.items() if key != "html"}}
    )


@router.get("/browser-devices", response_model=list[BrowserDeviceOut], summary="浏览器设备列表")
async def list_browser_devices(workspace_id: UUID, session: WorkspaceDb) -> list[BrowserDeviceOut]:
    rows = await browser_device_service.list_browser_devices(session, workspace_id)
    return [BrowserDeviceOut.model_validate(row) for row in rows]


@router.post(
    "/browser-devices/pairing-codes",
    response_model=PairingCodeOut,
    status_code=201,
    summary="生成本地 Worker 配对码",
)
async def create_pairing_code(
    workspace_id: UUID,
    payload: PairingCodeCreateIn,
    session: WorkspaceDb,
    ctx: ContentPublish,
) -> PairingCodeOut:
    return await browser_device_service.create_pairing_code(
        session, workspace_id=workspace_id, user_id=ctx.user_id, payload=payload
    )


@router.post(
    "/browser-devices/{device_id}/revoke",
    response_model=BrowserDeviceOut,
    summary="撤销浏览器设备令牌",
)
async def revoke_browser_device(
    workspace_id: UUID,
    device_id: UUID,
    session: WorkspaceDb,
    _: ContentPublish,
) -> BrowserDeviceOut:
    row = await browser_device_service.revoke_browser_device(
        session, workspace_id=workspace_id, device_id=device_id
    )
    return BrowserDeviceOut.model_validate(row)


@router.get("/platform-accounts", response_model=list[PlatformAccountOut], summary="平台账号列表")
async def list_platform_accounts(
    workspace_id: UUID, session: WorkspaceDb
) -> list[PlatformAccountOut]:
    rows = await browser_device_service.list_platform_accounts(session, workspace_id)
    return [PlatformAccountOut.model_validate(row) for row in rows]


@router.post(
    "/platform-accounts",
    response_model=PlatformAccountOut,
    status_code=201,
    summary="绑定平台账号 Profile",
)
async def create_platform_account(
    workspace_id: UUID,
    payload: PlatformAccountCreateIn,
    session: WorkspaceDb,
    _: ContentPublish,
) -> PlatformAccountOut:
    row = await browser_device_service.create_platform_account(
        session, workspace_id=workspace_id, payload=payload
    )
    return PlatformAccountOut.model_validate(row)


@router.post(
    "/contents/{content_id}/publish-jobs",
    response_model=PublishJobOut,
    status_code=201,
    summary="创建发布准备任务",
)
async def create_publish_job(
    workspace_id: UUID,
    content_id: UUID,
    payload: PublishJobCreateIn,
    response: Response,
    session: WorkspaceDb,
    ctx: ContentPublish,
) -> PublishJobOut:
    job, created = await publish_job_service.create_publish_job(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        user_id=ctx.user_id,
        payload=payload,
    )
    if not created:
        response.status_code = 200
    return PublishJobOut.model_validate(job)


@router.get("/publish-jobs", response_model=list[PublishJobOut], summary="发布任务列表")
async def list_publish_jobs(
    workspace_id: UUID,
    session: WorkspaceDb,
    content_id: UUID | None = None,
    state: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[PublishJobOut]:
    rows = await publish_job_service.list_publish_jobs(
        session, workspace_id=workspace_id, content_id=content_id, state=state, limit=limit
    )
    # 列表不返回内嵌图片的整份 HTML 快照，避免几十条任务把响应撑到几十 MB；
    # Worker 领取任务时仍从 claim 接口拿到完整 payload。
    return [_publish_job_out(row, omit_html=True) for row in rows]


@router.post(
    "/collection-jobs",
    response_model=CollectionJobOut,
    status_code=201,
    summary="手动创建指标采样任务",
)
async def create_collection_job(
    workspace_id: UUID,
    payload: CollectionJobCreateIn,
    session: WorkspaceDb,
    _: ContentPublish,
) -> CollectionJobOut:
    row = await publish_collection_service.create_collection_job(
        session, workspace_id=workspace_id, payload=payload
    )
    return CollectionJobOut.model_validate(row)


@router.get(
    "/collection-jobs",
    response_model=list[CollectionJobOut],
    summary="采样任务列表",
)
async def list_collection_jobs(
    workspace_id: UUID,
    session: WorkspaceDb,
    publication_id: UUID | None = None,
    publish_job_id: UUID | None = None,
    state: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[CollectionJobOut]:
    rows = await publish_collection_service.list_collection_jobs(
        session,
        workspace_id=workspace_id,
        publication_id=publication_id,
        publish_job_id=publish_job_id,
        state=state,
        limit=limit,
    )
    return [CollectionJobOut.model_validate(row) for row in rows]


@router.get(
    "/collection-jobs/{collection_id}",
    response_model=CollectionJobOut,
    summary="采样任务详情",
)
async def get_collection_job(
    workspace_id: UUID, collection_id: UUID, session: WorkspaceDb
) -> CollectionJobOut:
    row = await publish_collection_service.get_collection_job(
        session, workspace_id=workspace_id, collection_id=collection_id
    )
    return CollectionJobOut.model_validate(row)


@router.patch(
    "/collection-jobs/{collection_id}",
    response_model=CollectionJobOut,
    summary="修改采样计划或取消采样",
)
async def update_collection_job(
    workspace_id: UUID,
    collection_id: UUID,
    payload: CollectionJobUpdateIn,
    session: WorkspaceDb,
    _: ContentPublish,
) -> CollectionJobOut:
    row = await publish_collection_service.update_collection_job(
        session,
        workspace_id=workspace_id,
        collection_id=collection_id,
        payload=payload,
    )
    return CollectionJobOut.model_validate(row)


@router.delete(
    "/collection-jobs/{collection_id}",
    status_code=204,
    summary="删除非执行中的采样任务",
)
async def delete_collection_job(
    workspace_id: UUID,
    collection_id: UUID,
    session: WorkspaceDb,
    _: ContentPublish,
) -> None:
    await publish_collection_service.delete_collection_job(
        session, workspace_id=workspace_id, collection_id=collection_id
    )


@router.get(
    "/publish-jobs/{job_id}/collections",
    response_model=list[CollectionJobOut],
    summary="发布任务的指标采样计划与结果",
)
async def list_publish_job_collections(
    workspace_id: UUID, job_id: UUID, session: WorkspaceDb
) -> list[CollectionJobOut]:
    rows = await publish_collection_service.list_collection_jobs_for_job(
        session, workspace_id=workspace_id, job_id=job_id
    )
    return [CollectionJobOut.model_validate(row) for row in rows]


@router.get(
    "/publish-jobs/{job_id}", response_model=PublishJobDetailOut, summary="发布任务详情与执行尝试"
)
async def get_publish_job(
    workspace_id: UUID, job_id: UUID, session: WorkspaceDb
) -> PublishJobDetailOut:
    job, attempts = await publish_job_service.get_publish_job_detail(
        session, workspace_id=workspace_id, job_id=job_id
    )
    base = _publish_job_out(job, omit_html=True).model_dump()
    return PublishJobDetailOut(
        **base, attempts=[PublishAttemptOut.model_validate(attempt) for attempt in attempts]
    )


@router.post(
    "/publish-jobs/{job_id}/approve", response_model=PublishJobOut, summary="审批发布任务内容"
)
async def approve_publish_job(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
    ctx: ContentApprove,
) -> PublishJobOut:
    job = await publish_job_service.approve_publish_job(
        session, workspace_id=workspace_id, job_id=job_id, user_id=ctx.user_id
    )
    return PublishJobOut.model_validate(job)


@router.post(
    "/publish-jobs/{job_id}/mark-published",
    response_model=PublishJobMarkPublishedOut,
    summary="人工确认已发布并安排指标采样",
)
async def mark_publish_job_published(
    workspace_id: UUID,
    job_id: UUID,
    payload: PublishJobMarkPublishedIn,
    session: WorkspaceDb,
    _: ContentPublish,
) -> PublishJobMarkPublishedOut:
    job, publication, scheduled = await publish_collection_service.mark_publish_job_published(
        session, workspace_id=workspace_id, job_id=job_id, payload=payload
    )
    return PublishJobMarkPublishedOut(
        job=PublishJobOut.model_validate(job),
        publication_id=publication.id,
        scheduled_collections=scheduled,
    )


@router.post(
    "/publish-jobs/{job_id}/enqueue", response_model=PublishJobOut, summary="将发布任务加入本机队列"
)
async def enqueue_publish_job(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
    _: ContentPublish,
) -> PublishJobOut:
    job = await publish_job_service.enqueue_publish_job(
        session, workspace_id=workspace_id, job_id=job_id
    )
    return PublishJobOut.model_validate(job)


@router.patch(
    "/publish-jobs/{job_id}",
    response_model=PublishJobOut,
    summary="修改待审核发布任务",
)
async def update_publish_job(
    workspace_id: UUID,
    job_id: UUID,
    payload: PublishJobUpdateIn,
    session: WorkspaceDb,
    _: ContentPublish,
) -> PublishJobOut:
    job = await publish_job_service.update_publish_job(
        session, workspace_id=workspace_id, job_id=job_id, payload=payload
    )
    return PublishJobOut.model_validate(job)


@router.delete(
    "/publish-jobs/{job_id}",
    status_code=204,
    summary="删除待审核或已结束的发布任务",
)
async def delete_publish_job(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
    _: ContentPublish,
) -> None:
    await publish_job_service.delete_publish_job(session, workspace_id=workspace_id, job_id=job_id)


@router.post(
    "/publish-jobs/{job_id}/requeue-review",
    response_model=PublishJobOut,
    summary="人工确认后重新执行待检查任务",
)
async def requeue_publish_job_after_review(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
    _: ContentPublish,
) -> PublishJobOut:
    job = await publish_job_service.requeue_publish_job_after_review(
        session, workspace_id=workspace_id, job_id=job_id
    )
    return PublishJobOut.model_validate(job)


@router.post("/publish-jobs/{job_id}/cancel", response_model=PublishJobOut, summary="取消发布任务")
async def cancel_publish_job(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
    _: ContentPublish,
) -> PublishJobOut:
    job = await publish_job_service.cancel_publish_job(
        session, workspace_id=workspace_id, job_id=job_id
    )
    return PublishJobOut.model_validate(job)


__all__ = ["router"]
