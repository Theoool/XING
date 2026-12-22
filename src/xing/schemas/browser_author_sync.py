"""browser-agent 作者同步协议：claim / heartbeat / complete。

与 ``browser_publishing.py`` 的 collection 协议同构：设备令牌鉴权 →
领取（lease + fencing）→ 心跳续租 → 提交结果。browser-worker 只回传
**归一化后**的 ``AuthorWorkItem``（通用指标键 likes/comments/shares/saves/views），
平台字段映射（如抖音 ``digg_count``）在 adapter 里消化。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from xing.schemas.browser_publishing import PlatformAccountOut

AuthorSyncOutcome = Literal["SUCCEEDED", "FAILED"]
AuthorWorkMediaKindName = Literal["video", "images", "article"]


class AuthorWorkStats(BaseModel):
    """通用互动指标键（缺的为 None，不要填 0 冒充）。"""

    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    saves: int | None = Field(default=None, ge=0)
    views: int | None = Field(default=None, ge=0)


class AuthorWorkMedia(BaseModel):
    """短时效签名 URL（服务端会尽快下载/落库，不承诺长期有效）。"""

    video_url: str | None = Field(default=None, max_length=4000)
    video_urls: list[str] = Field(default_factory=list, max_length=20)


class AuthorWorkItem(BaseModel):
    """一条作品（browser-worker 归一化后回传的统一结构）。"""

    work_id: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=2000)
    title: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=30000)
    cover_url: str | None = Field(default=None, max_length=4000)
    duration_ms: int | None = Field(default=None, ge=0)
    published_at: datetime | None = None
    media_kind: AuthorWorkMediaKindName = "video"
    is_pinned: bool = False
    tags: list[str] = Field(default_factory=list, max_length=30)
    stats: AuthorWorkStats = Field(default_factory=AuthorWorkStats)
    media: AuthorWorkMedia | None = None


class AuthorProfileSnapshot(BaseModel):
    """作者资料快照（一次同步回传一份，覆盖 tracked_authors 上的同名列）。"""

    nickname: str | None = Field(default=None, max_length=200)
    avatar_url: str | None = Field(default=None, max_length=4000)
    signature: str | None = Field(default=None, max_length=1000)
    follower_count: int | None = Field(default=None, ge=0)
    following_count: int | None = Field(default=None, ge=0)
    total_likes: int | None = Field(default=None, ge=0)
    work_count: int | None = Field(default=None, ge=0)


class ClaimedAuthorSyncJobOut(BaseModel):
    """``POST /browser-agent/author-sync/claim`` 的响应。"""

    id: UUID
    workspace_id: UUID
    author_id: UUID
    platform: str
    platform_author_id: str
    author_url: str | None = None
    #: 公众号按名称添加时的搜索词（也是 searchbiz 的 query）；其他平台 / 场景可为空。
    author_nickname: str | None = None
    page_limit: int
    cursor: str | None = None
    lease_id: UUID
    fencing_token: int
    lease_expires_at: datetime
    account: PlatformAccountOut


class AuthorSyncHeartbeatIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)


class AuthorSyncHeartbeatOut(BaseModel):
    lease_expires_at: datetime


class AuthorSyncCompleteIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)
    outcome: AuthorSyncOutcome
    profile: AuthorProfileSnapshot | None = None
    #: worker 解析出的真实 platform_author_id（公众号按名称 / 短链时由 worker 回传）。
    resolved_author_id: str | None = Field(default=None, max_length=200)
    items: list[AuthorWorkItem] = Field(default_factory=list, max_length=200)
    has_more: bool = False
    cursor: str | None = Field(default=None, max_length=200)
    error_code: str | None = Field(default=None, max_length=80)
    error_message: str | None = Field(default=None, max_length=1000)


class AuthorSyncCompleteOut(BaseModel):
    job_id: UUID
    state: str
    attempt_count: int