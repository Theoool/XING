"""作者追踪（author tracking）的 API 契约：作者 / 作品 / 快照。

结构契约见 ``docs/architecture/AUTHOR_TRACKING_PLAN.md`` §3。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

AuthorPlatform = Literal["douyin", "wechat_mp"]
TrackedAuthorStatus = Literal["ACTIVE", "AUTH_REQUIRED", "ERROR", "PAUSED"]
AuthorWorkMediaKind = Literal["video", "images", "article"]
AuthorSyncJobState = Literal[
    "SCHEDULED", "COLLECTING", "SUCCEEDED", "FAILED", "CANCELLED"
]
AuthorSyncReason = Literal["MANUAL", "SCHEDULE", "BACKFILL"]

#: 与迁移 0106 的 CHECK（900–604800 秒）对齐。
MIN_SYNC_INTERVAL_SECONDS = 900
MAX_SYNC_INTERVAL_SECONDS = 604800


class AuthorCreateIn(BaseModel):
    """添加一个追踪作者：``url`` / ``platform_author_id`` / ``nickname`` 至少给一个。

    - 抖音：主页链接 ``https://www.douyin.com/user/<sec_uid>`` 或 ``platform_author_id``
    - 公众号：文章链接（带 ``__biz``）、不带 ``__biz`` 的短文章链接、
      ``platform_author_id``（fakeid），或 ``nickname``（worker 调 mp 后台 searchbiz 解析）
    - 只给 ``nickname`` 且未指定 ``platform`` 时默认按公众号处理
    """

    url: str | None = Field(default=None, max_length=2000)
    platform: AuthorPlatform | None = None
    platform_author_id: str | None = Field(default=None, max_length=200)
    nickname: str | None = Field(default=None, max_length=100)
    sync_interval_seconds: int | None = Field(
        default=None, ge=MIN_SYNC_INTERVAL_SECONDS, le=MAX_SYNC_INTERVAL_SECONDS
    )
    auto_chase: bool = False
    #: 是不是创作者自己的账号（决定评论抽出的受众问题 owner=self / competitor）。
    is_own_account: bool = False
    #: 是否转写该账号视频的口播稿（P1：抖音视频正文）。
    collect_transcripts: bool = False

    @model_validator(mode="after")
    def _need_author_identity(self) -> AuthorCreateIn:
        if not (self.url and self.url.strip()) and not (
            self.platform_author_id and self.platform_author_id.strip()
        ) and not (self.nickname and self.nickname.strip()):
            raise ValueError("url、platform_author_id、nickname 至少给一个")
        return self


class AuthorUpdateIn(BaseModel):
    """部分更新：间隔 / 自动追爆款 / 自己的号 / 暂停或恢复。"""

    sync_interval_seconds: int | None = Field(
        default=None, ge=MIN_SYNC_INTERVAL_SECONDS, le=MAX_SYNC_INTERVAL_SECONDS
    )
    auto_chase: bool | None = None
    is_own_account: bool | None = None
    collect_transcripts: bool | None = None
    status: Literal["ACTIVE", "PAUSED"] | None = None


class AuthorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    platform: AuthorPlatform
    platform_author_id: str
    url: str | None = None
    nickname: str | None = None
    avatar_url: str | None = None
    signature: str | None = None
    follower_count: int | None = None
    following_count: int | None = None
    total_likes: int | None = None
    work_count: int | None = None
    status: TrackedAuthorStatus
    sync_interval_seconds: int
    next_sync_at: datetime | None = None
    last_sync_at: datetime | None = None
    last_success_at: datetime | None = None
    consecutive_failures: int = 0
    last_error: dict[str, Any] | None = None
    auto_chase: bool = False
    #: 是否开启了该账号的评论采集（POST .../comments/sync 打开）。
    collect_comments: bool = False
    #: 是不是创作者自己的账号。
    is_own_account: bool = False
    #: 是否转写该账号视频的口播稿。
    collect_transcripts: bool = False
    created_at: datetime
    updated_at: datetime


class AuthorDetailOut(AuthorOut):
    """作者详情：与列表同形；保留单独的类型名以便后续追加字段。"""


class AuthorWorkOut(BaseModel):
    """一条作品。

    ``cover_url`` / ``latest_stats`` 由服务层补（DB 里只有 ``cover_key`` 与
    ``author_work_snapshots`` 的快照行）。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    author_id: UUID
    platform: AuthorPlatform
    platform_work_id: str
    url: str
    title: str = ""
    description: str = ""
    cover_key: str | None = None
    cover_url: str | None = None
    duration_ms: int | None = None
    published_at: datetime | None = None
    media_kind: AuthorWorkMediaKind = "video"
    is_pinned: bool = False
    tags: list[str] = Field(default_factory=list)
    is_available: bool = True
    first_seen_at: datetime
    last_seen_at: datetime
    latest_stats: dict[str, Any] = Field(default_factory=dict)
    #: 正文明细（列表只带元信息；正文文本走 ``GET .../works/{id}/body``）。
    body_kind: str | None = None
    body_chars: int | None = None
    body_fetched_at: datetime | None = None
    body_error: str | None = None


class AuthorWorkBodyOut(BaseModel):
    """一条作品的正文（``GET .../works/{work_id}/body``）。"""

    model_config = ConfigDict(from_attributes=True)

    work_id: UUID
    platform: AuthorPlatform
    media_kind: AuthorWorkMediaKind
    url: str
    title: str = ""
    body_kind: str | None = None
    body_source: str | None = None
    body_text: str | None = None
    body_chars: int | None = None
    body_fetched_at: datetime | None = None
    body_error: str | None = None


class AuthorWorkBodyFetchOut(BaseModel):
    """``POST .../works/{work_id}/body/fetch`` 的结果。"""

    queued: bool
    task_id: UUID | None = None


class AuthorWorkSnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    captured_at: datetime
    stats: dict[str, Any] = Field(default_factory=dict)
    source: str = "SYNC"


class AuthorWorksPageOut(BaseModel):
    items: list[AuthorWorkOut] = Field(default_factory=list)
    next_cursor: str | None = None


class AuthorSyncQueuedOut(BaseModel):
    job_id: UUID


class AuthorChaseOut(BaseModel):
    report_id: UUID
    task_id: UUID | None = None