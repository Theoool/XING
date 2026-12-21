"""deepener 的 worker handler 与检索/落库适配器（D2）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast
from uuid import UUID

from xing.agents import schemas as legacy_schemas
from xing.core.errors import NonRetryableError
from xing.graphs.deepener import AGENT_NAME, GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.state import current_context
from xing.schemas.deepener import DeepenResult, EvidenceItem, SearchPlan
from xing.schemas.search_doc import SearchDocState
from xing.search import SearchDoc, build_searcher
from xing.worker import graph_deepener_support as legacy
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler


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
        source_kind="UNKNOWN",
        event_id=str(item.event_id),
    ).model_dump(mode="json")


def _as_mapping(item: Any) -> dict[str, Any]:
    if hasattr(item, "model_dump"):
        return dict(item.model_dump())
    return dict(item)


def _doc_from_state(item: Any) -> legacy._Doc:
    state = SearchDocState.model_validate(_as_mapping(item))
    published = datetime.fromisoformat(state.published_at) if state.published_at else None
    doc = SearchDoc(
        title=state.title,
        snippet=state.snippet,
        url=state.url or None,
        source_label=state.source_label or None,
        published_at=published,
    )
    return legacy._Doc(
        index=state.index,
        doc=doc,
        event_id=UUID(str(state.event_id or "00000000-0000-0000-0000-000000000000")),
    )


def _evidence_from_state(
    items: list[dict[str, Any]], docs: list[legacy._Doc]
) -> list[legacy.Evidence]:
    by_index = {item.index: item for item in docs}
    accepted: list[legacy.Evidence] = []
    for raw in items:
        item = EvidenceItem.model_validate(_as_mapping(raw))
        target = by_index.get(item.doc_index)
        if target is None:
            continue
        accepted.append(
            legacy.Evidence(
                event_id=target.event_id,
                role=item.role,
                weight=legacy.ROLE_WEIGHT[item.role],
                quote=item.quote,
                claim=item.claim,
            )
        )
    return legacy._dedupe_evidence(accepted)


class DeepenerOps:
    def __init__(self, task: TaskContext) -> None:
        self.task = task

    async def load_topic(self, topic_id: str) -> dict[str, object]:
        topic = await legacy._load_topic(self.task, UUID(topic_id))
        brief = dict(topic.brief or {})
        already = legacy._is_deepened(topic)
        return {
            "title": topic.title,
            "angle": brief.get("angle") or "",
            "audience": brief.get("audience") or "",
            "brief": brief,
            "already_deepened": already,
            "plan_prompt": "" if already else await legacy._plan_prompt(self.task, topic),
        }

    async def enqueue_existing(self, topic_id: str) -> dict[str, object]:
        topic = await legacy._load_topic(self.task, UUID(topic_id))
        chain = await legacy._maybe_enqueue_generation(self.task, topic, topic.brief or {})
        return {
            **chain,
            "evidence_count": len((topic.brief or {}).get("evidence_refs") or []),
        }

    async def search(self, plan: SearchPlan) -> dict[str, object]:
        ctx = current_context()
        searcher = build_searcher(run_id=ctx.run_id, step_no=0)
        lplan = legacy_schemas.SearchPlan.model_validate(plan.model_dump())
        docs = await legacy._search_all(searcher, lplan)
        stored = await legacy._persist_docs(self.task, docs)
        return {"docs": [_doc_state(item) for item in stored], "provider": searcher.name}

    async def persist(self, state: dict[str, object]) -> dict[str, object]:
        topic = await legacy._load_topic(self.task, UUID(str(state.get("topic_id") or "")))
        docs = [
            _doc_from_state(item) for item in cast(list[dict[str, Any]], state.get("docs") or [])
        ]
        raw_digest = state.get("digest")
        digest = (
            raw_digest
            if isinstance(raw_digest, DeepenResult)
            else DeepenResult.model_validate(raw_digest or {})
        )
        evidence = _evidence_from_state(
            cast(list[dict[str, Any]], state.get("evidence") or []), docs
        )
        raw_plan = state.get("plan")
        plan = (
            raw_plan
            if isinstance(raw_plan, SearchPlan)
            else SearchPlan.model_validate(raw_plan or {})
        )
        lplan = legacy_schemas.SearchPlan.model_validate(plan.model_dump())
        provider = str(state.get("provider") or "unknown")
        run_id = current_context().run_id
        brief = legacy._build_brief(
            topic=topic,
            digest=digest,  # type: ignore[arg-type]
            evidence=evidence,
            plan=lplan,
            provider=provider,
            doc_count=len(docs),
            run_id=run_id,
            rejected=cast(int, state.get("rejected_quotes") or 0),
        )
        await legacy._write_evidence(self.task, topic.id, evidence)
        spans = await legacy._write_provenance(self.task, topic.id, evidence)
        brief.setdefault("search", {})["fulltext_spans"] = spans
        await legacy._write_brief(self.task, topic, brief, evidence)
        if provider != "stub":
            await legacy._enqueue_full_text(
                self.task, [item.event_id for item in docs if item.doc.url]
            )
        chain = await legacy._maybe_enqueue_generation(self.task, topic, brief)
        return {
            "evidence_count": len(evidence),
            "doc_count": len(docs),
            **chain,
        }


@graph_handler("deepen_topic")
async def handle_deepen_topic(task: TaskContext) -> dict[str, Any]:
    raw = task.input.get("topic_id")
    if not raw:
        raise NonRetryableError("deepen_topic 需要 input.topic_id", code="MISSING_TOPIC_ID")
    # 已经深入过就不再搜、不再生成（也不开新 run —— 否则重跑撞 agent_runs 唯一键）。
    # 但仍要确保「写 + 审」已经排上：brief 落库与排产是两次提交，中间崩溃会让重跑停在这里。
    topic_uuid = UUID(str(raw))
    topic = await legacy._load_topic(task, topic_uuid)
    if legacy._is_deepened(topic):
        chain = await legacy._maybe_enqueue_generation(task, topic, topic.brief or {})
        return {
            "topic_id": str(topic_uuid),
            "stage": "DEEPENED",
            "reused": True,
            "evidence_count": len((topic.brief or {}).get("evidence_refs") or []),
            "doc_count": 0,
            "provider": "reused",
            "run_id": "",
            **{k: str(v) for k, v in chain.items() if isinstance(v, (str, int))},
        }
    ops = DeepenerOps(task)
    out = await invoke_graph(
        GRAPH,
        task,
        agent_name=AGENT_NAME,
        input={"topic_id": str(raw)},
        goal="深入选题：检索事实、抽取证据并生成 brief",
        max_steps=5,
        max_cost=legacy._max_cost(task),
        service=ops,
    )
    return {
        "topic_id": str(out.get("topic_id") or raw),
        "stage": "DEEPENED",
        "reused": bool(out.get("reused")),
        "evidence_count": int(out.get("evidence_count") or 0),
        "doc_count": int(out.get("doc_count") or 0),
        "provider": str(out.get("provider") or "unknown"),
        "run_id": str(out.get("run_id") or ""),
        "write_task_id": str(out.get("write_task_id") or ""),
        "review_task_id": str(out.get("review_task_id") or ""),
    }
