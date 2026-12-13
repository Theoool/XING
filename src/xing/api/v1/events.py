"""外部事件接口。ingest 是热点数据进入系统的唯一入口。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Query, Response
from sqlalchemy import select

from xing.api.deps import ContentWrite, EventWrite, WorkspaceDb
from xing.models.event import ExternalEvent
from xing.retrieval.fetch import content_hash, fetch_full_text
from xing.schemas.common import Page
from xing.schemas.event import (
    EventCluesOut,
    EventFetchOut,
    EventIngest,
    EventIngestResult,
    EventOut,
)
from xing.schemas.lead import LeadVerdictOut
from xing.services import event_service, lead_service

router = APIRouter(prefix="/workspaces/{workspace_id}/events", tags=["events"])

SourceTypeFilter = Literal["NEWS", "SEARCH", "SOCIAL", "RSS", "API", "MANUAL", "OTHER", "ASSET"]


@router.post(
    "/ingest",
    response_model=EventIngestResult,
    status_code=201,
    summary="采集事件（幂等）",
    description="同一 workspace 下 (source_type, external_id) 唯一；重复投递返回 200 并更新原记录。",  # noqa: E501
)
async def ingest_event(
    workspace_id: UUID,
    payload: EventIngest,
    session: WorkspaceDb,
    response: Response,
    _perm: EventWrite,
) -> EventIngestResult:
    created, event = await event_service.ingest(session, workspace_id=workspace_id, payload=payload)
    if not created:
        response.status_code = 200
    return EventIngestResult(created=created, event=event)


@router.get("", response_model=Page[EventOut], summary="事件列表（键集分页）")
async def list_events(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
    source_type: SourceTypeFilter | None = None,
    q: Annotated[str | None, Query(description="标题/摘要模糊匹配")] = None,
) -> Page[EventOut]:
    items, next_cursor = await event_service.list_events(
        session,
        workspace_id=workspace_id,
        limit=limit,
        cursor=cursor,
        source_type=source_type,
        query=q,
    )
    return Page[EventOut](items=items, next_cursor=next_cursor)


@router.post(
    "/{event_id}/fetch",
    response_model=EventFetchOut,
    summary="按需抓取正文（lazy fetch）",
)
async def fetch_event(
    workspace_id: UUID,
    event_id: UUID,
    session: WorkspaceDb,
    _perm: EventWrite,
) -> EventFetchOut:
    event = await session.scalar(
        select(ExternalEvent).where(
            ExternalEvent.id == event_id,
            ExternalEvent.workspace_id == workspace_id,
        )
    )
    if event is None:
        return EventFetchOut(
            event_id=event_id,
            status="NOT_FOUND",
            fetch_status="ERROR",
            skipped=True,
            reason="事件不存在",
        )
    if not event.url:
        return EventFetchOut(
            event_id=event_id,
            status="NO_URL",
            fetch_status=event.fetch_status,
            skipped=True,
            reason="没有来源链接",
        )
    if event.fetch_status in {"FULL", "TOO_LARGE", "PAYWALL", "BLOCKED", "NO_TEXT"}:
        return EventFetchOut(
            event_id=event_id,
            status="CACHED",
            fetch_status=event.fetch_status,
            chars=len(event.full_text or ""),
            skipped=True,
            reason="已有终态，不重复抓取",
        )
    # 社媒/微信/知乎在实测中几乎无法抓取，直接标为仅摘要来源。
    if (event.source_platform or "").upper() in {"WEIBO", "WECHAT", "ZHIHU"}:
        return EventFetchOut(
            event_id=event_id,
            status="SKIPPED_SOURCE",
            fetch_status=event.fetch_status,
            skipped=True,
            reason="该来源在实测中不可抓取，请打开原文",
        )
    domain = urlparse(event.url).netloc
    if domain in {"m.weibo.cn", "weixin.sogou.com", "www.zhihu.com", "daily.zhihu.com"}:
        return EventFetchOut(
            event_id=event_id,
            status="SKIPPED_SOURCE",
            fetch_status=event.fetch_status,
            skipped=True,
            reason="该域名在实测中不可抓取，请打开原文",
        )

    result = await fetch_full_text(event.url, timeout=8.0)
    event.full_text = result.text
    event.content_hash = content_hash(result.text) if result.text else None
    event.fetched_at = datetime.now(UTC)
    event.fetch_status = result.status
    await session.commit()
    return EventFetchOut(
        event_id=event_id,
        status=result.status,
        fetch_status=result.status,
        chars=len(result.text or ""),
    )


@router.post(
    "/{event_id}/clues",
    response_model=EventCluesOut,
    summary="按需生成线索（单条事件）",
)
async def generate_event_clues(
    workspace_id: UUID,
    event_id: UUID,
    session: WorkspaceDb,
    _perm: ContentWrite,
) -> EventCluesOut:
    verdicts = await lead_service.judge_event_on_demand(
        session, workspace_id=workspace_id, event_id=event_id
    )
    return EventCluesOut(
        event_id=event_id,
        clues=[
            LeadVerdictOut(
                id=v.id,
                event_id=v.event_id,
                tier=v.tier,
                kind=v.kind,
                status=v.status,
                clue_index=v.clue_index,
                pillar_id=v.pillar_id,
                pillar_name=v.pillar_name,
                headline=v.headline,
                angle=v.angle,
                evidence=v.evidence,
                evidence_field=v.evidence_field,
                confidence=float(v.confidence),
                reason=v.reason,
            )
            for v in verdicts
        ],
    )


@router.get("/{event_id}", response_model=EventOut, summary="事件详情")
async def get_event(workspace_id: UUID, event_id: UUID, session: WorkspaceDb) -> EventOut:
    return await event_service.get_event(session, workspace_id=workspace_id, event_id=event_id)
