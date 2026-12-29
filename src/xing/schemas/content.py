
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ContentType = Literal["VIDEO_SCRIPT", "ARTICLE", "POST", "AUDIO", "DIALOGUE", "OTHER"]
ApprovalStatus = Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"]


class ContentCreate(BaseModel):
    title: str = Field(min_length=1)
    content_type: ContentType = "VIDEO_SCRIPT"
    topic_id: UUID | None = None
    decision_id: UUID | None = None

    body: str | None = None


class ContentVersionCreate(BaseModel):
    body: str = Field(min_length=1)
    title: str | None = None
    change_summary: str | None = None

    source: str | None = Field(default=None, max_length=64)


class ContentVersionOut(BaseModel):


    model_config = ConfigDict(from_attributes=True)

    id: UUID
    version_number: int
    title: str
    body: str
    metadata: dict[str, Any] = Field(validation_alias="extra_metadata")
    change_summary: str | None
    created_by: UUID | None
    created_at: datetime


class ContentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    topic_id: UUID | None
    decision_id: UUID | None
    source_task_id: UUID | None = None
    title: str
    summary: str | None = None
    content_type: str
    status: str
    current_version_number: int
    lock_version: int
    created_at: datetime
    updated_at: datetime
    pending_approval: bool = False
    current_version: ContentVersionOut | None = None


class ContentReview(BaseModel):
    comment: str | None = None


class TitleSelectIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ContentRevise(BaseModel):

    instruction: str = Field(min_length=1, max_length=2000)
    base_version: int | None = None


class ContentHumanize(BaseModel):

    instruction: str | None = Field(default=None, max_length=1000)


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    content_id: UUID
    stage: str
    status: str
    reviewer_id: UUID | None
    comment: str | None
    decided_at: datetime | None
    created_at: datetime
