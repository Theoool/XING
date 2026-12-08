"""Quality and cost dashboard response models."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class QualityMetricOut(BaseModel):
    key: str
    label: str
    value: float | int | None
    numerator: int | None = None
    denominator: int | None = None
    target: float | None = None


class QualityDailyOut(BaseModel):
    day: date
    wago: int
    active_creators: int
    adoption_rate: float | None
    export_users: int
    inserted_variants: int


class QualityStatsOut(BaseModel):
    period_start: datetime
    period_end: datetime
    metrics: list[QualityMetricOut]
    daily: list[QualityDailyOut] = Field(default_factory=list)


class CostBucketOut(BaseModel):
    key: str
    label: str
    calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost: float


class CostDailyOut(BaseModel):
    day: date
    calls: int
    total_tokens: int
    cost: float


class CostStatsOut(BaseModel):
    period_start: datetime
    period_end: datetime
    currency: str = "USD"
    calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    total_cost: float
    avg_cost_per_call: float
    by_day: list[CostDailyOut] = Field(default_factory=list)
    by_model: list[CostBucketOut] = Field(default_factory=list)
    by_purpose: list[CostBucketOut] = Field(default_factory=list)
    by_task_type: list[CostBucketOut] = Field(default_factory=list)
    by_agent: list[CostBucketOut] = Field(default_factory=list)


__all__ = [
    "CostBucketOut",
    "CostDailyOut",
    "CostStatsOut",
    "QualityDailyOut",
    "QualityMetricOut",
    "QualityStatsOut",
]
