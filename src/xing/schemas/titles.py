"""标题生成图的结构化输出契约。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TitleStyle = Literal["OPINION", "NUMBER", "CONTRAST", "QUESTION", "HOWTO"]


class TitleCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(description="标题候选", min_length=1, max_length=80)
    style: TitleStyle = Field(description="标题风格")
    promise: str = Field(description="正文必须兑现的阅读承诺", min_length=1, max_length=300)
    risk: str = Field(description="最容易过度承诺的地方", default="", max_length=300)


class TitleCandidates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    titles: list[TitleCandidate] = Field(description="标题候选列表", min_length=1, max_length=8)
    recommended_index: int = Field(description="推荐标题在列表中的 0 起始下标", ge=0)
    summary: str = Field(description="正文核心判断的摘要", min_length=1, max_length=300)
    cover_copy: str = Field(description="封面或分享卡片文案", min_length=1, max_length=120)


__all__ = ["TitleCandidate", "TitleCandidates", "TitleStyle"]
