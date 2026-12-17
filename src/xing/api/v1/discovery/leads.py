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
from xing.api.v1.discovery._lead_output import verdict_out
from xing.core.config import settings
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
from xing.services import brief_service, lead_cache, lead_relevance, lead_service

router = APIRouter(prefix="/workspaces/{workspace_id}/leads", tags=["leads"])


def _verdict_out(verdict: LeadVerdict | None) -> LeadVerdictOut | None:
    return verdict_out(verdict) if verdict is not None else None


@router.get("", response_model=list[LeadOut], summary="线索列表")
async def list_leads(
    workspace_id: UUID,
    session: WorkspaceDb,
    kind: LeadKind = "hot",
    limit: Annotated[int, Query(ge=1, le=60)] = 20,
    hours: Annotated[
        int | None,
        Query(ge=6, le=720, description="默认 hot=48、match=168 小时；显式传入可覆盖"),
    ] = None,
) -> list[LeadOut]:
    window_hours = lead_service.resolve_window_hours(kind, hours)
    cache_generation = await lead_cache.generation(workspace_id)
    cache_key = lead_cache.key(
        workspace_id,
        generation=cache_generation,
        kind=kind,
        limit=limit,
        window_hours=window_hours,
    )
    cached = await lead_cache.get(cache_key)
    if cached is not None:
        return [LeadOut.model_validate(item) for item in cached]

    brief = await brief_service.get_brief(session, workspace_id, allow_compile=False)
    items = await lead_service.list_leads(
        session,
        workspace_id=workspace_id,
        brief=brief,
        kind=kind,
        limit=limit,
        hours=hours,
        judge=False,
    )
    payload = [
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
    await lead_cache.set(cache_key, [item.model_dump(mode="json") for item in payload])
    return payload


@router.get("/brief", response_model=BriefOut, summary="当前判据")
async def get_brief(workspace_id: UUID, session: WorkspaceDb) -> BriefOut:
    brief = await brief_service.get_brief(session, workspace_id, allow_compile=False)
    return BriefOut(
        version=brief.version,
        identity=brief.identity,
        pillars=[BriefPillarOut.from_json(p) for p in brief.pillars],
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
    await lead_cache.invalidate(workspace_id)
    return verdict_out(verdict)


@router.post("/judge", response_model=JudgeResult, summary="重新判定")
async def judge(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: TopicWrite,
    kind: LeadKind = "hot",
    limit: Annotated[int, Query(ge=1, le=60)] = 20,
    hours: Annotated[
        int | None,
        Query(ge=6, le=720, description="默认 hot=48、match=168 小时；显式传入可覆盖"),
    ] = None,
) -> JudgeResult:
    brief = await brief_service.get_brief(session, workspace_id)
    window_hours = lead_service.resolve_window_hours(kind, hours)
    rows = await lead_service.load_candidates(
        session,
        workspace_id,
        hours=window_hours,
        limit=lead_service.candidate_event_limit(kind),
    )
    groups = await lead_service.build_groups_for(session, rows)
    if kind == "match":
        # 与 GET /leads?kind=match 使用同一套相关性预筛，不能在这里退回
        # 「按热度补齐」的旧 match_pool，否则「再判一批」会混入无关热点。
        ctx = await lead_relevance.load_context(
            session,
            workspace_id=workspace_id,
            corpus=lead_relevance.corpus_texts(rows),
        )
        await lead_relevance.prepare_semantic(
            session, ctx, [group.representative for group in groups]
        )
        groups = [
            group
            for group, _score in lead_service.match_pool_by_relevance(
                groups, ctx, cap=settings.lead_match_pool_cap
            )
        ]
    else:
        groups.sort(key=lambda group: group.heat, reverse=True)
    # 判定需要 lead_verdicts 的 event 外键；热榜虚拟候选在此落库，只处理可能
    # 进入这一轮判定的前几组，避免一次请求把整池热榜复制到工作区。
    candidate_groups = (
        groups if kind == "match" else groups[: max(limit * 4, 40)]
    )
    events = await lead_service.materialize_story_representatives(
        session, workspace_id=workspace_id, groups=candidate_groups
    )
    verdicts = await lead_service.judge_events(
        session,
        workspace_id=workspace_id,
        brief=brief,
        events=events,
        limit=limit,
    )
    counts = {"topic": 0, "material": 0, "none": 0}
    for verdict in verdicts.values():
        counts[verdict.tier] = counts.get(verdict.tier, 0) + 1
    await lead_cache.invalidate(workspace_id)
    return JudgeResult(
        judged=len(verdicts),
        topic=counts["topic"],
        material=counts["material"],
        none=counts["none"],
    )
