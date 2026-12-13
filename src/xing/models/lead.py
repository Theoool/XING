"""``workspace_briefs`` / ``lead_verdicts``：把配置编译成判据，再拿判据判事件。

## 为什么要有 ``workspace_briefs`` 这张表

旧链路的错不是权重，是**判据的输入形态**：``topic_service._collect_phrases`` 把
``strategy_config`` 里每一个字符串都当成关键词，于是「不喊口号，不写「在这个时代」」
这种整句、账号名「云中旧时」、标题格式术语「感叹号」「数字列表」全部进了词表。
它们永远不会出现在某条新闻的标题里，命中数恒为 0 —— 实测 9400 条待调研线索的
相关性均值 0.0071，排序 98.6% 由「多新 + 有没有链接」决定。

所以这里不再把配置当词表，而是把配置**编译**成结构化判据并存下来：

* ``identity``：写给谁、什么口吻、不写什么 —— 一句话，判定的总纲；
* ``pillars[].must_have / must_not``：从 ``pillar.rule`` 抽出来的可核对条件
  （「必须有一个具体到能拍照的画面」→ 具体场景清单；「不写探店不写测评」→ 禁令）；
* ``guards``：全局红线，来自 ``risks.content``；
* ``title_rules``：来自 ``strategy.titles``，用于改写标题。

``share`` 一律沿用配置里的原值，**不采信模型给的比例**：份量是用户的决定，
模型只负责把规则翻译成可核对的条件。``version`` 是输入快照的指纹，配置一改
指纹就变，旧判据自动失效，不需要手工清理缓存。

## 为什么 ``lead_verdicts`` 的 evidence 是普通 text 而不是 jsonb

一条判定只允许一个证据，且它必须是 ``title`` 或 ``summary`` 的**原文子串**。
落成单值而不是数组，是为了让「证据可核验」这件事变成一个约束而不是一句承诺：
一个字段、一段原文，前端标红即失败。``evidence_field`` 记住它出自哪个字段，
否则标题和摘要拼在一起做子串校验时，跨字段的拼接会被误判为命中。
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class WorkspaceBrief(Base):
    """一个工作区某个版本的判据。同一时刻只有一条 ``is_active``。"""

    __tablename__ = "workspace_briefs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="workspace_briefs_workspace_id_fkey"),
        nullable=False,
    )
    #: 输入快照指纹。配置或画像任一处改动，这个值就变，旧判据随之下岗。
    version: Mapped[str] = mapped_column(Text, nullable=False)

    identity: Mapped[str] = mapped_column(Text, nullable=False)
    #: [{id, name, share, must_have[], must_not[], example_angles[]}]
    pillars: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    #: 全局红线，逐条可核对，来自 risks.content 与画像里的拒绝项。
    guards: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: {max_chars, ban[], style}
    title_rules: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 编译时用到的输入摘要（pillar 条数、痛点条数、资产条数…），排障时不用回看配置。
    source_snapshot: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    #: ``llm`` 表示条件由模型从 rule 翻译而来；``rule`` 表示纯规则兜底（无模型可用时）。
    compiled_by: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'llm'"))
    model: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "version", name="workspace_briefs_version_key"),
        # 一个工作区同时只有一版生效。部分唯一索引把「忘记关旧版」变成写不进去，
        # 而不是靠调用方自觉。
        Index(
            "workspace_briefs_one_active",
            "workspace_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )


class LeadVerdict(Base):
    """一条事件在某版判据下的判定结果。"""

    __tablename__ = "lead_verdicts"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="lead_verdicts_workspace_id_fkey"),
        nullable=False,
    )
    event_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "external_events.id", ondelete="CASCADE", name="lead_verdicts_event_id_fkey"
        ),
        nullable=False,
    )
    #: 判据版本而不是 brief 主键：重新编译出同样指纹的 brief 时判据不必重跑。
    brief_version: Mapped[str] = mapped_column(Text, nullable=False)

    #: topic（能直接立项）/ material（能当素材，不能立项）/ none（与你无关）
    tier: Mapped[str] = mapped_column(Text, nullable=False)
    #: scene / phrase：入口类型。NULL 表示模型没给出，不阻断旧数据。
    kind: Mapped[str | None] = mapped_column(Text)
    #: NEW / SAVED / RESEARCHING / TOPIC / IGNORED
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'NEW'"))
    #: 一个事件最多 3 条线索，0 是最推荐的一条。
    clue_index: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    pillar_id: Mapped[str | None] = mapped_column(Text)
    pillar_name: Mapped[str | None] = mapped_column(Text)
    #: 按 title_rules 改写过的标题，而不是原文标题。
    headline: Mapped[str | None] = mapped_column(Text)
    #: 一句角度：从哪个口子写进去。
    angle: Mapped[str | None] = mapped_column(Text)
    #: 必须是 title / summary 的原文子串，由代码校验；校验不过的判定不入库。
    evidence: Mapped[str | None] = mapped_column(Text)
    evidence_field: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, server_default=text("0")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    judged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "event_id",
            "brief_version",
            "clue_index",
            name="lead_verdicts_workspace_event_brief_clue_key",
        ),
        Index("lead_verdicts_tier", "workspace_id", "brief_version", "tier"),
        Index("lead_verdicts_status", "workspace_id", "brief_version", "status"),
    )
