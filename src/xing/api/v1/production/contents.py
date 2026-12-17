"""内容接口。

改正文用 POST /versions，不是 PATCH body：
每一次人工修改都是一个版本，将来可以用来反推稳定偏好。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import ContentApprove, ContentWrite, CurrentUserId, WorkspaceDb
from xing.core.errors import ApiError
from xing.schemas.content import (
    ApprovalOut,
    ContentCreate,
    ContentHumanize,
    ContentOut,
    ContentReview,
    ContentRevise,
    ContentVersionCreate,
    ContentVersionOut,
    TitleSelectIn,
)
from xing.schemas.conversation import TaskRef
from xing.services import atom_service, content_service

router = APIRouter(prefix="/workspaces/{workspace_id}/contents", tags=["contents"])


@router.post("", response_model=ContentOut, status_code=201, summary="创建内容")
async def create_content(
    workspace_id: UUID,
    payload: ContentCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> ContentOut:
    return await content_service.create_content(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get("", response_model=list[ContentOut], summary="内容列表")
async def list_contents(
    workspace_id: UUID,
    session: WorkspaceDb,
    status: str | None = None,
    topic_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[ContentOut]:
    return await content_service.list_contents(
        session,
        workspace_id=workspace_id,
        status=status,
        topic_id=topic_id,
        limit=limit,
    )


@router.get("/{content_id}", response_model=ContentOut, summary="内容详情（含当前版本）")
async def get_content(workspace_id: UUID, content_id: UUID, session: WorkspaceDb) -> ContentOut:
    return await content_service.get_content(
        session, workspace_id=workspace_id, content_id=content_id
    )


@router.get("/{content_id}/titles", summary="标题候选")
async def get_title_candidates(
    workspace_id: UUID,
    content_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
) -> dict:
    return await content_service.get_title_candidates(
        session, workspace_id=workspace_id, content_id=content_id
    )


@router.post("/{content_id}/titles/generate", summary="生成标题候选")
async def generate_title_candidates(
    workspace_id: UUID,
    content_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> dict:
    return await content_service.request_title_generation(
        session, workspace_id=workspace_id, content_id=content_id, user_id=user_id
    )


@router.post("/{content_id}/titles/select", response_model=ContentOut, summary="选择标题")
async def select_title(
    workspace_id: UUID,
    content_id: UUID,
    payload: TitleSelectIn,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> ContentOut:
    return await content_service.select_title(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        title=payload.title,
        user_id=user_id,
    )


@router.get("/{content_id}/versions", response_model=list[ContentVersionOut], summary="版本历史")
async def list_versions(
    workspace_id: UUID, content_id: UUID, session: WorkspaceDb
) -> list[ContentVersionOut]:
    return await content_service.list_versions(
        session, workspace_id=workspace_id, content_id=content_id
    )


@router.post(
    "/{content_id}/versions",
    response_model=ContentOut,
    status_code=201,
    summary="新增版本",
    description="已通过审批的内容新增版本后会自动回到 REVIEW —— 审批是针对某一版的。",
)
async def add_version(
    workspace_id: UUID,
    content_id: UUID,
    payload: ContentVersionCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> ContentOut:
    # 来源标注只在不传时保持原样（空 metadata）。API 是「人在改」这条路径，
    # 所以强制 human: 前缀 —— 机器产生的版本由 worker 直接写，不经过这里，
    # 若允许客户端声称 ``agent:writer``，来源字段就失去了它唯一的意义。
    extra: dict[str, object] | None = None
    if payload.source:
        if not payload.source.startswith("human:"):
            raise ApiError(
                422,
                "BAD_VERSION_SOURCE",
                "API 新增版本的 source 只接受 human: 前缀（机器版本由 worker 写入）",
            )
        extra = {"source": payload.source, "changed_by_role": "human"}

    return await content_service.add_version(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        user_id=user_id,
        body=payload.body,
        title=payload.title,
        change_summary=payload.change_summary,
        extra_metadata=extra,
    )


@router.post(
    "/{content_id}/revise",
    response_model=TaskRef,
    status_code=202,
    summary="整篇改写",
    description=(
        "排一个 ``rewrite_content`` 任务：按 ``instruction`` 重写整篇，产出新版本，旧版保留。"
        "``base_version`` 是「我看着哪一版提的要求」，落后于当前版本会用那一版作为底稿。"
    ),
)
async def revise_content(
    workspace_id: UUID,
    content_id: UUID,
    payload: ContentRevise,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await content_service.revise_content(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        content_id=content_id,
        payload=payload,
    )


@router.post(
    "/{content_id}/humanize",
    response_model=TaskRef,
    status_code=202,
    summary="去 AI 味改写",
    description=(
        "排一个 ``humanize_content`` 任务：通过 style.humanize Skill 扫描 AI 腔并生成新版正文。"
        "旧版本保留，结果以 DRAFT 版本落库，不会自动发布。"
    ),
)
async def humanize_content(
    workspace_id: UUID,
    content_id: UUID,
    payload: ContentHumanize,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await content_service.humanize_content(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        content_id=content_id,
        payload=payload,
    )


@router.post(
    "/{content_id}/atoms/extract",
    response_model=TaskRef,
    status_code=202,
    summary="提取原子",
    description=(
        "排一个 ``extract_atoms`` 任务：从当前版本的正文里抽出立场/事实/案例，"
        "每条带原文引用。quote 不是原文子串的会被丢弃并计数。"
        "同一版本重复请求返回既有任务；改稿后是新的一次提取。"
    ),
)
async def extract_atoms(
    workspace_id: UUID,
    content_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
    force: Annotated[
        bool, Query(description="同一版本已经抽过、但结果不能用时，强制再抽一次")
    ] = False,
) -> TaskRef:
    return await atom_service.enqueue_extraction(
        session, workspace_id=workspace_id, content_id=content_id, force=force
    )


@router.post("/{content_id}/approve", response_model=ContentOut, summary="审核通过")
async def approve_content(
    workspace_id: UUID,
    content_id: UUID,
    payload: ContentReview,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentApprove,
) -> ContentOut:
    return await content_service.approve_content(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        user_id=user_id,
        comment=payload.comment,
    )


@router.post("/{content_id}/reject", response_model=ContentOut, summary="审核驳回")
async def reject_content(
    workspace_id: UUID,
    content_id: UUID,
    payload: ContentReview,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentApprove,
) -> ContentOut:
    return await content_service.reject_content(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        user_id=user_id,
        comment=payload.comment,
    )


@router.get("/{content_id}/approvals", response_model=list[ApprovalOut], summary="审批历史")
async def list_approvals(
    workspace_id: UUID, content_id: UUID, session: WorkspaceDb
) -> list[ApprovalOut]:
    return await content_service.list_approvals(
        session, workspace_id=workspace_id, content_id=content_id
    )
