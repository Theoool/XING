"""一键追爆款（chase_viral）接口：提交爆款 → 拆解 / 角度 → 成稿。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import ContentWrite, WorkspaceDb
from xing.schemas.viral import (
    ViralGenerateRequest,
    ViralLinkFetchOut,
    ViralLinkFetchRequest,
    ViralReportCreate,
    ViralReportOut,
    ViralReportSummary,
)
from xing.services import viral_service

router = APIRouter(prefix="/workspaces/{workspace_id}/viral-reports", tags=["viral"])


@router.post("", response_model=ViralReportOut, status_code=201, summary="一键追爆款")
async def create_viral_report(
    workspace_id: UUID,
    payload: ViralReportCreate,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> ViralReportOut:
    return await viral_service.create_report(
        session, workspace_id=workspace_id, user_id=ctx.user_id, payload=payload
    )


@router.post(
    "/fetch-link",
    response_model=ViralLinkFetchOut,
    summary="读取爆款链接",
)
async def fetch_viral_link(
    workspace_id: UUID,
    payload: ViralLinkFetchRequest,
    _: ContentWrite,
) -> ViralLinkFetchOut:
    """抓取链接并返回可编辑的预览（标题/正文/作者/指标），不落库。"""
    return await viral_service.fetch_link_preview(payload)


@router.get("", response_model=list[ViralReportSummary], summary="爆款报告列表")
async def list_viral_reports(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[ViralReportSummary]:
    return await viral_service.list_reports(session, workspace_id=workspace_id, limit=limit)


@router.get("/{report_id}", response_model=ViralReportOut, summary="爆款报告详情")
async def get_viral_report(
    workspace_id: UUID,
    report_id: UUID,
    session: WorkspaceDb,
) -> ViralReportOut:
    return await viral_service.get_report(session, workspace_id=workspace_id, report_id=report_id)


@router.post(
    "/{report_id}/generate",
    response_model=ViralReportOut,
    status_code=202,
    summary="指定角度重出成稿",
)
async def generate_viral_draft(
    workspace_id: UUID,
    report_id: UUID,
    payload: ViralGenerateRequest,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> ViralReportOut:
    return await viral_service.request_generation(
        session,
        workspace_id=workspace_id,
        user_id=ctx.user_id,
        report_id=report_id,
        payload=payload,
    )


__all__ = ["router"]
