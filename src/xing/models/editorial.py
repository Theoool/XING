"""编辑流程运行（一篇作品从研究到通过的单一状态）。

这张表不是「第四个任务队列」：执行仍然走 ``tasks``。它只回答一个问题：
**这篇作品现在处于哪一步、下一步建议做什么**。

``stage`` 由服务层根据相关任务的成败推导后写回，不由 handler 直接改 ——
否则 23 个 handler 每个都要知道流程，改一处漏二十处。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, SmallInteger, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class EditorialRunStatus:
    RUNNING = "RUNNING"
    WAITING_HUMAN = "WAITING_HUMAN"
    PASSED = "PASSED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class EditorialRun(Base):
    __tablename__ = "editorial_runs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="editorial_runs_workspace_fkey"),
        nullable=False,
    )
    topic_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("topics.id", ondelete="SET NULL", name="editorial_runs_topic_fkey")
    )
    content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="SET NULL", name="editorial_runs_content_fkey"),
    )
    #: TOPIC（选题链）| CONTENT（对已有稿件走评审/修订）
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    #: research | draft | review | revise | human | done
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'RUNNING'"))
    attempt: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    max_rounds: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("2"))
    #: 轻量投影（最近一次决策理由、阶段任务 id），不是业务的真相。
    state: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE", name="editorial_runs_created_by_fkey")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint("origin IN ('TOPIC','CONTENT')", name="editorial_runs_origin_check"),
        CheckConstraint(
            "stage IN ('research','draft','review','revise','human','done')",
            name="editorial_runs_stage_check",
        ),
        CheckConstraint(
            "status IN ('RUNNING','WAITING_HUMAN','PASSED','FAILED','CANCELLED')",
            name="editorial_runs_status_check",
        ),
        CheckConstraint(
            "attempt >= 0 AND attempt <= max_rounds",
            name="editorial_runs_attempt_check",
        ),
        Index(
            "idx_editorial_runs_active",
            "workspace_id",
            text("updated_at DESC"),
            postgresql_where=text("status IN ('RUNNING','WAITING_HUMAN')"),
        ),
        Index(
            "idx_editorial_runs_topic",
            "workspace_id",
            "topic_id",
            postgresql_where=text("topic_id IS NOT NULL"),
        ),
        Index(
            "idx_editorial_runs_content",
            "workspace_id",
            "content_id",
            postgresql_where=text("content_id IS NOT NULL"),
        ),
        {
            "comment": (
                "Per-workflow state: which stage a piece is in and what to do next."
            )
        },
    )
