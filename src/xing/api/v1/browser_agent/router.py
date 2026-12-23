"""本地 Browser Worker 协议：配对、心跳、领取与完成。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import BrowserAgentCtx, BrowserAgentDb
from xing.schemas.browser_author_sync import (
    AuthorSyncCompleteIn,
    AuthorSyncCompleteOut,
    AuthorSyncHeartbeatIn,
    AuthorSyncHeartbeatOut,
    ClaimedAuthorSyncJobOut,
)
from xing.schemas.browser_publishing import (
    BrowserAgentHeartbeatIn,
    BrowserAgentHeartbeatOut,
    BrowserAgentPairIn,
    BrowserAgentPairOut,
    ClaimedCollectionJobOut,
    ClaimedPublishJobOut,
    CollectionCompleteIn,
    CollectionCompleteOut,
    CollectionHeartbeatIn,
    CollectionHeartbeatOut,
    PublishJobCompleteIn,
    PublishJobCompleteOut,
    PublishJobHeartbeatIn,
    PublishJobHeartbeatOut,
)
from xing.schemas.comment import (
    ClaimedCommentSyncJobOut,
    CommentSyncCompleteIn,
    CommentSyncCompleteOut,
    CommentSyncHeartbeatIn,
    CommentSyncHeartbeatOut,
)
from xing.services import (
    author_service,
    browser_device_service,
    comment_service,
    publish_collection_service,
    publish_job_service,
)

router = APIRouter(prefix="/browser-agent", tags=["browser-agent"])


@router.post("/pair", response_model=BrowserAgentPairOut, summary="兑换一次性配对码")
async def pair(payload: BrowserAgentPairIn) -> BrowserAgentPairOut:
    return await browser_device_service.exchange_pairing_code(payload)


@router.post("/heartbeat", response_model=BrowserAgentHeartbeatOut, summary="设备心跳")
async def heartbeat(
    payload: BrowserAgentHeartbeatIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> BrowserAgentHeartbeatOut:
    now = await browser_device_service.heartbeat_device(session, device, payload)
    return BrowserAgentHeartbeatOut(device_id=device.device_id, server_time=now)


@router.post(
    "/jobs/claim",
    response_model=ClaimedPublishJobOut | None,
    summary="领取一个发布准备任务",
)
async def claim_job(
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> ClaimedPublishJobOut | None:
    return await publish_job_service.claim_next_publish_job(session, device)


@router.post(
    "/author-sync/claim",
    response_model=ClaimedAuthorSyncJobOut | None,
    summary="领取一个到期的作者同步任务",
)
async def claim_author_sync(
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> ClaimedAuthorSyncJobOut | None:
    return await author_service.claim_next_author_sync(session, device)


@router.post(
    "/author-sync/{job_id}/heartbeat",
    response_model=AuthorSyncHeartbeatOut,
    summary="续租作者同步任务",
)
async def heartbeat_author_sync(
    job_id: UUID,
    payload: AuthorSyncHeartbeatIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> AuthorSyncHeartbeatOut:
    expires_at = await author_service.heartbeat_author_sync(
        session, device, job_id=job_id, payload=payload
    )
    return AuthorSyncHeartbeatOut(lease_expires_at=expires_at)


@router.post(
    "/author-sync/{job_id}/complete",
    response_model=AuthorSyncCompleteOut,
    summary="提交作者同步结果或失败",
)
async def complete_author_sync(
    job_id: UUID,
    payload: AuthorSyncCompleteIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> AuthorSyncCompleteOut:
    row = await author_service.complete_author_sync(
        session, device, job_id=job_id, payload=payload
    )
    return AuthorSyncCompleteOut(
        job_id=row.id, state=row.state, attempt_count=row.attempt_count
    )


@router.post(
    "/comment-sync/claim",
    response_model=ClaimedCommentSyncJobOut | None,
    summary="领取一个评论采集任务",
)
async def claim_comment_sync(
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> ClaimedCommentSyncJobOut | None:
    return await comment_service.claim_next_comment_sync(session, device)


@router.post(
    "/comment-sync/{job_id}/heartbeat",
    response_model=CommentSyncHeartbeatOut,
    summary="续租评论采集任务",
)
async def heartbeat_comment_sync(
    job_id: UUID,
    payload: CommentSyncHeartbeatIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> CommentSyncHeartbeatOut:
    expires_at = await comment_service.heartbeat_comment_sync(
        session, device, job_id=job_id, payload=payload
    )
    return CommentSyncHeartbeatOut(lease_expires_at=expires_at)


@router.post(
    "/comment-sync/{job_id}/complete",
    response_model=CommentSyncCompleteOut,
    summary="提交评论采集结果或失败",
)
async def complete_comment_sync(
    job_id: UUID,
    payload: CommentSyncCompleteIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> CommentSyncCompleteOut:
    row = await comment_service.complete_comment_sync(
        session, device, job_id=job_id, payload=payload
    )
    return CommentSyncCompleteOut(
        job_id=row.id, state=row.state, attempt_count=row.attempt_count
    )


@router.post(
    "/collections/claim",
    response_model=ClaimedCollectionJobOut | None,
    summary="领取到期的发布后采样任务",
)
async def claim_collection(
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> ClaimedCollectionJobOut | None:
    return await publish_collection_service.claim_next_collection(session, device)


@router.post(
    "/collections/{collection_id}/heartbeat",
    response_model=CollectionHeartbeatOut,
    summary="续租采样任务",
)
async def heartbeat_collection(
    collection_id: UUID,
    payload: CollectionHeartbeatIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> CollectionHeartbeatOut:
    expires_at = await publish_collection_service.heartbeat_collection(
        session, device, collection_id=collection_id, payload=payload
    )
    return CollectionHeartbeatOut(lease_expires_at=expires_at)


@router.post(
    "/collections/{collection_id}/complete",
    response_model=CollectionCompleteOut,
    summary="提交采样结果或失败",
)
async def complete_collection(
    collection_id: UUID,
    payload: CollectionCompleteIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> CollectionCompleteOut:
    row, state = await publish_collection_service.complete_collection(
        session, device, collection_id=collection_id, payload=payload
    )
    return CollectionCompleteOut(
        collection_job_id=row.id, state=state, attempt_count=row.attempt_count
    )


@router.post(
    "/jobs/{job_id}/heartbeat",
    response_model=PublishJobHeartbeatOut,
    summary="续租发布任务",
)
async def heartbeat_job(
    job_id: UUID,
    payload: PublishJobHeartbeatIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> PublishJobHeartbeatOut:
    expires_at = await publish_job_service.heartbeat_publish_job(
        session, device, job_id=job_id, payload=payload
    )
    return PublishJobHeartbeatOut(lease_expires_at=expires_at)


@router.post(
    "/jobs/{job_id}/complete",
    response_model=PublishJobCompleteOut,
    summary="提交发布准备结果",
)
async def complete_job(
    job_id: UUID,
    payload: PublishJobCompleteIn,
    device: BrowserAgentCtx,
    session: BrowserAgentDb,
) -> PublishJobCompleteOut:
    job, outcome = await publish_job_service.complete_publish_job(
        session, device, job_id=job_id, payload=payload
    )
    return PublishJobCompleteOut(job_id=job.id, state=job.state, outcome=outcome)


__all__ = ["router"]
