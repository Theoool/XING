"""Activity timeline endpoints."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import ActivityRead, CurrentUserId, WorkspaceDb
from xing.schemas.activity import ActivityOut, TodayOut
from xing.services import activity_service

router = APIRouter(prefix="/workspaces/{workspace_id}/activity", tags=["activity"])


@router.get("", response_model=list[ActivityOut], summary="活动时间线")
async def list_activity(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ActivityRead,
    from_time: Annotated[datetime | None, Query(alias="from")] = None,
    to_time: Annotated[datetime | None, Query(alias="to")] = None,
    source: Annotated[list[str] | None, Query()] = None,
    min_importance: Annotated[int, Query(ge=1, le=5)] = 1,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    mine: Annotated[bool, Query()] = True,
) -> list[ActivityOut]:
    return await activity_service.timeline(
        session,
        workspace_id=workspace_id,
        user_id=user_id if mine else None,
        start=from_time,
        end=to_time,
        sources=source,
        min_importance=min_importance,
        limit=limit,
    )


@router.get("/today", response_model=TodayOut, summary="今日活动聚合")
async def today_activity(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ActivityRead,
    day: Annotated[date | None, Query()] = None,
    timezone: Annotated[str, Query(max_length=64)] = "Asia/Shanghai",
) -> TodayOut:
    return await activity_service.today(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        tz_name=timezone,
        day=day,
    )
