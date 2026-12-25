"""RSS 源管理、采集运行与监控统计的请求/响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlparse
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RssSourceStatus = Literal["ACTIVE", "PAUSED"]
#: 派生状态：INVALID = 连续失败被系统自动暂停（失效）；
#: FAILING = 仍有失败计数但还没到自动暂停；PAUSED = 用户手动暂停。
RssSourceState = Literal["ACTIVE", "PAUSED", "FAILING", "INVALID"]
RssBatchAction = Literal["PAUSE", "RESUME", "DELETE", "COLLECT"]
RssRunStatus = Literal["RUNNING", "SUCCEEDED", "FAILED", "SKIPPED"]
RssTriggerType = Literal["SCHEDULE", "MANUAL", "API"]
RssFeedKind = Literal["ARTICLE", "HOT_LIST"]


def _clean_keywords(values: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        value = raw.strip()
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        if len(value) > 50:
            raise ValueError("单个关键词不能超过 50 个字符")
        seen.add(key)
        cleaned.append(value)
    if len(cleaned) > 50:
        raise ValueError("关键词最多 50 个")
    return cleaned


class RssSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=2000)
    site_url: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, max_length=60)
    source_platform: str = Field(default="RSS", min_length=1, max_length=30)
    feed_kind: RssFeedKind = "ARTICLE"
    status: RssSourceStatus = "ACTIVE"
    fetch_interval_minutes: int = Field(default=60, ge=10, le=1440)
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)

    @field_validator("url", "site_url")
    @classmethod
    def _validate_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("只支持带主机名的 http / https 地址")
        if parsed.username or parsed.password:
            raise ValueError("不支持 URL 内嵌账号密码，请使用无需登录的 feed")
        return cleaned

    @model_validator(mode="after")
    def _validate_interval(self) -> RssSourceCreate:
        minimum = 10 if self.feed_kind == "HOT_LIST" else 60
        if self.fetch_interval_minutes < minimum:
            raise ValueError(f"{self.feed_kind} 源的最小抓取间隔是 {minimum} 分钟")
        return self

    @field_validator("include_keywords", "exclude_keywords")
    @classmethod
    def _validate_keywords(cls, value: list[str]) -> list[str]:
        return _clean_keywords(value)


class RssSourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=2000)
    site_url: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, max_length=60)
    source_platform: str | None = Field(default=None, min_length=1, max_length=30)
    feed_kind: RssFeedKind | None = None
    status: RssSourceStatus | None = None
    fetch_interval_minutes: int | None = Field(default=None, ge=10, le=1440)
    include_keywords: list[str] | None = None
    exclude_keywords: list[str] | None = None

    @field_validator("url", "site_url")
    @classmethod
    def _validate_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("只支持带主机名的 http / https 地址")
        if parsed.username or parsed.password:
            raise ValueError("不支持 URL 内嵌账号密码，请使用无需登录的 feed")
        return cleaned

    @field_validator("include_keywords", "exclude_keywords")
    @classmethod
    def _validate_keywords(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _clean_keywords(value)


class RssSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    share_group_id: UUID
    name: str
    url: str
    site_url: str | None
    feed_title: str | None
    category: str | None
    source_platform: str
    feed_kind: RssFeedKind
    status: RssSourceStatus
    state: RssSourceState
    fetch_interval_minutes: int
    include_keywords: list[str]
    exclude_keywords: list[str]
    next_run_at: datetime
    last_run_at: datetime | None
    last_success_at: datetime | None
    last_item_at: datetime | None
    last_http_status: int | None
    last_error: str | None
    consecutive_failures: int
    auto_paused: bool
    created_at: datetime
    updated_at: datetime


class RssRunOut(BaseModel):
    id: UUID
    source_id: UUID
    source_name: str
    task_id: UUID | None
    trigger_type: RssTriggerType
    status: RssRunStatus
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    http_status: int | None
    item_count: int
    inserted_count: int
    updated_count: int
    skipped_count: int
    error_code: str | None
    error_message: str | None
    detail: dict[str, Any] | None


class RssStatsOut(BaseModel):
    """监控面板的一屏摘要。计数都限定当前 workspace。"""

    sources_total: int
    sources_active: int
    sources_paused: int
    sources_due: int
    sources_failing: int
    #: 连续失败达到上限、被系统自动暂停的失效源数量。
    sources_invalid: int = 0
    #: 队列中/执行中的 RSS 采集任务数。
    tasks_queued: int
    tasks_running: int
    runs_24h: int
    runs_succeeded_24h: int
    runs_failed_24h: int
    items_24h: int
    inserted_24h: int
    last_run_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None


class RssCollectDueOut(BaseModel):
    enqueued: int
    due: int


class RssBatchIn(BaseModel):
    """批量操作选中源。一次最多 500 个，重复 ID 自动去重。"""

    action: RssBatchAction
    source_ids: list[UUID] = Field(min_length=1, max_length=500)

    @field_validator("source_ids")
    @classmethod
    def _dedupe(cls, value: list[UUID]) -> list[UUID]:
        seen: set[UUID] = set()
        cleaned: list[UUID] = []
        for item in value:
            if item in seen:
                continue
            seen.add(item)
            cleaned.append(item)
        return cleaned


class RssBatchOut(BaseModel):
    action: RssBatchAction
    requested: int
    affected: int
    skipped: int
    task_id: UUID | None = None


class RssItemOut(BaseModel):
    """一条已采集的 RSS 内容。

    刻意不返回 ``raw_payload``：里面是 feed 的原始 XML 解析结果，体积大且
    含有用户看不到意义的字段。列表页需要的是「能不能读、要不要导入」。
    """

    id: UUID
    source_id: UUID | None
    source_name: str | None
    title: str
    summary: str | None
    url: str | None
    published_at: datetime | None
    discovered_at: datetime
    #: 已导入时指向那篇资产；为空表示还没导入。
    imported_content_id: UUID | None


class RssItemPage(BaseModel):
    items: list[RssItemOut]
    total: int


class HotSourcePresetOut(BaseModel):
    key: str
    name: str
    platform: str
    url: str
    feed_kind: RssFeedKind = "HOT_LIST"
    reachable: bool | None = None
    http_status: int | None = None
    error: str | None = None


class HotSourceHealthOut(BaseModel):
    configured: bool
    base: str
    presets: list[HotSourcePresetOut] = Field(default_factory=list)


class HotSourceProvisionOut(BaseModel):
    created: int
    sources: list[RssSourceOut] = Field(default_factory=list)
    failed: int = 0
