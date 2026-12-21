"""Expander 的纯校验与提示词渲染辅助（无 IO、可单测）。"""

from __future__ import annotations

import re

from xing.graphs.expander_types import MAX_ROUNDS, ExpanderState
from xing.schemas.expander import (
    GroundedCandidate,
    GroundedCandidates,
    StanceItem,
    StanceSet,
)
from xing.schemas.search_doc import SearchDocState

SUPPLEMENT_CAMPS = ("SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE")
DOCS_IN_PROMPT = 14
MAX_CHARS_PER_DOC = 500
_SEED_LABEL = re.compile(r"^(方向|事件|摘要|来源)[：:]\s*")
_SUPPLEMENT_QUERIES: dict[str, tuple[str, ...]] = {
    "SUPPORT": ("{core} 支持 理由",),
    "OPPOSE": ("{core} 反对 质疑",),
    "CONDITIONAL": ("{core} 有条件 同意 前提",),
    "EXPERIENCE": ("{core} 亲历 经历",),
}


def squash(text: str) -> str:
    return "".join(text.split())


def seed_core(seed_text: str) -> str:
    text = _SEED_LABEL.sub("", seed_text.strip())
    head = re.split(r"[：:，,。；;？?！!\n]", text, maxsplit=1)[0].strip()
    return (head or text)[:40]


def missing_camps(stances: list[StanceItem]) -> list[str]:
    present = {item.camp for item in stances}
    return [camp for camp in SUPPLEMENT_CAMPS if camp not in present]


def supplement_queries(seed_text: str, missing: list[str]) -> list[str]:
    core = seed_core(seed_text)
    out: list[str] = []
    for camp in missing:
        for template in _SUPPLEMENT_QUERIES.get(camp, ()):
            out.append(template.format(core=core))
    return out


def render_docs(docs: list[SearchDocState]) -> str:
    return "\n".join(
        f"[{item.index}] {item.title[:100]}\n"
        f"    来源：{item.source}\n"
        f"    原文：{squash(item.snippet)[:MAX_CHARS_PER_DOC]}"
        for item in docs[:DOCS_IN_PROMPT]
    )


def render_stances(stances: list[StanceItem]) -> str:
    return "\n".join(
        f"[{index}] {item.label}（{item.camp}）\n"
        f"    主张：{item.claim}\n"
        f"    持有者：{item.audience}"
        for index, item in enumerate(stances, start=1)
    )


def validate_stances(raw: StanceSet, docs: list[SearchDocState]) -> tuple[list[StanceItem], int]:
    by_index = {item.index: item for item in docs}
    accepted: list[StanceItem] = []
    rejected = 0
    for item in raw.stances:
        target = by_index.get(item.doc_index)
        quote = squash(item.quote)
        if target is None or not quote or quote not in squash(target.snippet):
            rejected += 1
            continue
        # 统一构造成本模块的 StanceItem（带 event_id 字段）：调用方塞进来的可能是
        # 旧 agents.schemas 的同形对象，model_copy(update=...) 会把 event_id 丢掉。
        accepted.append(
            StanceItem(
                doc_index=item.doc_index,
                label=item.label.strip()[:40],
                camp=item.camp,
                claim=item.claim.strip()[:240],
                audience=item.audience.strip()[:120],
                quote=item.quote.strip()[:400],
                event_id=target.event_id or "",
            )
        )
    return accepted, rejected


def merge_stances(base: list[StanceItem], extra: list[StanceItem]) -> tuple[list[StanceItem], int]:
    seen = {squash(item.label).casefold() for item in base}
    merged = list(base)
    duplicates = 0
    for item in extra:
        key = squash(item.label).casefold()
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        merged.append(item)
    return merged, duplicates


def ground_candidates(
    result: GroundedCandidates, stances: list[StanceItem]
) -> tuple[list[GroundedCandidate], int]:
    kept: list[GroundedCandidate] = []
    dropped = 0
    for candidate in result.candidates:
        indexes = list(
            dict.fromkeys(index for index in candidate.stance_indexes if 1 <= index <= len(stances))
        )
        if not indexes:
            dropped += 1
            continue
        kept.append(candidate.model_copy(update={"stance_indexes": indexes}))
    return kept, dropped


__all__ = [
    "MAX_CHARS_PER_DOC",
    "SUPPLEMENT_CAMPS",
    "ground_candidates",
    "merge_stances",
    "missing_camps",
    "render_docs",
    "render_stances",
    "seed_core",
    "supplement_queries",
    "validate_stances",
]


def route_after_stances(state: ExpanderState) -> str:
    if (
        int(state.get("round") or 0) < MAX_ROUNDS
        and state.get("provider") != "stub"
        and bool(state.get("missing_after"))
    ):
        return "search_supplement"
    return "generate_candidates"


def route_after_supplement(state: ExpanderState) -> str:
    return "extract_supplement" if state.get("supplement_docs") else "generate_candidates"
