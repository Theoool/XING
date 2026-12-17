"""线索接口：只读为主，判定单独一个写端点。

``GET /leads`` 只有一种副作用：把判据编译/判定结果读出来。它**不写 topics 行** ——
旧链路 ``POST /topics/recommend`` 每次刷新都会插一批占位选题，于是「发现」这个
只读页面在库里留下九千多条没有 brief/thesis/verdict 的空行，还得靠前端过滤掉。

``POST /leads/judge`` 是唯一会花钱的端点（每条一次模型调用），所以单独拆出来，
并且要求 ``topic:write``：浏览不需要，主动重判才需要。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import TopicWrite, WorkspaceDb
from xing.models.lead import LeadVerdict
from xing.schemas.lead import (
    BriefOut,
    BriefPillarOut,
    JudgeResult,
    LeadKind,
    LeadOut,
    LeadVerdictOut,
    LeadVerdictStatusUpdate,
)
from xing.services import brief_service, lead_service

router = APIRouter(prefix="/workspaces/{workspace_id}/leads", tags=["leads"])


def _verdict_out(verdict: LeadVerdict | None) -> LeadVerdictOut | None:
    if verdict is None:
        return None
    return LeadVerdictOut(
        id=verdict.id,
        event_id=verdict.event_id,
        tier=verdict.tier,
        kind=verdict.kind,
        status=verdict.status,
        clue_index=verdict.clue_index,
        pillar_id=verdict.pillar_id,
        pillar_name=verdict.pillar_name,
        headline=verdict.headline,
        angle=verdict.angle,
        evidence=verdict.evidence,
        evidence_field=verdict.evidence_field,
        confidence=float(verdict.confidence),
        reason=verdict.reason,
    )


@router.get("", response_model=list[LeadOut], summary="线索列表")
async def list_leads(
    workspace_id: UUID,
    session: WorkspaceDb,
    kind: LeadKind = "hot",
    limit: Annotated[int, Query(ge=1, le=60)] = 20,
    hours: Annotated[
        int | None,
        Query(ge=6, le=720, description="省略时使用服务端按 kind 配置的默认窗口"),
    ] = None,
) -> list[LeadOut]:
    brief = await brief_service.get_brief(session, workspace_id)
    items = await lead_service.list_leads(
        session,
        workspace_id=workspace_id,
        brief=brief,
        kind=kind,
        limit=limit,
        hours=hours,
    )
    return [
        LeadOut(
            event_id=item.event_id,
            title=item.title,
            url=item.url,
            summary=item.summary,
            source_names=item.source_names,
            source_count=item.source_count,
            published_at=item.published_at,
            heat=item.heat,
            social=item.social,
            momentum=item.momentum,
            profile_match_score=item.profile_match_score,
            strategy_match_score=item.strategy_match_score,
            asset_match_score=item.asset_match_score,
            style_match_score=item.style_match_score,
            match_reasons=item.match_reasons,
            context_missing=item.context_missing,
            verdict=_verdict_out(item.verdict),
            researching_topic_id=item.researching_topic_id,
        )
        for item in items
    ]


@router.get("/brief", response_model=BriefOut, summary="当前判据")
async def get_brief(workspace_id: UUID, session: WorkspaceDb) -> BriefOut:
    brief = await brief_service.get_brief(session, workspace_id)
    return BriefOut(
        version=brief.version,
        identity=brief.identity,
        pillars=[
            BriefPillarOut(
                id=str(p.get("id")),
                name=str(p.get("name") or ""),
                share=float(p.get("share") or 0),
                must_have=[str(x) for x in p.get("must_have") or []],
                must_not=[str(x) for x in p.get("must_not") or []],
                example_angles=[str(x) for x in p.get("example_angles") or []],
            )
            for p in brief.pillars
        ],
        guards=[str(g) for g in brief.guards],
        title_rules=dict(brief.title_rules or {}),
        compiled_by=brief.compiled_by,
        created_at=brief.created_at,
    )


@router.patch(
    "/verdicts/{verdict_id}/status",
    response_model=LeadVerdictOut,
    summary="更新线索状态",
)
async def update_verdict_status(
    workspace_id: UUID,
    verdict_id: UUID,
    payload: LeadVerdictStatusUpdate,
    session: WorkspaceDb,
    _: TopicWrite,
) -> LeadVerdictOut:
    verdict = await lead_service.update_verdict_status(
        session, workspace_id=workspace_id, verdict_id=verdict_id, status=payload.status
    )
    return _verdict_out(verdict)


@router.post("/judge", response_model=JudgeResult, summary="重新判定")
async def judge(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: TopicWrite,
    kind: LeadKind = "hot",
    limit: Annotated[int, Query(ge=1, le=60)] = 20,
    hours: Annotated[
        int | None,
        Query(ge=6, le=720, description="省略时使用服务端按 kind 配置的默认窗口"),
    ] = None,
) -> JudgeResult:
    brief = await brief_service.get_brief(session, workspace_id)
    rows = await lead_service.load_candidates(
        session, workspace_id, hours=lead_service.resolve_window_hours(kind, hours)
    )
    groups = await lead_service.build_groups_for(session, rows)
    if kind == "match":
        groups = lead_service.match_pool(groups, brief, cap=160, fill=limit)
    else:
        groups.sort(key=lambda group: group.heat, reverse=True)
    verdicts = await lead_service.judge_events(
        session,
        workspace_id=workspace_id,
        brief=brief,
        events=[group.representative for group in groups],
        limit=limit,
    )
    counts = {"topic": 0, "material": 0, "none": 0}
    for verdict in verdicts.values():
        counts[verdict.tier] = counts.get(verdict.tier, 0) + 1
    return JudgeResult(
        judged=len(verdicts),
        topic=counts["topic"],
        material=counts["material"],
        none=counts["none"],
    )
