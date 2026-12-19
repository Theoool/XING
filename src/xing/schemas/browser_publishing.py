"""本地浏览器设备与发布任务 API 契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

BrowserPlatformName = Literal["WECHAT", "XIAOHONGSHU", "DOUYIN"]
PublishOutcomeName = Literal[
    "PREPARED", "AUTH_REQUIRED", "LAYOUT_CHANGED", "FAILED", "NEEDS_REVIEW"
]
FailureCategoryName = Literal[
    "AUTH", "CONTENT", "PLATFORM_LAYOUT", "TRANSIENT", "AMBIGUOUS", "DEVICE", "CONFIG"
]


class BrowserDeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    status: str
    token_prefix: str | None = None
    agent_version: str | None = None
    os: str | None = None
    capabilities: dict[str, Any]
    last_seen_at: datetime | None = None
    paired_at: datetime | None = None
    pairing_expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class PairingCodeCreateIn(BaseModel):
    device_name_hint: str | None = Field(default=None, max_length=120)
    installation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,80}$")


class PairingCodeOut(BaseModel):
    device_id: UUID
    code: str
    expires_at: datetime


class PlatformAccountCreateIn(BaseModel):
    device_id: UUID
    platform: BrowserPlatformName = "WECHAT"
    profile_key: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    display_name: str = Field(min_length=1, max_length=120)


class PlatformAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    device_id: UUID
    platform: str
    profile_key: str
    display_name: str
    status: str
    last_checked_at: datetime | None = None
    created_at: datetime


class PublishJobCreateIn(BaseModel):
    platform_account_id: UUID
    title: str | None = Field(default=None, max_length=64)
    body: str | None = Field(default=None, max_length=200_000)
    #: 已按平台内联样式渲染的 HTML 快照（可含 data:image 图片）。
    #: 为空时 Worker 退回本地降级排版。
    html: str | None = Field(default=None, max_length=8_000_000)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=160)


class PublishJobUpdateIn(BaseModel):
    title: str | None = Field(default=None, max_length=100)
    body: str | None = Field(default=None, max_length=200_000)
    html: str | None = Field(default=None, max_length=8_000_000)
    platform_account_id: UUID | None = None
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    scheduled_at: datetime | None = None


class PublishAttemptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    device_id: UUID
    attempt_number: int
    status: str
    fencing_token: int
    adapter_version: str | None = None
    phase: str | None = None
    message: str | None = None
    outcome: str | None = None
    result: dict[str, Any]
    error: dict[str, Any] | None = None
    heartbeat_at: datetime
    lease_expires_at: datetime
    started_at: datetime
    finished_at: datetime | None = None


class PublishJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    content_id: UUID
    content_version_number: int
    platform_account_id: UUID
    device_id: UUID
    platform: str
    job_kind: str
    state: str
    payload: dict[str, Any]
    payload_hash: str
    idempotency_key: str
    submit_policy: str
    approved_at: datetime | None = None
    publication_id: UUID | None = None
    failure_category: str | None = None
    max_attempts: int
    retryable: bool = False
    scheduled_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None
    enqueued_at: datetime | None = None
    prepared_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class PublishJobDetailOut(PublishJobOut):
    attempts: list[PublishAttemptOut] = Field(default_factory=list)


class CollectionJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    publication_id: UUID
    publish_job_id: UUID | None = None
    platform_account_id: UUID
    device_id: UUID
    platform: str
    age_bucket: str
    collection_kind: str
    state: str
    due_at: datetime
    attempt_count: int
    fencing_token: int
    result_summary: dict[str, Any]
    error_code: str | None = None
    error_message: str | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class CollectionJobCreateIn(BaseModel):
    publication_id: UUID
    platform_account_id: UUID
    age_bucket: Literal["1H", "6H", "24H", "72H", "7D", "30D"]
    due_at: datetime | None = None


class CollectionJobUpdateIn(BaseModel):
    due_at: datetime | None = None
    state: Literal["SCHEDULED", "CANCELLED"] | None = None


class BrowserAgentPairIn(BaseModel):
    code: str = Field(min_length=8, max_length=64)
    installation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,80}$")
    device_name: str = Field(min_length=1, max_length=120)
    agent_version: str = Field(min_length=1, max_length=40)
    os: str = Field(min_length=1, max_length=40)
    capabilities: dict[str, Any] = Field(default_factory=dict)


class BrowserAgentPairOut(BaseModel):
    device_id: UUID
    workspace_id: UUID
    token: str
    token_prefix: str


class BrowserAgentHeartbeatIn(BaseModel):
    agent_version: str | None = Field(default=None, max_length=40)
    os: str | None = Field(default=None, max_length=40)
    capabilities: dict[str, Any] = Field(default_factory=dict)


class BrowserAgentHeartbeatOut(BaseModel):
    device_id: UUID
    server_time: datetime


class ClaimedPublishJobOut(BaseModel):
    id: UUID
    workspace_id: UUID
    job_kind: str
    platform: str
    payload: dict[str, Any]
    lease_id: UUID
    fencing_token: int
    lease_expires_at: datetime
    adapter_version: str
    account: PlatformAccountOut


class PublishJobHeartbeatIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)
    phase: str | None = Field(default=None, max_length=64)
    message: str | None = Field(default=None, max_length=500)


class PublishJobHeartbeatOut(BaseModel):
    lease_expires_at: datetime


class PublishJobCompleteIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)
    outcome: PublishOutcomeName
    adapter_version: str = Field(min_length=1, max_length=40)
    result: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = Field(default=None, max_length=80)
    error_message: str | None = Field(default=None, max_length=1000)
    failure_category: FailureCategoryName | None = None
    mutation_started: bool = False


class PublishJobCompleteOut(BaseModel):
    job_id: UUID
    state: str
    outcome: PublishOutcomeName


class PublishJobMarkPublishedIn(BaseModel):
    publish_url: str | None = Field(default=None, max_length=2048)
    external_post_id: str | None = Field(default=None, max_length=255)
    published_at: datetime | None = None


class PublishJobMarkPublishedOut(BaseModel):
    job: PublishJobOut
    publication_id: UUID
    scheduled_collections: dict[str, datetime]


class ClaimedCollectionJobOut(BaseModel):
    id: UUID
    workspace_id: UUID
    publication_id: UUID
    collection_kind: str
    age_bucket: str
    due_at: datetime
    lease_id: UUID
    fencing_token: int
    lease_expires_at: datetime
    publication_title: str
    publication_url: str | None = None
    account: PlatformAccountOut


class CollectionHeartbeatIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)


class CollectionHeartbeatOut(BaseModel):
    lease_expires_at: datetime


class CollectionCompleteIn(BaseModel):
    lease_id: UUID
    fencing_token: int = Field(ge=1)
    outcome: Literal["SUCCEEDED", "FAILED"]
    views: int = Field(default=0, ge=0)
    likes: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    shares: int = Field(default=0, ge=0)
    saves: int = Field(default=0, ge=0)
    followers_gained: int = 0
    watch_time_ms: int = Field(default=0, ge=0)
    raw_metrics: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = Field(default=None, max_length=80)
    error_message: str | None = Field(default=None, max_length=1000)


class CollectionCompleteOut(BaseModel):
    collection_job_id: UUID
    state: str
    attempt_count: int


__all__ = [
    "BrowserAgentHeartbeatIn",
    "BrowserAgentHeartbeatOut",
    "BrowserAgentPairIn",
    "BrowserAgentPairOut",
    "BrowserDeviceOut",
    "ClaimedCollectionJobOut",
    "CollectionJobCreateIn",
    "CollectionJobOut",
    "CollectionJobUpdateIn",
    "ClaimedPublishJobOut",
    "CollectionCompleteIn",
    "CollectionCompleteOut",
    "CollectionHeartbeatIn",
    "CollectionHeartbeatOut",
    "PairingCodeCreateIn",
    "PairingCodeOut",
    "PlatformAccountCreateIn",
    "PlatformAccountOut",
    "PublishAttemptOut",
    "PublishJobCompleteIn",
    "PublishJobCompleteOut",
    "PublishJobCreateIn",
    "PublishJobDetailOut",
    "PublishJobHeartbeatIn",
    "PublishJobHeartbeatOut",
    "PublishJobMarkPublishedIn",
    "PublishJobMarkPublishedOut",
    "PublishJobOut",
    "PublishJobUpdateIn",
]
