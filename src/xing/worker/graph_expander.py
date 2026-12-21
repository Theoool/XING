"""expander 的 worker handler 与检索/落库适配器（D1）。

图本身只表达流程；这里把既有检索、轨迹、立场与候选持久化 helper 适配成
``GraphContext.service``。这样双轨期间不复制业务落库逻辑，旧 legacy 仍
原样保留。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, cast
from uuid import UUID

import structlog

from xing.agents import schemas as legacy_schemas
from xing.core.errors import NonRetryableError
from xing.graphs.expander import AGENT_NAME, GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.state import current_context
from xing.schemas.expander import OpinionPlan
from xing.schemas.search_doc import SearchDocState
from xing.search import SearchConfigError, SearchError, build_searcher
from xing.search.sources import SOURCE_KINDS
from xing.worker import graph_expander_support as legacy
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


def _doc_state(item: legacy._Doc) -> dict[str, Any]:
    return SearchDocState(
        index=item.index,
        identity=item.doc.identity,
        title=item.doc.title,
        url=item.doc.url or "",
        source=item.doc.source,
        source_label=item.doc.source_label or "",
        snippet=item.doc.snippet,
        published_at=item.doc.published_at.isoformat() if item.doc.published_at else None,
        source_kind=item.source_kind,
        event_id=str(item.event_id),
    ).model_dump(mode="json")


def _as_mapping(item: Any) -> dict[str, Any]:
    if hasattr(item, "model_dump"):
        return dict(item.model_dump())
    return dict(item)


def _mix_from_state(docs: list[Any]) -> dict[str, int]:
    counts = Counter(str(_as_mapping(item).get("source_kind") or "UNKNOWN") for item in docs)
    return {kind: counts[kind] for kind in SOURCE_KINDS if counts[kind]}


def _stance_from_state(item: Any) -> legacy.Stance:
    data = _as_mapping(item)
    return legacy.Stance(
        event_id=UUID(str(data["event_id"])),
        label=str(data.get("label") or ""),
        camp=str(data.get("camp") or ""),
        claim=str(data.get("claim") or ""),
        audience=str(data.get("audience") or ""),
        quote=str(data.get("quote") or ""),
    )



def _build_searcher(run_id: UUID) -> Any:
    """建 searcher；配置错是终态（重试不会变对），转成 NonRetryableError。"""
    try:
        return build_searcher(run_id=run_id, step_no=0)
    except SearchConfigError as exc:
        raise NonRetryableError(str(exc), code="SEARCH_NOT_CONFIGURED") from exc

class ExpanderOps:
    """把 legacy expander helper 包装成图可调用的 IO 边界。"""

    def __init__(self, task: TaskContext, seed_type: str) -> None:
        self.task = task
        self.seed_type = seed_type

    async def resolve_seed(self, task_input: dict[str, object]) -> dict[str, object]:
        seed_text, seed_event_id = await legacy._resolve_seed(self.task, self.seed_type)
        return {
            "seed_text": seed_text,
            "seed_event_id": str(seed_event_id) if seed_event_id else None,
        }

    async def strategy(self) -> dict[str, object] | None:
        return await legacy._active_strategy_config(self.task.workspace_id)

    async def initial_search(self, plan: OpinionPlan, seed_text: str) -> dict[str, object]:
        lplan = [
            legacy_schemas.OpinionQuery(query=item.query, target=item.target)
            for item in plan.queries
        ]
        retrievals = legacy._plan_retrievals(lplan, legacy._seed_core(seed_text))
        ctx = current_context()
        searcher = _build_searcher(ctx.run_id)
        docs, traces = await legacy._search_all(searcher, retrievals)
        await legacy._record_traces(self.task, ctx.run_id, round_no=0, traces=traces)
        stored = await legacy._persist_docs(self.task, docs)
        return {"docs": [_doc_state(item) for item in stored], "provider": searcher.name}

    async def supplement_search(self, queries: list[str], exclude: list[str]) -> dict[str, object]:
        ctx = current_context()
        searcher = _build_searcher(ctx.run_id)
        retrievals = [legacy._Retrieval(text=query, layer="SUPPLEMENT") for query in queries]
        try:
            docs, traces = await legacy._search_all(
                searcher,
                retrievals,
                limit=legacy.MAX_SUPPLEMENT_DOCS,
                exclude=set(exclude),
            )
            await legacy._record_traces(self.task, ctx.run_id, round_no=1, traces=traces)
        except SearchError as exc:
            log.warning("graph.expander_supplement_failed", error=str(exc)[:200])
            return {"docs": [], "provider": searcher.name}
        stored = await legacy._persist_docs(self.task, docs)
        return {"docs": [_doc_state(item) for item in stored], "provider": searcher.name}

    async def persist(self, state: dict[str, object]) -> dict[str, object]:
        raw_stances = cast(list[Any], state.get("stances") or [])
        stances = [_stance_from_state(item) for item in raw_stances]
        stance_ids = await legacy._persist_stances(self.task, stances)
        raw_grounded = cast(list[Any], state.get("grounded") or [])
        grounded: list[legacy._Grounded] = []
        for raw in raw_grounded:
            item = _as_mapping(raw)
            candidate = legacy_schemas.GroundedCandidate.model_validate(item)
            grounded.append(
                legacy._Grounded(
                    candidate=candidate,
                    indexes=tuple(int(index) for index in item.get("stance_indexes") or []),
                )
            )
        docs = cast(list[Any], state.get("docs") or [])
        supplement_docs = cast(list[Any], state.get("supplement_docs") or [])
        supplement_stances = [
            _stance_from_state(item)
            for item in cast(list[Any], state.get("supplement_stances") or [])
        ]
        supplement = legacy._Supplement(
            queries=tuple(
                str(item) for item in cast(list[object], state.get("supplement_queries") or [])
            ),
            docs=len(supplement_docs),
            source_mix=_mix_from_state(supplement_docs),
            stances=tuple(supplement_stances),
            dropped_stances=cast(int, state.get("supplement_dropped") or 0),
            duplicate_stances=cast(int, state.get("supplement_duplicate") or 0),
            missing_before=tuple(
                str(item) for item in cast(list[object], state.get("missing_before") or [])
            ),
            missing_after=tuple(
                str(item) for item in cast(list[object], state.get("missing_after") or [])
            ),
        )
        seed_event_id = state.get("seed_event_id")
        topic_ids = await legacy._persist(
            self.task,
            grounded,
            stances,
            stance_ids,
            UUID(str(seed_event_id)) if seed_event_id else None,
            current_context().run_id,
            provider=str(state.get("provider") or "unknown"),
            doc_count=len(docs) + len(supplement_docs),
            source_mix=legacy._merge_mix(_mix_from_state(docs), _mix_from_state(supplement_docs)),
            supplement=supplement,
        )
        return {"topic_ids": [str(item) for item in topic_ids]}


@graph_handler("expand_topics")
async def handle_expand_topics(task: TaskContext) -> dict[str, Any]:
    seed_type = str(task.input.get("seed_type") or "event").strip().lower()
    count = legacy._clamp(int(task.input.get("count") or legacy.DEFAULT_COUNT))
    reused = await legacy._existing_topics(task)
    if reused:
        return {"topic_ids": [str(item) for item in reused], "count": len(reused), "reused": True}
    ops = ExpanderOps(task, seed_type)
    out = await invoke_graph(
        GRAPH,
        task,
        agent_name=AGENT_NAME,
        input={"seed_type": seed_type, "count": count},
        goal="展开选题：检索舆论立场并生成候选",
        max_steps=9,
        max_cost=legacy._max_cost(task),
        service=ops,
    )
    opinion_task_id = await legacy._enqueue_opinion_check(task)
    docs = list(out.get("docs") or [])
    supplement_docs = list(out.get("supplement_docs") or [])
    supplemental = {
        "rounds": 1 if supplement_docs else 0,
        "queries": list(out.get("supplement_queries") or []),
        "new_docs": len(supplement_docs),
        "new_stances": len(out.get("supplement_stances") or []),
        "duplicate_stances": int(out.get("supplement_duplicate") or 0),
        "dropped_stances": int(out.get("supplement_dropped") or 0),
        "missing_before": list(out.get("missing_before") or []),
        "missing_after": list(out.get("missing_after") or []),
    }
    topic_ids = [str(item) for item in out.get("topic_ids") or []]
    return {
        "topic_ids": topic_ids,
        "count": len(topic_ids),
        "run_id": str(out.get("run_id") or ""),
        "stance_count": len(out.get("stances") or []),
        "doc_count": len(docs) + len(supplement_docs),
        "dropped_stances": int(out.get("dropped_stances") or 0),
        "dropped_candidates": int(out.get("dropped_candidates") or 0),
        "provider": str(out.get("provider") or "unknown"),
        "missing_camps": list(out.get("missing_after") or []),
        "supplement": supplemental,
        "opinion_task_id": str(opinion_task_id) if opinion_task_id else None,
        "seed_docs": len(docs) + len(supplement_docs),
    }
