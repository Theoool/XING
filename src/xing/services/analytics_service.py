"""Workspace quality and cost aggregations for the analytics dashboards."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.evals.metrics import summarize_calls
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentVersion
from xing.models.creative import (
    CreativeBrief,
    CreativeFeedback,
    CreativeIdea,
    CreativeSignal,
)
from xing.models.lead import LeadVerdict
from xing.models.query_record import QueryRecord
from xing.models.recommendation import RecommendationEvent
from xing.models.runtime import AgentRun, LlmCall
from xing.models.task import Task
from xing.schemas.analytics import (
    CostBucketOut,
    CostDailyOut,
    CostStatsOut,
    QualityDailyOut,
    QualityMetricOut,
    QualityStatsOut,
)
from xing.services.ranking_eval import funnel_rates

TZ = ZoneInfo("Asia/Shanghai")
MAX_DAYS = 92
_WS = re.compile(r"\s+")


def _compact(value: object) -> str:
    return _WS.sub("", str(value or ""))


def _period(start: date | None, end: date | None) -> tuple[datetime, datetime, list[date]]:
    today = datetime.now(TZ).date()
    end_day = end or today
    start_day = start or (end_day - timedelta(days=6))
    if start_day > end_day:
        raise ApiError(422, "INVALID_PERIOD", "开始日期不能晚于结束日期")
    if (end_day - start_day).days + 1 > MAX_DAYS:
        raise ApiError(422, "PERIOD_TOO_LARGE", f"一次最多查询 {MAX_DAYS} 天")
    start_dt = datetime.combine(start_day, time.min, TZ)
    end_dt = datetime.combine(end_day + timedelta(days=1), time.min, TZ)
    days = [start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1)]
    return start_dt, end_dt, days


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


async def _scalar_int(session: AsyncSession, stmt) -> int:
    return int(await session.scalar(stmt) or 0)


async def _quality_metrics(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    start: datetime,
    end: datetime,
) -> tuple[list[QualityMetricOut], int, int, float | None, int, int]:
    active_creators = await _scalar_int(
        session,
        select(func.count(func.distinct(Content.created_by))).where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            Content.updated_at >= start,
            Content.updated_at < end,
        ),
    )

    latest_version = ContentVersion.version_number == Content.current_version_number
    has_evidence = or_(
        func.coalesce(func.jsonb_array_length(ContentVersion.extra_metadata["facts_used"]), 0) > 0,
        func.coalesce(func.jsonb_array_length(ContentVersion.extra_metadata["source_asset_ids"]), 0)
        > 0,
        func.coalesce(func.jsonb_array_length(ContentVersion.extra_metadata["evidence_refs"]), 0)
        > 0,
        ContentVersion.extra_metadata.has_key("brief"),
    )
    exported = (
        select(AssetEvent.id)
        .where(
            AssetEvent.workspace_id == workspace_id,
            AssetEvent.content_id == Content.id,
            AssetEvent.event_type == "EXPORTED",
            AssetEvent.created_at >= start,
            AssetEvent.created_at < end,
        )
        .exists()
    )
    wago_numerator = await _scalar_int(
        session,
        select(func.count(func.distinct(Content.id)))
        .select_from(Content)
        .join(ContentVersion, ContentVersion.content_id == Content.id)
        .where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            Content.asset_kind != "DERIVED",
            Content.variant_group_id.is_(None),
            latest_version,
            or_(Content.status == "READY", exported),
            has_evidence,
        ),
    )

    feedback_counts = dict(
        (
            await session.execute(
                select(CreativeFeedback.action, func.count())
                .where(
                    CreativeFeedback.workspace_id == workspace_id,
                    CreativeFeedback.created_at >= start,
                    CreativeFeedback.created_at < end,
                )
                .group_by(CreativeFeedback.action)
            )
        ).all()
    )
    accepted = int(feedback_counts.get("ACCEPT", 0))
    rejected = int(feedback_counts.get("REJECT", 0))

    # 线索处置漏斗：采纳 / (采纳 + 忽略)，未处理单独显示在分母外。
    lead_status_counts = dict(
        (
            await session.execute(
                select(LeadVerdict.status, func.count())
                .where(
                    LeadVerdict.workspace_id == workspace_id,
                    LeadVerdict.judged_at >= start,
                    LeadVerdict.judged_at < end,
                )
                .group_by(LeadVerdict.status)
            )
        ).all()
    )
    lead_funnel = funnel_rates(lead_status_counts)

    # 推荐位曝光/点击：只算点击率，不把曝光数本身塞进质量指标列表。
    rec_counts = dict(
        (
            await session.execute(
                select(RecommendationEvent.kind, func.count())
                .where(
                    RecommendationEvent.workspace_id == workspace_id,
                    RecommendationEvent.created_at >= start,
                    RecommendationEvent.created_at < end,
                )
                .group_by(RecommendationEvent.kind)
            )
        ).all()
    )
    rec_impressions = int(rec_counts.get("IMPRESSION", 0))
    rec_clicks = int(rec_counts.get("CLICK", 0))

    briefs_total = await _scalar_int(
        session,
        select(func.count())
        .select_from(CreativeBrief)
        .where(
            CreativeBrief.workspace_id == workspace_id,
            CreativeBrief.created_at >= start,
            CreativeBrief.created_at < end,
        ),
    )
    briefs_with_draft = await _scalar_int(
        session,
        select(func.count())
        .select_from(CreativeBrief)
        .where(
            CreativeBrief.workspace_id == workspace_id,
            CreativeBrief.created_at >= start,
            CreativeBrief.created_at < end,
            CreativeBrief.content_id.is_not(None),
        ),
    )

    roots_total = await _scalar_int(
        session,
        select(func.count())
        .select_from(Content)
        .where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            Content.asset_kind != "DERIVED",
            Content.created_at >= start,
            Content.created_at < end,
        ),
    )
    roots_with_variant = await _scalar_int(
        session,
        select(func.count(func.distinct(Content.parent_asset_id))).where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            Content.asset_kind == "DERIVED",
            Content.parent_asset_id.is_not(None),
            Content.created_at >= start,
            Content.created_at < end,
        ),
    )

    active_users = set(
        (
            await session.execute(
                select(Content.created_by).where(
                    Content.workspace_id == workspace_id,
                    Content.updated_at >= start,
                    Content.updated_at < end,
                )
            )
        )
        .scalars()
        .all()
    )
    active_users.update(
        actor
        for actor in (
            await session.execute(
                select(AssetEvent.actor_id).where(
                    AssetEvent.workspace_id == workspace_id,
                    AssetEvent.actor_id.is_not(None),
                    AssetEvent.created_at >= start,
                    AssetEvent.created_at < end,
                )
            )
        )
        .scalars()
        .all()
        if actor is not None
    )
    export_users = set(
        (
            await session.execute(
                select(AssetEvent.actor_id).where(
                    AssetEvent.workspace_id == workspace_id,
                    AssetEvent.actor_id.is_not(None),
                    AssetEvent.event_type == "EXPORTED",
                    AssetEvent.created_at >= start,
                    AssetEvent.created_at < end,
                )
            )
        )
        .scalars()
        .all()
    )

    grounded_total = 0
    grounded_ok = 0
    signals = (
        (
            await session.execute(
                select(CreativeSignal)
                .where(
                    CreativeSignal.workspace_id == workspace_id,
                    CreativeSignal.created_at >= start,
                    CreativeSignal.created_at < end,
                )
                .limit(2000)
            )
        )
        .scalars()
        .all()
    )
    asset_versions: dict[tuple[UUID, int], str] = {}
    for signal in signals:
        for evidence in signal.evidences or []:
            if not isinstance(evidence, dict):
                continue
            try:
                key = (
                    UUID(str(evidence.get("asset_id"))),
                    int(str(evidence.get("asset_version"))),
                )
            except (TypeError, ValueError):
                continue
            asset_versions.setdefault(key, "")
    if asset_versions:
        rows = (
            await session.execute(
                select(
                    ContentVersion.content_id,
                    ContentVersion.version_number,
                    ContentVersion.body,
                ).where(
                    ContentVersion.workspace_id == workspace_id,
                    tuple_(ContentVersion.content_id, ContentVersion.version_number).in_(
                        list(asset_versions)
                    ),
                )
            )
        ).all()
        asset_versions.update({(row[0], row[1]): row[2] or "" for row in rows})
    for signal in signals:
        grounded_total += 1
        evidences = [item for item in (signal.evidences or []) if isinstance(item, dict)]
        valid = bool(evidences)
        for item in evidences:
            try:
                asset_id = UUID(str(item.get("asset_id")))
                version = int(str(item.get("asset_version")))
            except (TypeError, ValueError):
                valid = False
                break
            quote = _compact(item.get("quote"))
            if not quote or quote not in _compact(asset_versions.get((asset_id, version), "")):
                valid = False
                break
        if valid:
            grounded_ok += 1

    ideas_total = await _scalar_int(
        session,
        select(func.count())
        .select_from(CreativeIdea)
        .where(
            CreativeIdea.workspace_id == workspace_id,
            CreativeIdea.created_at >= start,
            CreativeIdea.created_at < end,
        ),
    )
    ideas_grounded = await _scalar_int(
        session,
        select(func.count())
        .select_from(CreativeIdea)
        .where(
            CreativeIdea.workspace_id == workspace_id,
            CreativeIdea.created_at >= start,
            CreativeIdea.created_at < end,
            func.jsonb_array_length(CreativeIdea.source_asset_ids) > 0,
        ),
    )

    query_total = await _scalar_int(
        session,
        select(func.count())
        .select_from(QueryRecord)
        .where(
            QueryRecord.workspace_id == workspace_id,
            QueryRecord.created_at >= start,
            QueryRecord.created_at < end,
            QueryRecord.outcome != "EMPTY",
        ),
    )
    query_reused = await _scalar_int(
        session,
        select(func.count())
        .select_from(QueryRecord)
        .where(
            QueryRecord.workspace_id == workspace_id,
            QueryRecord.created_at >= start,
            QueryRecord.created_at < end,
            QueryRecord.outcome == "REUSED",
        ),
    )

    call_rows = (
        await session.execute(
            select(
                LlmCall.status,
                LlmCall.output_mode,
                LlmCall.latency_ms,
                LlmCall.cost,
                LlmCall.input_tokens,
                LlmCall.output_tokens,
                LlmCall.error,
            )
            .where(
                LlmCall.workspace_id == workspace_id,
                LlmCall.started_at >= start,
                LlmCall.started_at < end,
            )
            .limit(5000)
        )
    ).all()
    call_summary = summarize_calls(
        [
            {
                "status": row[0],
                "output_mode": row[1],
                "latency_ms": row[2],
                "cost": float(row[3] or 0),
                "input_tokens": row[4],
                "output_tokens": row[5],
                "error": row[6],
            }
            for row in call_rows
        ]
    )
    agent_total = await _scalar_int(
        session,
        select(func.count())
        .select_from(AgentRun)
        .where(
            AgentRun.workspace_id == workspace_id,
            AgentRun.started_at >= start,
            AgentRun.started_at < end,
        ),
    )
    agent_invalid = await _scalar_int(
        session,
        select(func.count())
        .select_from(AgentRun)
        .where(
            AgentRun.workspace_id == workspace_id,
            AgentRun.started_at >= start,
            AgentRun.started_at < end,
            AgentRun.status == "FAILED",
            AgentRun.error["code"].astext == "INVALID_OUTPUT",
        ),
    )
    schema_calls = int(call_summary.get("schema_calls") or 0)
    metrics = [
        QualityMetricOut(
            key="wago",
            label="WAGO（每活跃创作者）",
            value=_rate(wago_numerator, active_creators),
            numerator=wago_numerator,
            denominator=active_creators,
        ),
        QualityMetricOut(
            key="creative_adoption",
            label="创意采纳率",
            value=_rate(accepted, accepted + rejected),
            numerator=accepted,
            denominator=accepted + rejected,
            target=0.25,
        ),
        QualityMetricOut(
            key="lead_adoption",
            label="线索采纳率",
            value=lead_funnel["adoption_rate"],
            numerator=lead_funnel["adopted"],
            denominator=lead_funnel["decided"],
            target=0.25,
        ),
        QualityMetricOut(
            key="lead_ignore",
            label="线索忽略率",
            value=lead_funnel["ignore_rate"],
            numerator=lead_funnel["ignored"],
            denominator=lead_funnel["decided"],
        ),
        QualityMetricOut(
            key="recommendation_ctr",
            label="推荐点击率",
            value=round(rec_clicks / rec_impressions, 4) if rec_impressions else None,
            numerator=rec_clicks,
            denominator=rec_impressions,
        ),
        QualityMetricOut(
            key="idea_to_draft",
            label="创意→初稿转化率",
            value=_rate(briefs_with_draft, briefs_total),
            numerator=briefs_with_draft,
            denominator=briefs_total,
            target=0.4,
        ),
        QualityMetricOut(
            key="variant_output",
            label="初稿→变体产出率",
            value=_rate(roots_with_variant, roots_total),
            numerator=roots_with_variant,
            denominator=roots_total,
            target=0.3,
        ),
        QualityMetricOut(
            key="export_usage",
            label="导出使用率",
            value=_rate(len(export_users), len(active_users)),
            numerator=len(export_users),
            denominator=len(active_users),
            target=0.15,
        ),
        QualityMetricOut(
            key="signal_groundedness",
            label="信号 groundedness",
            value=_rate(grounded_ok, grounded_total),
            numerator=grounded_ok,
            denominator=grounded_total,
            target=0.95,
        ),
        QualityMetricOut(
            key="idea_groundedness",
            label="创意 groundedness",
            value=_rate(ideas_grounded, ideas_total),
            numerator=ideas_grounded,
            denominator=ideas_total,
            target=0.95,
        ),
        QualityMetricOut(
            key="query_reuse",
            label="查询复用率",
            value=_rate(query_reused, query_total),
            numerator=query_reused,
            denominator=query_total,
            target=0.2,
        ),
        QualityMetricOut(
            key="agent_invalid_output_rate",
            label="Agent 无效输出率",
            value=_rate(agent_invalid, agent_total),
            numerator=agent_invalid,
            denominator=agent_total,
            target=0.02,
        ),
        QualityMetricOut(
            key="schema_fallback_rate",
            label="结构化输出降级率",
            value=float(call_summary["schema_fallback_rate"]) if schema_calls else None,
            numerator=round(float(call_summary["schema_fallback_rate"]) * schema_calls)
            if schema_calls
            else 0,
            denominator=schema_calls,
            target=0.05,
        ),
        QualityMetricOut(
            key="llm_p95_latency_ms",
            label="LLM P95 延迟（ms）",
            value=call_summary.get("p95_latency_ms"),
            denominator=int(call_summary.get("calls") or 0),
        ),
        QualityMetricOut(
            key="llm_failure_rate",
            label="LLM 调用失败率",
            value=_rate(int(call_summary.get("failed") or 0), int(call_summary.get("calls") or 0)),
            numerator=int(call_summary.get("failed") or 0),
            denominator=int(call_summary.get("calls") or 0),
        ),
    ]
    return (
        metrics,
        active_creators,
        wago_numerator,
        _rate(accepted, accepted + rejected),
        len(export_users),
        roots_with_variant,
    )


async def quality_stats(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    start: date | None,
    end: date | None,
) -> QualityStatsOut:
    start_dt, end_dt, days = _period(start, end)
    metrics, *_ = await _quality_metrics(
        session, workspace_id=workspace_id, start=start_dt, end=end_dt
    )
    daily: list[QualityDailyOut] = []
    for day in days:
        day_start = datetime.combine(day, time.min, TZ)
        day_end = day_start + timedelta(days=1)
        _, creators, wago, adoption, export_users, variants = await _quality_metrics(
            session, workspace_id=workspace_id, start=day_start, end=day_end
        )
        daily.append(
            QualityDailyOut(
                day=day,
                wago=wago,
                active_creators=creators,
                adoption_rate=adoption,
                export_users=export_users,
                inserted_variants=variants,
            )
        )
    return QualityStatsOut(
        period_start=start_dt,
        period_end=end_dt,
        metrics=metrics,
        daily=daily,
    )


def _cost_bucket(
    key: str, calls: int, tokens_in: int, tokens_out: int, cost: Decimal
) -> CostBucketOut:
    return CostBucketOut(
        key=key,
        label=key or "UNKNOWN",
        calls=calls,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        total_tokens=tokens_in + tokens_out,
        cost=float(cost or 0),
    )


async def cost_stats(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    start: date | None,
    end: date | None,
) -> CostStatsOut:
    start_dt, end_dt, _ = _period(start, end)
    base = (
        LlmCall.workspace_id == workspace_id,
        LlmCall.started_at >= start_dt,
        LlmCall.started_at < end_dt,
    )

    total = (
        await session.execute(
            select(
                func.count(LlmCall.id),
                func.coalesce(func.sum(LlmCall.input_tokens), 0),
                func.coalesce(func.sum(LlmCall.output_tokens), 0),
                func.coalesce(func.sum(LlmCall.cost), 0),
            ).where(*base)
        )
    ).one()
    calls = int(total[0] or 0)
    tokens_in = int(total[1] or 0)
    tokens_out = int(total[2] or 0)
    cost = Decimal(total[3] or 0)

    day_expr = func.date_trunc("day", func.timezone("Asia/Shanghai", LlmCall.started_at))
    day_rows = (
        await session.execute(
            select(
                day_expr,
                func.count(LlmCall.id),
                func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0),
                func.coalesce(func.sum(LlmCall.cost), 0),
            )
            .where(*base)
            .group_by(day_expr)
            .order_by(day_expr)
        )
    ).all()
    by_day = [
        CostDailyOut(
            day=row[0].date(),
            calls=int(row[1]),
            total_tokens=int(row[2]),
            cost=float(row[3] or 0),
        )
        for row in day_rows
    ]

    async def group(
        label_expr,
        *joins,
    ) -> list[CostBucketOut]:
        stmt = select(
            label_expr,
            func.count(LlmCall.id),
            func.coalesce(func.sum(LlmCall.input_tokens), 0),
            func.coalesce(func.sum(LlmCall.output_tokens), 0),
            func.coalesce(func.sum(LlmCall.cost), 0),
        ).select_from(LlmCall)
        for join in joins:
            stmt = stmt.join(*join) if isinstance(join, tuple) else stmt.join(join)
        stmt = stmt.where(*base).group_by(label_expr).order_by(func.sum(LlmCall.cost).desc())
        rows = (await session.execute(stmt)).all()
        return [
            _cost_bucket(str(row[0] or "UNKNOWN"), int(row[1]), int(row[2]), int(row[3]), row[4])
            for row in rows
        ]

    by_model = await group(LlmCall.model_provider.concat("/").concat(LlmCall.model_name))
    by_purpose = await group(LlmCall.purpose)
    by_task_type = await group(
        func.coalesce(Task.task_type, "UNASSIGNED"),
        (AgentRun, AgentRun.id == LlmCall.run_id),
        (Task, Task.id == AgentRun.task_id),
    )
    by_agent = await group(
        func.coalesce(AgentRun.agent_name, "UNKNOWN"),
        (AgentRun, AgentRun.id == LlmCall.run_id),
    )

    return CostStatsOut(
        period_start=start_dt,
        period_end=end_dt,
        calls=calls,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        total_tokens=tokens_in + tokens_out,
        total_cost=float(cost),
        avg_cost_per_call=float(cost / calls) if calls else 0.0,
        by_day=by_day,
        by_model=by_model,
        by_purpose=by_purpose,
        by_task_type=by_task_type,
        by_agent=by_agent,
    )


__all__ = ["cost_stats", "quality_stats"]
