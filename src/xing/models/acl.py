"""Per-resource ACL entries for contents and collections."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class ResourceAcl(Base):
    __tablename__ = "resource_acl"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="resource_acl_workspace_id_fkey"),
        nullable=False,
    )
    resource_type: Mapped[str] = mapped_column(Text, nullable=False)
    resource_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    subject_type: Mapped[str] = mapped_column(Text, nullable=False)
    subject_user_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE", name="resource_acl_subject_user_id_fkey")
    )
    subject_role: Mapped[str | None] = mapped_column(Text)
    capability: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT", name="resource_acl_created_by_fkey"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "resource_type IN ('CONTENT','COLLECTION')",
            name="resource_acl_resource_check",
        ),
        CheckConstraint(
            "(subject_type = 'USER' AND subject_user_id IS NOT NULL AND subject_role IS NULL) "
            "OR (subject_type = 'ROLE' AND subject_user_id IS NULL "
            "AND subject_role IN ('OWNER','ADMIN','EDITOR','VIEWER'))",
            name="resource_acl_subject_check",
        ),
        CheckConstraint(
            "capability IN ('READ','WRITE','MANAGE')",
            name="resource_acl_capability_check",
        ),
        Index(
            "idx_resource_acl_workspace",
            "workspace_id",
            "resource_type",
            "resource_id",
        ),
        Index(
            "idx_resource_acl_user",
            "workspace_id",
            "subject_user_id",
            postgresql_where=text("subject_user_id IS NOT NULL"),
        ),
        Index(
            "resource_acl_unique",
            "resource_type",
            "resource_id",
            "subject_type",
            text("COALESCE(subject_user_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            text("COALESCE(subject_role, '')"),
            "capability",
            unique=True,
        ),
    )


__all__ = ["ResourceAcl"]
