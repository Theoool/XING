"""阶段上下文包（Context Pack）。

每个包只装这一阶段真正要看的材料，并有明确的「不装什么」：

- ``ResearchPack``：给检索规划。装立场与缺口，不装风格规则。
- ``ReviewPack``：给评审。装论点、反例、证据缺口与机检结果，不装检索日志。

包是纯数据 + ``render()``，因此可单测、可快照、可 diff —— 提示词里
「为什么模型没看到反例」从此有一个可检查的答案。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class StanceView:
    label: str
    camp: str
    claim: str


@dataclass(frozen=True, slots=True)
class ResearchPack:
    """检索规划的输入。"""

    title: str
    angle: str = ""
    audience: str = ""
    thesis: str = ""
    why_now: str = ""
    stances: tuple[StanceView, ...] = ()
    missing_camps: tuple[str, ...] = ()
    source_mix: dict[str, int] = field(default_factory=dict)

    def render(self) -> str:
        lines = [f"选题：{self.title}"]
        for label, value in (
            ("角度", self.angle),
            ("目标读者", self.audience),
            ("暂定论点", self.thesis),
            ("为什么现在写", self.why_now),
        ):
            if value:
                lines.append(f"{label}：{value}")

        if self.stances:
            lines.append("")
            lines.append("已有立场（上一阶段已经检索到，不要重复查）：")
            for stance in self.stances[:12]:
                lines.append(f"- [{stance.camp}] {stance.label}：{stance.claim}")
        else:
            lines.append("")
            lines.append("已有立场：（上一阶段没有采到可用立场）")

        if self.source_mix:
            mix = "，".join(f"{key} {value}" for key, value in sorted(self.source_mix.items()))
            lines.append(f"材料来源分布：{mix}")

        if self.missing_camps:
            lines.append(f"缺口（上一阶段没有搜到的阵营）：{'、'.join(self.missing_camps)}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ReviewPack:
    """评审的输入。缺任何一项，评审就只能凭「读起来顺不顺」打分。"""

    title: str
    content_type: str
    body: str
    goal: str = ""
    audience_state: str = ""
    thesis: str = ""
    counterpoints: tuple[str, ...] = ()
    evidence_gaps: tuple[str, ...] = ()
    facts: str = ""
    title_candidates: str = ""
    focus: str = ""
    checks: dict[str, Any] = field(default_factory=dict)
    max_body_chars: int = 6000

    def render(self) -> str:
        body = self.body[: self.max_body_chars]
        note = (
            ""
            if len(self.body) <= self.max_body_chars
            else f"\n（正文过长，以下为前 {self.max_body_chars} 字）"
        )
        lines = [
            f"标题：{self.title}",
            f"类型：{self.content_type}",
            f"审核要点：\n{self.focus or '（未提供，按通用标准审核）'}",
            "",
        ]
        if self.goal or self.audience_state:
            lines.append("简报承诺（这篇答应读者的事）：")
            if self.goal:
                lines.append(f"- 目标：{self.goal}")
            if self.audience_state:
                lines.append(f"- 读者状态：{self.audience_state}")
        if self.thesis:
            lines.append(f"- 核心论点：{self.thesis}")
        lines.append("")
        if self.counterpoints:
            lines.append("必须回应的反例（正文若没回应，记 issue）：")
            lines.extend(f"- {item}" for item in self.counterpoints)
        else:
            lines.append("必须回应的反例：（写作时没有记录反例）")
        lines.append("")
        if self.evidence_gaps:
            lines.append("证据缺口（写作时已声明，正文不得假装已解决）：")
            lines.extend(f"- {item}" for item in self.evidence_gaps)
            lines.append("")
        if self.checks:
            parts = []
            for key, value in self.checks.items():
                parts.append(f"{key}={value}")
            lines.append("机检结果：" + "，".join(parts))
            lines.append("")
        lines.append(f"事实基线（正文不得超出它）：\n{self.facts or '（本次没有调研材料）'}")
        lines.append("")
        lines.append(f"标题候选与承诺：\n{self.title_candidates or '（本次没有标题候选）'}")
        lines.append("")
        lines.append(f"正文{note}：\n{body}")
        return "\n".join(lines)
