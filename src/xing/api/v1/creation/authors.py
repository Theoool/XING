"""作者追踪接口：作者 CRUD、立即同步、作品列表与指标快照。"""

from __future__ import annotations

import logging
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.api.deps import ContentWrite, KnowledgeWrite, WorkspaceDb
from xing.core.errors import ApiError
from xing.models.author import AuthorSyncReason, AuthorWork, AuthorWorkSnapshot
from xing.schemas.author import (
    AuthorChaseOut,
    AuthorCreateIn,
    AuthorDetailOut,
    AuthorOut,
    AuthorSyncQueuedOut,
    AuthorUpdateIn,
    AuthorWorkBodyFetchOut,
    AuthorWorkBodyOut,
    AuthorWorkOut,
    AuthorWorkSnapshotOut,
    AuthorWorksPageOut,
)
from xing.schemas.comment import AuthorCommentSyncOut, WorkCommentOut
from xing.schemas.comment_questions import CommentQuestionExtractionOut
from xing.schemas.knowledge import AssetOut
from xing.services import (
    author_body_service,
    author_service,
    comment_question_service,
    comment_service,
    knowledge_service,
    viral_service,
)
from xing.storage import get_storage

log = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}/authors", tags=["authors"])


@router.post("", response_model=AuthorOut, status_code=201, summary="添加追踪作者")
async def create_author(
    workspace_id: UUID,
    payload: AuthorCreateIn,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> AuthorOut:
    """粘作者主页链接（或平台 author id）；有可用 platform account 时会立刻排一次同步。"""
    author = await author_service.create_tracked_author(
        session, workspace_id=workspace_id, user_id=ctx.user_id, payload=payload
    )
    return AuthorOut.model_validate(author)


@router.get("", response_model=list[AuthorOut], summary="追踪作者列表")
async def list_authors(workspace_id: UUID, session: WorkspaceDb) -> list[AuthorOut]:
    rows = await author_service.list_tracked_authors(session, workspace_id)
    return [AuthorOut.model_validate(row) for row in rows]


@router.get("/{author_id}", response_model=AuthorDetailOut, summary="追踪作者详情")
async def get_author(
    workspace_id: UUID, author_id: UUID, session: WorkspaceDb
) -> AuthorDetailOut:
    author = await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    return AuthorDetailOut.model_validate(author)


@router.patch("/{author_id}", response_model=AuthorOut, summary="更新追踪作者")
async def update_author(
    workspace_id: UUID,
    author_id: UUID,
    payload: AuthorUpdateIn,
    session: WorkspaceDb,
    _: ContentWrite,
) -> AuthorOut:
    """改同步间隔 / 开关自动追爆款 / 暂停或恢复（status = PAUSED | ACTIVE）。"""
    author = await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    updated = await author_service.update_tracked_author(session, author=author, payload=payload)
    return AuthorOut.model_validate(updated)


@router.delete("/{author_id}", status_code=204, summary="停止追踪作者")
async def delete_author(
    workspace_id: UUID,
    author_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> None:
    author = await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    await author_service.delete_tracked_author(session, author=author)


@router.post(
    "/{author_id}/sync",
    response_model=AuthorSyncQueuedOut,
    status_code=202,
    summary="立即同步该作者",
)
async def sync_author(
    workspace_id: UUID,
    author_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> AuthorSyncQueuedOut:
    """手动排一次同步（经 browser-worker 领取）。

    已有进行中的任务、或 workspace 还没有绑定对应平台的账号 → 409。
    """
    author = await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    job = await author_service.enqueue_author_sync(
        session, author=author, reason=AuthorSyncReason.MANUAL, page_limit=1
    )
    if job is None:
        raise ApiError(
            409,
            "AUTHOR_SYNC_NOT_QUEUED",
            "已有进行中的同步任务，或还没有绑定对应的平台账号",
        )
    return AuthorSyncQueuedOut(job_id=job.id)


@router.post(
    "/{author_id}/comments/extract-questions",
    response_model=CommentQuestionExtractionOut,
    summary="从评论里抽受众问题并记入选题账本",
    description=(
        "规则预筛（问号 / 疑问词 / 求教词）→ LLM 合并同义问法 → 写入 audience_questions"
        "（source=COMMENT，同一问题再被问只累加 frequency）。可用 work_id 只看某条作品的评论。"
    ),
)
async def extract_comment_questions(
    workspace_id: UUID,
    author_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
    work_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> CommentQuestionExtractionOut:
    await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    return await comment_question_service.extract_questions_from_comments(
        session,
        workspace_id=workspace_id,
        author_id=author_id,
        work_id=work_id,
        limit=limit,
    )


@router.post(
    "/{author_id}/comments/sync",
    response_model=AuthorCommentSyncOut,
    status_code=202,
    summary="打开该账号的评论采集并给最近作品排队",
    description=(
        "把 collect_comments 置为 true，并给该作者最近 limit 条作品各排一个评论采集任务"
        "（经 browser-worker 领取）。平台不支持评论采集时 422。"
    ),
)
async def sync_author_comments(
    workspace_id: UUID,
    author_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
    limit: int = Query(default=5, ge=1, le=20),
) -> AuthorCommentSyncOut:
    return await comment_service.enqueue_author_comment_sync(
        session, workspace_id=workspace_id, author_id=author_id, limit=limit
    )


@router.get(
    "/{author_id}/comments",
    response_model=list[WorkCommentOut],
    summary="该账号下已采集的评论",
    description="按赞数倒序；可用 work_id 只看某条作品的评论。",
)
async def list_author_comments(
    workspace_id: UUID,
    author_id: UUID,
    session: WorkspaceDb,
    work_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[WorkCommentOut]:
    await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    return await comment_service.list_comments(
        session,
        workspace_id=workspace_id,
        author_id=author_id,
        work_id=work_id,
        limit=limit,
    )


async def _latest_stats(
    session: AsyncSession, work_ids: list[UUID]
) -> dict[UUID, dict[str, object]]:
    """每个作品最近一条快照（group-by 子查询，避免 DISTINCT ON 的方言依赖）。"""
    if not work_ids:
        return {}
    latest = (
        select(
            AuthorWorkSnapshot.work_id.label("work_id"),
            func.max(AuthorWorkSnapshot.captured_at).label("captured_at"),
        )
        .where(AuthorWorkSnapshot.work_id.in_(work_ids))
        .group_by(AuthorWorkSnapshot.work_id)
        .subquery()
    )
    stmt = select(AuthorWorkSnapshot).join(
        latest,
        (AuthorWorkSnapshot.work_id == latest.c.work_id)
        & (AuthorWorkSnapshot.captured_at == latest.c.captured_at),
    )
    rows = (await session.execute(stmt)).scalars()
    return {row.work_id: dict(row.stats) for row in rows}


async def _work_out(work: AuthorWork, stats: dict[str, object]) -> AuthorWorkOut:
    out = AuthorWorkOut.model_validate(work)
    out.latest_stats = stats
    if work.cover_key:
        try:
            out.cover_url = await get_storage().presign_get(work.cover_key, ttl=3600)
        except Exception:  # noqa: BLE001 - 预签名失败不阻断列表
            log.warning(
                "author_works.presign_failed",
                extra={"work_id": str(work.id)},
            )
    return out


@router.get("/{author_id}/works", response_model=AuthorWorksPageOut, summary="作者作品列表")
async def list_author_works(
    workspace_id: UUID,
    author_id: UUID,
    session: WorkspaceDb,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
) -> AuthorWorksPageOut:
    await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    rows, next_cursor = await author_service.list_author_works(
        session, author_id=author_id, limit=limit, cursor=cursor
    )
    stats = await _latest_stats(session, [row.id for row in rows])
    items = [await _work_out(row, stats.get(row.id, {})) for row in rows]
    return AuthorWorksPageOut(items=items, next_cursor=next_cursor)


@router.get(
    "/{author_id}/works/{work_id}/snapshots",
    response_model=list[AuthorWorkSnapshotOut],
    summary="作品指标快照",
)
async def list_work_snapshots(
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID,
    session: WorkspaceDb,
) -> list[AuthorWorkSnapshotOut]:
    await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    work = await session.scalar(
        select(AuthorWork.id).where(
            AuthorWork.id == work_id, AuthorWork.author_id == author_id
        )
    )
    if work is None:
        raise ApiError(404, "AUTHOR_WORK_NOT_FOUND", "作品不存在")
    rows = await author_service.list_work_snapshots(session, work_id=work_id)
    return [AuthorWorkSnapshotOut.model_validate(row) for row in rows]


@router.post(
    "/{author_id}/works/{work_id}/chase",
    response_model=AuthorChaseOut,
    status_code=202,
    summary="用这条作品追爆款",
)
async def chase_author_work(
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> AuthorChaseOut:
    """把作者作品接进「一键追爆款」：VIDEO 走 下载→字幕→结构→分析，TEXT 直接分析。"""
    author = await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    work = await session.scalar(
        select(AuthorWork).where(AuthorWork.id == work_id, AuthorWork.author_id == author_id)
    )
    if work is None:
        raise ApiError(404, "AUTHOR_WORK_NOT_FOUND", "作品不存在")
    stats = (await _latest_stats(session, [work.id])).get(work.id, {})
    report, task_id = await viral_service.create_report_from_author_work(
        session,
        workspace_id=workspace_id,
        user_id=ctx.user_id,
        author=author,
        work=work,
        stats=stats,
    )
    return AuthorChaseOut(report_id=report.id, task_id=task_id)


def _work_body_out(work: AuthorWork) -> AuthorWorkBodyOut:
    return AuthorWorkBodyOut(
        work_id=work.id,
        platform=cast(Any, work.platform),
        media_kind=cast(Any, work.media_kind),
        url=work.url,
        title=work.title or "",
        body_kind=work.body_kind,
        body_source=work.body_source,
        body_text=work.body_text,
        body_chars=work.body_chars,
        body_fetched_at=work.body_fetched_at,
        body_error=work.body_error,
    )


@router.get(
    "/{author_id}/works/{work_id}/body",
    response_model=AuthorWorkBodyOut,
    summary="作品正文",
    description="公众号文章正文（#js_content）/ 抖音图文 desc / 抖音口播稿；没有就是空。",
)
async def get_author_work_body(
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID,
    session: WorkspaceDb,
) -> AuthorWorkBodyOut:
    await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    work = await session.scalar(
        select(AuthorWork).where(
            AuthorWork.id == work_id,
            AuthorWork.author_id == author_id,
            AuthorWork.workspace_id == workspace_id,
        )
    )
    if work is None:
        raise ApiError(404, "AUTHOR_WORK_NOT_FOUND", "作品不存在")
    return _work_body_out(work)


@router.post(
    "/{author_id}/works/{work_id}/body/fetch",
    response_model=AuthorWorkBodyFetchOut,
    summary="抓取作品正文（公众号文章正文 / 抖音口播稿）",
    description=(
        "按作品类型派发：wechat_mp 的 article → 排 fetch_author_body 抓文章正文；"
        "douyin 的 video → 排 transcribe_author_work 转写口播稿（幂等）。"
        "已有正文或平台不适用时 queued=false。"
    ),
)
async def fetch_author_work_body(
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> AuthorWorkBodyFetchOut:
    await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    work = await session.scalar(
        select(AuthorWork).where(
            AuthorWork.id == work_id,
            AuthorWork.author_id == author_id,
            AuthorWork.workspace_id == workspace_id,
        )
    )
    if work is None:
        raise ApiError(404, "AUTHOR_WORK_NOT_FOUND", "作品不存在")
    task_id = await author_body_service.enqueue_work_body(
        session, work=work, created_by=ctx.user_id
    )
    return AuthorWorkBodyFetchOut(queued=task_id is not None, task_id=task_id)


@router.post(
    "/{author_id}/works/{work_id}/body/to-knowledge",
    response_model=AssetOut,
    status_code=201,
    summary="把作品正文存入知识库",
    description=(
        "把公众号正文 / 抖音口播稿 / 图文 desc 存成知识资产（text/markdown，sha256 去重），"
        "与上传文件走同一条解析链路 —— 解析完成后可被知识库检索，也可挂到选题上。"
    ),
)
async def save_work_body_to_knowledge(
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID,
    session: WorkspaceDb,
    _: KnowledgeWrite,
) -> AssetOut:
    await author_service.get_tracked_author(
        session, workspace_id=workspace_id, author_id=author_id
    )
    work = await session.scalar(
        select(AuthorWork).where(
            AuthorWork.id == work_id,
            AuthorWork.author_id == author_id,
            AuthorWork.workspace_id == workspace_id,
        )
    )
    if work is None:
        raise ApiError(404, "AUTHOR_WORK_NOT_FOUND", "作品不存在")
    body = (work.body_text or "").strip()
    if not body:
        raise ApiError(
            422, "AUTHOR_WORK_BODY_EMPTY", "这条作品还没有正文（先抓正文，或转写口播稿）"
        )
    base = (work.title or work.platform_work_id or "author-work").strip()[:80]
    return await knowledge_service.import_text(
        session, workspace_id=workspace_id, filename=f"{base}.md", text=body
    )


__all__ = ["router"]
