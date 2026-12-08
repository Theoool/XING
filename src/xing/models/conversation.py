"""对话：一次写作来回的全部消息。

``Conversation``        一次对话。``kind=DRAFT`` 从零聊出一篇，``kind=REVISE``
                        对已有内容继续改。``content_id`` 在首次成稿后回填。
``ConversationMessage`` 对话里的一条消息。**append-only** —— 改简报是插新行
                        并移动会话指针，不是更新旧行（见 ``0016_conversations``）。

``metadata`` 的列名撞上 SQLAlchemy Declarative 的保留属性（``Base.metadata``），
所以 ORM 侧叫 ``extra_metadata``，列名仍是 ``metadata``；Pydantic 用
``validation_alias`` 接上，API 契约不变。这个坑 ``content_versions`` 已经踩过，
这里照抄同一套写法以免两处不一致。
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

#: ``conversations.kind`` / ``status`` 与 ``conversation_messages.role`` / ``kind``
#: 的取值。库里存的就是字符串（CHECK 约束保证），这里只是给调用方一组常量，
#: 避免各处手写 "DRAFT" 拼错。
DRAFT = "DRAFT"
REVISE = "REVISE"
ASK = "ASK"
#: 系统级 Agent 会话。复用同一套消息表，但走 orchestrator 而不是 ASK 检索。
AGENT = "AGENT"

OPEN = "OPEN"
ARCHIVED = "ARCHIVED"

USER = "user"
ASSISTANT = "assistant"
SYSTEM = "system"

TEXT = "TEXT"
BRIEF = "BRIEF"
SEGMENT = "SEGMENT"
NOTICE = "NOTICE"


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("kind IN ('DRAFT', 'REVISE', 'ASK')", name="conversations_kind_check"),
        CheckConstraint("status IN ('OPEN', 'ARCHIVED')", name="conversations_status_check"),
        CheckConstraint(
            "scope_type IS NULL OR scope_type IN ('WORKSPACE', 'ASSET')",
            name="conversations_scope_type_check",
        ),
        CheckConstraint(
            "(scope_type IS NULL AND scope_id IS NULL) "
            "OR (scope_type = 'WORKSPACE' AND scope_id IS NULL) "
            "OR (scope_type = 'ASSET' AND scope_id IS NOT NULL)",
            name="conversations_scope_check",
        ),
        Index("idx_conversations_content", "content_id"),
        Index("idx_conversations_workspace_updated", "workspace_id", text("updated_at DESC")),
        Index(
            "idx_conversations_workspace_kind_updated",
            "workspace_id",
            "kind",
            text("updated_at DESC"),
        ),
        {
            "comment": (
                "One writing conversation. kind=DRAFT starts from nothing; kind=REVISE "
                "continues an existing content row."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="conversations_workspace_id_fkey"),
        nullable=False,
    )
    #: 成稿之后回填。SET NULL 而不是 CASCADE：删文章不该删掉写它的思考过程。
    content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="SET NULL", name="conversations_content_id_fkey"),
        comment=(
            "SET NULL, not CASCADE: deleting an article must not delete the thinking "
            "that produced it."
        ),
    )
    topic_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("topics.id", ondelete="SET NULL", name="conversations_topic_id_fkey"),
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'DRAFT'"))
    #: ASK 会话的范围：WORKSPACE（问全部资产）或 ASSET（只问一篇资产）。
    #: WRITING 会话保持 NULL。
    scope_type: Mapped[str | None] = mapped_column(Text)
    scope_id: Mapped[UUID | None] = mapped_column(Uuid)
    title: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'OPEN'"))
    #: 最新一份「已确认」简报的消息 id。刻意不带外键 —— 见迁移文档。
    current_brief_message_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        comment=(
            "Pointer to the latest confirmed BRIEF message. Deliberately no FK: "
            "conversations -> messages -> conversations would form a cycle, and the "
            "ON DELETE SET NULL backstop would have to write an append-only table."
        ),
    )
    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT", name="conversations_created_by_fkey"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('user', 'assistant', 'system')", name="conversation_messages_role_check"
        ),
        CheckConstraint(
            "kind IN ('TEXT', 'BRIEF', 'SEGMENT', 'NOTICE')",
            name="conversation_messages_kind_check",
        ),
        Index(
            "idx_conversation_messages_conversation",
            "conversation_id",
            text("created_at DESC"),
            "id",
        ),
        {
            "comment": (
                "Append-only. Editing a brief inserts a new row and moves the conversation "
                "pointer; nothing here is ever UPDATEd."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="conversation_messages_workspace_id_fkey"
        ),
        nullable=False,
    )
    conversation_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "conversations.id",
            ondelete="CASCADE",
            name="conversation_messages_conversation_id_fkey",
        ),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'TEXT'"),
        comment=(
            "TEXT = plain reply; BRIEF = structured article brief under metadata.brief; "
            "SEGMENT = segment rewrite result; NOTICE = system/error notice."
        ),
    )
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    #: 列名是 metadata（保留），属性名避开 Declarative 保留字。
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 由队列任务产出时回填，前端据此把实时阶段事件挂到「正在写」的那条气泡上。
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="conversation_messages_task_id_fkey"),
        comment=(
            "Set when this message was produced by a queued task, so the UI can attach "
            "live phase events to the bubble that is still being written."
        ),
    )
    run_id: Mapped[UUID | None] = mapped_column(Uuid)
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="conversation_messages_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


__all__ = [
    "ARCHIVED",
    "ASK",
    "ASSISTANT",
    "BRIEF",
    "Conversation",
    "ConversationMessage",
    "DRAFT",
    "NOTICE",
    "OPEN",
    "REVISE",
    "SEGMENT",
    "SYSTEM",
    "TEXT",
    "USER",
]
