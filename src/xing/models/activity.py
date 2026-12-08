"""Append-only activity ledger.

Only user-visible actions and task terminal states belong here. It is *not* a
mirror of every table: the ledger feeds the daily digest and the agent's
"what happened today" tool, so noise is a correctness problem, not just cost.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class ActivityEvent(Base):
    __tablename__ = "activity_events"
    __table_args__ = (
        UniqueConstraint("workspace_id", "dedupe_key", name="activity_events_dedupe_key"),
        CheckConstraint("importance BETWEEN 1 AND 5", name="activity_events_importance_check"),
        Index("activity_events_timeline", "workspace_id", text("occurred_at DESC")),
        Index(
            "activity_events_user_timeline",
            "workspace_id",
            "actor_id",
            text("occurred_at DESC"),
        ),
        Index(
            "activity_events_source_timeline",
            "workspace_id",
            "source",
            text("occurred_at DESC"),
        ),
        {"comment": "Append-only ledger of user-visible actions and task outcomes."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="activity_events_workspace_id_fkey"),
        nullable=False,
    )
    actor_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL", name="activity_events_actor_id_fkey")
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    importance: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    entity_type: Mapped[str | None] = mapped_column(Text)
    #: Soft reference on purpose: deleting a task/content must not erase history.
    entity_id: Mapped[UUID | None] = mapped_column(Uuid)
    task_id: Mapped[UUID | None] = mapped_column(Uuid)
    agent_run_id: Mapped[UUID | None] = mapped_column(Uuid)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


__all__ = ["ActivityEvent"]
