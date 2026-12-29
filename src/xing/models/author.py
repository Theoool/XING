"""作者追踪：tracked_authors / author_works / author_work_snapshots / author_sync_jobs。

一行 ``tracked_authors`` = 一个 workspace 关注的一位作者；``author_works`` 是同步
回来的作品；``author_work_snapshots`` 是每次同步的指标快照（通用键
likes/comments/shares/saves/views）；``author_sync_jobs`` 是 browser-worker 领取
的同步任务（lease + fencing，同一作者同一时刻只允许一个未完成任务）。

结构契约见 ``docs/archive/AUTHOR_TRACKING_PLAN.md`` 与迁移 0106。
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


class AuthorPlatform:
    DOUYIN = "douyin"
    WECHAT_MP = "wechat_mp"


class TrackedAuthorStatus:
    ACTIVE = "ACTIVE"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ERROR = "ERROR"
    PAUSED = "PAUSED"


class AuthorWorkMediaKind:
    VIDEO = "video"
    IMAGES = "images"
    ARTICLE = "article"


class AuthorWorkBodyKind:
    """正文的类型：公众号文章正文 / 抖音口播稿 / 图文 desc。"""

    ARTICLE = "ARTICLE"
    TRANSCRIPT = "TRANSCRIPT"
    CAPTION = "CAPTION"


class AuthorWorkBodySource:
    """正文从哪来：公众号 HTML / 视频转写 / desc 本身。"""

    WECHAT_HTML = "WECHAT_HTML"
    WHISPER = "WHISPER"
    DESC = "DESC"


class AuthorSyncJobState:
    SCHEDULED = "SCHEDULED"
    COLLECTING = "COLLECTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class AuthorSyncReason:
    MANUAL = "MANUAL"
    SCHEDULE = "SCHEDULE"
    BACKFILL = "BACKFILL"


class TrackedAuthor(Base):
    __tablename__ = "tracked_authors"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="tracked_authors_workspace_id_fkey",
        ),
        nullable=False,
    )
    #: douyin / wechat_mp（能力表见 docs/archive/AUTHOR_TRACKING_PLAN.md）
    platform: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'douyin'"))
    platform_author_id: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    nickname: Mapped[str | None] = mapped_column(Text)
    avatar_url: Mapped[str | None] = mapped_column(Text)
    signature: Mapped[str | None] = mapped_column(Text)
    follower_count: Mapped[int | None] = mapped_column(Integer)
    following_count: Mapped[int | None] = mapped_column(Integer)
    total_likes: Mapped[int | None] = mapped_column(BigInteger)
    work_count: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    sync_interval_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("21600")
    )
    next_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    last_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: 历史列：自动追爆款支线已下线，代码不再读写；列保留（只删代码，不动表）。
    auto_chase: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    #: 是否采集该账号作品的评论。默认 false：评论是第三方 UGC，只有用户明确要采才采。
    collect_comments: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    #: 是否创作者自己的账号：评论抽出的受众问题据此打 ``source_ref.owner``
    #: （self = 读者直接问我；false = competitor，更像「内容缺口」）。
    is_own_account: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    #: 是否转写该账号视频的口播稿（抖音视频 → faster-whisper → author_works.body_text）。
    #: 默认 false：转写烧本机 CPU，只有用户明确要转写这个账号才开。
    collect_transcripts: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="tracked_authors_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "platform",
            "platform_author_id",
            name="tracked_authors_workspace_platform_author_key",
        ),
        CheckConstraint(
            "platform IN ('douyin', 'wechat_mp')",
            name="tracked_authors_platform_check",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'AUTH_REQUIRED', 'ERROR', 'PAUSED')",
            name="tracked_authors_status_check",
        ),
        CheckConstraint(
            "sync_interval_seconds BETWEEN 900 AND 604800",
            name="tracked_authors_interval_check",
        ),
        CheckConstraint("consecutive_failures >= 0", name="tracked_authors_failures_check"),
        CheckConstraint(
            "char_length(platform_author_id) BETWEEN 1 AND 200",
            name="tracked_authors_author_id_check",
        ),
        Index(
            "idx_tracked_authors_due",
            "next_sync_at",
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("idx_tracked_authors_workspace", "workspace_id", text("created_at DESC")),
        {
            "comment": (
                "Authors a workspace tracks: sync cadence, status and profile snapshot."
            )
        },
    )


class AuthorWork(Base):
    __tablename__ = "author_works"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="author_works_workspace_id_fkey",
        ),
        nullable=False,
    )
    author_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "tracked_authors.id",
            ondelete="CASCADE",
            name="author_works_author_id_fkey",
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'douyin'"))
    platform_work_id: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    #: MinIO 对象键（外链签名会过期，封面/视频落自己的存储）
    cover_key: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    media_kind: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'video'")
    )
    is_pinned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: {video_url, video_urls[]} —— 短时效签名 URL，由 browser-worker 回传
    media_urls: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 正文纯文本（公众号文章正文 / 抖音口播稿 / 图文 desc）。
    body_text: Mapped[str | None] = mapped_column(Text)
    #: ARTICLE / TRANSCRIPT / CAPTION（见 ``AuthorWorkBodyKind``）。
    body_kind: Mapped[str | None] = mapped_column(Text)
    #: WECHAT_HTML / WHISPER / DESC（见 ``AuthorWorkBodySource``）。
    body_source: Mapped[str | None] = mapped_column(Text)
    #: 正文字数（``char_length(body_text)``）。
    body_chars: Mapped[int | None] = mapped_column(Integer)
    body_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 最近一次失败原因：``FETCH_FAILED:<code>`` / ``TOO_SHORT``。
    body_error: Mapped[str | None] = mapped_column(Text)
    is_available: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("author_id", "platform_work_id", name="author_works_author_work_key"),
        CheckConstraint(
            "platform IN ('douyin', 'wechat_mp')", name="author_works_platform_check"
        ),
        CheckConstraint(
            "media_kind IN ('video', 'images', 'article')",
            name="author_works_media_kind_check",
        ),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="author_works_duration_check",
        ),
        CheckConstraint(
            "body_kind IS NULL OR body_kind IN ('ARTICLE', 'TRANSCRIPT', 'CAPTION')",
            name="author_works_body_kind_check",
        ),
        CheckConstraint(
            "body_source IS NULL OR body_source IN ('WECHAT_HTML', 'WHISPER', 'DESC')",
            name="author_works_body_source_check",
        ),
        Index("idx_author_works_author_published", "author_id", text("published_at DESC")),
        Index("idx_author_works_workspace_created", "workspace_id", text("created_at DESC")),
        {
            "comment": (
                "Works collected from a tracked author (cover, copy, metrics, media urls)."
            )
        },
    )


class AuthorWorkSnapshot(Base):
    __tablename__ = "author_work_snapshots"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="author_work_snapshots_workspace_id_fkey",
        ),
        nullable=False,
    )
    work_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "author_works.id",
            ondelete="CASCADE",
            name="author_work_snapshots_work_id_fkey",
        ),
        nullable=False,
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    #: 通用指标键：likes / comments / shares / saves / views（缺的键不写）
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'SYNC'"))

    __table_args__ = (
        CheckConstraint("source IN ('SYNC', 'MANUAL')", name="author_work_snapshots_source_check"),
        Index(
            "idx_author_work_snapshots_work_captured",
            "work_id",
            text("captured_at DESC"),
        ),
        {
            "comment": (
                "Metric snapshots per work, normalized keys: likes/comments/shares/saves/views."
            )
        },
    )


class AuthorSyncJob(Base):
    __tablename__ = "author_sync_jobs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="author_sync_jobs_workspace_id_fkey",
        ),
        nullable=False,
    )
    author_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "tracked_authors.id",
            ondelete="CASCADE",
            name="author_sync_jobs_author_id_fkey",
        ),
        nullable=False,
    )
    platform_account_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "platform_accounts.id",
            ondelete="RESTRICT",
            name="author_sync_jobs_platform_account_id_fkey",
        ),
        nullable=False,
    )
    device_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "browser_devices.id",
            ondelete="RESTRICT",
            name="author_sync_jobs_device_id_fkey",
        ),
        nullable=False,
    )
    state: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'SCHEDULED'")
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'SCHEDULE'"))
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

    __table_args__ = (
        CheckConstraint(
            "state IN ('SCHEDULED','COLLECTING','SUCCEEDED','FAILED','CANCELLED')",
            name="author_sync_jobs_state_check",
        ),
        CheckConstraint(
            "reason IN ('MANUAL','SCHEDULE','BACKFILL')",
            name="author_sync_jobs_reason_check",
        ),
        CheckConstraint("page_limit BETWEEN 1 AND 20", name="author_sync_jobs_page_limit_check"),
        CheckConstraint("attempt_count >= 0", name="author_sync_jobs_attempt_check"),
        CheckConstraint("fencing_token >= 0", name="author_sync_jobs_fencing_check"),
        Index(
            "author_sync_jobs_one_open_per_author",
            "author_id",
            unique=True,
            postgresql_where=text("state IN ('SCHEDULED', 'COLLECTING')"),
        ),
        Index(
            "idx_author_sync_jobs_claim",
            "device_id",
            "created_at",
            postgresql_where=text("state = 'SCHEDULED'"),
        ),
        Index("idx_author_sync_jobs_workspace", "workspace_id", "state"),
        {
            "comment": (
                "Author sync jobs claimed by local browser workers (lease + fencing)."
            )
        },
    )


__all__ = [
    "AuthorPlatform",
    "AuthorSyncJob",
    "AuthorSyncJobState",
    "AuthorSyncReason",
    "AuthorWork",
    "AuthorWorkBodyKind",
    "AuthorWorkBodySource",
    "AuthorWorkMediaKind",
    "AuthorWorkSnapshot",
    "TrackedAuthor",
    "TrackedAuthorStatus",
]