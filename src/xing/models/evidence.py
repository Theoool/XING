"""证据层：断言（claims）与引用区间（evidence_spans）。

两者分工：claim 是「这句话要证明什么」，span 是「原文里哪一段在证明它」。
中间不设第三张表 —— 关系直接挂在 claim_evidence 上，查一条断言的全部出处
是一条 join，没有 N+1。
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, Uuid
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class Claim(Base):
    __tablename__ = "claims"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=sa_text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="claims_workspace_fkey"),
        nullable=False,
    )
    topic_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("topics.id", ondelete="CASCADE", name="claims_topic_fkey")
    )
    editorial_run_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "editorial_runs.id", ondelete="SET NULL", name="claims_editorial_run_fkey"
        ),
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    #: 规范化文本的 sha1，幂等键的一部分。
    text_hash: Mapped[str] = mapped_column(Text, nullable=False)
    #: FACT / INFERENCE / OPINION
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    #: FULL / PARTIAL / NONE —— 由机检给出，不由模型自评。
    support: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )
    superseded_by: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("claims.id", ondelete="SET NULL", name="claims_superseded_by_fkey")
    )

    __table_args__ = (
        CheckConstraint("kind IN ('FACT','INFERENCE','OPINION')", name="claims_kind_check"),
        CheckConstraint(
            "support IN ('FULL','PARTIAL','NONE')", name="claims_support_check"
        ),
        Index(
            "claims_topic_text",
            "topic_id",
            "text_hash",
            unique=True,
            postgresql_where=sa_text("topic_id IS NOT NULL"),
        ),
        Index("claims_workspace", "workspace_id", sa_text("created_at DESC")),
    )


class ClaimEvidence(Base):
    __tablename__ = "claim_evidence"

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="claim_evidence_workspace_fkey"),
        nullable=False,
    )
    claim_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("claims.id", ondelete="CASCADE", name="claim_evidence_claim_fkey"),
        primary_key=True,
    )
    event_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "external_events.id", ondelete="CASCADE", name="claim_evidence_event_fkey"
        ),
        primary_key=True,
    )
    span_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("evidence_spans.id", ondelete="SET NULL", name="claim_evidence_span_fkey")
    )
    #: SUPPORTS / CONTRADICTS / CONTEXT
    relation: Mapped[str] = mapped_column(Text, primary_key=True)

    __table_args__ = (
        CheckConstraint(
            "relation IN ('SUPPORTS','CONTRADICTS','CONTEXT')",
            name="claim_evidence_relation_check",
        ),
        Index("claim_evidence_event", "workspace_id", "event_id"),
    )


class EvidenceSpan(Base):
    __tablename__ = "evidence_spans"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=sa_text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="evidence_spans_workspace_fkey"),
        nullable=False,
    )
    event_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("external_events.id", ondelete="CASCADE", name="evidence_spans_event_fkey"),
        nullable=False,
    )
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    #: quote ± 300 字。进 prompt 的是这个，不是那一句话。
    window_text: Mapped[str] = mapped_column(Text, nullable=False)
    quote_hash: Mapped[str] = mapped_column(Text, nullable=False)
    #: FULLTEXT / SNIPPET。摘要级引用只能算 PARTIAL。
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "origin IN ('FULLTEXT','SNIPPET')", name="evidence_spans_origin_check"
        ),
        CheckConstraint("end_offset > start_offset", name="evidence_spans_range_check"),
        Index(
            "evidence_spans_event_quote",
            "event_id",
            "quote_hash",
            unique=True,
        ),
        Index("evidence_spans_workspace", "workspace_id", sa_text("created_at DESC")),
    )
