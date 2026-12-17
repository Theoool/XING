"""Article draft creation endpoint."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.brief import ArticleDraftCreate
from xing.schemas.conversation import TaskRef
from xing.services import article_draft_service

router = APIRouter(
    prefix="/workspaces/{workspace_id}/article-drafts",
    tags=["article-drafts"],
)


@router.post(
    "",
    response_model=TaskRef,
    status_code=202,
    summary="从简报生成初稿",
    deprecated=True,
    description="已废弃：旧生产管线入口。正文版本改走 `contents` 与 `editorial` 流程。",
)
async def create_article_draft(
    workspace_id: UUID,
    payload: ArticleDraftCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await article_draft_service.enqueue_article_draft(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=payload,
    )
