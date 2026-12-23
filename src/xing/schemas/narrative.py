"""叙事规划（v3）：写稿前先定「怎么讲」—— 2–3 个叙事骨架 + 选一个。

存在 ``topics.brief["narrative"]``（沿用 brief 的 JSONB，不新建表；见
docs/TOPIC_DECISION_SYSTEM.md v3）。核心约束：

- **多样性配额**：3 个骨架的 ``opening_type`` 互不相同（1 常规 + 1 跨结构 + 1 探索）；
- **只定结构不改事实**：section 只写「功能 + 要解决什么」，不写正文；
- **可度量**：``opening_type`` 的取值与 ``style/shape.py`` 的判别口径一致，
  开场类型熵 / 骨架复用率可以直接算。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

OpeningType = Literal["SCENE", "JUDGMENT", "QUESTION", "DATA", "STORY", "CONTRAST"]
SectionFunction = Literal[
    "HOOK", "CONTEXT", "CLAIM", "EVIDENCE", "COUNTER", "BOUNDARY", "ACTION", "CLOSING"
]
Perspective = Literal["I", "WE", "YOU", "THIRD"]

OPENING_LABELS: dict[str, str] = {
    "SCENE": "场景开场",
    "JUDGMENT": "判断先行",
    "QUESTION": "问题开场",
    "DATA": "数据开场",
    "STORY": "故事开场",
    "CONTRAST": "反差开场",
}
FUNCTION_LABELS: dict[str, str] = {
    "HOOK": "钩子",
    "CONTEXT": "背景",
    "CLAIM": "论点",
    "EVIDENCE": "证据",
    "COUNTER": "反方",
    "BOUNDARY": "边界",
    "ACTION": "行动",
    "CLOSING": "收束",
}
PERSPECTIVE_LABELS: dict[str, str] = {
    "I": "第一人称",
    "WE": "我们",
    "YOU": "你",
    "THIRD": "第三方",
}


class PlannedSection(BaseModel):
    """一节的结构（只有功能和目的，不写正文）。"""

    model_config = ConfigDict(extra="forbid")

    function: SectionFunction = Field(description="这一节的功能")
    purpose: str = Field(min_length=2, max_length=200, description="这一节要解决读者的什么疑问")


class PlannedSkeleton(BaseModel):
    """一个叙事骨架候选。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=40, description="骨架的名字（给人看的）")
    opening_type: OpeningType = Field(description="开场类型")
    sections: list[PlannedSection] = Field(min_length=3, max_length=8)
    perspective: Perspective = Field(description="叙述视角")
    closing: str = Field(min_length=2, max_length=120, description="怎么收束")
    rationale: str | None = Field(
        default=None, max_length=300, description="为什么这个结构适合这篇"
    )


class NarrativeDraft(BaseModel):
    """模型输出：2–3 个骨架（还没编号、还没选）。"""

    model_config = ConfigDict(extra="forbid")

    skeletons: list[PlannedSkeleton] = Field(min_length=2, max_length=3)


class NarrativeSkeleton(PlannedSkeleton):
    """编号之后的骨架（存进 topics.brief.narrative）。"""

    id: str = Field(min_length=1, max_length=8)


class NarrativePlan(BaseModel):
    """存在 ``topics.brief["narrative"]`` 的完整叙事计划。"""

    model_config = ConfigDict(extra="forbid")

    skeletons: list[NarrativeSkeleton] = Field(default_factory=list)
    chosen_id: str | None = None
    generated_at: str | None = None
    source: str = "llm"


class NarrativeChooseIn(BaseModel):
    """``POST .../narrative/choose`` 的请求体。"""

    skeleton_id: str = Field(min_length=1, max_length=8)


__all__ = [
    "FUNCTION_LABELS",
    "NarrativeChooseIn",
    "NarrativeDraft",
    "NarrativePlan",
    "NarrativeSkeleton",
    "OPENING_LABELS",
    "PERSPECTIVE_LABELS",
    "Perspective",
    "PlannedSection",
    "PlannedSkeleton",
    "SectionFunction",
    "OpeningType",
]
