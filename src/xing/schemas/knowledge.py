"""知识库的入参出参。

列表不返回 ``body``：一份十万字的文档，列表页返回十份就是几 MB 的 JSON，
而列表页要的只是「这是什么、解析完了没」。详情才有正文。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from xing.schemas.atom import Atom as Atom
from xing.schemas.atom import AtomBatch as AtomBatch

AssetStatus = Literal["PENDING", "PARSING", "READY", "FAILED"]
ItemKind = Literal["EXPERIENCE", "KNOWLEDGE", "OPINION", "CASE", "PRODUCT", "BRAND"]
ItemLibrary = Literal["INBOX", "OPINION", "MATERIAL", "FACT"]
ItemGranularity = Literal["ATOM", "PASSAGE", "DOCUMENT"]
SourceGrade = Literal["PRIMARY", "AUTHORITY", "MEDIA", "EXPERIENCE", "RUMOR"]
ItemRights = Literal["OWNED", "LICENSED", "PUBLIC_DOMAIN", "UNKNOWN"]
ItemOrigin = Literal["UPLOAD", "CONTENT", "API", "MANUAL", "RETRO"]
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
    #: 用途分区。观点库 / 素材库不是两张表，是同一条原子换分区。
    library: ItemLibrary
    #: 属于哪个栏目。NULL = 还没归档。
    pillar_id: UUID | None
    granularity: ItemGranularity
    origin: ItemOrigin
    title: str | None
    body: str
    #: 原文里的那一句。导入资料的条目 body 即原文，这里为 None。
    evidence_quote: str | None
    confidence: float
    confirmed_by_user: bool
    visibility: Visibility
    #: 这是哪类来源。``source_rank`` 是它的数值投影（1 = 一手，5 = 传闻），
    #: 供检索按可信度过滤时使用；由数据库生成，只读。
    source_grade: SourceGrade | None
    source_rank: int | None
    rights: ItemRights
    created_at: datetime
    updated_at: datetime


class ItemBrief(BaseModel):
    """列表条目：正文只给开头，够认出是哪一段就行。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    asset_id: UUID | None
    source_asset_id: UUID | None
    kind: ItemKind
    library: ItemLibrary
    pillar_id: UUID | None
    granularity: ItemGranularity
    origin: ItemOrigin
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
    #: 人工分区：把导入的东西从 INBOX 归到素材库 / 观点库。
    library: ItemLibrary | None = None
    #: 归档到栏目。传 null 不清空 —— 「没归档」和「取消归档」是两件事，
    #: 后者用显式的 pillar_id = 空串表达太别扭，这一版先不支持取消。
    pillar_id: UUID | None = None
    granularity: ItemGranularity | None = None
    source_grade: SourceGrade | None = None
    rights: ItemRights | None = None
    #: 显式确认。没有「取消确认」的入参：确认是对「这条是真的」的背书，
    #: 撤回它应该删掉这条重来，而不是留一条「曾经确认过」的记录。
    confirmed: bool | None = None


class BulkArchive(BaseModel):
    """一次把多条原子归到同一个栏目（或换分区）。

    为什么是显式 id 列表而不是「按筛选条件全改」：``WHERE kind = 'OPINION'``
    这样的批量更新在误操作时无法撤销，而人手上没有「刚才改了哪 251 条」的
    名单。显式 id 让前端必须把人看到的那一页 id 交上来，动作范围就等于
    人看见的范围。
    """

    item_ids: list[UUID] = Field(min_length=1, max_length=200)
    #: 换分区。``None`` = 不动。
    library: ItemLibrary | None = None
    #: 归栏目。``None`` = 不动。
    pillar_id: UUID | None = None

    @model_validator(mode="after")
    def _need_a_target(self) -> BulkArchive:
        if self.library is None and self.pillar_id is None:
            raise ValueError("library 与 pillar_id 至少要给一个")
        return self


class BulkArchiveOut(BaseModel):
    #: 真改到的行数。
    updated: int
    #: 传上来但不属于本 workspace（或已被删）的 id 数。
    #: 单独返回，而不是让 ``updated`` 少几个 —— 前端要能区分「改成功了 3 条」
    #: 和「你说改 5 条，其实只找到 3 条」。
    missing: int


class LibraryUsage(BaseModel):
    """一个分区的一行。"""

    library: ItemLibrary
    items: int
    #: 其中已归栏目的。
    archived: int
    #: 其中被真正用过的（INJECTED 或 CITED）。
    used: int
    #: 被召回次数，**仅供参考**。召回不等于采用：搜得越勤它越大，
    #: 所以它不参与调用率分子。
    retrieved: int


class PillarUsage(BaseModel):
    pillar_id: UUID
    name: str
    items: int
    used: int


class PillarOption(BaseModel):
    id: UUID
    name: str
    weight: float


class UsageSummary(BaseModel):
    """知识库调用报表。回答「存的这些东西有没有被用」。

    口径固定，不随查询参数漂移：

    - **分母** ``eligible``：入库满 ``stale_days`` 天**且**已归栏目的原子。
      两个条件缺一不可 —— 刚入库的还没来得及用，没归栏目的人根本找不到它，
      把这两类算进分母，等于用「还没开始」去惩罚调用率。
    - **分子** ``used_eligible``：上述集合里有过 INJECTED 或 CITED 的。
      RETRIEVED 不算：它只说明被搜到了。
    - ``eligible == 0`` 时 ``usage_rate`` 为 0.0，但这**不代表 0%**。
      前端必须看 ``eligible`` 决定显示「暂无数据」还是百分比。
    """

    stale_days: int
    total_items: int
    #: 已归栏目的总数。
    archived: int
    #: 已归栏目但还没满 ``stale_days`` 天的。它们将来会进分母，现在不算 ——
    #: 没有这个数，页面上「可评估 0」会被读成「一条都没归档」。
    maturing: int
    #: 已归档条目里最老的那条入库了几天。前端用它算「还差几天」。
    oldest_archived_days: int | None
    eligible: int
    used_eligible: int
    usage_rate: float
    #: 当前 profile。栏目为空时前端要能直接去建，所以顺手带上。
    profile_id: UUID | None
    by_library: list[LibraryUsage]
    by_pillar: list[PillarUsage]
    #: 零调用清单：已归栏目、满 ``stale_days`` 天、从没进过 prompt 的原子。
    #: 只列已归栏目的 —— 没归档的属于「待归档」问题，不是「没被用」问题。
    unused: list[ItemBrief]
    unused_total: int
    #: 归档下拉的选项。
    pillars: list[PillarOption]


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


TopicKnowledgeRelation = Literal["SUPPORTS", "CONTRASTS", "CONTEXT", "SOURCE"]
TopicKnowledgeState = Literal["PENDING", "CONFIRMED", "REJECTED"]


class TopicKnowledgeCreate(BaseModel):
    """人工把一条知识挂到选题上。

    人显式建立的关系直接是 CONFIRMED —— 这不是「AI 提议等人批」，而是
    「人已经决定用它」。
    """

    item_id: UUID
    relation: TopicKnowledgeRelation = "SUPPORTS"
    weight: float = Field(default=1.0, ge=0.0, le=1.0)
    note: str | None = Field(default=None, max_length=2000)


class TopicKnowledgeUpdate(BaseModel):
    """人工确认或否掉一条 AI 提议。``relation`` 是主键的一部分。"""

    relation: TopicKnowledgeRelation = "SUPPORTS"
    state: TopicKnowledgeState
    note: str | None = Field(default=None, max_length=2000)


class TopicKnowledgeOut(BaseModel):
    """选题 ↔ 知识的一行，带够人看懂「这是什么素材」的字段。"""

    topic_id: UUID
    item_id: UUID
    relation: TopicKnowledgeRelation
    weight: float
    state: TopicKnowledgeState
    note: str | None = None
    created_at: datetime
    item_title: str | None = None
    item_kind: ItemKind | None = None
    item_library: ItemLibrary | None = None
    quote: str
    source_grade: SourceGrade | None = None
    source: str = ""


class ItemTopicRef(BaseModel):
    """一条知识被哪些选题引用。反查用，不需要正文。"""

    topic_id: UUID
    topic_title: str
    relation: TopicKnowledgeRelation
    state: TopicKnowledgeState
    note: str | None = None
    created_at: datetime


TemplateKind = Literal["OPENING", "ARGUMENT", "LIST", "STORY", "CONTRAST", "RETRO"]
TemplateStatus = Literal["ACTIVE", "ARCHIVED"]


class KnowledgeTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    template_kind: TemplateKind = "OPENING"
    skeleton: str = Field(min_length=1, max_length=8000)
    variables: list[Any] = Field(default_factory=list)
    example_content_id: UUID | None = None


class KnowledgeTemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    template_kind: TemplateKind | None = None
    skeleton: str | None = Field(default=None, min_length=1, max_length=8000)
    variables: list[Any] | None = None
    example_content_id: UUID | None = None
    status: TemplateStatus | None = None


class KnowledgeTemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    template_kind: TemplateKind
    skeleton: str
    variables: list[Any] = Field(default_factory=list)
    example_content_id: UUID | None = None
    use_count: int
    status: TemplateStatus
    created_at: datetime
    updated_at: datetime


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
    "ItemOrigin",
    "ItemTopicRef",
    "KnowledgeTemplateCreate",
    "KnowledgeTemplateOut",
    "KnowledgeTemplateUpdate",
    "SearchHit",
    "TopicKnowledgeCreate",
    "TopicKnowledgeOut",
    "TopicKnowledgeRelation",
    "TopicKnowledgeState",
    "TemplateKind",
    "TemplateStatus",
    "TopicKnowledgeUpdate",
    "UrlImport",
]


__all__.extend(["Atom", "AtomBatch"])
