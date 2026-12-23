"""评论采集的 API 契约：browser-agent 协议（claim / heartbeat / complete）+ 读接口。

与 ``browser_author_sync.py`` 同构：设备令牌鉴权 → 领取（lease + fencing）→ 心跳续租 →
提交结果。browser-worker 只回传**归一化后**的 ``CommentItem``（``platform_comment_id``
→ ``comment_id``；``digg_count`` → ``like_count`` 由 adapter 消化）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from xing.schemas.browser_publishing import PlatformAccountOut

CommentSyncOutcome = Literal["SUCCEEDED", "FAILED"]


class CommentItem(BaseModel):
    """一条评论（browser-worker 归一化后回传）。

    ``author_key`` 是**匿名指纹**（sha256 前 32 位），不是昵称——评论者身份不进库。
    """

    comment_id: str = Field(min_length=1, max_length=200)
    parent_comment_id: str | None = Field(default=None, max_length=200)
    text: str = Field(min_length=1, max_length=2000)
    like_count: int | None = Field(default=None, ge=0)
    reply_count: int | None = Field(default=None, ge=0)
    published_at: datetime | None = None
    author_key: str | None = Field(default=None, max_length=64)


class ClaimedCommentSyncJobOut(BaseModel):
    """``POST /browser-agent/comment-sync/claim`` 的响应。"""

    id: UUID
    workspace_id: UUID
    work_id: UUID
    author_id: UUID
    platform: str
    platform_work_id: str
    work_url: str
    page_limit: int
    cursor: str | None = None
    lease_id: UUID
    fencing_token: int
    lease_expires_at: datetime
    account: PlatformAccountOut


class CommentSyncHeartbeatIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)


class CommentSyncHeartbeatOut(BaseModel):
    lease_expires_at: datetime


class CommentSyncCompleteIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)
    outcome: CommentSyncOutcome
    items: list[CommentItem] = Field(default_factory=list, max_length=500)
    has_more: bool = False
    cursor: str | None = Field(default=None, max_length=200)
    error_code: str | None = Field(default=None, max_length=80)
    error_message: str | None = Field(default=None, max_length=1000)


class CommentSyncCompleteOut(BaseModel):
    job_id: UUID
    state: str
    attempt_count: int


class WorkCommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    work_id: UUID
    author_id: UUID
    platform: str
    platform_comment_id: str
    parent_comment_id: str | None = None
    text: str
    like_count: int | None = None
    reply_count: int | None = None
    published_at: datetime | None = None
    author_key: str | None = None
    collected_at: datetime


class AuthorCommentSyncOut(BaseModel):
    """``POST .../authors/{author_id}/comments/sync`` 的结果。"""

    author_id: UUID
    collect_comments: bool
    #: 本次新排进队列的采集任务数。
    queued: int
    #: 本次考虑的作品数（作者最近的作品里取前 N 条）。
    considered: int


__all__ = [
    "AuthorCommentSyncOut",
    "ClaimedCommentSyncJobOut",
    "CommentItem",
    "CommentSyncCompleteIn",
    "CommentSyncCompleteOut",
    "CommentSyncHeartbeatIn",
    "CommentSyncHeartbeatOut",
    "CommentSyncOutcome",
    "WorkCommentOut",
]
