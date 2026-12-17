"""批量导入批次与条目的 API 契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from xing.schemas.asset import (
    AssetKind,
    AssetType,
    AssetVisibility,
)

ImportJobKind = Literal["URL_BATCH", "FILE_BATCH", "ZIP", "OPML", "RSS_ITEMS"]
ImportJobStatus = Literal[
    "QUEUED",
    "RUNNING",
    "COMPLETED",
    "PARTIAL",
    "FAILED",
    "CANCELLED",
]
ImportItemStatus = Literal[
    "PENDING",
    "RUNNING",
    "SUCCEEDED",
    "SKIPPED",
    "FAILED",
    "CANCELLED",
]
ImportSourceKind = Literal["URL", "FILE", "RSS_FEED", "RSS_ITEM"]

MAX_BATCH_URLS = 200
MAX_BATCH_FILES = 50
MAX_OPML_FEEDS = 500
MAX_RSS_ITEMS = 200

_TRACKING_QUERY_PREFIXES = ("utm_",)
_TRACKING_QUERY_KEYS = {"fbclid", "gclid", "spm"}


def normalize_import_url(raw: str) -> str:
    """校验并归一化待导入 URL。

    归一化同时服务于去重：去掉片段、跟踪参数、默认端口，主机名小写。
    查询参数按原顺序保留（除跟踪参数），避免重排触发某些站点的签名校验。
    """
    value = raw.strip()
    if not value:
        raise ValueError("URL 不能为空")
    if len(value) > 2048:
        raise ValueError("URL 不能超过 2048 个字符")
    parsed = urlsplit(value)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("只支持带主机名的 http / https 地址")
    if parsed.username or parsed.password:
        raise ValueError("不支持 URL 内嵌账号密码")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("URL 端口无效") from exc
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"
    else:
        netloc = host

    query = [
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith(_TRACKING_QUERY_PREFIXES)
        and key.lower() not in _TRACKING_QUERY_KEYS
    ]
    return urlunsplit((scheme, netloc, parsed.path or "/", urlencode(query), ""))


class ImportBatchOptions(BaseModel):
    """批量导入的公共目标选项。"""

    collection_id: UUID | None = None
    parent_asset_id: UUID | None = None
    visibility: AssetVisibility = "WORKSPACE"
    language: str = Field(default="zh", min_length=2, max_length=16)
    asset_type: AssetType = "ARTICLE"
    asset_kind: AssetKind = "SOURCE"


class ImportUrlBatchCreate(ImportBatchOptions):
    urls: list[str] = Field(min_length=1, max_length=MAX_BATCH_URLS)

    @field_validator("urls")
    @classmethod
    def _validate_urls(cls, values: list[str]) -> list[str]:
        return [normalize_import_url(value) for value in values]


class ImportRssItemsCreate(BaseModel):
    event_ids: list[UUID] = Field(min_length=1, max_length=MAX_RSS_ITEMS)


class ImportJobItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    source_kind: ImportSourceKind
    source_ref: str
    title: str | None
    status: ImportItemStatus
    content_id: UUID | None
    mime: str | None
    size_bytes: int | None
    sha256: str | None
    meta: dict[str, Any]
    result: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    attempt: int
    task_id: UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ImportJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    kind: ImportJobKind
    status: ImportJobStatus
    created_by: UUID
    source_name: str | None
    options: dict[str, Any]
    total_items: int
    succeeded_items: int
    skipped_items: int
    failed_items: int
    cancelled_items: int
    started_at: datetime | None
    finished_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ImportJobDetailOut(ImportJobOut):
    items: list[ImportJobItemOut] = Field(default_factory=list)


__all__ = [
    "ImportBatchOptions",
    "ImportItemStatus",
    "ImportJobDetailOut",
    "ImportJobItemOut",
    "ImportJobKind",
    "ImportJobOut",
    "ImportJobStatus",
    "ImportRssItemsCreate",
    "ImportSourceKind",
    "ImportUrlBatchCreate",
    "MAX_BATCH_FILES",
    "MAX_BATCH_URLS",
    "MAX_OPML_FEEDS",
    "MAX_RSS_ITEMS",
    "normalize_import_url",
]
