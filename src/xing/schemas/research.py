"""调研图的结构化输出契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ResearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(description="3-6 句可引用的事实摘要", min_length=1, max_length=4000)
    keywords: list[str] = Field(
        description="不超过 5 个检索关键词", default_factory=list, max_length=5
    )
    source_notes: list[str] = Field(
        description="brief 中提到的具体来源", default_factory=list, max_length=20
    )


__all__ = ["ResearchResult"]
