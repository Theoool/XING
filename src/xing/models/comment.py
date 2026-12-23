"""评论采集：``work_comments`` / ``comment_sync_jobs``。

设计见 ``docs/COMMENT_COLLECTION.md``，迁移 ``0112_work_comments``。

* ``work_comments`` —— 作品下的评论正文。只存 ``text`` + 匿名 ``author_key``
  （sha256 前 32 位）；**不存昵称 / 头像 / 主页** —— 评论是第三方 UGC，
  存「谁在说」不是需求。唯一键 ``(workspace_id, platform, platform_comment_id)``：
  重采同一评论只更新点赞/回复数，不新增。
* ``comment_sync_jobs`` —— browser-agent 领取的评论采集任务，照 ``author_sync_jobs``
  的 lease + fencing 协议；``comment_sync_jobs_one_open_per_work`` 保证同一作品
  同一时刻只有一个未完成任务。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

#: ``WorkComment.text`` 列会在类体里遮蔽同名的 ``text()`` 构造函数；先在模块层算好。
_NOW = text("now()")


class CommentSyncJobState:
    SCHEDULED = "SCHEDULED"
    COLLECTING = "COLLECTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class CommentSyncReason:
    MANUAL = "MANUAL"
    SCHEDULE = "SCHEDULE"
    BACKFILL = "BACKFILL"


class WorkComment(Base):
    """作品下的一条评论（正文 + 匿名作者指纹）。"""

    __tablename__ = "work_comments"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "platform",
            "platform_comment_id",
            name="work_comments_platform_key",
        ),
        CheckConstraint(
            "char_length(text) BETWEEN 1 AND 2000", name="work_comments_text_check"
        ),
        CheckConstraint(
            "(like_count IS NULL OR like_count >= 0)"
            " AND (reply_count IS NULL OR reply_count >= 0)",
            name="work_comments_counts_check",
        ),
        Index("idx_work_comments_work", "work_id", text("like_count DESC")),
        Index(
            "idx_work_comments_workspace",
            "workspace_id",
            "work_id",
            text("created_at DESC"),
        ),
        {
            "comment": (
                "Comments collected from tracked author works (text + anonymous author_key)."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="work_comments_workspace_id_fkey",
        ),
        nullable=False,
    )
    work_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "author_works.id",
            ondelete="CASCADE",
            name="work_comments_work_id_fkey",
        ),
        nullable=False,
    )
    #: 冗余列：按作者过滤评论不用 join author_works。
    author_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "tracked_authors.id",
            ondelete="CASCADE",
            name="work_comments_author_id_fkey",
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'douyin'"))
    platform_comment_id: Mapped[str] = mapped_column(Text, nullable=False)
    #: 回复的顶层评论 id；NULL = 顶层评论。
    parent_comment_id: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    like_count: Mapped[int | None] = mapped_column(Integer)
    reply_count: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 评论者匿名指纹（sha256 前 32 位）——不存昵称/头像/主页。
    author_key: Mapped[str | None] = mapped_column(Text)
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )

    def __repr__(self) -> str:
        return f"<WorkComment {self.platform_comment_id} {self.text[:20]!r}>"


class CommentSyncJob(Base):
    """评论采集任务（browser-agent 领取）。"""

    __tablename__ = "comment_sync_jobs"

    __table_args__ = (
        CheckConstraint(
            "state IN ('SCHEDULED','COLLECTING','SUCCEEDED','FAILED','CANCELLED')",
            name="comment_sync_jobs_state_check",
        ),
        CheckConstraint(
            "reason IN ('MANUAL','SCHEDULE','BACKFILL')",
            name="comment_sync_jobs_reason_check",
        ),
        CheckConstraint(
            "page_limit BETWEEN 1 AND 20", name="comment_sync_jobs_page_limit_check"
        ),
        CheckConstraint("attempt_count >= 0", name="comment_sync_jobs_attempt_check"),
        CheckConstraint("fencing_token >= 0", name="comment_sync_jobs_fencing_check"),
        Index(
            "comment_sync_jobs_one_open_per_work",
            "work_id",
            unique=True,
            postgresql_where=text("state IN ('SCHEDULED', 'COLLECTING')"),
        ),
        Index(
            "idx_comment_sync_jobs_claim",
            "device_id",
            "created_at",
            postgresql_where=text("state = 'SCHEDULED'"),
        ),
        Index("idx_comment_sync_jobs_workspace", "workspace_id", "state"),
        {
            "comment": (
                "Comment sync jobs claimed by local browser workers (lease + fencing)."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="comment_sync_jobs_workspace_id_fkey",
        ),
        nullable=False,
    )
    work_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "author_works.id",
            ondelete="CASCADE",
            name="comment_sync_jobs_work_id_fkey",
        ),
        nullable=False,
    )
    author_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "tracked_authors.id",
            ondelete="CASCADE",
            name="comment_sync_jobs_author_id_fkey",
        ),
        nullable=False,
    )
    platform_account_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "platform_accounts.id",
            ondelete="RESTRICT",
            name="comment_sync_jobs_platform_account_id_fkey",
        ),
        nullable=False,
    )
    device_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "browser_devices.id",
            ondelete="RESTRICT",
            name="comment_sync_jobs_device_id_fkey",
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'douyin'"))
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'SCHEDULED'"))
    reason: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'MANUAL'"))
    page_limit: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    cursor: Mapped[str | None] = mapped_column(Text)
    lease_id: Mapped[UUID | None] = mapped_column(Uuid)
    fencing_token: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    result_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    def __repr__(self) -> str:
        return f"<CommentSyncJob {self.state} work={self.work_id}>"


__all__ = [
    "CommentSyncJob",
    "CommentSyncJobState",
    "CommentSyncReason",
    "WorkComment",
]
