"""Daily digest endpoints."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query

from xing.api.deps import CurrentUserId, DigestRead, WorkspaceDb
from xing.core.config import settings
from xing.schemas.digest import DigestOut, DigestRebuildIn
from xing.services import digest_service

router = APIRouter(prefix="/workspaces/{workspace_id}/digests", tags=["digests"])


@router.get("", response_model=list[DigestOut], summary="摘要列表")
async def list_digests(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: DigestRead,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[DigestOut]:
    return await digest_service.list_digests(
        session, workspace_id=workspace_id, user_id=user_id, limit=limit
    )


@router.get("/{day}", response_model=DigestOut | None, summary="单日摘要")
async def get_digest(
    workspace_id: UUID,
    day: date,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: DigestRead,
) -> DigestOut | None:
    return await digest_service.get_digest(
        session, workspace_id=workspace_id, user_id=user_id, day=day
    )


@router.post("/rebuild", response_model=DigestOut, summary="重建摘要")
async def rebuild_digest(
    workspace_id: UUID,
    payload: DigestRebuildIn,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: DigestRead,
) -> DigestOut:
    tz = payload.timezone or settings.digest_timezone
    day = payload.day or datetime.now(ZoneInfo(tz)).date()
    return await digest_service.build_for_user(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        day=day,
        tz_name=tz,
    )
