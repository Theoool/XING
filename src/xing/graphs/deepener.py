"""deepener：计划→检索→证据与 brief（task_type=deepen_topic）。

输入：选题 id；输出：evidence/doc 计数与 write/review task id
失败：检索失败或没有材料 → 重试/NonRetryableError；模型输出不合 schema → InvalidOutput
边界：三步流程显式建图；检索、落库与排产只经 context.service。
"""

from __future__ import annotations

from typing import Protocol, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.core.errors import NonRetryableError
from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.deepener import DIGEST_PROMPT, PLAN_PROMPT
from xing.schemas.deepener import DeepenResult, EvidenceItem, SearchPlan
from xing.schemas.search_doc import SearchDocState

AGENT_NAME = "deepener"
MAX_DOCS_IN_PROMPT = 12
MAX_CHARS_PER_DOC = 600
MAX_OUTPUT_TOKENS_PLAN = 600
MAX_OUTPUT_TOKENS_DIGEST = 4000


class DeepenerService(Protocol):
    async def load_topic(self, topic_id: str) -> dict[str, object]: ...
    async def enqueue_existing(self, topic_id: str) -> dict[str, object]: ...
    async def search(self, plan: SearchPlan) -> dict[str, object]: ...
    async def persist(self, state: dict[str, object]) -> dict[str, object]: ...


class DeepenerState(TypedDict, total=False):
    topic_id: str
    topic_title: str
    topic_angle: str
    topic_audience: str
    topic_brief: dict[str, object]
    already_deepened: bool
    plan_prompt: str
    plan: SearchPlan
    docs: list[SearchDocState]
    provider: str
    digest: DeepenResult
    evidence: list[EvidenceItem]
    rejected_quotes: int
    reused: bool
    evidence_count: int
    doc_count: int
    write_task_id: str
    review_task_id: str


def _squash(text: str) -> str:
    return "".join(text.split())


def _render_digest_docs(docs: list[SearchDocState]) -> str:
    return "\n".join(
        f"[{item.index}] {item.title[:120]}\n"
        f"    来源：{item.source}\n"
        f"    原文：{_squash(item.snippet)[:MAX_CHARS_PER_DOC]}"
        for item in docs[:MAX_DOCS_IN_PROMPT]
    )


def validate_evidence(
    digest: DeepenResult, docs: list[SearchDocState]
) -> tuple[list[EvidenceItem], int]:
    by_index = {item.index: item for item in docs}
    accepted: list[EvidenceItem] = []
    seen: set[tuple[int, str]] = set()
    rejected = 0
    for item in digest.evidence:
        target = by_index.get(item.doc_index)
        quote = _squash(item.quote)
        if target is None or not quote or quote not in _squash(target.snippet):
            rejected += 1
            continue
        key = (item.doc_index, quote[:80])
        if key in seen:
            continue
        seen.add(key)
        accepted.append(
            item.model_copy(
                update={"quote": item.quote.strip()[:600], "claim": item.claim.strip()[:300]}
            )
        )
    return accepted, rejected


def fallback_evidence(docs: list[SearchDocState]) -> list[EvidenceItem]:
    """引文全部不合法时，用材料原文兜底为 BACKGROUND，避免假成功。"""
    return [
        EvidenceItem(
            doc_index=item.index,
            role="BACKGROUND",
            quote=item.snippet[:600],
            claim=item.title[:300],
        )
        for item in docs[:3]
    ]


def _as_dict(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, dict) else {}


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float, str)):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    return default


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _ops(runtime: Runtime[GraphContext]) -> DeepenerService:
    if runtime.context.service is None:
        raise RuntimeError("deepener 需要 GraphContext.service")
    return cast(DeepenerService, runtime.context.service)


async def load_topic(state: DeepenerState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    loaded = await _ops(runtime).load_topic(str(state.get("topic_id") or ""))
    return {
        "topic_title": str(loaded.get("title") or ""),
        "topic_angle": str(loaded.get("angle") or ""),
        "topic_audience": str(loaded.get("audience") or ""),
        "topic_brief": _as_dict(loaded.get("brief")),
        "already_deepened": bool(loaded.get("already_deepened")),
        "plan_prompt": str(loaded.get("plan_prompt") or ""),
        "reused": bool(loaded.get("already_deepened")),
    }


def route_after_load(state: DeepenerState) -> str:
    return "reuse_existing" if state.get("already_deepened") else "plan_queries"


async def reuse_existing(state: DeepenerState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    chain = await _ops(runtime).enqueue_existing(str(state.get("topic_id") or ""))
    return {
        "reused": True,
        "write_task_id": str(chain.get("write_task_id") or ""),
        "review_task_id": str(chain.get("review_task_id") or ""),
        "evidence_count": _as_int(chain.get("evidence_count")),
    }


async def plan_queries(state: DeepenerState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    chat = runtime.context.model(
        LlmPurpose.PLAN, prompt=PLAN_PROMPT, max_output_tokens=MAX_OUTPUT_TOKENS_PLAN
    )
    llm = structured(chat, SearchPlan, prompt=PLAN_PROMPT)
    prompt_value = await PLAN_PROMPT.ainvoke({"pack": str(state.get("plan_prompt") or "")})
    return {"plan": await llm.ainvoke(prompt_value)}


async def search_documents(
    state: DeepenerState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    result = await _ops(runtime).search(state["plan"])
    docs = [SearchDocState.model_validate(item) for item in _as_list(result.get("docs"))]
    if not docs:
        raise NonRetryableError("检索没有返回任何材料，无法建立事实基线", code="NO_SEARCH_RESULT")
    return {"docs": docs, "provider": str(result.get("provider") or "unknown")}


async def digest_evidence(
    state: DeepenerState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    docs = list(state.get("docs") or [])
    chat = runtime.context.model(
        LlmPurpose.GENERATE,
        prompt=DIGEST_PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS_DIGEST,
    )
    llm = structured(chat, DeepenResult, prompt=DIGEST_PROMPT)
    prompt_value = await DIGEST_PROMPT.ainvoke(
        {
            "title": str(state.get("topic_title") or ""),
            "angle": str(state.get("topic_angle") or ""),
            "audience": str(state.get("topic_audience") or ""),
            "docs": _render_digest_docs(docs),
        }
    )
    digest = await llm.ainvoke(prompt_value)
    evidence, rejected = validate_evidence(digest, docs)
    if not evidence:
        evidence = fallback_evidence(docs)
    return {"digest": digest, "evidence": evidence, "rejected_quotes": rejected}


async def persist_deepening(
    state: DeepenerState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    result = await _ops(runtime).persist(dict(state))
    return {
        "evidence_count": _as_int(result.get("evidence_count"), len(state.get("evidence") or [])),
        "doc_count": _as_int(result.get("doc_count"), len(state.get("docs") or [])),
        "write_task_id": str(result.get("write_task_id") or ""),
        "review_task_id": str(result.get("review_task_id") or ""),
        "reused": False,
    }


def build_graph() -> CompiledStateGraph[DeepenerState, GraphContext, DeepenerState, DeepenerState]:
    graph = StateGraph(DeepenerState, context_schema=GraphContext)
    graph.add_node("load_topic", load_topic)
    graph.add_node("reuse_existing", reuse_existing)
    graph.add_node("plan_queries", plan_queries)
    graph.add_node("search_documents", search_documents)
    graph.add_node("digest_evidence", digest_evidence)
    graph.add_node("persist_deepening", persist_deepening)
    graph.add_edge(START, "load_topic")
    graph.add_conditional_edges(
        "load_topic",
        route_after_load,
        {"reuse_existing": "reuse_existing", "plan_queries": "plan_queries"},
    )
    graph.add_edge("reuse_existing", END)
    graph.add_edge("plan_queries", "search_documents")
    graph.add_edge("search_documents", "digest_evidence")
    graph.add_edge("digest_evidence", "persist_deepening")
    graph.add_edge("persist_deepening", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = [
    "AGENT_NAME",
    "GRAPH",
    "DeepenerState",
    "build_graph",
    "fallback_evidence",
    "validate_evidence",
]
