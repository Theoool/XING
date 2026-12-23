"""评论 → 受众问题的抽取契约（模型输出 + API 响应）。"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class ExtractedQuestion(BaseModel):
    """模型从候选评论里提炼出的一个「受众问题」。"""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=4,
        max_length=200,
        description="用提问者的原意写成的受众问题（不要扩写成选题标题）",
    )
    audience: str | None = Field(
        default=None, max_length=120, description="谁在问 / 什么场景（能从评论看出才写）"
    )
    comment_indexes: list[Annotated[int, Field(ge=1)]] = Field(
        min_length=1,
        description="依据的候选评论序号（1 起始，对应清单里的编号）",
    )


class QuestionExtraction(BaseModel):
    """模型输出：从候选清单里留下的问题（可以是空列表）。"""

    model_config = ConfigDict(extra="forbid")

    questions: list[ExtractedQuestion] = Field(default_factory=list, max_length=30)


class ExtractedQuestionOut(BaseModel):
    """一条被接受的抽取结果（comment_ids 已校验回真实评论）。"""

    question: str
    audience: str | None = None
    comment_ids: list[str] = Field(default_factory=list)


class CommentQuestionExtractionOut(BaseModel):
    """``POST .../comments/extract-questions`` 的结果。"""

    #: 本次扫了多少条评论
    scanned: int
    #: 规则预筛后送模型的候选数
    candidates: int
    #: 模型返回且通过校验（序号合法）的问题数
    extracted: int
    #: 新写入 audience_questions 的数
    created: int
    #: 命中已有问题（frequency + 1）的数
    merged: int
    questions: list[ExtractedQuestionOut] = Field(default_factory=list)


__all__ = [
    "CommentQuestionExtractionOut",
    "ExtractedQuestion",
    "ExtractedQuestionOut",
    "QuestionExtraction",
]
