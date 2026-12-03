"""ASK 对话的 API 契约。"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from xing.schemas.conversation import MessageOut

AskScopeType = Literal["WORKSPACE", "ASSET"]


class AskConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    scope_type: AskScopeType = "WORKSPACE"
    scope_id: UUID | None = None

    @model_validator(mode="after")
    def _scope_matches_type(self) -> AskConversationCreate:
        if self.scope_type == "ASSET" and self.scope_id is None:
            raise ValueError("ASSET scope 必须提供 scope_id")
        if self.scope_type == "WORKSPACE" and self.scope_id is not None:
            raise ValueError("WORKSPACE scope 不能提供 scope_id")
        return self


class AskMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class AskCitation(BaseModel):
    n: int
    source_type: Literal["CONTENT", "KNOWLEDGE"]
    source_id: UUID
    title: str
    snippet: str
    chunk_id: UUID
    score: float


class AskSendOut(BaseModel):
    user_message: MessageOut
    assistant_message: MessageOut


__all__ = [
    "AskCitation",
    "AskConversationCreate",
    "AskMessageCreate",
    "AskScopeType",
    "AskSendOut",
]
