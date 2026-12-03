"""知识库的入参出参。

列表不返回 ``body``：一份十万字的文档，列表页返回十份就是几 MB 的 JSON，
而列表页要的只是「这是什么、解析完了没」。详情才有正文。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AssetStatus = Literal["PENDING", "PARSING", "READY", "FAILED"]
ItemKind = Literal["EXPERIENCE", "KNOWLEDGE", "OPINION", "CASE", "PRODUCT", "BRAND"]
Visibility = Literal["PRIVATE", "WORKSPACE", "PUBLIC"]


class AssetPresign(BaseModel):
    """申请一个上传位。

    ``size_bytes`` 必填：预签名 URL 不能限制大小（S3 的 POST policy 才行），
    所以大小在 commit 阶段核对，这里先记下「用户说多大」。
    """

    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=50 * 1024 * 1024)
    mime: str = Field(default="", max_length=120)


class AssetPresignOut(BaseModel):
    asset_id: UUID
    #: 预签名 PUT。浏览器直接往这里发字节，不经过 API。
    upload_url: str
    #: 必须原样带回的请求头。漏一个就是 403 —— 签名把 Host 与 Content-Type
    #: 都算进了 canonical request。
    headers: dict[str, str]
    expires_in: int
    #: 用户取消上传时用来收尾（删除占位行与对象）。
    storage_key: str


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    mime: str
    size_bytes: int
    sha256: str | None
    status: AssetStatus
    error: str | None
    char_count: int
    created_at: datetime
    updated_at: datetime


class AssetCommitOut(BaseModel):
    asset: AssetOut
    #: True = 这份文件之前就传过，返回的是既有的资产，没有重新解析。
    #: 前端据此提示「已存在，复用上次的解析结果」而不是假装传成功了。
    duplicate: bool


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    #: 原子有两个来源：导入的知识资产（``asset_id``）或自己写的内容
    #: （``source_asset_id``）。数据库保证至少一个非空，所以这里两个都可空。
    asset_id: UUID | None
    source_asset_id: UUID | None
    source_version_number: int | None
    kind: ItemKind
    title: str | None
    body: str
    #: 原文里的那一句。导入资料的条目 body 即原文，这里为 None。
    evidence_quote: str | None
    confidence: float
    confirmed_by_user: bool
    visibility: Visibility
    created_at: datetime
    updated_at: datetime


class ItemBrief(BaseModel):
    """列表条目：正文只给开头，够认出是哪一段就行。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    asset_id: UUID | None
    source_asset_id: UUID | None
    kind: ItemKind
    title: str | None
    excerpt: str
    char_count: int
    confirmed_by_user: bool
    visibility: Visibility
    created_at: datetime


class ItemUpdate(BaseModel):
    """人工校对。

    ``body`` 也允许改：解析出来的错字（尤其是 PDF 的断行）只有人能修。
    改完不重新切块 —— 切块是 W4 的事，这里只保证「知识是对的」。
    """

    kind: ItemKind | None = None
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, min_length=1)
    visibility: Visibility | None = None
    #: 显式确认。没有「取消确认」的入参：确认是对「这条是真的」的背书，
    #: 撤回它应该删掉这条重来，而不是留一条「曾经确认过」的记录。
    confirmed: bool | None = None


class UrlImport(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


HitPath = Literal["VEC", "FTS", "BOTH"]


class SearchHit(BaseModel):
    """一条检索结果。

    ``hit_path`` 和 ``score`` 一起返回，是刻意的：只给一个分数，用户没法判断
    「为什么这条排在前面」；告诉他是语义命中、关键词命中还是两者都命中，
    「搜不到我想要的」才变成一个能排查的问题（是分词没切对，还是向量没懂）。
    """

    chunk_id: UUID
    #: RRF 融合分数。两路都命中约 0.033，单路第一约 0.016 —— 它不是相似度，
    #: 只用于排序，不能当成「匹配度百分比」展示。
    score: float
    hit_path: HitPath

    content: str
    seq: int
    token_count: int

    item_id: UUID
    item_kind: ItemKind
    item_title: str | None
    #: 内容原子没有知识资产：``asset_id`` 为 None，来源在 ``source_asset_id``。
    asset_id: UUID | None
    source_asset_id: UUID | None
    #: 显示名。来自资料的取文件名，来自内容的取内容标题；两者都缺时为空串，
    #: 让「没有名字」表现为空串而不是 null —— 前端不必处理第三种情况。
    filename: str


__all__ = [
    "AssetCommitOut",
    "AssetOut",
    "AssetPresign",
    "AssetPresignOut",
    "HitPath",
    "ItemBrief",
    "ItemKind",
    "ItemOut",
    "ItemUpdate",
    "SearchHit",
    "UrlImport",
]
