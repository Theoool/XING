"""本地浏览器设备、平台账号与发布任务。

``publications`` 表示平台上已经发生的发布事实；这里四张表表示“让本机专用
Chrome 去完成一次发布准备”的控制面状态。P1 的公众号任务只保存草稿，成功
后停在 ``AWAITING_FINAL_CLICK``，不写入 ``publications``。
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


class BrowserDeviceStatus:
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"


class PlatformAccountStatus:
    UNKNOWN = "UNKNOWN"
    READY = "READY"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    LAYOUT_CHANGED = "LAYOUT_CHANGED"
    DISABLED = "DISABLED"


class BrowserPlatform:
    WECHAT = "WECHAT"
    ZHIHU = "ZHIHU"
    XIAOHONGSHU = "XIAOHONGSHU"
    BILIBILI = "BILIBILI"
    DOUYIN = "DOUYIN"


class PublishJobKind:
    WECHAT_DRAFT = "WECHAT_DRAFT"
    XIAOHONGSHU_DRAFT = "XIAOHONGSHU_DRAFT"


class PublishJobState:
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    QUEUED = "QUEUED"
    PREPARING = "PREPARING"
    AWAITING_FINAL_CLICK = "AWAITING_FINAL_CLICK"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    LAYOUT_CHANGED = "LAYOUT_CHANGED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    CANCELLED = "CANCELLED"


class PublishAttemptStatus:
    LEASED = "LEASED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


class PublishOutcome:
    PREPARED = "PREPARED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    LAYOUT_CHANGED = "LAYOUT_CHANGED"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class PublishSubmitPolicy:
    MANUAL_FINAL = "MANUAL_FINAL"


class PublishFailureCategory:
    AUTH = "AUTH"
    CONTENT = "CONTENT"
    PLATFORM_LAYOUT = "PLATFORM_LAYOUT"
    TRANSIENT = "TRANSIENT"
    AMBIGUOUS = "AMBIGUOUS"
    DEVICE = "DEVICE"
    CONFIG = "CONFIG"


class BrowserDevice(Base):
    __tablename__ = "browser_devices"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="browser_devices_workspace_id_fkey"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    installation_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'PENDING'"))
    pairing_code_hash: Mapped[str | None] = mapped_column(Text)
    pairing_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_hash: Mapped[str | None] = mapped_column(Text)
    token_prefix: Mapped[str | None] = mapped_column(Text)
    agent_version: Mapped[str | None] = mapped_column(Text)
    os: Mapped[str | None] = mapped_column(Text)
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL", name="browser_devices_created_by_fkey")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','ACTIVE','REVOKED')", name="browser_devices_status_check"
        ),
        CheckConstraint(
            "installation_id IS NULL OR installation_id ~ '^[A-Za-z0-9_-]{8,80}$'",
            name="browser_devices_installation_id_check",
        ),
        CheckConstraint(
            "(status = 'PENDING' AND pairing_code_hash IS NOT NULL "
            "AND pairing_expires_at IS NOT NULL) "
            "OR (status IN ('ACTIVE','REVOKED') AND token_hash IS NOT NULL)",
            name="browser_devices_credential_check",
        ),
        Index(
            "browser_devices_pairing_code_unique",
            "pairing_code_hash",
            unique=True,
            postgresql_where=text("pairing_code_hash IS NOT NULL"),
        ),
        Index(
            "browser_devices_token_hash_unique",
            "token_hash",
            unique=True,
            postgresql_where=text("token_hash IS NOT NULL"),
        ),
        Index(
            "browser_devices_workspace_installation_unique",
            "workspace_id",
            "installation_id",
            unique=True,
            postgresql_where=text("installation_id IS NOT NULL"),
        ),
        Index("idx_browser_devices_workspace_status", "workspace_id", "status"),
        {"comment": "Paired local browser workers; tokens and cookies never leave the device."},
    )


class PlatformAccount(Base):
    __tablename__ = "platform_accounts"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="platform_accounts_workspace_id_fkey"),
        nullable=False,
    )
    device_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "browser_devices.id", ondelete="CASCADE", name="platform_accounts_device_id_fkey"
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    profile_key: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'UNKNOWN'"))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "device_id", "platform", "profile_key", name="platform_accounts_device_profile_key"
        ),
        CheckConstraint(
            "platform IN ('WECHAT','ZHIHU','XIAOHONGSHU','BILIBILI','DOUYIN')",
            name="platform_accounts_platform_check",
        ),
        CheckConstraint(
            "status IN ('UNKNOWN','READY','AUTH_REQUIRED','LAYOUT_CHANGED','DISABLED')",
            name="platform_accounts_status_check",
        ),
        CheckConstraint(
            "profile_key ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$'",
            name="platform_accounts_profile_key_check",
        ),
        Index("idx_platform_accounts_workspace_platform", "workspace_id", "platform"),
        {"comment": "Platform accounts bound to a local browser profile."},
    )


class PublishJob(Base):
    __tablename__ = "publish_jobs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="publish_jobs_workspace_id_fkey"),
        nullable=False,
    )
    content_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="RESTRICT", name="publish_jobs_content_id_fkey"),
        nullable=False,
    )
    content_version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    production_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("productions.id", ondelete="SET NULL", name="publish_jobs_production_id_fkey"),
    )
    platform_account_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "platform_accounts.id",
            ondelete="RESTRICT",
            name="publish_jobs_platform_account_id_fkey",
        ),
        nullable=False,
    )
    device_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("browser_devices.id", ondelete="RESTRICT", name="publish_jobs_device_id_fkey"),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    job_kind: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'DRAFT'"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_hash: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    submit_policy: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'MANUAL_FINAL'")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="publish_jobs_approved_by_fkey"),
    )
    publication_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "publications.id",
            ondelete="SET NULL",
            name="publish_jobs_publication_id_fkey",
        ),
    )
    failure_category: Mapped[str | None] = mapped_column(Text)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL", name="publish_jobs_created_by_fkey")
    )
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key", name="publish_jobs_idempotency_key"),
        CheckConstraint(
            "state IN ('DRAFT','APPROVED','QUEUED','PREPARING','AWAITING_FINAL_CLICK',"
            "'PUBLISHED','FAILED','AUTH_REQUIRED','LAYOUT_CHANGED','NEEDS_REVIEW','CANCELLED')",
            name="publish_jobs_state_check",
        ),
        CheckConstraint(
            "job_kind IN ('WECHAT_DRAFT','ZHIHU_DRAFT','XIAOHONGSHU_DRAFT')",
            name="publish_jobs_kind_check",
        ),
        CheckConstraint("max_attempts BETWEEN 1 AND 10", name="publish_jobs_max_attempts_check"),
        CheckConstraint(
            "failure_category IS NULL OR failure_category IN "
            "('AUTH','CONTENT','PLATFORM_LAYOUT','TRANSIENT','AMBIGUOUS','DEVICE','CONFIG')",
            name="publish_jobs_failure_category_check",
        ),
        CheckConstraint(
            "submit_policy IN ('MANUAL_FINAL')", name="publish_jobs_submit_policy_check"
        ),
        Index(
            "uq_publish_jobs_active_account",
            "platform_account_id",
            unique=True,
            postgresql_where=text(
                "state IN ('APPROVED','QUEUED','PREPARING','AWAITING_FINAL_CLICK')"
            ),
        ),
        Index(
            "uq_publish_jobs_active_payload",
            "platform_account_id",
            "payload_hash",
            unique=True,
            postgresql_where=text(
                "state IN ('APPROVED','QUEUED','PREPARING','AWAITING_FINAL_CLICK')"
            ),
        ),
        Index(
            "idx_publish_jobs_claim",
            "device_id",
            "created_at",
            postgresql_where=text("state = 'QUEUED'"),
        ),
        Index("idx_publish_jobs_workspace_state", "workspace_id", "state", "created_at"),
        Index("idx_publish_jobs_content", "content_id"),
        {"comment": "Durable publication preparations executed by paired local browser workers."},
    )


class PublishAttempt(Base):
    __tablename__ = "publish_attempts"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="publish_attempts_workspace_id_fkey"),
        nullable=False,
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("publish_jobs.id", ondelete="CASCADE", name="publish_attempts_job_id_fkey"),
        nullable=False,
    )
    device_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "browser_devices.id", ondelete="RESTRICT", name="publish_attempts_device_id_fkey"
        ),
        nullable=False,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'LEASED'"))
    lease_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False)
    adapter_version: Mapped[str | None] = mapped_column(Text)
    phase: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text)
    failure_category: Mapped[str | None] = mapped_column(Text)
    mutation_started: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    result: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("job_id", "attempt_number", name="publish_attempts_job_attempt_key"),
        UniqueConstraint("lease_id", name="publish_attempts_lease_id_key"),
        CheckConstraint("attempt_number >= 1", name="publish_attempts_number_check"),
        CheckConstraint("fencing_token >= 1", name="publish_attempts_fencing_check"),
        CheckConstraint(
            "status IN ('LEASED','RUNNING','SUCCEEDED','FAILED','EXPIRED')",
            name="publish_attempts_status_check",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('PREPARED','AUTH_REQUIRED','LAYOUT_CHANGED',"
            "'FAILED','NEEDS_REVIEW')",
            name="publish_attempts_outcome_check",
        ),
        CheckConstraint(
            "failure_category IS NULL OR failure_category IN "
            "('AUTH','CONTENT','PLATFORM_LAYOUT','TRANSIENT','AMBIGUOUS','DEVICE','CONFIG')",
            name="publish_attempts_failure_category_check",
        ),
        Index(
            "uq_publish_attempts_active_job",
            "job_id",
            unique=True,
            postgresql_where=text("status IN ('LEASED','RUNNING')"),
        ),
        Index("idx_publish_attempts_job_created", "job_id", text("created_at DESC")),
        Index("idx_publish_attempts_device_active", "device_id", "status", "lease_expires_at"),
        {"comment": "Append-only execution attempts with lease/fencing state."},
    )


__all__ = [
    "BrowserDevice",
    "BrowserDeviceStatus",
    "BrowserPlatform",
    "PlatformAccount",
    "PlatformAccountStatus",
    "PublishAttempt",
    "PublishAttemptStatus",
    "PublishFailureCategory",
    "PublishJob",
    "PublishJobKind",
    "PublishJobState",
    "PublishOutcome",
    "PublishSubmitPolicy",
]
