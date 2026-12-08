"""``ip_profiles`` / ``ip_profile_versions`` / ``ip_content_pillars`` 的 ORM 映射。

和 ``strategies`` 是同一个模式，不是两套：主表只放「谁、指针、锁计数」，
配置全部在版本快照里。所以没有「PUT 整条 Profile」这种接口——改字段必须
新增一版，否则历史审计会指向一个和当时不一样的内容。

``current_version`` 是**按列值匹配**的关系（``version_number`` 等于父行的
``current_version_number``），必须 ``viewonly=True``。否则 ORM 会以为它能
反向维护这个指针，flush 时写出意料之外的 UPDATE。指针只由
``ip_profile_service.add_version`` 在行锁内显式推进。

字段名、约束名、索引名必须与 ``0013_ip_profile.py`` 逐项一致。这个仓库的
原则是「模型侧迁就库侧」：迁移里写死什么名字，这里就跟什么名字。少写一个
``name=`` 会让 naming_convention 生成另一个名字，然后 ``alembic check``
永远红着。
"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from xing.db.base import Base


class IpProfile(Base):
    """创作者的公开身份。一个工作区一条（``workspace_id`` 唯一）。"""

    __tablename__ = "ip_profiles"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="ip_profiles_workspace_id_fkey",
        ),
        nullable=False,
    )

    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    #: 一句话身份。列表页和 prompt 都用它，所以单独成列而不是埋进 bio。
    headline: Mapped[str | None] = mapped_column(Text)
    bio: Mapped[str | None] = mapped_column(Text)
    #: 专业领域。与 positioning 的区别：domain 是「做什么的」，positioning 是
    #: 「在这个领域里凭什么被记住」。
    domain: Mapped[str | None] = mapped_column(Text)
    positioning: Mapped[str | None] = mapped_column(Text)
    #: 差异化优势。写作时用来避免「和所有人都一样的观点」。
    differentiation: Mapped[str | None] = mapped_column(Text)
    target_audience: Mapped[str | None] = mapped_column(Text)
    #: 受众的具体痛点。与 target_audience 分开：前者是「谁」，后者是「他难受在哪」，
    #: 选题匹配靠的是后者。
    audience_pain: Mapped[str | None] = mapped_column(Text)
    #: 商业目标。决定内容该往转化还是往影响力倾斜。
    business_goal: Mapped[str | None] = mapped_column(Text)

    #: tone / rhythm / preferred / banned。形状由 prompt 组装方拥有，库里只存。
    voice: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="tone / rhythm / preferred / banned. Shape is owned by the prompt "
        "builder, not the DB.",
    )
    #: {field: [{asset_id, quote, note, observed_at}]}。服务端机检后才写入。
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 证据不足 2 条的字段名。保留字段本身，只把缺口显式告诉用户。
    evidence_gaps: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    #: 指向 ``ip_profile_versions.version_number`` 的指针，无外键守护。
    current_version_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
        comment="Pointer to ip_profile_versions.version_number. No FK guard; only the "
        "service layer advances it, inside a row lock.",
    )
    #: 变更计数，不是乐观锁（没有 WHERE lock_version = :expected）。bigint——
    #: 库侧就是 bigint，写成 Integer 会让 alembic check 报 modify_type。
    lock_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    #: 注解用 Any：跨类字符串注解要靠 SQLAlchemy 延迟解析，模块加载顺序一变就炸。
    current_version: Mapped[Any] = relationship(
        "IpProfileVersion",
        primaryjoin=lambda: and_(
            IpProfile.id == foreign(IpProfileVersion.profile_id),
            IpProfileVersion.version_number == IpProfile.current_version_number,
        ),
        viewonly=True,
        uselist=False,
        innerjoin=True,
        lazy="joined",
    )

    __table_args__ = (
        # 名字显式写死，与迁移里的 ip_profiles_workspace_id_key 对齐。
        # 不写的话 naming_convention 会生成 uq_ip_profiles_workspace_id，
        # alembic check 立刻报「要 drop 一个、建一个」。
        UniqueConstraint("workspace_id", name="ip_profiles_workspace_id_key"),
        {
            "comment": (
                "Who the creator is: identity, positioning, audience, voice. "
                "One per workspace. Content lives in ip_profile_versions, not here."
            )
        },
    )

    def __repr__(self) -> str:
        return f"<IpProfile {self.display_name} v{self.current_version_number}>"


class IpProfileVersion(Base):
    """不可变快照。只有 INSERT，没有 UPDATE——这是审计能成立的前提。"""

    __tablename__ = "ip_profile_versions"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="ip_profile_versions_workspace_id_fkey",
        ),
        nullable=False,
    )
    profile_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "ip_profiles.id",
            ondelete="CASCADE",
            name="ip_profile_versions_profile_id_fkey",
        ),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 全字段快照。存 JSON 而不是又拆一堆列：字段集还会长（社媒账号、经历），
    #: 而现在没有任何按字段查快照的需求。
    snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        comment="Full-field snapshot. Storing JSON instead of columns: the field set "
        "grows (social accounts, experience), and nothing queries inside it by field.",
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    evidence_gaps: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    change_summary: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id",
            ondelete="RESTRICT",
            name="ip_profile_versions_created_by_fkey",
        ),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("profile_id", "version_number", name="ip_profile_versions_unique"),
        Index(
            "idx_ip_profile_versions_workspace_profile",
            "workspace_id",
            "profile_id",
        ),
        {"comment": ("Immutable snapshot per save. Only INSERT: the audit trail is the point.")},
    )

    def __repr__(self) -> str:
        return f"<IpProfileVersion {self.profile_id} v{self.version_number}>"


class PillarStatus:
    """支柱状态。取值域与 CHECK 约束 ``ip_content_pillars_status_check`` 同步。

    没有 DRAFT：支柱要么在用来指导选题，要么被归档。留一个「草稿」状态会让
    「为什么这条选题没匹配到支柱」多一种解释。
    """

    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class IpContentPillar(Base):
    """内容支柱。会被选题的 ``fit_reason`` 引用，所以是行不是数组。"""

    __tablename__ = "ip_content_pillars"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="ip_content_pillars_workspace_id_fkey",
        ),
        nullable=False,
    )
    profile_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "ip_profiles.id",
            ondelete="CASCADE",
            name="ip_content_pillars_profile_id_fkey",
        ),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    #: 排序权重。之和**不必**等于 1——硬性归一化会让「只想加一个支柱」
    #: 变成「必须重算全部」，而它只用于排序。
    weight: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, server_default=text("0.25")
    )
    #: ACTIVE / ARCHIVED，取值域见 PillarStatus
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("profile_id", "name", name="ip_content_pillars_profile_id_name_key"),
        CheckConstraint(
            "status IN ('ACTIVE', 'ARCHIVED')",
            name="ip_content_pillars_status_check",
        ),
        CheckConstraint(
            "weight >= 0 AND weight <= 1",
            name="ip_content_pillars_weight_check",
        ),
        Index(
            "idx_ip_content_pillars_profile",
            "workspace_id",
            "profile_id",
            "status",
        ),
        {
            "comment": (
                "Recurring themes the creator writes about. Referenced by topic fit "
                "reasons, so they are rows, not a JSONB array."
            )
        },
    )

    def __repr__(self) -> str:
        return f"<IpContentPillar {self.name} {self.status}>"


__all__ = ["IpContentPillar", "IpProfile", "IpProfileVersion", "PillarStatus"]
