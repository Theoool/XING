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
from typing import Any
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
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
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
        comment="Groups atoms from one extraction run. Plain uuid until recipe_runs exists.",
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
    #: 用途分区。六库里的观点库 / 素材库是同一条原子换分区，不是两张表。
    library: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'MATERIAL'"),
        comment=(
            "INBOX / OPINION / MATERIAL / FACT. The six libraries are views over one "
            "atom table, not six tables: an atom is one sentence with a source and the "
            "library only says what it may be used for."
        ),
    )
    #: 属于哪个栏目。项目自己的素材不挂栏目，就永远只能靠语义猜。
    pillar_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "ip_content_pillars.id",
            ondelete="SET NULL",
            name="knowledge_items_pillar_id_fkey",
        ),
        comment="Content pillar this atom belongs to. NULL = not filed yet.",
    )
    granularity: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'ATOM'"),
        comment=(
            "ATOM / PASSAGE / DOCUMENT. A whole imported PDF is one item whose body is "
            "the full text; calling it an atom inflates every usage ratio."
        ),
    )
    #: 这条原子从哪条路径进来。复盘回流标 RETRO，人才知道它只是候选。
    origin: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'UPLOAD'"),
        comment="UPLOAD / CONTENT / API / MANUAL / RETRO.",
    )
    #: 这是哪类来源。与 verification_status（核验过没有）、confidence（模型把握）
    #: 是三件不同的事，绝不可互相代替。
    source_grade: Mapped[str | None] = mapped_column(
        Text,
        comment="PRIMARY / AUTHORITY / MEDIA / EXPERIENCE / RUMOR. NULL = unknown.",
    )
    #: ``source_grade`` 的数值投影，生成列。字典序会把 PRIMARY 排到最后一名，
    #: 直接比较字符串等于让一手资料永远被过滤掉。
    source_rank: Mapped[int | None] = mapped_column(
        SmallInteger,
        Computed(
            "CASE source_grade"
            " WHEN 'PRIMARY' THEN 1 WHEN 'AUTHORITY' THEN 2 WHEN 'MEDIA' THEN 3"
            " WHEN 'EXPERIENCE' THEN 4 WHEN 'RUMOR' THEN 5 END",
            persisted=True,
        ),
        comment="Numeric projection of source_grade. Generated, never drifts.",
    )
    rights: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'OWNED'"),
        comment="OWNED / LICENSED / PUBLIC_DOMAIN / UNKNOWN.",
    )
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
        CheckConstraint(
            "library IN ('INBOX','OPINION','MATERIAL','FACT')",
            name="knowledge_items_library_check",
        ),
        CheckConstraint(
            "granularity IN ('ATOM','PASSAGE','DOCUMENT')",
            name="knowledge_items_granularity_check",
        ),
        CheckConstraint(
            "origin IN ('UPLOAD','CONTENT','API','MANUAL','RETRO')",
            name="knowledge_items_origin_check",
        ),
        CheckConstraint(
            "source_grade IS NULL OR source_grade IN "
            "('PRIMARY','AUTHORITY','MEDIA','EXPERIENCE','RUMOR')",
            name="knowledge_items_source_grade_check",
        ),
        CheckConstraint(
            "rights IN ('OWNED','LICENSED','PUBLIC_DOMAIN','UNKNOWN')",
            name="knowledge_items_rights_check",
        ),
        # 供 topic_knowledge 的复合外键引用。worker 是 BYPASSRLS，
        # 只有复合键能挡住「把 A 租户的知识挂到 B 租户的选题上」。
        UniqueConstraint("id", "workspace_id", name="knowledge_items_id_workspace_key"),
        Index("idx_knowledge_items_workspace_kind", "workspace_id", "kind"),
        Index("idx_knowledge_items_asset", "asset_id"),
        Index("idx_knowledge_items_source_asset", "source_asset_id"),
        Index("idx_knowledge_items_library", "workspace_id", "library"),
        Index(
            "idx_knowledge_items_pillar",
            "pillar_id",
            postgresql_where=text("pillar_id IS NOT NULL"),
        ),
        Index(
            "idx_knowledge_items_source_rank",
            "workspace_id",
            "source_rank",
            postgresql_where=text("source_rank IS NOT NULL"),
        ),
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


class KnowledgeItemTag(Base):
    """原子挂的主题标签。

    复用 ``content_tags`` 那份受控词表，不新建自由标签：一个 workspace 里出现
    「AI 写作」「AI写作」「ai写作」三条同义标签，按标签检索就退化成按人记忆检索。

    ``workspace_id`` 是冗余列。留着它，RLS 可以直接按列收口，按标签倒查素材
    也不必回 ``knowledge_items`` 取租户。
    """

    __tablename__ = "knowledge_item_tags"

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="knowledge_item_tags_workspace_id_fkey",
        ),
        nullable=False,
    )
    item_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "knowledge_items.id",
            ondelete="CASCADE",
            name="knowledge_item_tags_item_id_fkey",
        ),
        primary_key=True,
    )
    tag_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "content_tags.id",
            ondelete="CASCADE",
            name="knowledge_item_tags_tag_id_fkey",
        ),
        primary_key=True,
    )
    #: AI / HUMAN。AI 打的标可以批量重打；人改过的不能。
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'HUMAN'"))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint("source IN ('AI','HUMAN')", name="knowledge_item_tags_source_check"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="knowledge_item_tags_confidence_check",
        ),
        Index("knowledge_item_tags_workspace_tag", "workspace_id", "tag_id"),
        {"comment": "Atom → controlled tag. Same vocabulary as contents."},
    )


class KnowledgeUsageDaily(Base):
    """调用记账的日聚合。

    三档按成本递增：``RETRIEVED``（检索命中）、``INJECTED``（真进了 prompt，
    没被 token 预算截断）、``CITED``（成稿正文含该条 ``evidence_quote``，纯子串
    匹配，不调模型）。

    聚合成日粒度：一次写作会命中几十条，一条一次事件表在三个月后就是几十万行，
    而报表只问「这周哪些素材被用过」。要逐次审计的场景不存在 —— 真正需要逐次
    记录的是人接受/否掉（``knowledge_usage_events``），那才是低频高价值信号。
    """

    __tablename__ = "knowledge_usage_daily"

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="knowledge_usage_daily_workspace_id_fkey"
        ),
        primary_key=True,
    )
    item_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "knowledge_items.id",
            ondelete="CASCADE",
            name="knowledge_usage_daily_item_id_fkey",
        ),
        primary_key=True,
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    #: RETRIEVED / INJECTED / CITED
    stage: Mapped[str] = mapped_column(Text, primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (
        CheckConstraint(
            "stage IN ('RETRIEVED','INJECTED','CITED')",
            name="knowledge_usage_daily_stage_check",
        ),
        CheckConstraint("hits >= 0", name="knowledge_usage_daily_hits_check"),
        Index("knowledge_usage_daily_day_stage", "workspace_id", "day", "stage"),
        {
            "comment": (
                "Per-day counters. The denominator of the 'usage rate' metric is "
                "items older than 30 days that have an owner — never all items."
            )
        },
    )

class TopicKnowledge(Base):
    """选题 ↔ 知识原子的连接行。

    这张表回答的是「这条素材凭什么出现在这个选题里」。``relation`` 不是标签
    而是使用方式：``CONTRASTS`` 就是反方证据的落点。``state`` 把「AI 提议」
    和「人确认过」分开 —— 被明确否掉的那一行不删，留作检索排序的负样本。

    ``workspace_id`` 是冗余列：RLS 按它收口，按 item 反查选题也不必先回
    ``knowledge_items`` 取租户。复合外键保证 worker 绕过 RLS 时也写不进
    跨租户的关系。
    """

    __tablename__ = "topic_knowledge"

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="topic_knowledge_workspace_id_fkey",
        ),
        nullable=False,
    )
    topic_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    item_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    #: SUPPORTS / CONTRASTS / CONTEXT / SOURCE
    relation: Mapped[str] = mapped_column(
        Text, primary_key=True, server_default=text("'SUPPORTS'")
    )
    #: 这条素材对这个选题有多重要。0~1，用于证据包排序。
    weight: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, server_default=text("1.0")
    )
    #: PENDING / CONFIRMED / REJECTED。AI 只写 PENDING，人才能改后两者。
    state: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'PENDING'")
    )
    note: Mapped[str | None] = mapped_column(Text)
    #: 谁建立的关系。不建外键：删掉用户不该让历史关系失去归属，
    #: 与 ``knowledge_usage_events`` 的 topic/content/run 同一原则。
    created_by: Mapped[UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["topic_id", "workspace_id"],
            ["topics.id", "topics.workspace_id"],
            name="topic_knowledge_topic_workspace_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["item_id", "workspace_id"],
            ["knowledge_items.id", "knowledge_items.workspace_id"],
            name="topic_knowledge_item_workspace_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "relation IN ('SUPPORTS','CONTRASTS','CONTEXT','SOURCE')",
            name="topic_knowledge_relation_check",
        ),
        CheckConstraint(
            "state IN ('PENDING','CONFIRMED','REJECTED')",
            name="topic_knowledge_state_check",
        ),
        CheckConstraint("weight >= 0 AND weight <= 1", name="topic_knowledge_weight_check"),
        Index("idx_topic_knowledge_item", "workspace_id", "item_id"),
        Index("idx_topic_knowledge_topic_state", "workspace_id", "topic_id", "state"),
        {
            "comment": (
                "Why an atom belongs to a topic. AI writes PENDING; only a human "
                "moves a row to CONFIRMED or REJECTED."
            )
        },
    )


class KnowledgeUsageEvent(Base):
    """低频、高价值的人工事件：人接受或否掉一条知识。

    日聚合（``knowledge_usage_daily``）回答「用了几次」，这张表回答「哪一次
    被人明确否掉了」。被召回又被否掉是最值钱的排序信号，所以它不删、不聚合，
    也不混进三档计数。
    """

    __tablename__ = "knowledge_usage_events"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="knowledge_usage_events_workspace_id_fkey",
        ),
        nullable=False,
    )
    item_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "knowledge_items.id",
            ondelete="CASCADE",
            name="knowledge_usage_events_item_id_fkey",
        ),
        nullable=False,
    )
    #: ACCEPTED / REJECTED
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: 事件发生时的选题 / 内容 / run。刻意不建外键：删掉选题或 run 之后，
    #: 「当时被否过」仍然是一条需要保留的事实。
    topic_id: Mapped[UUID | None] = mapped_column(Uuid)
    content_id: Mapped[UUID | None] = mapped_column(Uuid)
    agent_run_id: Mapped[UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN ('ACCEPTED','REJECTED')",
            name="knowledge_usage_events_type_check",
        ),
        Index(
            "idx_knowledge_usage_events_item",
            "workspace_id",
            "item_id",
            text("created_at DESC"),
        ),
        Index("idx_knowledge_usage_events_topic", "workspace_id", "topic_id"),
        {
            "comment": (
                "Human accept/reject events. Low frequency, high value: a rejected "
                "recall is the strongest ranking signal the system has."
            )
        },
    )

class KnowledgeTemplate(Base):
    """可被套用的结构骨架。

    ``contents.asset_type='TEMPLATE'`` 表示「这篇稿子本身是一份模板」，是内容；
    这张表表示「这套结构可以被另一篇稿子套用」，是工具。两者不合并。
    """

    __tablename__ = "knowledge_templates"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="knowledge_templates_workspace_id_fkey",
        ),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    #: OPENING / ARGUMENT / LIST / STORY / CONTRAST / RETRO
    template_kind: Mapped[str] = mapped_column(Text, nullable=False)
    #: 带占位符的骨架，例如「现象：{scene}\n反常识：{claim}」
    skeleton: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    example_content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "contents.id",
            ondelete="SET NULL",
            name="knowledge_templates_example_content_id_fkey",
        ),
    )
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    created_by: Mapped[UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="knowledge_templates_workspace_name_key"),
        CheckConstraint(
            "template_kind IN ('OPENING','ARGUMENT','LIST','STORY','CONTRAST','RETRO')",
            name="knowledge_templates_kind_check",
        ),
        CheckConstraint(
            "status IN ('ACTIVE','ARCHIVED')",
            name="knowledge_templates_status_check",
        ),
        Index(
            "idx_knowledge_templates_workspace_kind",
            "workspace_id",
            "template_kind",
            "status",
        ),
        {
            "comment": (
                "Reusable structure skeletons. Distinct from contents with "
                "asset_type='TEMPLATE': this is a tool, that is a piece of content."
            )
        },
    )
