"""API contracts for the S3 capability registry and execution audit."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SkillRunCreate(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    version: int | None = Field(default=None, ge=1)
    goal: str | None = Field(default=None, max_length=500)


class SkillVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    definition: dict[str, Any]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    prompt_fragments: dict[str, Any]
    tool_allowlist: list[str]
    model_policy: dict[str, Any]
    budget: dict[str, Any]
    created_at: datetime


class SkillOut(BaseModel):
    key: str
    name: str
    description: str
    status: str
    current_version: int
    workspace_id: UUID | None
    version: SkillVersionOut


class ToolVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    handler_key: str
    timeout_ms: int
    cost_policy: dict[str, Any]
    created_at: datetime


class ToolOut(BaseModel):
    key: str
    name: str
    description: str
    kind: str
    side_effect: str
    status: str
    current_version: int
    workspace_id: UUID | None
    version: ToolVersionOut


class ToolCallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tool_id: UUID | None = None
    tool_key: str
    tool_version: int
    status: str
    input: dict[str, Any]
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    latency_ms: int
    cost: Decimal
    created_at: datetime


class SkillRunOut(BaseModel):
    id: UUID
    workspace_id: UUID
    run_id: UUID
    task_id: UUID | None
    skill_id: UUID
    skill_key: str
    skill_name: str
    skill_version: int
    status: str
    input: dict[str, Any]
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    step_count: int
    cost: Decimal
    started_at: datetime
    completed_at: datetime | None
    created_at: datetime
    tool_calls: list[ToolCallOut] = Field(default_factory=list)


__all__ = [
    "SkillOut",
    "SkillRunCreate",
    "SkillRunOut",
    "SkillVersionOut",
    "ToolCallOut",
    "ToolOut",
    "ToolVersionOut",
]
