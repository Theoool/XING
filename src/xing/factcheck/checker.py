"""Deterministic fact-token comparison for source/variant pairs.

This is not a truth oracle. It compares extractable tokens and sentence shape:
numbers, dates, and proper nouns. Semantic equivalence and whether the source
itself is true are explicitly left unchecked.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any

import jieba.posseg as pseg

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;])\s*|\n+")
_DATE_PATTERNS = (
    re.compile(r"(?<!\d)(?:19|20)\d{2}\s*[-/年]\s*\d{1,2}(?:\s*[-/月]\s*\d{1,2}\s*日?)?(?!\d)"),
    re.compile(r"(?<!\d)\d{1,2}\s*月\s*\d{1,2}\s*日?(?!\d)"),
    re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)"),
)
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    r"(?:\s*(?:%|％|万|亿|元|美元|块|年|月|日|天|小时|分钟|秒|岁|倍))?"
)
_EN_PROPER_RE = re.compile(r"\b[A-Z][A-Za-z0-9&.-]{1,}\b")
_SENTENCE_STRIP = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class FactToken:
    kind: str
    value: str
    sentence: str


def check_facts(source_text: str, output_text: str, *, source_version: int) -> dict[str, Any]:
    source_facts = extract_facts(source_text)
    output_facts = extract_facts(output_text)
    source_values = {(fact.kind, fact.value) for fact in source_facts}
    conflicts: list[dict[str, str]] = []
    new_facts: list[str] = []
    seen_new: set[str] = set()

    for fact in output_facts:
        if (fact.kind, fact.value) in source_values:
            continue
        similar = _best_similar_sentence(fact.sentence, source_facts)
        if similar is not None and similar[1] >= 0.55:
            conflict = {
                "type": fact.kind,
                "source": similar[0].value,
                "variant": fact.value,
                "sentence": fact.sentence,
            }
            if conflict not in conflicts:
                conflicts.append(conflict)
        elif fact.value not in seen_new:
            seen_new.add(fact.value)
            new_facts.append(fact.value)

    unchecked: list[str] = []
    if not source_facts or not output_facts:
        unchecked.append("no_extractable_facts")
    unchecked.extend(["semantic_equivalence", "source_truth"])

    return {
        "checked": True,
        "method": "deterministic_tokens_v1",
        "source_version": source_version,
        "conflicts": conflicts,
        "new_facts": new_facts,
        "unchecked": unchecked,
        "passed": not conflicts,
        "fact_count": len(output_facts),
    }


def extract_facts(text: str) -> list[FactToken]:
    sentences = [part.strip() for part in _SENTENCE_SPLIT.split(text or "") if part.strip()]
    facts: list[FactToken] = []
    for sentence in sentences:
        masked = sentence
        for pattern in _DATE_PATTERNS:
            for match in pattern.finditer(sentence):
                value = _normalize(match.group(0))
                facts.append(FactToken("DATE", value, sentence))
            masked = pattern.sub(" ", masked)

        for match in _NUMBER_RE.finditer(masked):
            value = _normalize(match.group(0))
            if value:
                facts.append(FactToken("NUMBER", value, sentence))

        for word, flag in pseg.cut(sentence):
            if flag in {"nr", "ns", "nt", "nz"} and len(word.strip()) >= 2:
                facts.append(FactToken("PROPER", _normalize(word), sentence))
        for match in _EN_PROPER_RE.finditer(sentence):
            value = _normalize(match.group(0))
            if value and value not in {"the", "this", "that", "a", "an"}:
                facts.append(FactToken("PROPER", value, sentence))

    deduped: list[FactToken] = []
    seen: set[tuple[str, str, str]] = set()
    for fact in facts:
        key = (fact.kind, fact.value, fact.sentence)
        if key not in seen:
            seen.add(key)
            deduped.append(fact)
    return deduped


def iter_output_text(value: Any) -> str:
    """Flatten all strings in a Recipe output for scanning."""
    chunks: list[str] = []
    if isinstance(value, str):
        chunks.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            chunks.append(iter_output_text(item))
    elif isinstance(value, list):
        for item in value:
            chunks.append(iter_output_text(item))
    return "\n".join(chunk for chunk in chunks if chunk)


def _best_similar_sentence(
    sentence: str, source_facts: list[FactToken]
) -> tuple[FactToken, float] | None:
    best: tuple[FactToken, float] | None = None
    left = _normalize(sentence)
    for fact in source_facts:
        score = difflib.SequenceMatcher(None, left, _normalize(fact.sentence)).ratio()
        if best is None or score > best[1]:
            best = (fact, score)
    return best


def _normalize(text: str) -> str:
    return _SENTENCE_STRIP.sub("", text).lower()


__all__ = ["FactToken", "check_facts", "extract_facts", "iter_output_text"]
