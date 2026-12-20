"""planner 的输出契约（规范 §5：形状只定义一次）。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ContentPlan(BaseModel):
    """一条 goal 拆出来的三步计划（固定三步，模型只填每步做什么）。"""

    content_title: str = Field(description="最终发布的标题，像人写的，不超过 30 字", max_length=120)
    research_brief: str = Field(description="调研要查清的事实、数据与背景，具体到可检索")
    write_brief: str = Field(description="写作写什么、面向谁、什么结构、多少篇幅")
    review_focus: str = Field(description="审核最该盯住的三个点：事实准确性、合规、与目标一致")


__all__ = ["ContentPlan"]
