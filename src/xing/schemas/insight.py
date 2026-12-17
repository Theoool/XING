"""Processed opinion-map API and raw Recipe output models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

OpinionTrend = Literal["STABLE", "SHIFT", "REVERSAL", "REFINEMENT"]
OpinionChangeType = Literal["SHIFT", "REVERSAL", "REFINEMENT"]


class RawOpinionPoint(BaseModel):
    asset_id: str
    quote: str
    statement: str


class RawOpinionCluster(BaseModel):
    cluster_key: str
    label: str
    summary: str
    points: list[RawOpinionPoint]


class RawOpinionChange(BaseModel):
    cluster_key: str
    change_type: OpinionChangeType
    reason: str
    before: RawOpinionPoint
    after: RawOpinionPoint


class RawOpinionOutput(BaseModel):
    clusters: list[RawOpinionCluster] = Field(default_factory=list)
    changes: list[RawOpinionChange] = Field(default_factory=list)


class OpinionPointRef(BaseModel):
    content_id: UUID
    title: str
    observed_at: datetime
    statement: str
    quote: str


class OpinionClusterOut(BaseModel):
    cluster_key: str
    label: str
    summary: str
    point_count: int
    first_seen_at: datetime
    last_seen_at: datetime
    current_statement: str
    trend: OpinionTrend


class OpinionChangeOut(BaseModel):
    cluster_key: str
    change_type: OpinionChangeType
    reason: str
    before: OpinionPointRef
    after: OpinionPointRef


class OpinionAnalysisOut(BaseModel):
    asset_ids: list[UUID]
    clusters: list[OpinionClusterOut]
    changes: list[OpinionChangeOut]
    points: list[OpinionPointRef]
    warnings: list[str] = Field(default_factory=list)
    recipe_run_id: UUID | None = None
    created_at: datetime


__all__ = [
    "OpinionAnalysisOut",
    "OpinionChangeOut",
    "OpinionClusterOut",
    "OpinionPointRef",
    "OpinionTrend",
    "RawOpinionChange",
    "RawOpinionCluster",
    "RawOpinionOutput",
    "RawOpinionPoint",
]
