"""Expander 图的输入/输出契约（检索 → 立场 → 候选）。"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

OpinionTarget = Literal["DISPUTE", "OPPOSE", "SUPPORT", "VOICE", "SEGMENT"]


class OpinionQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(description="用于检索公开讨论的查询词", min_length=1, max_length=300)
    target: OpinionTarget = Field(description="这条查询要找的舆论切面")


class OpinionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queries: list[OpinionQuery] = Field(
        description="2 到 5 条舆论检索需求", min_length=3, max_length=5
    )


class StanceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_index: int = Field(description="引用的材料序号，1 起始", ge=1)
    label: str = Field(description="立场短标签", min_length=1, max_length=40)
    camp: Literal["SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE", "OBSERVER"] = Field(
        description="立场阵营"
    )
    claim: str = Field(description="这条立场的核心主张", min_length=1, max_length=240)
    audience: str = Field(description="持有该立场的人群或场景", min_length=1, max_length=120)
    quote: str = Field(description="材料中逐字连续的一段引文", min_length=1, max_length=1000)
    event_id: str = Field(
        description="系统回填的材料事件 id；模型可留空", default="", max_length=64
    )


class StanceSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stances: list[StanceItem] = Field(
        description="从材料中抽出的立场", default_factory=list, max_length=40
    )


class GroundedCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(description="候选选题标题", min_length=1, max_length=500)
    angle: str = Field(description="切入角度", min_length=1, max_length=500)
    audience: str = Field(description="具体目标受众", min_length=1, max_length=300)
    thesis: str = Field(description="可被反驳的核心论点", min_length=1, max_length=800)
    why_now: str = Field(description="为什么是现在", min_length=1, max_length=300)
    stance_indexes: list[Annotated[int, Field(ge=1)]] = Field(
        description="引用的立场序号（1 起始）", min_length=1
    )


class GroundedCandidates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[GroundedCandidate] = Field(
        description="引用立场的候选选题", min_length=3, max_length=10
    )


__all__ = [
    "GroundedCandidate",
    "GroundedCandidates",
    "OpinionPlan",
    "OpinionQuery",
    "OpinionTarget",
    "StanceItem",
    "StanceSet",
]
