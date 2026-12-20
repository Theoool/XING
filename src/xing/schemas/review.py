"""内容审核图的结构化输出契约。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ReviewVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["PASS", "FAIL"] = Field(description="是否可进入人工终审")
    score: int = Field(description="综合分，0 到 100", ge=0, le=100)
    issues: list[str] = Field(description="需要修改的具体问题", default_factory=list, max_length=20)
    title_promise_ok: bool = Field(description="标题承诺是否被正文兑现")
    title_promise_note: str = Field(description="标题承诺检查说明", default="", max_length=300)


__all__ = ["ReviewVerdict"]
