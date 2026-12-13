"""用户 / 工作区的模型连接。

一行代表「一个厂商 + 一个 Base URL + 一个加密后的 API Key + 一组模型名」。
API Key 只以密文形式落库；``api_key_last4`` 只用于 UI 展示，``api_key_fingerprint``
用于去重/审计，不存明文。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class ModelConnection(Base):
    __tablename__ = "model_connections"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    owner_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'USER'"))
    owner_user_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id", ondelete="CASCADE", name="model_connections_owner_user_id_fkey"
        ),
    )
    workspace_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="model_connections_workspace_id_fkey"),
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_last4: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    key_version: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("1")
    )
    capabilities: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{CHAT}'::text[]")
    )
    chat_model: Mapped[str | None] = mapped_column(Text)
    embedding_model: Mapped[str | None] = mapped_column(Text)
    fast_model: Mapped[str | None] = mapped_column(Text)
    smart_model: Mapped[str | None] = mapped_column(Text)
    embedding_dim: Mapped[int | None] = mapped_column(Integer)
    input_price_per_1k: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, server_default=text("0")
    )
    output_price_per_1k: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, server_default=text("0")
    )
    max_output_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("8192")
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_test_error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL", name="model_connections_created_by_fkey")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "(owner_type = 'USER' AND owner_user_id IS NOT NULL AND workspace_id IS NULL) OR "
            "(owner_type = 'WORKSPACE' AND owner_user_id IS NULL AND workspace_id IS NOT NULL)",
            name="model_connections_owner_check",
        ),
        CheckConstraint(
            "status IN ('ACTIVE','DISABLED','INVALID')",
            name="model_connections_status_check",
        ),
        CheckConstraint("key_version >= 1", name="model_connections_key_version_check"),
        CheckConstraint(
            "cardinality(capabilities) >= 1 AND capabilities <@ ARRAY['CHAT','EMBEDDING']::text[]",
            name="model_connections_capabilities_check",
        ),
        CheckConstraint(
            "NOT ('CHAT' = ANY(capabilities)) OR chat_model IS NOT NULL",
            name="model_connections_chat_model_check",
        ),
        CheckConstraint(
            "NOT ('EMBEDDING' = ANY(capabilities)) OR "
            "(embedding_model IS NOT NULL AND embedding_dim IS NOT NULL)",
            name="model_connections_embedding_model_check",
        ),
        CheckConstraint(
            "input_price_per_1k >= 0 AND output_price_per_1k >= 0",
            name="model_connections_price_check",
        ),
        CheckConstraint("max_output_tokens > 0", name="model_connections_max_output_check"),
        Index(
            "model_connections_user_name",
            "owner_user_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("owner_type = 'USER'"),
        ),
        Index(
            "model_connections_workspace_name",
            "workspace_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("owner_type = 'WORKSPACE'"),
        ),
        Index(
            "model_connections_user_default",
            "owner_user_id",
            unique=True,
            postgresql_where=text("owner_type = 'USER' AND is_default"),
        ),
        Index(
            "model_connections_workspace_default",
            "workspace_id",
            unique=True,
            postgresql_where=text("owner_type = 'WORKSPACE' AND is_default"),
        ),
        Index(
            "model_connections_user",
            "owner_user_id",
            text("created_at DESC"),
            postgresql_where=text("owner_type = 'USER'"),
        ),
        Index(
            "model_connections_workspace",
            "workspace_id",
            text("created_at DESC"),
            postgresql_where=text("owner_type = 'WORKSPACE'"),
        ),
        Index("model_connections_owner_status", "owner_user_id", "workspace_id", "status"),
    )

    def __repr__(self) -> str:
        return f"<ModelConnection {self.name} {self.provider}>"


class WorkspaceModelSetting(Base):
    __tablename__ = "workspace_model_settings"

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="workspace_model_settings_workspace_id_fkey",
        ),
        primary_key=True,
    )
    embedding_connection_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "model_connections.id",
            ondelete="SET NULL",
            name="workspace_model_settings_embedding_connection_id_fkey",
        ),
    )
    embedding_model: Mapped[str | None] = mapped_column(Text)
    embedding_dim: Mapped[int | None] = mapped_column(Integer)
    updated_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id", ondelete="SET NULL", name="workspace_model_settings_updated_by_fkey"
        ),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "embedding_dim IS NULL OR embedding_dim = 1024",
            name="workspace_model_settings_dim_check",
        ),
    )


__all__ = ["ModelConnection", "WorkspaceModelSetting"]
