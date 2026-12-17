"""Processed insight snapshots.

Raw Recipe output is kept in ``recipe_runs``. This table stores only the
post-validated, UI-ready payload (for now the opinion map), so callers do not
have to re-run quote checks just to read the latest analysis.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class IpInsightSnapshot(Base):
    __tablename__ = "ip_insight_snapshots"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="ip_insight_snapshots_workspace_id_fkey",
        ),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    recipe_run_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "recipe_runs.id",
            ondelete="SET NULL",
            name="ip_insight_snapshots_recipe_run_id_fkey",
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('OPINION_MAP')", name="ip_insight_snapshots_kind_check"
        ),
        Index(
            "idx_ip_insight_snapshots_workspace",
            "workspace_id",
            "kind",
            text("created_at DESC"),
        ),
    )


__all__ = ["IpInsightSnapshot"]
