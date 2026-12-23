"""IP 叙事卡（v4）：``ip_narrative_versions`` —— 「我怎么看」的版本化快照。

``ip_profiles`` 回答「我是谁」，``creator_voice_*`` 回答「我怎么说」；这里补
「我怎么看」：母题、立场、评价姿态、常打的冲突、证据偏好、开场/结构偏好、禁用边界。

照 ``ip_profile_versions`` 的不可变版本模式：只 INSERT，``version_number`` 递增，
最新一版就是「当前卡」。``card`` 是 JSONB（见 ``xing.schemas.ip_narrative.IpNarrativeCard``）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class IpNarrativeVersion(Base):
    """一条 IP 叙事卡版本（不可变快照）。"""

    __tablename__ = "ip_narrative_versions"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "version_number", name="ip_narrative_versions_ws_version_key"
        ),
        CheckConstraint("version_number >= 1", name="ip_narrative_versions_version_check"),
        Index("idx_ip_narrative_versions_workspace", "workspace_id", "version_number"),
        {"comment": "Versioned IP narrative card (motifs/positions/evaluation posture)."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="ip_narrative_versions_workspace_id_fkey",
        ),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 见 ``xing.schemas.ip_narrative.IpNarrativeCard`` 的字段。
    card: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 每个字段的证据（段落/资产 id），可选。
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    change_summary: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id", ondelete="SET NULL", name="ip_narrative_versions_created_by_fkey"
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    def __repr__(self) -> str:
        return f"<IpNarrativeVersion v{self.version_number}>"


__all__ = ["IpNarrativeVersion"]
