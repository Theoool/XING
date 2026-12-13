"""Daily digest: the agent's stable entry point into "yesterday"."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class DailyDigest(Base):
    __tablename__ = "daily_digests"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "user_id",
            "digest_date",
            "period",
            name="daily_digests_day_key",
        ),
        CheckConstraint(
            "period IN ('DAY','WEEK')", name="daily_digests_period_check"
        ),
        CheckConstraint(
            "status IN ('BUILDING','READY','FAILED')", name="daily_digests_status_check"
        ),
        Index(
            "daily_digests_user_timeline",
            "workspace_id",
            "user_id",
            text("digest_date DESC"),
        ),
        {"comment": "Per-user daily digest derived from activity_events."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="daily_digests_workspace_id_fkey"),
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE", name="daily_digests_user_id_fkey"),
        nullable=False,
    )
    digest_date: Mapped[date] = mapped_column(Date, nullable=False)
    #: DAY / WEEK。周报与日报共用一张表；UNIQUE 必须带上它，否则同一天
    #: 的日报和周刊会互相覆盖。
    period: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'DAY'")
    )
    timezone: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'Asia/Shanghai'")
    )
    summary_md: Mapped[str] = mapped_column(Text, nullable=False)
    highlights: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    open_loops: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    event_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    first_event_id: Mapped[UUID | None] = mapped_column(Uuid)
    last_event_id: Mapped[UUID | None] = mapped_column(Uuid)
    model: Mapped[str | None] = mapped_column(Text)
    cost: Mapped[float] = mapped_column(Numeric(18, 8), nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'READY'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


__all__ = ["DailyDigest"]
