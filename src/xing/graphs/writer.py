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

#: 「一句一段」的判定：一段只有一个句子、且短于这个字数。
#: 只拦这种，不再拿「平均段长 37 字」当硬指标 —— 那个数是从「一句一行」的
#: 抓取排版量出来的，拿它回炉只会把稿子切成等距的 49 段（实测 slop 反而升高）。
FORM_ONE_SENTENCE_CHARS = 40

#: 「一句一段」的段落占比达到它，才判碎段。
FORM_FRAGMENT_SHARE = 0.5

#: 段数少于这个数不做碎段判定（太短的稿子占比没有统计意义）。
FORM_MIN_PARAGRAPHS = 8

#: 碎段合并目标：一段攒到 ~45 字左右就断开（纯排版操作，不调模型）。
FORM_MERGE_TARGET_CHARS = 45

#: 一句话的边界（句末标点 + 紧跟的收尾引号/括号）。
_SENTENCE_END = re.compile(r"[。！？!?…]+[」』”’）)]*")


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
    #: 篇幅机检区间（由 prepare 按 content_type 给出；缺省时不查篇幅）。
    length_floor: int | None
    length_ceiling: int | None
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


def body_metrics(draft: str) -> dict[str, object]:
    """正文形态：字数（非空白字符）、段数、平均段长。

    段 = 非空且非标题（``#`` 开头）的行。与 ``content.length`` 的字数口径一致
    （去空白计字符，标点计入）。
    """
    paragraphs = [
        line.strip()
        for line in draft.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    lengths = [len("".join(p.split())) for p in paragraphs]
    mean = round(sum(lengths) / len(lengths), 1) if lengths else 0.0
    return {
        "chars": len("".join(draft.split())),
        "paragraphs": len(paragraphs),
        "mean_paragraph": mean,
    }


def format_issue(
    draft: str,
    *,
    floor: int | None = None,
    ceiling: int | None = None,
    metrics: Mapping[str, object] | None = None,
) -> dict[str, object] | None:
    """程序级形态校验：只拦三类硬伤 —— 字数低于下限、超过上限、一句一段。

    以前篇幅只写在提示词里，模型写短了照样落库（实测 1365 字低于 1400 下限）。
    但形态检查不拿「平均段长」当尺子：那个数来自「一句一行」的抓取排版，
    实测把 29 段 / 均 63 字的初稿按它切成 49 段 / 均 37 字后更像模板（slop 11→15）。
    所以这里只抓「一句一段」——并且由 ``rewrite_form`` 用纯排版合并处理，不调模型。
    """
    m = dict(metrics) if metrics is not None else body_metrics(draft)
    chars = int(_as_float(m.get("chars")))
    paragraphs = int(_as_float(m.get("paragraphs")))

    if floor is not None and chars < floor:
        return {
            "part": "length",
            "direction": "expand",
            "score": 1.0,
            "instruction": (
                f"这篇正文只有 {chars} 字，低于下限 {floor} 字，视为没写完。"
                "按原写作要求把它补到至少 "
                f"{floor} 字：把材料里还没用上的具体事实、数字、条件、反例和推导写进来，"
                "把已经提到但没展开的那笔账当场算给读者看（拆成哪几项、各占多少）。"
                "保留原有判断和好句子，只补和接；不要重复已有句子，不要用排比、升华或"
                "材料里没有的事实凑字。"
            ),
        }
    if ceiling is not None and chars > ceiling:
        return {
            "part": "length",
            "direction": "trim",
            "score": 1.0,
            "instruction": (
                f"这篇正文有 {chars} 字，超过上限 {ceiling} 字。删掉重复、次要例证和多余修饰，"
                "保留核心事实、数字与论证链条，压到上限以内；不要新增事实。"
            ),
        }
    if paragraphs >= FORM_MIN_PARAGRAPHS:
        parts = _paragraph_texts(draft)
        one_line = sum(1 for part in parts if _is_one_sentence_short(part))
        if one_line / max(1, len(parts)) >= FORM_FRAGMENT_SHARE:
            return {
                "part": "paragraphs",
                "direction": "merge",
                "score": 1.0,
                "instruction": (
                    f"这篇正文有一半以上的段落是一句一段（{one_line} / {paragraphs} 段都是"
                    "单独一个短句）。把只承载半句话或情绪短句的段落并进相邻段，"
                    "让每段有一件完整的事；不改变事实、顺序和篇幅。"
                ),
            }
    return None


def _paragraph_texts(draft: str) -> list[str]:
    """正文的段落（非空、非标题行），与 ``body_metrics`` 同口径。"""
    return [
        line.strip()
        for line in draft.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _is_one_sentence_short(part: str) -> bool:
    """一段只有一个句子，而且短于 ``FORM_ONE_SENTENCE_CHARS``。"""
    clean = "".join(part.split())
    return len(clean) <= FORM_ONE_SENTENCE_CHARS and len(_SENTENCE_END.findall(clean)) <= 1


def reflow_paragraphs(draft: str, target: int = FORM_MERGE_TARGET_CHARS) -> str:
    """把「一句一段」的碎段并回段，不改一个字。

    碎段不需要模型改写：模型一改就会顺手加「首先/其次」或把三段并成一整屏
    （实测均值从 20 直接冲到 246）。这里只做排版级合并：相邻的普通段攒到
    ``target`` 字左右并成一段；标题、列表项、引用块保持独立，不参与合并。
    """
    blocks = [b.strip() for b in re.split(r"\n\s*\n", draft) if b.strip()]
    out: list[str] = []
    current = ""
    for block in blocks:
        head = block.lstrip()
        special = (
            head.startswith("#")
            or head.startswith(">")
            or bool(re.match(r"^(?:[-*+]|\d+[.、)])\s", head))
        )
        if special:
            if current:
                out.append(current)
                current = ""
            out.append(block)
            continue
        if not current:
            current = block
        elif len("".join(current.split())) < target:
            current += block
        else:
            out.append(current)
            current = block
    if current:
        out.append(current)
    return "\n\n".join(out)


def review_draft(
    draft: str,
    recent_works: Sequence[Mapping[str, object]],
    *,
    floor: int | None = None,
    ceiling: int | None = None,
) -> dict[str, object]:
    """判这次稿子要不要改、改哪儿。**纯函数**，所以可以直接单测。

    先查形态（字数下限/上限、段落过碎），再查与最近文章的重合度：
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
    if not draft.strip():
        return review

    metrics = body_metrics(draft)
    review["metrics"] = metrics
    # 只有调用方给了篇幅区间才做形态检查（生产路径一定给；旧调用方只看相似度）。
    issue = (
        format_issue(draft, floor=floor, ceiling=ceiling, metrics=metrics)
        if floor is not None or ceiling is not None
        else None
    )
    if issue is not None:
        review.update(
            needs="form",
            part=issue["part"],
            direction=issue.get("direction"),
            score=issue["score"],
            instruction=issue["instruction"],
        )
        return review

    works = _recent_works(recent_works)
    if not works:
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
    """重新判稿：先查形态（字数、段落），再查开头/结尾/结构像不像最近的文章。"""
    return {
        "review": review_draft(
            str(state.get("draft") or ""),
            list(state.get("recent_works") or []),
            floor=state.get("length_floor"),
            ceiling=state.get("length_ceiling"),
        )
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


async def rewrite_form(
    state: WriterState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """形态回炉：字数不够就补、超了删、段落碎了合并；用原写作要求做依据。

    字数问题把具体差距连同原写作要求交回模型改；碎段只做排版级合并
    （``reflow_paragraphs``），不调模型。候选稿没有朝目标改善就保留原稿，
    避免越改越差。
    """
    item = dict(state.get("review") or {})
    draft = str(state.get("draft") or "")
    before = body_metrics(draft)
    part = str(item.get("part") or "length")
    direction = str(item.get("direction") or "")
    original_prompt = str(state.get("prompt") or "")
    instruction = str(item.get("instruction") or "")
    user = "\n\n".join(
        piece
        for piece in [
            "原写作要求：\n" + original_prompt if original_prompt else "",
            "这是当前正文：\n<<<\n" + draft + "\n>>>",
            "这次只做下面这一件事，其他要求不变：\n" + instruction,
            "只输出修改后的完整正文（Markdown），不要标题，不要解释。",
        ]
        if piece
    )
    record: dict[str, object] = {
        "round": int(state.get("round") or 0),
        "part": part,
        "score": item.get("score"),
        "rewritten": False,
    }
    if direction == "merge":
        # 碎段只做排版级合并，不调模型：改一个字都算改稿，而这里只需要并段。
        merged = reflow_paragraphs(draft)
        after_merge = body_metrics(merged)
        merged_mean = _as_float(after_merge.get("mean_paragraph"))
        before_mean = _as_float(before.get("mean_paragraph"))
        if merged_mean <= before_mean:
            record["error"] = "reflow did not merge paragraphs"
            return {"round": int(state.get("round") or 0) + 1, "history": [record]}
        record.update(
            rewritten=True,
            method="reflow",
            paragraphs_after=int(_as_float(after_merge.get("paragraphs"))),
            mean_paragraph_after=merged_mean,
        )
        return {
            "draft": merged,
            "round": int(state.get("round") or 0) + 1,
            "history": [record],
        }

    chat = runtime.context.model(
        LlmPurpose.REPAIR,
        max_output_tokens=max(1600, int(state.get("max_output_tokens") or 4000)),
        prompt=WRITER_PROMPT,
    )
    messages = await WRITER_PROMPT.ainvoke({"user_prompt": user})
    response = await chat.llm.ainvoke(messages, config=chat.config())
    candidate = strip_citation_markers(str(response.content)).strip()
    if not candidate:
        record["error"] = "empty rewrite"
        return {"round": int(state.get("round") or 0) + 1, "history": [record]}

    after = body_metrics(candidate)
    before_chars = int(_as_float(before.get("chars")))
    after_chars = int(_as_float(after.get("chars")))
    before_mean = _as_float(before.get("mean_paragraph"))
    after_mean = _as_float(after.get("mean_paragraph"))
    if direction == "expand" and after_chars <= before_chars:
        record["error"] = "rewrite did not add length"
        return {"round": int(state.get("round") or 0) + 1, "history": [record]}
    if direction == "trim" and after_chars >= before_chars:
        record["error"] = "rewrite did not cut length"
        return {"round": int(state.get("round") or 0) + 1, "history": [record]}
    record.update(rewritten=True, chars_after=after_chars, mean_paragraph_after=after_mean)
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
    if needs == "edge":
        return "rewrite_edge"
    if needs == "form":
        return "rewrite_form"
    return "rewrite_structure"


# ---------------------------------------------------------------- 构图


def build() -> CompiledStateGraph[WriterState, GraphContext, WriterState, WriterState]:
    graph: StateGraph[WriterState, GraphContext, WriterState, WriterState] = StateGraph(
        WriterState, context_schema=GraphContext
    )
    graph.add_node("prepare", prepare)
    graph.add_node("draft", draft)
    graph.add_node("review", review)
    graph.add_node("rewrite_edge", rewrite_edge)
    graph.add_node("rewrite_form", rewrite_form)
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
            "rewrite_form": "rewrite_form",
            "rewrite_structure": "rewrite_structure",
            "persist": "persist",
        },
    )
    graph.add_edge("rewrite_edge", "review")
    graph.add_edge("rewrite_form", "review")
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
