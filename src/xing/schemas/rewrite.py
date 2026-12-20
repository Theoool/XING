"""改写图的结构化输出契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class RewriteDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(
        description="改写后的完整正文或目标段落，保持原有事实与引用", min_length=1, max_length=40000
    )


__all__ = ["RewriteDraft"]
