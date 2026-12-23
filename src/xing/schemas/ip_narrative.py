"""IP 叙事卡（v4）的请求 / 响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class IpNarrativeCard(BaseModel):
    """「我怎么看」：母题 / 立场 / 评价姿态 / 冲突类型 / 证据偏好 / 开场结构偏好 / 禁用。"""

    motifs: list[str] = Field(default_factory=list, description="长期母题")
    positions: list[str] = Field(default_factory=list, description="反常识立场 / 价值观")
    evaluation_posture: str | None = Field(
        default=None, description="评价姿态：裁判 / 同行 / 教练 / 观察者"
    )
    conflict_types: list[str] = Field(default_factory=list, description="常打的冲突类型")
    evidence_pref: list[str] = Field(default_factory=list, description="证据偏好：亲历 / 数据 …")
    opening_pref: list[str] = Field(default_factory=list, description="开场偏好")
    structure_pref: list[str] = Field(default_factory=list, description="结构偏好")
    rhythm_pref: str | None = Field(default=None, description="节奏偏好")
    forbidden: list[str] = Field(default_factory=list, description="禁用边界")


class IpNarrativeVersionCreate(BaseModel):
    """新增一版 IP 叙事卡（整体快照）。"""

    card: IpNarrativeCard
    evidence: dict[str, Any] = Field(default_factory=dict)
    change_summary: str | None = Field(default=None, max_length=300)


class IpNarrativeVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version_number: int
    card: IpNarrativeCard
    evidence: dict[str, Any] = Field(default_factory=dict)
    change_summary: str | None = None
    created_by: UUID | None = None
    created_at: datetime


class IpNarrativeCurrentOut(BaseModel):
    """``GET /ip-narrative``：当前卡（没有就是 null）。"""

    current: IpNarrativeVersionOut | None = None


__all__ = [
    "IpNarrativeCard",
    "IpNarrativeCurrentOut",
    "IpNarrativeVersionCreate",
    "IpNarrativeVersionOut",
]
