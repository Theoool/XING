"""viral_reports 表：一次「一键追爆款」的输入、拆解、角度与成稿指针。

一行 = 用户粘贴的一条爆款 + 系统对它的全部处理结果。任务不在这里，
``analyze_task_id`` / ``draft_task_id`` 指向 ``tasks``；任务状态由既有队列
推进，报表状态由 handler 推进 + 读模型按任务终态派生 FAILED。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class ViralReport(Base):
    __tablename__ = "viral_reports"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="viral_reports_workspace_id_fkey",
        ),
        nullable=False,
    )
    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT", name="viral_reports_created_by_fkey"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'QUEUED'"))
    #: 输入形态：TEXT（粘贴/链接正文）或 VIDEO（上传的视频，先转写字幕再做结构卡）
    media_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'TEXT'"))
    platform: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'generic'"))
    source_url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str | None] = mapped_column(Text)

    metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    viral_score: Mapped[float | None] = mapped_column(Float(precision=53))
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    gene_card: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    angles: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    recommended_angle_id: Mapped[str | None] = mapped_column(Text)
    selected_angle_id: Mapped[str | None] = mapped_column(Text)

    auto_generate: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    instruction: Mapped[str | None] = mapped_column(Text)
    target_chars: Mapped[int | None] = mapped_column(Integer)

    content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="SET NULL", name="viral_reports_content_id_fkey"),
    )
    video_task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="viral_reports_video_task_id_fkey"),
    )
    structure_task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="viral_reports_structure_task_id_fkey"),
    )
    analyze_task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="viral_reports_analyze_task_id_fkey"),
    )
    angles_task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="viral_reports_angles_task_id_fkey"),
    )
    draft_task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="viral_reports_draft_task_id_fkey"),
    )
    #: 从作者作品「追爆款」时的回链（author tracking）
    author_work_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "author_works.id",
            ondelete="SET NULL",
            name="viral_reports_author_work_id_fkey",
        ),
    )
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    # ---------------- 视频专属（media_kind=VIDEO） ----------------
    media_key: Mapped[str | None] = mapped_column(Text)
    media_mime: Mapped[str | None] = mapped_column(Text)
    media_size: Mapped[int | None] = mapped_column(BigInteger)
    media_duration_ms: Mapped[int | None] = mapped_column(Integer)
    #: {language, provider, duration_ms, text, segments:[{start_ms,end_ms,text}]}
    transcript: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: 确定性统计（时长/字数/语速/最长停顿/首句…）
    video_stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: viral.video_deconstruct 的结构卡输出
    video_structure: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('QUEUED','TRANSCRIBING','STRUCTURING','ANALYZING',"
            "'ANGLING','ANGLES_READY','GENERATING','DRAFT_READY','FAILED')",
            name="viral_reports_status_check",
        ),
        CheckConstraint(
            "media_kind IN ('TEXT','VIDEO')",
            name="viral_reports_media_kind_check",
        ),
        CheckConstraint(
            "viral_score IS NULL OR (viral_score >= 0 AND viral_score <= 100)",
            name="viral_reports_score_check",
        ),
        CheckConstraint(
            "char_length(title) BETWEEN 1 AND 300",
            name="viral_reports_title_check",
        ),
        CheckConstraint(
            "char_length(body) BETWEEN 1 AND 30000",
            name="viral_reports_body_check",
        ),
        Index("idx_viral_reports_workspace_created", "workspace_id", text("created_at DESC")),
        Index("idx_viral_reports_workspace_status", "workspace_id", "status"),
        Index(
            "idx_viral_reports_author_work",
            "author_work_id",
            postgresql_where=text("author_work_id IS NOT NULL"),
        ),
    )


__all__ = ["ViralReport"]
