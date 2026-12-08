"""GEPA 的离线种子：从已确认的反馈里挖规则候选，做三目标 Pareto。

真正的 GEPA 需要「生成 → 评测 → 变异」的回路，而这条回路必须有模型与
校准集。这里先把**不需要生成**的那一半做扎实：

1. 把 ``CONSUMED`` 的改写事件按 ``signal`` 聚合成权重；
2. 每个信号对应一条可执行规则；
3. 生成单规则与组合规则候选；
4. 按「覆盖率 / 与指纹的冲突 / 紧凑度」三目标求 Pareto 前沿。

它不写档案、不改 prompt。输出是给人看的候选，应用与否由 ``derive_voice``
之外的决策负责 —— 优化一个测不准的目标，只会更快地测不准。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: 信号 → 可执行规则。只收 VOICE/TONE 里的信号；其他类型不该进这里。
SIGNAL_RULES: dict[str, str] = {
    "add_first_person": "多用第一人称，直接下判断。",
    "remove_first_person": "少用第一人称，把判断交给事实。",
    "prefer_concrete_expression": "少用抽象动词（进行/实现/赋能），多写具体动作。",
    "prefer_shorter_sentences": "句子更短，长短句交替。",
    "prefer_longer_explanations": "关键处用长句把条件讲完。",
    "soften": "少用绝对化表述（一定、必然、从来）。",
    "harden": "判断更确定，少用模糊限制语。",
    "address_reader": "多把读者拉进来（你会发现、你可能）。",
    "calm_down": "少用感叹号。",
    "amp_up": "需要强调时可以用感叹号。",
    "wording_preference": "优先作者改写后的措辞，不回到同义的通用表达。",
    "reorganize_paragraphs": "按作者改后的顺序组织段落。",
}

#: 最多几张规则进一个候选。超过三张，模型会开始「按清单写作」。
MAX_RULES = 3


@dataclass(frozen=True, slots=True)
class Candidate:
    signals: tuple[str, ...]
    rules: tuple[str, ...]

    @property
    def key(self) -> str:
        return "|".join(self.signals)


def signal_weights(events: list[dict[str, Any]]) -> dict[str, float]:
    """按置信度累加每个信号。重复出现的信号更值得变成规则。"""
    weights: dict[str, float] = {}
    for event in events:
        signal = str(event.get("signal") or "").strip()
        if signal not in SIGNAL_RULES:
            continue
        weights[signal] = weights.get(signal, 0.0) + float(event.get("confidence") or 0.5)
    return weights


def mine(weights: dict[str, float]) -> list[Candidate]:
    """单规则 + 两两组合 + 前三组合。只保留有权重的信号。"""
    ordered = [
        signal
        for signal, _ in sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    ]
    picked: list[Candidate] = []
    seen: set[str] = set()

    def add(signals: tuple[str, ...]) -> None:
        key = "|".join(signals)
        if key in seen:
            return
        seen.add(key)
        picked.append(Candidate(signals=signals, rules=tuple(SIGNAL_RULES[s] for s in signals)))

    for signal in ordered:
        add((signal,))
    for index, left in enumerate(ordered):
        for right in ordered[index + 1 :]:
            add((left, right))
    if len(ordered) >= 3:
        add(tuple(ordered[:3]))
    return picked


def score(
    candidate: Candidate,
    weights: dict[str, float],
    fingerprint: dict[str, Any],
) -> dict[str, Any]:
    """三目标：覆盖率越高越好、冲突越低越好、规则越短越好。"""
    total = sum(weights.values()) or 1.0
    coverage = sum(weights.get(signal, 0.0) for signal in candidate.signals) / total
    conflict = max((_conflict(signal, fingerprint) for signal in candidate.signals), default=0.0)
    chars = len("".join(candidate.rules))
    compactness = max(0.0, 1.0 - chars / 240.0)
    value = round(0.7 * coverage + 0.2 * compactness - 0.4 * conflict, 4)
    return {
        "signals": list(candidate.signals),
        "rules": list(candidate.rules),
        "coverage": round(coverage, 4),
        "conflict": round(conflict, 4),
        "compactness": round(compactness, 4),
        "score": value,
    }


def pareto(scored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """非支配解：覆盖率不低、冲突不高、紧凑度不低，且至少一项严格更好。"""
    front: list[dict[str, Any]] = []
    for item in scored:
        dominated = False
        for other in scored:
            if other is item:
                continue
            if (
                other["coverage"] >= item["coverage"]
                and other["conflict"] <= item["conflict"]
                and other["compactness"] >= item["compactness"]
                and (
                    other["coverage"] > item["coverage"]
                    or other["conflict"] < item["conflict"]
                    or other["compactness"] > item["compactness"]
                )
            ):
                dominated = True
                break
        if not dominated:
            front.append(item)
    return sorted(front, key=lambda item: (-item["score"], item["signals"]))


def _conflict(signal: str, fingerprint: dict[str, Any]) -> float:
    """规则与作者已有指纹是否打架。打架的规则不该被优化器偏好。"""
    sentence = fingerprint.get("sentence") or {}
    person = fingerprint.get("person") or {}
    rhetoric = fingerprint.get("rhetoric") or {}
    first = float(person.get("first") or 0)
    mean = float(sentence.get("mean") or 0)
    absolute = float(rhetoric.get("absolute") or 0)

    if signal == "add_first_person" and first < 0.08:
        return 1.0
    if signal == "remove_first_person" and first > 0.35:
        return 1.0
    if signal == "prefer_shorter_sentences" and 0 < mean < 14:
        return 1.0
    if signal == "prefer_longer_explanations" and mean > 32:
        return 1.0
    if signal == "soften" and absolute > 0.05:
        return 1.0
    if signal == "harden" and absolute < 0.02:
        return 1.0
    if signal == "address_reader" and float(person.get("second") or 0) < 0.03:
        return 1.0
    return 0.0


__all__ = [
    "MAX_RULES",
    "SIGNAL_RULES",
    "Candidate",
    "mine",
    "pareto",
    "score",
    "signal_weights",
]
