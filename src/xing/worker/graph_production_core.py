"""B 泳道产线单发图的 worker handler（C1）。

每个 handler 只做三件事：调用既有取数/落库 helper 准备输入 → ``invoke_graph``
→ 复用既有业务 helper 落结果。节点本身不碰 DB；灰度开关仍由
``settings.agent_backend`` 控制，默认 legacy。
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

import structlog
from sqlalchemy import select, update

from xing.agents import opinion as legacy_opinion
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.graphs.opinion import AGENT_NAME as OPINION_AGENT
from xing.graphs.opinion import GRAPH as OPINION_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.scorer import AGENT_NAME as SCORER_AGENT
from xing.graphs.scorer import GRAPH as SCORER_GRAPH
from xing.hotlist.event_momentum import blend_trend, load_event_momentum
from xing.models.event import ExternalEvent
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.topic import Topic, TopicStatus
from xing.schemas.opinion import (
    Camp,
    OpinionCandidateView,
    OpinionCoverage,
    OpinionSnapshot,
    OpinionStanceView,
    OpinionVerdicts,
)
from xing.schemas.scoring import TopicScores
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


def _snapshot_for_graph(snapshot: legacy_opinion._Snapshot) -> OpinionSnapshot:
    stance_index = {item.id: index for index, item in enumerate(snapshot.stances, start=1)}
    stances = [
        OpinionStanceView(
            index=index,
            label=item.label,
            camp=cast(Camp, item.camp),
            claim=item.claim,
            audience=item.audience,
            quote=item.quote,
        )
        for index, item in enumerate(snapshot.stances, start=1)
    ]
    candidates = [
        OpinionCandidateView(
            index=index,
            id=str(item.id),
            title=item.title,
            angle=item.angle,
            audience=item.audience,
            thesis=item.thesis,
            stance_indexes=[stance_index[sid] for sid in item.stance_ids if sid in stance_index],
        )
        for index, item in enumerate(snapshot.candidates, start=1)
    ]
    return OpinionSnapshot(
        stances=stances,
        candidates=candidates,
        coverage=OpinionCoverage.model_validate(snapshot.coverage),
    )


@graph_handler("check_opinion")
async def handle_check_opinion(task: TaskContext) -> dict[str, Any]:
    raw = task.input.get("seed_task_id")
    if not raw:
        raise NonRetryableError("check_opinion 需要 input.seed_task_id", code="MISSING_SEED_TASK")
    seed_task_id = UUID(str(raw))
    snapshot = await legacy_opinion._load(task.workspace_id, seed_task_id)
    if not snapshot.stances:
        raise NonRetryableError("这一批候选没有立场池，无法做舆论检测", code="NO_STANCE_POOL")
    if not snapshot.candidates:
        return {"checked": 0, "kept": 0, "rejected": [], "note": "没有可检测的候选"}

    graph_input = _snapshot_for_graph(snapshot)
    out = await invoke_graph(
        OPINION_GRAPH,
        task,
        agent_name=OPINION_AGENT,
        input={"snapshot": graph_input.model_dump(mode="json")},
        goal=f"舆论检测：{len(snapshot.candidates)} 个候选 / {len(snapshot.stances)} 条立场",
        max_steps=3,
        max_cost=legacy_opinion._max_cost(task),
    )
    verdicts = OpinionVerdicts.model_validate(out["verdicts"])
    decisions = legacy_opinion._decide(snapshot, verdicts)  # type: ignore[arg-type]
    run_id = UUID(str(out["run_id"]))
    rejected_ids, kept_ids = await legacy_opinion._apply(snapshot, decisions, run_id)
    score_task_id = await legacy_opinion._enqueue_scoring(task, seed_task_id) if kept_ids else None
    return {
        "checked": len(decisions),
        "kept": len(kept_ids),
        "rejected": [str(item) for item in rejected_ids],
        "run_id": str(run_id),
        "coverage": snapshot.coverage,
        "score_task_id": str(score_task_id) if score_task_id else None,
    }


@graph_handler("score_topics")
async def handle_score_topics(task: TaskContext) -> dict[str, Any]:
    raw = task.input.get("seed_task_id")
    if not raw:
        raise NonRetryableError("score_topics 需要 input.seed_task_id", code="MISSING_SEED_TASK")
    seed_task_id = UUID(str(raw))
    candidates = await _scorer_load(task.workspace_id, seed_task_id)
    if not candidates:
        raise NonRetryableError("没有可打分的候选选题", code="NO_CANDIDATES")
    if all(item.relevance_score is not None for item in candidates):
        return {"scored": len(candidates), "reused": True}
    strategy = await _scorer_active_strategy_config(task.workspace_id)
    trend = await _scorer_trend_baseline(task.workspace_id, candidates[0].seed_event_id)

    serialized = [
        {"id": str(item.id), "title": item.title, "brief": item.brief or {}} for item in candidates
    ]
    out = await invoke_graph(
        SCORER_GRAPH,
        task,
        agent_name=SCORER_AGENT,
        input={"candidates": serialized, "strategy": strategy},
        goal=f"给 {len(candidates)} 个候选选题打分",
        max_steps=3,
        max_cost=_scorer_max_cost(task),
    )
    result = TopicScores.model_validate(out["scores"])
    ranked = await _scorer_apply(candidates, result, trend)
    recommended = [item["topic_id"] for item in ranked if item["status"] == "RECOMMENDED"]
    return {
        "scored": len(ranked),
        "recommended": recommended,
        "ranking": ranked,
        "run_id": str(out["run_id"]),
    }


# ---------------------------------------------------------------- scorer helpers
# 旧 ``agents/scorer.py`` 已删；以下 helper / 常量原样搬过来（图 handler 仍用）。

_SCORER_RECOMMEND_LIMIT = 3
_SCORER_W_TREND = Decimal("0.20")
_SCORER_W_RELEVANCE = Decimal("0.45")
_SCORER_W_POTENTIAL = Decimal("0.35")
_SCORER_OPINION_TIER = {"GROUNDED": 0, "WEAK": 1}


async def _scorer_load(workspace_id: UUID, seed_task_id: UUID) -> list[Topic]:
    """这一批候选（CANDIDATE / RECOMMENDED），按 created_at, id 稳定排序。"""
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(Topic)
                .where(
                    Topic.workspace_id == workspace_id,
                    Topic.seed_task_id == seed_task_id,
                    Topic.status.in_((TopicStatus.CANDIDATE, TopicStatus.RECOMMENDED)),
                )
                .order_by(Topic.created_at, Topic.id)
            )
        ).scalars()
        return list(rows)


async def _scorer_trend_baseline(workspace_id: UUID, event_id: UUID | None) -> Decimal | None:
    """种子的趋势分：新鲜度 + 热榜势头（有才加）。没有种子事件就 None。"""
    if event_id is None:
        return None
    async with WorkerSession() as session:
        event = await session.scalar(
            select(ExternalEvent).where(
                ExternalEvent.id == event_id,
                ExternalEvent.workspace_id == workspace_id,
            )
        )
        if event is None:
            return None
        occurred = event.source_published_at or event.discovered_at
        motion = await load_event_momentum(session, [event])
    age_hours = max(0.0, (datetime.now(UTC) - occurred).total_seconds() / 3600.0)
    freshness = 1.0 / (1.0 + age_hours / 24.0)
    item = motion.get(event_id)
    return Decimal(str(blend_trend(freshness, item.score if item is not None else None)))


async def _scorer_apply(
    candidates: list[Topic],
    result: TopicScores,
    trend: Decimal | None,
) -> list[dict[str, Any]]:
    """把评分写回，并按总分排序（越界 index 忽略；全越界 → 不可重试错误）。"""
    by_index = {score.index: score for score in result.scores}

    w_relevance, w_potential = _SCORER_W_RELEVANCE, _SCORER_W_POTENTIAL
    if trend is None:
        scale = Decimal("1") / (w_relevance + w_potential)
        w_relevance, w_potential = w_relevance * scale, w_potential * scale

    scored: list[dict[str, Any]] = []
    for index, topic in enumerate(candidates, start=1):
        score = by_index.get(index)
        if score is None:
            continue
        relevance = Decimal(str(round(score.relevance, 4)))
        potential = Decimal(str(round(score.potential, 4)))
        overall = w_relevance * relevance + w_potential * potential
        if trend is not None:
            overall += _SCORER_W_TREND * trend
        verdict = str(((topic.brief or {}).get("opinion") or {}).get("verdict") or "")
        scored.append(
            {
                "topic": topic,
                "relevance": relevance,
                "potential": potential,
                "overall": round(float(overall), 4),
                "reason": score.reason,
                "opinion": verdict or None,
                "tier": _SCORER_OPINION_TIER.get(verdict, 1),
            }
        )

    if not scored:
        raise NonRetryableError(
            "模型返回的 index 全部越界，没有一条评分可用", code="NO_VALID_SCORE"
        )

    scored.sort(key=lambda item: (item["tier"], -item["overall"]))

    updates: list[dict[str, Any]] = []
    ranked: list[dict[str, Any]] = []
    for rank, item in enumerate(scored):
        row: Topic = item["topic"]
        status = (
            TopicStatus.RECOMMENDED if rank < _SCORER_RECOMMEND_LIMIT else TopicStatus.CANDIDATE
        )
        updates.append(
            {
                "id": row.id,
                "relevance_score": item["relevance"],
                "potential_score": item["potential"],
                "trend_score": trend,
                "status": status,
                "brief": {**(row.brief or {}), "score_reason": item["reason"]},
            }
        )
        ranked.append(
            {
                "topic_id": str(row.id),
                "title": row.title,
                "overall": item["overall"],
                "relevance": float(item["relevance"]),
                "potential": float(item["potential"]),
                "trend": float(trend) if trend is not None else None,
                "status": status,
                "reason": item["reason"],
                "opinion": item["opinion"],
            }
        )

    async with WorkerSession() as session:
        await session.execute(update(Topic).execution_options(synchronize_session=False), updates)
        await session.commit()

    return ranked


async def _scorer_active_strategy_config(workspace_id: UUID) -> dict[str, Any] | None:
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(StrategyVersion.strategy_config)
                .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
                .where(
                    Strategy.workspace_id == workspace_id,
                    Strategy.status == StrategyStatus.ACTIVE,
                    StrategyVersion.version_number == Strategy.current_version_number,
                )
                .limit(1)
            )
        ).first()
    return dict(row[0] or {}) if row is not None else None


def _scorer_max_cost(task: TaskContext) -> Decimal:
    raw = task.input.get("max_cost")
    return Decimal(str(raw)) if raw is not None else Decimal("0.3")
