"""Capability registry and execution audit models.

S3 separates three things that are easy to conflate:

- A Recipe says *how this kind of content is made*.
- A Tool says *what deterministic capability the Recipe may call*.
- A RecipeRun says *which Recipe version ran, with what input, output and cost*.

Versions are immutable by contract. A change means a new row, never an UPDATE
of an existing definition. That is why there is no updated_at on version
tables: a version with an updated_at would invite silent mutation.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class Recipe(Base):
    __tablename__ = "recipes"
    __table_args__ = (
        Index(
            "uq_recipes_global_key",
            "key",
            unique=True,
            postgresql_where=text("workspace_id IS NULL"),
        ),
        Index(
            "uq_recipes_workspace_key",
            "workspace_id",
            "key",
            unique=True,
            postgresql_where=text("workspace_id IS NOT NULL"),
        ),
        Index("idx_recipes_status", "status", "key"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="recipes_workspace_id_fkey",
        ),
    )
    key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class RecipeVersion(Base):
    __tablename__ = "recipe_versions"
    __table_args__ = (
        UniqueConstraint(
            "recipe_id",
            "version",
            name="uq_recipe_versions_recipe_version",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    recipe_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("recipes.id", ondelete="CASCADE", name="recipe_versions_recipe_id_fkey"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    output_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prompt_fragments: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    tool_allowlist: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    model_policy: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    budget: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="recipe_versions_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Tool(Base):
    __tablename__ = "tools"
    __table_args__ = (
        Index(
            "uq_tools_global_key",
            "key",
            unique=True,
            postgresql_where=text("workspace_id IS NULL"),
        ),
        Index(
            "uq_tools_workspace_key",
            "workspace_id",
            "key",
            unique=True,
            postgresql_where=text("workspace_id IS NOT NULL"),
        ),
        Index("idx_tools_status", "status", "key"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="tools_workspace_id_fkey"),
    )
    key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'INTERNAL'"))
    side_effect: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'READ'"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ToolVersion(Base):
    __tablename__ = "tool_versions"
    __table_args__ = (
        UniqueConstraint("tool_id", "version", name="uq_tool_versions_tool_version"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    tool_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("tools.id", ondelete="CASCADE", name="tool_versions_tool_id_fkey"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    output_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    handler_key: Mapped[str] = mapped_column(Text, nullable=False)
    timeout_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("10000"))
    cost_policy: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="tool_versions_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class RecipeRun(Base):
    __tablename__ = "recipe_runs"
    __table_args__ = (
        Index("idx_recipe_runs_workspace_created", "workspace_id", text("created_at DESC")),
        Index("idx_recipe_runs_recipe", "recipe_id", "recipe_version", text("created_at DESC")),
        Index("idx_recipe_runs_status", "workspace_id", "status", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="recipe_runs_workspace_id_fkey"),
        nullable=False,
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("agent_runs.id", ondelete="RESTRICT", name="recipe_runs_run_id_fkey"),
        nullable=False,
    )
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="recipe_runs_task_id_fkey"),
    )
    recipe_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("recipes.id", ondelete="RESTRICT", name="recipe_runs_recipe_id_fkey"),
        nullable=False,
    )
    recipe_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'RUNNING'"))
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    step_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cost: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, server_default=text("0")
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ToolCall(Base):
    __tablename__ = "tool_calls"
    __table_args__ = (
        Index("idx_tool_calls_recipe_run", "recipe_run_id", text("created_at ASC")),
        Index("idx_tool_calls_run", "run_id", text("created_at ASC")),
        Index(
            "idx_tool_calls_key",
            "run_id",
            "tool_key",
            text("created_at ASC"),
            postgresql_where=text("tool_key IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="tool_calls_workspace_id_fkey"),
        nullable=False,
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("agent_runs.id", ondelete="RESTRICT", name="tool_calls_run_id_fkey"),
        nullable=False,
    )
    #: Agent 直接调用工具时没有 RecipeRun；Recipe 运行时仍会填。
    recipe_run_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("recipe_runs.id", ondelete="CASCADE", name="tool_calls_recipe_run_id_fkey"),
    )
    #: Recipe 工具填 tools.id；Agent 内部工具没有这一行，改填 tool_key。
    tool_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tools.id", ondelete="RESTRICT", name="tool_calls_tool_id_fkey"),
    )
    #: Agent 内部工具名（activity.read 等）。Recipe 工具保持 NULL。
    tool_key: Mapped[str | None] = mapped_column(Text)
    tool_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'RUNNING'"))
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cost: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class RecipeRunStatus:
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class ToolCallStatus:
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


__all__ = [
    "Recipe",
    "RecipeVersion",
    "Tool",
    "ToolVersion",
    "RecipeRun",
    "ToolCall",
    "RecipeRunStatus",
    "ToolCallStatus",
]
