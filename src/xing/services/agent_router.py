"""Two-stage intent router.

Stage 1 is a cheap classifier. v1 uses deterministic keyword rules so tests and
offline runs are reproducible; the same labels are written to
``query_records.intent_kind`` and can later train/replace the classifier.
"""

from __future__ import annotations

from dataclasses import dataclass, field

INTENTS = ("LOOKUP", "STATUS", "PLAN", "CREATE", "EDIT", "REVIEW", "CHITCHAT")

_RULES: dict[str, tuple[str, ...]] = {
    "STATUS": (
        "今天",
        "昨天",
        "做了什么",
        "进度",
        "待办",
        "审批",
        "失败",
        "卡住",
        "状态",
        "怎么样了",
        "多少",
    ),
    "PLAN": ("接下来", "规划", "计划", "先做", "优先级", "建议", "安排"),
    "CREATE": ("写一篇", "生成", "创建", "初稿", "选题", "创意", "文案"),
    "EDIT": ("修改", "润色", "扩写", "缩写", "改写", "变体", "调整"),
    "REVIEW": ("检查", "审核", "评估", "质量", "风险", "合规"),
    "CHITCHAT": ("你好", "谢谢", "在吗"),
}


@dataclass(frozen=True)
class IntentResult:
    intent: str
    confidence: float
    entities: dict[str, str] = field(default_factory=dict)


def classify(query: str) -> IntentResult:
    text = query.strip()
    if not text:
        return IntentResult("CHITCHAT", 0.5)

    hits: list[tuple[str, int]] = []
    for intent, words in _RULES.items():
        matched = sum(1 for word in words if word in text)
        if matched:
            hits.append((intent, matched))
    if not hits:
        return IntentResult("LOOKUP", 0.55)

    hits.sort(key=lambda item: item[1], reverse=True)
    intent, matched = hits[0]
    # Ambiguous: status questions usually start with "今天/最近".
    if (
        len(hits) > 1
        and hits[1][1] == matched
        and any(word in text for word in _RULES["STATUS"])
    ):
        intent = "STATUS"
    confidence = min(0.95, 0.6 + 0.1 * matched)
    return IntentResult(intent, round(confidence, 2))


__all__ = ["INTENTS", "IntentResult", "classify"]
