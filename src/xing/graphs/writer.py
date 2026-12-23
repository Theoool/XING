"""writer：写稿图（context → draft → 重写循环 → 落库，task_type=write_content，D3）。

流程画成图（而不是藏在 handler 的 if/while 里）：

    START → prepare ─(已有稿件)──────────────────────────────→ persist → END
                    └(新稿)→ draft → review ─┬(开头/结尾太像)→ rewrite_edge ─┐
                                              ├(整篇结构太像)→ rewrite_structure┤
                                              └(没问题/到上限)──→ persist ←─────┘（回 review）

两条边都回 ``review``：改完要**重新判**，不是改完就信 —— 与旧
``writer._reduce_repetition`` 的语义一致（段级先修、修完算结构、结构仍像才重排）。
循环有上限（``MAX_ROUNDS``）：一次段改写 + 一次整篇重排，到此为止。

边界：节点不碰 SQL —— 材料准备与落库都走 ``context.service``（见
``worker/graph_writer.py`` 的适配器）；模型调用走 ``context.model(...)``。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Annotated, Protocol, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.content.evidence import strip_citation_markers
from xing.core.errors import NonRetryableError
from xing.creative import diversity
from xing.graphs.state import GraphContext
from xing.models.runtime import LlmPurpose
from xing.prompts import compose
from xing.prompts.writer import PROMPT as WRITER_PROMPT

AGENT_NAME = "writer"

#: 重写循环上限：段改写一次 + 整篇重排一次（与旧 ``_reduce_repetition`` 相同）。
MAX_ROUNDS = 2

#: 段改写的输出预算（一段话）。
SEGMENT_MAX_OUTPUT = 600

#: 结构重排至少要有这么长才值得做（太短的文章「结构像」没有意义）。
MIN_STRUCTURE_CHARS = 250

#: 整篇重排后至少保留原文的这个比例，否则视为模型把稿子写没了。
STRUCTURE_MIN_RATIO = 0.55


class WriterService(Protocol):
    """图与「材料/落库」之间的唯一接口（实现见 ``worker/graph_writer.py``）。"""

    async def prepare(self, payload: Mapping[str, object]) -> dict[str, object]: ...

    async def persist(self, state: Mapping[str, object], *, run_id: str) -> dict[str, object]: ...


class WriterState(TypedDict, total=False):
    task_id: str
    input: dict[str, object]
    title: str
    content_type: str
    #: 已有稿件（重跑幂等）：不再调模型，只补一次回挂
    reused: bool
    content_id: str
    version_number: int
    actor_id: str
    prompt: str
    max_output_tokens: int
    profile: str
    recent_works: list[dict[str, object]]
    draft: str
    round: int
    review: dict[str, object]
    history: Annotated[list[dict[str, object]], lambda left, right: [*left, *right]]
    result: dict[str, object]


# ---------------------------------------------------------------- 纯函数


def _as_float(value: object) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def _recent_works(items: Sequence[Mapping[str, object]]) -> list[diversity.RecentWork]:
    works: list[diversity.RecentWork] = []
    for item in items:
        raw_shape = item.get("shape")
        works.append(
            diversity.RecentWork(
                title=str(item.get("title") or ""),
                opening=str(item.get("opening") or ""),
                middle=str(item.get("middle") or ""),
                closing=str(item.get("closing") or ""),
                shape=dict(raw_shape) if isinstance(raw_shape, dict) else None,
            )
        )
    return works


def review_draft(draft: str, recent_works: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """判这次稿子要不要改、改哪儿。**纯函数**，所以可以直接单测。

    与旧 ``_reduce_repetition`` 同一套阈值（``diversity`` 里的两个常量）：
    开头/结尾与最近文章字面太像 → 段改写；整篇结构太像 → 整篇重排。
    """
    review: dict[str, object] = {
        "needs": "done",
        "part": None,
        "score": 0.0,
        "matched_title": "",
        "opening_score": 0.0,
        "closing_score": 0.0,
        "structure_score": 0.0,
        "instruction": "",
    }
    works = _recent_works(recent_works)
    if not works or not draft.strip():
        return review

    opening = diversity.first_paragraph(draft)
    closing = diversity.last_paragraph(draft)
    open_score, open_match = diversity.most_similar(
        opening, [(work.title, work.opening) for work in works]
    )
    close_score, close_match = diversity.most_similar(
        closing, [(work.title, work.closing) for work in works]
    )
    shape_score, shape_match = diversity.shape_similarity(draft, works)
    review.update(
        opening_score=open_score,
        closing_score=close_score,
        structure_score=shape_score,
    )

    if max(open_score, close_score) >= diversity.SIMILARITY_THRESHOLD:
        part = "opening" if open_score >= close_score else "closing"
        review.update(
            needs="edge",
            part=part,
            score=max(open_score, close_score),
            matched_title=open_match if part == "opening" else close_match,
            instruction=_edge_instruction(part),
        )
        return review

    if (
        len(draft.strip()) >= MIN_STRUCTURE_CHARS
        and shape_score >= diversity.STRUCTURE_REWRITE_THRESHOLD
    ):
        review.update(
            needs="structure",
            part="structure",
            score=shape_score,
            matched_title=shape_match,
            instruction=_structure_instruction(shape_match),
        )
    return review


def _edge_instruction(part: str) -> str:
    if part == "opening":
        return (
            "这个开头与最近一篇文章太像。保留原意和事实，换一个进入方式；"
            "不要复用其中的具体场景、物件、人物、动作、句式，也不要重复原开头。"
            "不要新增事实、数字或引语。只输出改写后的开头这一段，不要解释。"
        )
    return (
        "这个结尾与最近一篇文章太像。保留原意和事实，换一个收束方式；"
        "不要复用其中的具体场景、物件、人物、动作、句式，也不要重复原结尾。"
        "不要新增事实、数字或引语。只输出改写后的结尾这一段，不要解释。"
    )


def _structure_instruction(match_title: str) -> str:
    return (
        f"这篇正文与最近文章《{match_title}》的结构太像（小标题 / 段落节律 / 首尾功能）。"
        "保留核心判断与既有事实（正文不要写 [n] 引用标记），重排整篇：换一个进入方式，"
        "至少改变两类结构维度（小标题、段落功能、叙事视角或时间线）；"
        "不要复用那篇文章的具体场景、物件、人物、动作、句式，也不要新增事实或引语。"
        "只输出改写后的完整正文 Markdown，不要标题，不要解释。"
    )


# ---------------------------------------------------------------- 节点


async def prepare(state: WriterState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """材料准备：标题/类型/证据/上下文 → 给模型看的 user prompt。"""
    service = runtime.context.service
    if service is None:
        raise NonRetryableError("writer 图缺少 service 适配器", code="MISSING_SERVICE")
    out = await service.prepare(dict(state.get("input") or {}))  # type: ignore[attr-defined]
    return {**out, "round": 0}


async def draft(state: WriterState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """起草：一次生成式调用（system 是整篇公众号写作规范）。"""
    chat = runtime.context.model(
        LlmPurpose.GENERATE,
        max_output_tokens=int(state.get("max_output_tokens") or 4000),
        prompt=WRITER_PROMPT,
    )
    messages = await WRITER_PROMPT.ainvoke({"user_prompt": str(state.get("prompt") or "")})
    response = await chat.llm.ainvoke(messages, config=chat.config())
    text = strip_citation_markers(str(response.content)).strip()
    if not text:
        raise NonRetryableError("模型返回空正文", code="EMPTY_COMPLETION")
    return {"draft": text}


async def review(state: WriterState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """重新判稿：开头/结尾/结构像不像最近的文章。"""
    return {
        "review": review_draft(str(state.get("draft") or ""), list(state.get("recent_works") or []))
    }


async def rewrite_edge(state: WriterState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """段改写：只重写太像的那一段（开头或结尾），其余原样保留。"""
    item = dict(state.get("review") or {})
    draft = str(state.get("draft") or "")
    part = str(item.get("part") or "opening")
    system, prompt = compose.compose_segment(
        position=0,
        total=1,
        target_text=diversity.first_paragraph(draft)
        if part == "opening"
        else diversity.last_paragraph(draft),
        instruction=str(item.get("instruction") or ""),
        profile=str(state.get("profile") or ""),
    )
    chat = runtime.context.model(LlmPurpose.REPAIR, max_output_tokens=SEGMENT_MAX_OUTPUT)
    response = await chat.llm.ainvoke(
        [SystemMessage(content=system), HumanMessage(content=prompt)], config=chat.config()
    )
    parts = [
        piece.strip()
        for piece in re.split(r"\n\s*\n", str(response.content).strip())
        if piece.strip()
    ]
    record: dict[str, object] = {
        "round": int(state.get("round") or 0),
        "part": part,
        "score": item.get("score"),
        "matched_title": item.get("matched_title"),
        "rewritten": False,
    }
    if not parts:
        return {"round": int(state.get("round") or 0) + 1, "history": [record]}
    new_text = strip_citation_markers(parts[0] if part == "opening" else parts[-1])
    body = (
        diversity.replace_first_paragraph(draft, new_text)
        if part == "opening"
        else diversity.replace_last_paragraph(draft, new_text)
    )
    record.update(rewritten=True, new_text=new_text[:200])
    return {"draft": body, "round": int(state.get("round") or 0) + 1, "history": [record]}


async def rewrite_structure(
    state: WriterState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """整篇重排：结构仍像最近的文章时换一套组织方式；没变好就保留原稿。"""
    item = dict(state.get("review") or {})
    draft = str(state.get("draft") or "")
    before = _as_float(item.get("score"))
    works = _recent_works(list(state.get("recent_works") or []))
    system, prompt = compose.compose_revise(
        body=draft,
        instruction=str(item.get("instruction") or ""),
        profile=str(state.get("profile") or ""),
    )
    chat = runtime.context.model(
        LlmPurpose.REPAIR,
        max_output_tokens=min(6000, max(1200, int(len(draft) * 1.7))),
    )
    response = await chat.llm.ainvoke(
        [SystemMessage(content=system), HumanMessage(content=prompt)], config=chat.config()
    )
    candidate = strip_citation_markers(str(response.content)).strip()
    record: dict[str, object] = {
        "round": int(state.get("round") or 0),
        "part": "structure",
        "score": before,
        "rewritten": False,
    }
    floor = max(200, int(len(draft.strip()) * STRUCTURE_MIN_RATIO))
    if not works or len(candidate) < floor:
        record["error"] = "rewritten body too short"
        return {"round": int(state.get("round") or 0) + 1, "history": [record]}
    after, _match = diversity.shape_similarity(candidate, works)
    record["score_after"] = after
    if after >= before:
        record["error"] = "structure did not improve"
        return {"round": int(state.get("round") or 0) + 1, "history": [record]}
    record.update(rewritten=True, matched_title=item.get("matched_title"))
    return {
        "draft": candidate,
        "round": int(state.get("round") or 0) + 1,
        "history": [record],
    }


async def persist(state: WriterState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """落库：写 contents / content_versions、回挂会话、标记 grounding。"""
    service = runtime.context.service
    if service is None:
        raise NonRetryableError("writer 图缺少 service 适配器", code="MISSING_SERVICE")
    out = await service.persist(state, run_id=str(runtime.context.run_id))  # type: ignore[attr-defined]
    # 顶层也放一份 content_id / version_number：agent_runs.output 直接可查（与旧 handler 同口径）
    return {
        "result": out,
        "content_id": out.get("content_id"),
        "version_number": out.get("version_number"),
    }


# ---------------------------------------------------------------- 路由


def route_after_prepare(state: WriterState) -> str:
    """已经有稿（重跑幂等）→ 跳过模型，直接落到「回挂 + 收尾」。"""
    return "skip" if state.get("reused") else "draft"


def route_after_review(state: WriterState) -> str:
    """改不改、改哪儿、还是收尾。循环有上限：到 ``MAX_ROUNDS`` 就收。"""
    needs = str((state.get("review") or {}).get("needs") or "done")
    if needs == "done" or int(state.get("round") or 0) >= MAX_ROUNDS:
        return "persist"
    return "rewrite_edge" if needs == "edge" else "rewrite_structure"


# ---------------------------------------------------------------- 构图


def build() -> CompiledStateGraph[WriterState, GraphContext, WriterState, WriterState]:
    graph: StateGraph[WriterState, GraphContext, WriterState, WriterState] = StateGraph(
        WriterState, context_schema=GraphContext
    )
    graph.add_node("prepare", prepare)
    graph.add_node("draft", draft)
    graph.add_node("review", review)
    graph.add_node("rewrite_edge", rewrite_edge)
    graph.add_node("rewrite_structure", rewrite_structure)
    graph.add_node("persist", persist)
    graph.add_edge(START, "prepare")
    graph.add_conditional_edges(
        "prepare", route_after_prepare, {"draft": "draft", "skip": "persist"}
    )
    graph.add_edge("draft", "review")
    graph.add_conditional_edges(
        "review",
        route_after_review,
        {
            "rewrite_edge": "rewrite_edge",
            "rewrite_structure": "rewrite_structure",
            "persist": "persist",
        },
    )
    graph.add_edge("rewrite_edge", "review")
    graph.add_edge("rewrite_structure", "review")
    graph.add_edge("persist", END)
    return graph.compile()


WRITER_GRAPH = build()

__all__ = [
    "AGENT_NAME",
    "MAX_ROUNDS",
    "WRITER_GRAPH",
    "WriterService",
    "WriterState",
    "build",
    "review_draft",
]
