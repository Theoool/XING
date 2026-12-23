"""Deepener 图的输入/输出契约（检索计划 → 证据 → 完整 brief）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SearchPurpose = Literal["FACT", "COUNTER", "DATA", "BACKGROUND"]
EvidenceRole = Literal["PRIMARY", "SUPPORTING", "CONTRADICTING", "BACKGROUND"]


class SearchQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(description="事实检索查询词", min_length=1, max_length=300)
    purpose: SearchPurpose = Field(description="这条查询要验证的目的")


class SearchPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queries: list[SearchQuery] = Field(
        description="2 到 5 条检索需求", min_length=2, max_length=5
    )


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_index: int = Field(description="引用的材料序号，1 起始", ge=1)
    role: EvidenceRole = Field(description="证据对核心论点的作用")
    quote: str = Field(description="材料中逐字连续的一段引文", min_length=1, max_length=1000)
    claim: str = Field(description="这条证据支持的判断", min_length=1, max_length=300)


class DeepenResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thesis: str = Field(description="核心论点，一句话", min_length=1, max_length=500)
    differentiator: str = Field(description="与同类内容的不同之处", min_length=1, max_length=500)
    outline: list[str] = Field(description="正文结构", min_length=3, max_length=8)
    counterpoints: list[str] = Field(
        description="可回应的反例（材料里有才写，可为空）", default_factory=list, max_length=10
    )
    evidence: list[EvidenceItem] = Field(description="可用证据", min_length=1, max_length=20)


__all__ = [
    "DeepenResult",
    "EvidenceItem",
    "EvidenceRole",
    "SearchPlan",
    "SearchPurpose",
    "SearchQuery",
]
