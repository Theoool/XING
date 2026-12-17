"""发现页统一推荐接口，并记录曝光/点击埋点。

埋点是旁路：写失败只记日志并回滚，不能让「看推荐」失败。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Query, Response

from xing.api.deps import WorkspaceDb
from xing.schemas.creative import RecommendationClickIn, RecommendationOut
from xing.services import recommendation_service, recommendation_tracking

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["recommendations"])


@router.get("/recommendations", response_model=list[RecommendationOut], summary="发现页混合推荐")
async def recommendations(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=30)] = 10,
) -> list[RecommendationOut]:
    items = await recommendation_service.build_recommendations(
        session, workspace_id=workspace_id, limit=limit
    )
    try:
        await recommendation_tracking.record_impressions(
            session, workspace_id=workspace_id, items=items
        )
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - 曝光埋点失败不影响推荐结果
        await session.rollback()
        log.warning("recommendation.impression_failed", error=str(exc))
    return items


@router.post(
    "/recommendations/click",
    status_code=204,
    summary="记录推荐位点击",
)
async def recommendation_click(
    workspace_id: UUID,
    payload: RecommendationClickIn,
    session: WorkspaceDb,
) -> Response:
    try:
        await recommendation_tracking.record_click(
            session,
            workspace_id=workspace_id,
            source=payload.source,
            item_id=payload.item_id,
            event_id=payload.event_id,
        )
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - 点击埋点失败不影响前端跳转
        await session.rollback()
        log.warning("recommendation.click_failed", error=str(exc))
    return Response(status_code=204)
