"""发布后指标采样任务。"""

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


class CollectionJobState:
    SCHEDULED = "SCHEDULED"
    COLLECTING = "COLLECTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class CollectionKind:
    WECHAT_POST_METRICS = "WECHAT_POST_METRICS"


class BrowserCollectionJob(Base):
    __tablename__ = "browser_collection_jobs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="browser_collection_jobs_workspace_id_fkey",
        ),
        nullable=False,
    )
    publication_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "publications.id",
            ondelete="CASCADE",
            name="browser_collection_jobs_publication_id_fkey",
        ),
        nullable=False,
    )
    publish_job_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "publish_jobs.id",
            ondelete="SET NULL",
            name="browser_collection_jobs_publish_job_id_fkey",
        ),
    )
    platform_account_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "platform_accounts.id",
            ondelete="RESTRICT",
            name="browser_collection_jobs_platform_account_id_fkey",
        ),
        nullable=False,
    )
    device_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "browser_devices.id",
            ondelete="RESTRICT",
            name="browser_collection_jobs_device_id_fkey",
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    collection_kind: Mapped[str] = mapped_column(Text, nullable=False)
    age_bucket: Mapped[str] = mapped_column(Text, nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'SCHEDULED'"))
    lease_id: Mapped[UUID | None] = mapped_column(Uuid)
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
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

    __table_args__ = (
        UniqueConstraint(
            "publication_id",
            "collection_kind",
            "age_bucket",
            name="browser_collection_jobs_publication_bucket_key",
        ),
        CheckConstraint("platform = 'WECHAT'", name="browser_collection_jobs_platform_check"),
        CheckConstraint(
            "collection_kind IN ('WECHAT_POST_METRICS')",
            name="browser_collection_jobs_kind_check",
        ),
        CheckConstraint(
            "age_bucket IN ('1H','6H','24H','72H','7D','30D')",
            name="browser_collection_jobs_age_check",
        ),
        CheckConstraint(
            "state IN ('SCHEDULED','COLLECTING','SUCCEEDED','FAILED','CANCELLED')",
            name="browser_collection_jobs_state_check",
        ),
        CheckConstraint("attempt_count >= 0", name="browser_collection_jobs_attempt_check"),
        CheckConstraint("fencing_token >= 0", name="browser_collection_jobs_fencing_check"),
        Index(
            "idx_browser_collection_jobs_claim",
            "device_id",
            "due_at",
            postgresql_where=text("state = 'SCHEDULED'"),
        ),
        Index("idx_browser_collection_jobs_workspace", "workspace_id", "state", "due_at"),
        Index("idx_browser_collection_jobs_publication", "publication_id", "due_at"),
        {
            "comment": (
                "Scheduled post-publication metric collections executed by local browser workers."
            )
        },
    )


__all__ = ["BrowserCollectionJob", "CollectionJobState", "CollectionKind"]
