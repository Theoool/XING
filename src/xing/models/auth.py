"""认证相关的四张表：会话、一次性令牌、第三方账号、工作区邀请。

这四张表里只有 ``workspace_invites`` 开了 RLS（它有 workspace_id）。
其余三张是用户级对象，跨工作区存在，RLS 的租户维度表达不了 ——
和 ``workspaces`` 一样，靠应用层每条查询都带 ``user_id`` 来保证不越权。

``token_hash`` 一律存 SHA-256 十六进制。库里没有明文 token，所以
「备份泄露 = 账号被接管」这条路径被堵死。
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE", name="user_sessions_user_id_fkey"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    auth_method: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'password'")
    )
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("token_hash", name="user_sessions_token_hash_unique"),
        Index("idx_user_sessions_user", "user_id", text("last_seen_at DESC")),
        Index(
            "idx_user_sessions_expiry",
            "expires_at",
            postgresql_where=text("revoked_at IS NULL"),
        ),
        CheckConstraint(
            "auth_method IN ('password', 'github')", name="user_sessions_auth_method_check"
        ),
        {
            "comment": (
                "Opaque bearer session. Only sha256(token) is stored; "
                "plaintext never touches the DB."
            )
        },
    )


class AuthToken(Base):
    """邮箱验证 / 重置密码的一次性令牌。

    刻意不删过期行：``used_at`` 非空说明「用过了」，``expires_at`` 已过说明
    「太晚了」，两者的用户提示不同（前者要他重新申请，后者可以给个更明确的
    「链接已过期」）。删掉就分不清了。
    """

    __tablename__ = "auth_tokens"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE", name="auth_tokens_user_id_fkey"),
        nullable=False,
    )
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("token_hash", name="auth_tokens_token_hash_unique"),
        Index("idx_auth_tokens_user", "user_id", "purpose", text("created_at DESC")),
        CheckConstraint(
            "purpose IN ('VERIFY_EMAIL', 'RESET_PASSWORD')", name="auth_tokens_purpose_check"
        ),
        {
            "comment": (
                "Single-use email tokens. Consuming one sets used_at; rows are kept so a "
                "replayed link is distinguishable from an expired one."
            )
        },
    )


class UserOAuthAccount(Base):
    __tablename__ = "user_oauth_accounts"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE", name="user_oauth_accounts_user_id_fkey"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_user_id: Mapped[str] = mapped_column(Text, nullable=False)
    provider_login: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id", name="user_oauth_provider_user_unique"),
        Index("idx_user_oauth_user", "user_id"),
        # 一个用户在同一 provider 下只能绑一个账号，否则「用哪个 GitHub 登录」没有答案。
        Index("user_oauth_user_provider_unique", "user_id", "provider", unique=True),
        CheckConstraint("provider IN ('github')", name="user_oauth_accounts_provider_check"),
    )


class WorkspaceInvite(Base):
    """邀请链接。

    ``payload`` 没有用 JSONB —— 邀请需要被查询（「这个工作区有哪些待接受邀请」）、
    去重（同一邮箱不能重复邀请）、以及过期判断，全部是结构化字段，塞 JSON 里
    只会让这三件事都变难。
    """

    __tablename__ = "workspace_invites"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="workspace_invites_workspace_id_fkey"),
        nullable=False,
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    invited_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT", name="workspace_invites_invited_by_fkey"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="workspace_invites_accepted_by_fkey"),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("token_hash", name="workspace_invites_token_hash_unique"),
        Index("idx_workspace_invites_workspace", "workspace_id", text("created_at DESC")),
        Index(
            "workspace_invites_pending_unique",
            "workspace_id",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
        CheckConstraint(
            "role IN ('ADMIN', 'EDITOR', 'VIEWER')", name="workspace_invites_role_check"
        ),
    )


class AuthMethod:
    PASSWORD = "password"
    GITHUB = "github"


class AuthTokenPurpose:
    VERIFY_EMAIL = "VERIFY_EMAIL"
    RESET_PASSWORD = "RESET_PASSWORD"


class UserStatus:
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DELETED = "DELETED"
