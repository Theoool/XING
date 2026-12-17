"""Article brief creation endpoint."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.brief import ArticleBriefCreate
from xing.schemas.conversation import TaskRef
from xing.services import article_brief_service

router = APIRouter(
    prefix="/workspaces/{workspace_id}/article-briefs",
    tags=["article-briefs"],
)


@router.post(
    "",
    response_model=TaskRef,
    status_code=202,
    summary="生成文章简报",
    deprecated=True,
    description=(
        "已废弃：旧生产管线入口。现行链路为选题选定后启动作品"
        "（`works` + `editorial` + `contents`）。"
    ),
)
async def create_article_brief(
    workspace_id: UUID,
    payload: ArticleBriefCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await article_brief_service.enqueue_article_brief(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=payload,
    )
