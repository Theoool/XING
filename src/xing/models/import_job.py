"""批量导入批次与条目。

一个批次（``import_jobs``）代表用户的一次批量导入动作：多 URL、多文件、
ZIP、OPML 或一批 RSS 条目。每个待处理输入是 ``import_job_items`` 的一行，
由 worker 的 ``import_job_item`` 任务逐条执行。

为什么拆成两张表而不是在 assets 上挂一个 batch_id：

- 批次有自己的生命周期（排队/运行/部分完成/取消/重试失败项），失败项需要
  保留原始输入与错误原因，而不能只存在于一条任务记录的 ``error`` 里；
- 单条任务天然做到失败隔离与重试：一条 URL 抓不到不应让整批其它条目失败；
- 文件字节在 worker 解析前暂存在对象存储，键与大小/摘要记在条目上，
  解析完成后即可清理，不要求把 50MB 二进制塞进数据库。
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
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

IMPORT_JOB_KINDS = ("URL_BATCH", "FILE_BATCH", "ZIP", "OPML", "RSS_ITEMS")
IMPORT_JOB_STATUSES = (
    "QUEUED",
    "RUNNING",
    "COMPLETED",
    "PARTIAL",
    "FAILED",
    "CANCELLED",
)
IMPORT_ITEM_STATUSES = (
    "PENDING",
    "RUNNING",
    "SUCCEEDED",
    "SKIPPED",
    "FAILED",
    "CANCELLED",
)
IMPORT_SOURCE_KINDS = ("URL", "FILE", "RSS_FEED", "RSS_ITEM")


class ImportJob(Base):
    __tablename__ = "import_jobs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="import_jobs_workspace_id_fkey",
        ),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'QUEUED'")
    )
    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT", name="import_jobs_created_by_fkey"),
        nullable=False,
    )
    source_name: Mapped[str | None] = mapped_column(Text)
    options: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    total_items: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    succeeded_items: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    skipped_items: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    failed_items: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cancelled_items: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('URL_BATCH','FILE_BATCH','ZIP','OPML','RSS_ITEMS')",
            name="import_jobs_kind_check",
        ),
        CheckConstraint(
            "status IN ('QUEUED','RUNNING','COMPLETED','PARTIAL','FAILED','CANCELLED')",
            name="import_jobs_status_check",
        ),
        CheckConstraint(
            "total_items >= 0 AND succeeded_items >= 0 AND skipped_items >= 0 "
            "AND failed_items >= 0 AND cancelled_items >= 0",
            name="import_jobs_counts_check",
        ),
        Index("idx_import_jobs_workspace_created", "workspace_id", text("created_at DESC")),
        Index("idx_import_jobs_workspace_status", "workspace_id", "status"),
    )


class ImportJobItem(Base):
    __tablename__ = "import_job_items"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="import_job_items_workspace_id_fkey",
        ),
        nullable=False,
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "import_jobs.id",
            ondelete="CASCADE",
            name="import_job_items_job_id_fkey",
        ),
        nullable=False,
    )
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="import_job_items_task_id_fkey"),
    )
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'PENDING'")
    )
    content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="SET NULL", name="import_job_items_content_id_fkey"),
    )
    storage_key: Mapped[str | None] = mapped_column(Text)
    mime: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "source_kind IN ('URL','FILE','RSS_FEED','RSS_ITEM')",
            name="import_job_items_source_kind_check",
        ),
        CheckConstraint(
            "status IN ('PENDING','RUNNING','SUCCEEDED','SKIPPED','FAILED','CANCELLED')",
            name="import_job_items_status_check",
        ),
        CheckConstraint("attempt >= 0", name="import_job_items_attempt_check"),
        Index("idx_import_job_items_job", "job_id", "created_at"),
        Index("idx_import_job_items_workspace_status", "workspace_id", "status"),
        Index(
            "idx_import_job_items_workspace_ref",
            "workspace_id",
            "source_kind",
            "source_ref",
        ),
        Index(
            "idx_import_job_items_workspace_sha",
            "workspace_id",
            "sha256",
            postgresql_where=text("sha256 IS NOT NULL"),
        ),
    )


__all__ = [
    "IMPORT_ITEM_STATUSES",
    "IMPORT_JOB_KINDS",
    "IMPORT_JOB_STATUSES",
    "IMPORT_SOURCE_KINDS",
    "ImportJob",
    "ImportJobItem",
]
