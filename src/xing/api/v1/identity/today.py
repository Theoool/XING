"""工作区今天页的只读聚合入口。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import WorkspaceDb
from xing.schemas.today import WorkspaceTodayOut
from xing.services import today_service

router = APIRouter(prefix="/workspaces/{workspace_id}/today", tags=["today"])


@router.get("", response_model=WorkspaceTodayOut, summary="今天工作台聚合")
async def get_today(workspace_id: UUID, session: WorkspaceDb) -> WorkspaceTodayOut:
    return await today_service.get_today(session, workspace_id=workspace_id)


__all__ = ["router"]
