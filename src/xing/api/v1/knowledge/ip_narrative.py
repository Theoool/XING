"""IP 叙事卡（v4）接口：读当前卡 / 新增一版。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import CurrentUserId, ProfileWrite, WorkspaceDb
from xing.schemas.ip_narrative import (
    IpNarrativeCurrentOut,
    IpNarrativeVersionCreate,
    IpNarrativeVersionOut,
)
from xing.services import ip_narrative_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["ip-profiles"])


@router.get(
    "/ip-narrative",
    response_model=IpNarrativeCurrentOut,
    summary="当前 IP 叙事卡",
    description=(
        "最新一版（母题 / 立场 / 评价姿态 / 冲突 / 证据偏好 / 禁用）；"
        "没有则 current=null。"
    ),
)
async def get_ip_narrative(workspace_id: UUID, session: WorkspaceDb) -> IpNarrativeCurrentOut:
    row = await ip_narrative_service.get_current(session, workspace_id=workspace_id)
    return IpNarrativeCurrentOut(
        current=ip_narrative_service.to_out(row) if row is not None else None
    )


@router.post(
    "/ip-narrative",
    response_model=IpNarrativeVersionOut,
    status_code=201,
    summary="新增一版 IP 叙事卡",
    description="版本化对象：每次整体快照，version_number 自增（最新一版即当前卡）。",
)
async def add_ip_narrative(
    workspace_id: UUID,
    payload: IpNarrativeVersionCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ProfileWrite,
) -> IpNarrativeVersionOut:
    row = await ip_narrative_service.add_version(
        session,
        workspace_id=workspace_id,
        card=payload.card,
        evidence=payload.evidence,
        change_summary=payload.change_summary,
        created_by=user_id,
    )
    return ip_narrative_service.to_out(row)


__all__ = ["router"]
