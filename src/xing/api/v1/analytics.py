"""Workspace quality and cost dashboards."""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import AnalyticsCost, AnalyticsRead, WorkspaceDb
from xing.schemas.analytics import CostStatsOut, QualityStatsOut
from xing.services import analytics_service

router = APIRouter(prefix="/workspaces/{workspace_id}/analytics", tags=["analytics"])


@router.get("/quality", response_model=QualityStatsOut, summary="质量看板")
async def quality(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: AnalyticsRead,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
) -> QualityStatsOut:
    return await analytics_service.quality_stats(
        session, workspace_id=workspace_id, start=from_date, end=to_date
    )


@router.get("/cost", response_model=CostStatsOut, summary="成本看板")
async def cost(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: AnalyticsCost,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
) -> CostStatsOut:
    return await analytics_service.cost_stats(
        session, workspace_id=workspace_id, start=from_date, end=to_date
    )
