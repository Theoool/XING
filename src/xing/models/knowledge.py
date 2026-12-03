"""知识库的三张表。

三张表是三个生命周期，不是一个东西的三个视图：

``KnowledgeAsset``  一次上传。字节在对象存储里，这里只存「它在哪、是什么、
                    解析到哪一步」。``sha256`` 可空 —— presign 时服务器还没
                    见到字节，提交时才算出来（见 ``knowledge_service.commit``）。
``KnowledgeItem``   从文件里读出来的一条内容。``confirmed_by_user`` 是「人认过」，
                    与 ``confidence``（模型自述的把握）是两件事，不能合并。
``KnowledgeChunk``  检索单位。W4 才写入，现在建表是为了让三张表的外键、
                    索引和授权在一个迁移里讲完。

``tsv`` 是 ``GENERATED ALWAYS AS ... STORED``，必须用 ``Computed`` 声明，
否则 ``alembic check`` 会认为模型少了一列（``external_events.search_vector``
踩过同一次坑）。
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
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
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

#: 切片正文的全文索引。'simple' 不是「简化」，是「不做语言相关的词干化」——
#: 中文分词本来就不在 PG 里，用 english 只会对英文做错事。
#:
#: 自变量是 ``content_tokens`` 而不是 ``content``：PG 没有中文词典，直接吃原文
#: 会把整个分句当成一个词元（见 ``0015_chunk_tokens`` 的实测）。分词在应用侧
#: 做完，这里只负责「按空格切开」，于是 simple 对中文和对英文的行为终于一致。
#: ``coalesce`` 兜住 0015 之前索引的行 —— 它们没有分词结果，退回按标点匹配。
_TSV_SQL = "to_tsvector('simple', coalesce(content_tokens, content))"


class KnowledgeAsset(Base):
    __tablename__ = "knowledge_assets"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="knowledge_assets_workspace_id_fkey"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    mime: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: 提交时服务端算出。上传未完成的资产是 NULL，而唯一索引把 NULL 视为互不相等。
    sha256: Mapped[str | None] = mapped_column(
        Text,
        comment=(
            "Computed server-side at commit, streaming over the stored object. NULL "
            "while the upload is still in flight; the unique index treats NULLs as distinct."
        ),
    )
    #: 桶内对象键。永远不是 URL —— 预签名会过期，键不会。
    storage_key: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment=("Object key inside the bucket. Never a URL: presigned URLs expire, keys do not."),
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'PENDING'"))
    error: Mapped[str | None] = mapped_column(Text)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "sha256",
            name="knowledge_assets_workspace_id_sha256_key",
        ),
        Index("idx_knowledge_assets_workspace_created", "workspace_id", text("created_at DESC")),
        Index("idx_knowledge_assets_workspace_status", "workspace_id", "status"),
        {
            "comment": (
                "One row per uploaded file. State machine PENDING -> PARSING -> "
                "READY/FAILED; the bytes live in object storage, not here."
            )
        },
    )


class KnowledgeItem(Base):
    __tablename__ = "knowledge_items"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="knowledge_items_workspace_id_fkey"),
        nullable=False,
    )
    #: 原子有两个可能的来源，二选一（CHECK 保证不能同时为空/同时有值）：
    #: ``asset_id`` 是导入的资料，``source_asset_id`` 是自己写的内容。
    asset_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("knowledge_assets.id", ondelete="CASCADE", name="knowledge_items_asset_id_fkey"),
        nullable=True,
    )
    #: 从 ``contents`` 抽出的原子指向这里。
    source_asset_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="CASCADE", name="knowledge_items_source_asset_id_fkey"),
        comment="Atom extracted from a content the user wrote. Exclusive with asset_id.",
    )
    #: 钉住不可变版本：不记版本号，改一次稿，引文就再也机检不了。
    source_version_number: Mapped[int | None] = mapped_column(
        Integer,
        comment=(
            "Immutable content_versions.version_number this atom quotes. Required with "
            "source_asset_id."
        ),
    )
    extraction_run_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        comment="Groups atoms from one extraction run. Plain uuid until skill_runs exists.",
    )
    #: 原文里的那一句。导入资料的条目 body 即原文，这一列为 NULL。
    evidence_quote: Mapped[str | None] = mapped_column(
        Text,
        comment="Verbatim span from the source. NULL when body is already the source text.",
    )
    #: EXPERIENCE / KNOWLEDGE / OPINION / CASE / PRODUCT / BRAND。
    kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment=(
            "EXPERIENCE / KNOWLEDGE / OPINION / CASE / PRODUCT / BRAND. Filtering by "
            "kind is how the prompt builder picks what is relevant to a piece."
        ),
    )
    title: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, server_default=text("1.0")
    )
    #: 只有人能把它升成事实。worker 里没有任何一行代码会把它置 true。
    confirmed_by_user: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
        comment="Only a human can promote an item to fact. Nothing in the worker sets this.",
    )
    visibility: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'PRIVATE'"))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        # 恰好一个来源。两个都有值时，检索取的显示名（知识资产）和版本号
        # （内容版本）会指向不同的东西 —— 来源必须唯一。
        CheckConstraint(
            "(asset_id IS NULL) <> (source_asset_id IS NULL)",
            name="knowledge_items_source_check",
        ),
        CheckConstraint(
            "source_asset_id IS NULL OR source_version_number IS NOT NULL",
            name="knowledge_items_source_version_check",
        ),
        Index("idx_knowledge_items_workspace_kind", "workspace_id", "kind"),
        Index("idx_knowledge_items_asset", "asset_id"),
        Index("idx_knowledge_items_source_asset", "source_asset_id"),
        {
            "comment": (
                "What was read out of an asset: one experience, opinion, case... "
                "AI output is unconfirmed until a human says so."
            )
        },
    )


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="knowledge_chunks_workspace_id_fkey"),
        nullable=False,
    )
    item_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("knowledge_items.id", ondelete="CASCADE", name="knowledge_chunks_item_id_fkey"),
        nullable=False,
    )
    #: 内容原子的切片挂不上 ``knowledge_assets``，所以这一列必须可空：
    #: 否则原子只能「写进库但永远检索不到」（检索里是 INNER JOIN）。
    asset_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "knowledge_assets.id", ondelete="CASCADE", name="knowledge_chunks_asset_id_fkey"
        ),
        nullable=True,
        comment=(
            "NULL for chunks of atoms extracted from contents; the owning item carries "
            "source_asset_id instead."
        ),
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    #: 应用侧分词结果，空格连接。为 NULL 表示这一行建于 0015 之前，尚未分词；
    #: ``tsv`` 会对它退回按原文（标点）匹配。
    content_tokens: Mapped[str | None] = mapped_column(
        Text,
        comment=(
            "Whitespace-joined tokens from the app-side segmenter. NULL on rows indexed "
            "before 0015; the tsvector falls back to the raw content for those."
        ),
    )
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 维度写死在列类型里（1024 = text-embedding-v3）。换维度要重算全量，
    #: 所以它必须是一个显式的迁移，而不是一个改环境变量就能变的东西。
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)
    tsv: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(_TSV_SQL, persisted=True),
        comment=(
            "Generated from content_tokens (app-side segmentation) so that simple config "
            "sees one Chinese word per token instead of one sentence."
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("item_id", "seq", name="knowledge_chunks_item_id_seq_key"),
        Index(
            "knowledge_chunks_vec_idx",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("knowledge_chunks_tsv_idx", "tsv", postgresql_using="gin"),
        Index("idx_knowledge_chunks_workspace", "workspace_id"),
        {
            "comment": (
                "Retrieval unit. One item split into seq-ordered pieces, each with a "
                "1024-dim embedding and a generated tsvector."
            )
        },
    )
