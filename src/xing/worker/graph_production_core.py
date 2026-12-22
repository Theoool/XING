"""B 泳道产线单发图的 worker handler（C1）。

每个 handler 只做三件事：调用既有取数/落库 helper 准备输入 → ``invoke_graph``
→ 复用既有业务 helper 落结果。节点本身不碰 DB；G1 收口后这些
图的 handler 直接注册，不再走配置开关。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

import structlog
from sqlalchemy import select, update

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.graphs.opinion import AGENT_NAME as OPINION_AGENT
from xing.graphs.opinion import GRAPH as OPINION_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.scorer import AGENT_NAME as SCORER_AGENT
from xing.graphs.scorer import GRAPH as SCORER_GRAPH
from xing.hotlist.event_momentum import blend_trend, load_event_momentum
from xing.models.event import ExternalEvent
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.topic import OpinionStance, Topic, TopicStance, TopicStatus
from xing.schemas.opinion import (
    Camp,
    OpinionCandidateView,
    OpinionCoverage,
    OpinionSnapshot,
    OpinionStanceView,
    OpinionVerdicts,
)
from xing.schemas.scoring import TopicScores
from xing.schemas.task import TaskCreate
from xing.search import sources
from xing.search.sources import SOURCE_KINDS
from xing.services.task_service import create_task
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


def _snapshot_for_graph(snapshot: _OpinionSnapshot) -> OpinionSnapshot:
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
    snapshot = await _opinion_load(task.workspace_id, seed_task_id)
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
        max_cost=_opinion_max_cost(task),
    )
    verdicts = OpinionVerdicts.model_validate(out["verdicts"])
    decisions = _opinion_decide(snapshot, verdicts)
    run_id = UUID(str(out["run_id"]))
    rejected_ids, kept_ids = await _opinion_apply(snapshot, decisions, run_id)
    score_task_id = await _opinion_enqueue_scoring(task, seed_task_id) if kept_ids else None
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
    with bind_worker_tenant(workspace_id=workspace_id):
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
    with bind_worker_tenant(workspace_id=workspace_id):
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

    with bind_worker_tenant(workspace_id=candidates[0].workspace_id):
        async with WorkerSession() as session:
            await session.execute(
                update(Topic).execution_options(synchronize_session=False), updates
            )
            await session.flush()

    return ranked


async def _scorer_active_strategy_config(workspace_id: UUID) -> dict[str, Any] | None:
    with bind_worker_tenant(workspace_id=workspace_id):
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

# ---------------------------------------------------------------- opinion helpers
# 旧 ``agents/opinion.py`` 已删；以下 dataclass / helper 原样搬过来（图 handler 仍用）。

_OPINION_MAX_CANDIDATES = 8
_OPINION_CAMP_ORDER = ("SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE", "OBSERVER")

@dataclass(frozen=True, slots=True)
class _OpinionCandidate:
    id: UUID
    title: str
    angle: str
    audience: str
    thesis: str
    stance_ids: tuple[UUID, ...]
    #: 原样带上，写回时合并而不是覆盖 —— 打分器可能已经写进 score_reason。
    brief: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _OpinionSnapshot:
    stances: list[OpinionStance]
    candidates: list[_OpinionCandidate]
    coverage: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _OpinionDecision:
    verdict: str
    reason: str
    audience_identified: bool
    overlap_with: list[int]


def _opinion_decide(
    snapshot: _OpinionSnapshot, verdicts: OpinionVerdicts
) -> list[_OpinionDecision]:
    """把模型判定与机检合并成最终结论。

    机检优先：立场集合与受众完全相同 → 无论模型怎么说都只能是 WEAK。
    「换皮」是结构事实，不该由一个可能被措辞骗过的模型来裁决。
    """
    by_index = {item.candidate_index: item for item in verdicts.verdicts}
    duplicates = _opinion_duplicate_groups(snapshot.candidates)

    decisions: list[_OpinionDecision] = []
    for position, candidate in enumerate(snapshot.candidates, start=1):
        item = by_index.get(position)
        if item is None:
            decisions.append(
                _OpinionDecision(
                    verdict="WEAK",
                    reason="检测没有对这个候选给出结论",
                    audience_identified=bool(candidate.audience.strip()),
                    overlap_with=[],
                )
            )
            continue

        verdict = item.verdict
        reason = item.reason
        audience_ok = item.audience_identified

        if position in duplicates:
            if verdict == "GROUNDED":
                verdict = "WEAK"
            twin = duplicates[position]
            reason = f"{reason}（与候选 {twin} 的立场集合和受众完全相同）"

        # 受众识别不出来，就不能算「清楚写给谁」。降级而不是直接否掉：
        # 立场是真的，只是还没找准人 —— 这种候选值得留给人看。
        if verdict == "GROUNDED" and not audience_ok:
            verdict = "WEAK"
            reason = f"{reason}（目标受众无法对应到立场池里的具体人群）"

        decisions.append(
            _OpinionDecision(
                verdict=verdict,
                reason=reason,
                audience_identified=audience_ok,
                overlap_with=list(item.overlap_with),
            )
        )
    return decisions


def _opinion_duplicate_groups(candidates: list[_OpinionCandidate]) -> dict[int, int]:
    """找出「立场集合 + 受众」完全相同的候选，返回 {重复者: 第一个出现的序号}。"""
    seen: dict[tuple[frozenset[UUID], str], int] = {}
    duplicates: dict[int, int] = {}
    for position, candidate in enumerate(candidates, start=1):
        key = (frozenset(candidate.stance_ids), candidate.audience.strip())
        first = seen.get(key)
        if first is not None:
            duplicates[position] = first
            continue
        seen[key] = position
    return duplicates


async def _opinion_apply(
    snapshot: _OpinionSnapshot,
    decisions: list[_OpinionDecision],
    run_id: UUID,
) -> tuple[list[UUID], list[UUID]]:
    """写回结论：不合格的置 REJECTED，其余保留原状态。

    状态只在这里改一次。``brief.opinion`` 会同时写进覆盖率，
    这样「当时舆论池里有什么」和「这个候选被怎么判」能一起回看。
    """
    checked_at = datetime.now(UTC).isoformat()
    rejected: list[UUID] = []
    kept: list[UUID] = []
    rejected_rows: list[dict[str, Any]] = []
    kept_rows: list[dict[str, Any]] = []

    for candidate, decision in zip(snapshot.candidates, decisions, strict=True):
        brief = dict(candidate.brief)
        brief["opinion"] = {
            "checked": True,
            "verdict": decision.verdict,
            "reason": decision.reason,
            "audience_identified": decision.audience_identified,
            "overlap_with": decision.overlap_with,
            "coverage": snapshot.coverage,
            "checked_at": checked_at,
            "run_id": str(run_id),
        }
        if decision.verdict == "UNGROUNDED":
            rejected.append(candidate.id)
            rejected_rows.append(
                {"id": candidate.id, "brief": brief, "status": TopicStatus.REJECTED}
            )
        else:
            kept.append(candidate.id)
            kept_rows.append({"id": candidate.id, "brief": brief})

    async with WorkerSession() as session:
        if kept_rows:
            await session.execute(
                update(Topic).execution_options(synchronize_session=False), kept_rows
            )
        if rejected_rows:
            await session.execute(
                update(Topic).execution_options(synchronize_session=False), rejected_rows
            )
        await session.flush()

    return rejected, kept


async def _opinion_load(workspace_id: UUID, seed_task_id: UUID) -> _OpinionSnapshot:
    with bind_worker_tenant(workspace_id=workspace_id):
        async with WorkerSession() as session:
            stances = list(
                (
                    await session.execute(
                        select(OpinionStance)
                        .where(
                            OpinionStance.workspace_id == workspace_id,
                            OpinionStance.seed_task_id == seed_task_id,
                        )
                        .order_by(OpinionStance.created_at, OpinionStance.id)
                    )
                ).scalars()
            )
            topics = list(
                (
                    await session.execute(
                        select(Topic)
                        .where(
                            Topic.workspace_id == workspace_id,
                            Topic.seed_task_id == seed_task_id,
                            Topic.status.in_((TopicStatus.CANDIDATE, TopicStatus.RECOMMENDED)),
                        )
                        .order_by(Topic.created_at, Topic.id)
                        .limit(_OPINION_MAX_CANDIDATES)
                    )
                ).scalars()
            )

            links: dict[UUID, list[UUID]] = {}
            if topics:
                rows = (
                    await session.execute(
                        select(TopicStance.topic_id, TopicStance.stance_id).where(
                            TopicStance.topic_id.in_([item.id for item in topics])
                        )
                    )
                ).all()
                for topic_id, stance_id in rows:
                    links.setdefault(topic_id, []).append(stance_id)

            candidates = [
                _OpinionCandidate(
                    id=item.id,
                    title=item.title,
                    angle=str((item.brief or {}).get("angle") or ""),
                    audience=str((item.brief or {}).get("audience") or ""),
                    thesis=str((item.brief or {}).get("thesis") or ""),
                    stance_ids=tuple(links.get(item.id, ())),
                    brief=dict(item.brief or {}),
                )
                for item in topics
            ]

            event_ids = {item.event_id for item in stances}
            event_rows = (
                (
                    await session.execute(
                        select(ExternalEvent.url, ExternalEvent.source_kind).where(
                            ExternalEvent.id.in_(event_ids),
                            ExternalEvent.workspace_id == workspace_id,
                        )
                    )
                ).all()
                if event_ids
                else []
            )

    # 来源构成按**材料**算，不按立场算：一篇材料抽三条立场，它仍然只代表
    # 一个人的一次发言。用 URL 现算而不是读列，是为了让改分类表立刻生效
    # （存量数据的 source_kind 是当时判的，规则改了它不会自动跟着变）。
    kind_counts: Counter[str] = Counter()
    for url, stored_kind in event_rows:
        kind, _rule = sources.classify(url) if url else (stored_kind or "UNKNOWN", "stored")
        kind_counts[kind] += 1
    doc_total = sum(kind_counts.values())

    camp_counts = Counter(item.camp for item in stances)
    coverage = {
        "doc_count": len(event_ids),
        "source_count": len({url for url, _ in event_rows if url}),
        "stance_count": len(stances),
        "camp_counts": {
            camp: camp_counts[camp] for camp in _OPINION_CAMP_ORDER if camp_counts[camp]
        },
        "missing_camps": [camp for camp in _OPINION_CAMP_ORDER if not camp_counts[camp]],
        # 「谁在说话」的构成。全是 MEDIA 时，camp_counts 只是「几篇文章站哪边」，
        # 不是「多少人站哪边」—— 这个区别以前在数据里根本看不出来。
        "source_mix": {kind: kind_counts[kind] for kind in SOURCE_KINDS if kind_counts[kind]},
        "ugc_ratio": round(kind_counts["UGC"] / doc_total, 2) if doc_total else 0.0,
    }
    return _OpinionSnapshot(stances=stances, candidates=candidates, coverage=coverage)


async def _opinion_enqueue_scoring(task: TaskContext, seed_task_id: UUID) -> UUID | None:
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            created = await create_task(
                session,
                workspace_id=task.workspace_id,

                created_by=task.created_by,
                payload=TaskCreate(
                    task_type="score_topics",
                    input={"seed_task_id": str(seed_task_id)},
                    assigned_agent="scorer",
                    priority=task.priority,
                    dedup_key=f"{seed_task_id}:score",
                ),
            )
    return created.id


def _opinion_max_cost(task: TaskContext) -> Decimal:
    raw = task.input.get("max_cost")
    return Decimal(str(raw)) if raw is not None else Decimal("0.3")


