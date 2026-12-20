"""舆论检测与扩张链路的图内契约。

这些模型只承载可序列化的图状态与 LLM 输出：不引用 ORM，也不把数据库行
直接塞进 state（规范 §4.1）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Camp = Literal["SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE", "OBSERVER"]
Verdict = Literal["GROUNDED", "WEAK", "UNGROUNDED"]


class OpinionStanceView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(description="立场在本次快照中的 1 起始序号", ge=1)
    label: str = Field(
        description="短标签，用于在候选引用中回指这条立场", min_length=1, max_length=80
    )
    camp: Camp = Field(description="立场阵营")
    claim: str = Field(description="该立场的主张", min_length=1, max_length=500)
    audience: str = Field(description="持有该立场的人群或角色", min_length=1, max_length=200)
    quote: str = Field(description="材料中的逐字引文", min_length=1, max_length=1200)


class OpinionCandidateView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(description="候选在本次快照中的 1 起始序号", ge=1)
    id: str = Field(description="候选的稳定标识，通常是 topics.id", min_length=1, max_length=64)
    title: str = Field(description="候选标题", min_length=1, max_length=500)
    angle: str = Field(description="候选的切入角度", min_length=1, max_length=500)
    audience: str = Field(description="候选的目标受众", min_length=1, max_length=300)
    thesis: str = Field(description="候选的核心论点", min_length=1, max_length=800)
    stance_indexes: list[int] = Field(
        description="候选引用的立场序号，1 起始", default_factory=list
    )


class OpinionCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_count: int = Field(description="材料篇数", ge=0)
    source_count: int = Field(description="不同来源数", ge=0)
    stance_count: int = Field(description="立场条数", ge=0)
    camp_counts: dict[str, int] = Field(description="各阵营的立场数量", default_factory=dict)
    missing_camps: list[str] = Field(description="尚未覆盖的阵营", default_factory=list)
    source_mix: dict[str, int] = Field(description="按来源类型的材料分布", default_factory=dict)
    ugc_ratio: float = Field(description="用户发言材料占比", ge=0, le=1)


class OpinionSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stances: list[OpinionStanceView] = Field(description="立场池")
    candidates: list[OpinionCandidateView] = Field(description="待检测的候选")
    coverage: OpinionCoverage = Field(description="材料与阵营覆盖统计")


class OpinionVerdictItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_index: int = Field(description="对应候选的 1 起始序号", ge=1)
    verdict: Verdict = Field(
        description="Grounded 表示有真实舆论支撑；Weak 表示需要降权；Ungrounded 表示无支撑"
    )
    audience_identified: bool = Field(description="目标受众是否能在立场池中对应到具体人群")
    overlap_with: list[int] = Field(description="与哪些候选重叠，填候选序号", default_factory=list)
    reason: str = Field(description="可复核的判定理由", min_length=1, max_length=600)


class OpinionVerdicts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdicts: list[OpinionVerdictItem] = Field(description="每个候选的舆论判定")
    missing_camps: list[str] = Field(description="立场池里缺失的阵营", default_factory=list)
    note: str = Field(description="补充说明", default="", max_length=500)


__all__ = [
    "Camp",
    "OpinionCandidateView",
    "OpinionCoverage",
    "OpinionSnapshot",
    "OpinionStanceView",
    "OpinionVerdictItem",
    "OpinionVerdicts",
    "Verdict",
]
