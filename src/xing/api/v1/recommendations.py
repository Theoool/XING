"""发现页统一推荐接口。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import WorkspaceDb
from xing.schemas.creative import RecommendationOut
from xing.services import recommendation_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["recommendations"])


@router.get("/recommendations", response_model=list[RecommendationOut], summary="发现页混合推荐")
async def recommendations(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=30)] = 10,
) -> list[RecommendationOut]:
    return await recommendation_service.build_recommendations(
        session, workspace_id=workspace_id, limit=limit
    )
