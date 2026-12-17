"""external_events 的 ORM 映射。

两个特殊列：

``search_vector`` 是 ``GENERATED ALWAYS AS ... STORED`` 的生成列，必须用
``Computed`` 声明。不声明的话 ``alembic check`` 会认为模型少了一列，
每次都催你加一个已经存在的列。

``raw_payload`` 是原始载荷，只进不出（API 不返回它），保留原文便于回放与排查。
"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

# 生成列的表达式必须与 DDL 逐字对齐，否则 autogenerate 会认为需要重建列
_SEARCH_VECTOR_SQL = "to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(summary, ''))"


#: 可以作为「发现页线索」的来源类型。
#: SEARCH 是研究检索产生的证据材料，ASSET 是自己的旧文引文；
#: 两者都不是外部线索，不能进入热点/匹配线索候选池。
LEAD_SOURCE_TYPES: tuple[str, ...] = (
    "RSS",
    "NEWS",
    "SOCIAL",
    "API",
    "MANUAL",
    "OTHER",
)


class ExternalEvent(Base):
    __tablename__ = "external_events"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="external_events_workspace_id_fkey"),
        nullable=False,
    )
    # NEWS / SEARCH / SOCIAL / RSS / API / MANUAL / OTHER，见 SourceType
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: 「谁在说话」：MEDIA / UGC / OFFICIAL / VESTED / UNKNOWN。
    #: 由 ``search/sources.py`` 按 URL 判定；UNKNOWN 表示没认出来，不表示不重要。
    #: 和 ``source_type`` 正交：后者记「怎么进来的」，前者记「什么性质」。
    #: 注释文本必须与迁移里的 COMMENT ON COLUMN 逐字一致，否则 alembic check
    #: 会一直报 modify_comment。
    source_kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'UNKNOWN'"),
        comment=(
            "Who is speaking: MEDIA / UGC / OFFICIAL / VESTED / UNKNOWN. "
            "Classified from the URL by search/sources.py; UNKNOWN means "
            "unclassified, not unimportant."
        ),
    )
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    source_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: 从哪个 RSS 源采集来的。普通 ingest / 搜索结果为空。
    #: 不复制源名与 URL，源信息仍只在 rss_sources 里有一份。
    rss_source_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "rss_sources.id",
            ondelete="SET NULL",
            name="external_events_rss_source_id_fkey",
        ),
    )
    #: 聚类归属。为空表示还未聚类。
    cluster_id: Mapped[UUID | None] = mapped_column(Uuid)
    #: RSS / ZHIHU / WEIBO / WECHAT；平台维度，不是接入方式。
    source_platform: Mapped[str | None] = mapped_column(Text)
    #: ARTICLE / HOT_LIST。
    feed_kind: Mapped[str | None] = mapped_column(Text)
    #: 热榜原始排名（1 = 最高）。
    heat_rank: Mapped[int | None] = mapped_column(Integer)
    #: 平台原始热度值。不同平台不可直接比较。
    heat_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    #: 互动数据，如点赞/评论/转发；没有就为空对象。
    engagement: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed(_SEARCH_VECTOR_SQL, persisted=True)
    )
    #: 标题 + 摘要的语义向量（1024 维，与知识库共用 text-embedding-v3）。
    #: 可空：模型连接缺失、调用失败或还没回填时保持 NULL —— 读路径把它当「无语义信号」，
    #: 不降级成 0 分，否则未向量化的事件会被静默排到后面。
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))
    #: 这条条目被导入成资产后的 id。为空表示还没导入。
    #: 刻意不加外键：资产被彻底删除时这一列自然失效即可，条目本身是采集记录，
    #: 不该跟着资产一起消失。
    imported_content_id: Mapped[UUID | None] = mapped_column(Uuid)
    #: 抓到的正文。NULL 表示还没抓或抓不到（见 ``fetch_status``）。
    full_text: Mapped[str | None] = mapped_column(Text)
    #: 正文哈希，用于「同一条材料只抓一次」与去重。
    content_hash: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: SUMMARY_ONLY / FULL / BLOCKED / PAYWALL / TOO_LARGE / NO_TEXT / ERROR
    fetch_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'SUMMARY_ONLY'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "fetch_status IN "
            "('SUMMARY_ONLY','FULL','BLOCKED','PAYWALL','TOO_LARGE','NO_TEXT','ERROR')",
            name="external_events_fetch_status_check",
        ),
        # 复合外键的被引用侧。只为满足「被引用列组必须唯一」这条语法要求，
        # 但它把「事件属于哪个租户」变成可被 topics.seed_event_id 引用的既有事实。
        UniqueConstraint("id", "workspace_id", name="external_events_id_workspace_key"),
        # ingest 的幂等键。ON CONFLICT 就是打在这个约束上。
        UniqueConstraint(
            "workspace_id", "source_type", "external_id", name="external_events_source_unique"
        ),
        Index(
            "idx_external_events_workspace_discovered", "workspace_id", text("discovered_at DESC")
        ),
        Index(
            "idx_external_events_source_published",
            "workspace_id",
            "source_type",
            text("source_published_at DESC"),
        ),
        # RSS 内容列表的取数路径：按源筛选、按发现时间倒序。
        # 带 where 是因为这张表里绝大多数行不是 RSS（搜索结果、手工 ingest），
        # 部分索引比全表索引小一个量级。
        Index(
            "idx_external_events_rss_feed",
            "workspace_id",
            "rss_source_id",
            "discovered_at",
            postgresql_where=text("rss_source_id IS NOT NULL"),
        ),
        # search_vector 生成列保留，但不建 GIN：全库 idx_scan=0，白占 76MB；
        # 真启用全文检索时再补索引。当前用的是 title 的 trigram。
        Index(
            "idx_external_events_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
        # 「这题的材料里有多少是用户发言」按租户 + 类型扫，来源构成统计走它。
        Index("idx_external_events_kind", "workspace_id", "source_kind"),
        Index(
            "idx_external_events_hash",
            "workspace_id",
            "content_hash",
            postgresql_where=text("content_hash IS NOT NULL"),
        ),
        Index(
            "idx_external_events_cluster",
            "cluster_id",
            postgresql_where=text("cluster_id IS NOT NULL"),
        ),
        Index(
            "idx_external_events_rss_source",
            "workspace_id",
            "rss_source_id",
            text("discovered_at DESC"),
            postgresql_where=text("rss_source_id IS NOT NULL"),
        ),
        # 语义召回 / 同故事相似度用。没有部分索引：pgvector 的 HNSW 与 WHERE 组合
        # 在旧版本上不支持，创意图也用了同样的全局表索引。
        Index(
            "idx_external_events_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        {"comment": "External world events collected from news/search/social/etc."},
    )

    def __repr__(self) -> str:
        return f"<ExternalEvent {self.source_type}:{self.external_id}>"


class SourceType:
    NEWS = "NEWS"
    SEARCH = "SEARCH"
    SOCIAL = "SOCIAL"
    RSS = "RSS"
    API = "API"
    MANUAL = "MANUAL"
    OTHER = "OTHER"
    #: 来自用户自有资产的引文（创意卡 → 写稿链路的证据）。
    #: 它不是「外面发生了什么」，热点/事件列表默认要把它过滤掉。
    ASSET = "ASSET"
