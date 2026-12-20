"""B 泳道产线单发图的 worker handler（C1）。

每个 handler 只做三件事：调用既有取数/落库 helper 准备输入 → ``invoke_graph``
→ 复用既有业务 helper 落结果。节点本身不碰 DB；灰度开关仍由
``settings.agent_backend`` 控制，默认 legacy。
"""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

import structlog

from xing.agents import opinion as legacy_opinion
from xing.agents import scorer as legacy_scorer
from xing.core.errors import NonRetryableError
from xing.graphs.opinion import AGENT_NAME as OPINION_AGENT
from xing.graphs.opinion import GRAPH as OPINION_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.scorer import AGENT_NAME as SCORER_AGENT
from xing.graphs.scorer import GRAPH as SCORER_GRAPH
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
    candidates = await legacy_scorer._load(task.workspace_id, seed_task_id)
    if not candidates:
        raise NonRetryableError("没有可打分的候选选题", code="NO_CANDIDATES")
    if all(item.relevance_score is not None for item in candidates):
        return {"scored": len(candidates), "reused": True}
    strategy = await legacy_scorer._active_strategy_config(task.workspace_id)
    trend = await legacy_scorer._trend_baseline(task.workspace_id, candidates[0].seed_event_id)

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
        max_cost=legacy_scorer._max_cost(task),
    )
    result = TopicScores.model_validate(out["scores"])
    ranked = await legacy_scorer._apply(candidates, result, trend)  # type: ignore[arg-type]
    recommended = [item["topic_id"] for item in ranked if item["status"] == "RECOMMENDED"]
    return {
        "scored": len(ranked),
        "recommended": recommended,
        "ranking": ranked,
        "run_id": str(out["run_id"]),
    }
