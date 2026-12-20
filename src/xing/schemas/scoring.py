"""选题打分图的结构化输出契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TopicScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(description="候选选题的 1 起始序号", ge=1)
    relevance: float = Field(description="与账号定位的相关度，0 到 1", ge=0, le=1)
    potential: float = Field(description="做成内容的潜力，0 到 1", ge=0, le=1)
    reason: str = Field(description="一句话说明评分理由", min_length=1, max_length=500)


class TopicScores(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scores: list[TopicScore] = Field(description="候选选题的评分列表")


__all__ = ["TopicScore", "TopicScores"]
